import type { ResearchResult } from "./types";

function getApiBase(): string {
  if (typeof window !== "undefined") {
    const envUrl = process.env.NEXT_PUBLIC_API_URL?.trim();
    if (envUrl) {
      const withProtocol = /^https?:\/\//i.test(envUrl) ? envUrl : `https://${envUrl}`;
      return withProtocol.replace(/\/+$/, "");
    }
  }
  return process.env.NEXT_PUBLIC_API_URL?.trim().replace(/\/+$/, "") || "http://localhost:8000";
}

const API_BASE = getApiBase();

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function researchTopic(topic: string, timeoutMs = 60000): Promise<ResearchResult> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(`${API_BASE}/research`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic }),
      signal: controller.signal,
    });

    clearTimeout(timeoutId);

    if (!response.ok) {
      const raw = await response.text().catch(() => "Unknown error");
      let detail = raw;
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && "detail" in parsed) {
          detail = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
        }
      } catch {
        // Not JSON, use raw text
      }
      throw new ApiError(detail, response.status);
    }

    return (await response.json()) as ResearchResult;
  } catch (err: any) {
    clearTimeout(timeoutId);
    if (err.name === "AbortError") {
      throw new ApiError("Request timed out. Please try again.", 408);
    }
    throw err;
  }
}

async function pingHealth(timeoutMs = 5000, signal?: AbortSignal): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort, { once: true });

  try {
    const res = await fetch(`${API_BASE}/health`, {
      method: "GET",
      cache: "no-store",
      signal: controller.signal,
    });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}

/**
 * Probes /health before opening the SSE stream.
 * If the backend is cold-starting (e.g. Render free tier), invokes onWaking
 * while polling until /health returns 200 OK or maxWaitMs expires.
 */
export async function ensureBackendAwake(
  onWaking: (elapsedSeconds: number) => void,
  signal?: AbortSignal,
  maxWaitMs = 75000,
): Promise<void> {
  const startedAt = Date.now();
  let wakingNotified = false;

  const slowTimer = setTimeout(() => {
    if (!signal?.aborted) {
      wakingNotified = true;
      onWaking(Math.max(1, Math.round((Date.now() - startedAt) / 1000)));
    }
  }, 1500);

  try {
    const firstOk = await pingHealth(5000, signal);
    clearTimeout(slowTimer);
    if (firstOk) return;

    while (!signal?.aborted) {
      const elapsedSec = Math.max(1, Math.round((Date.now() - startedAt) / 1000));
      if (!wakingNotified || elapsedSec > 0) {
        wakingNotified = true;
        onWaking(elapsedSec);
      }

      if (Date.now() - startedAt >= maxWaitMs) {
        throw new Error(
          "Backend server did not respond in time (cold start or offline). Please verify server status and retry.",
        );
      }

      await new Promise<void>((resolve, reject) => {
        const waitTimer = setTimeout(resolve, 3000);
        signal?.addEventListener(
          "abort",
          () => {
            clearTimeout(waitTimer);
            reject(new DOMException("Aborted", "AbortError"));
          },
          { once: true },
        );
      });

      if (await pingHealth(5000, signal)) {
        return;
      }
    }
  } finally {
    clearTimeout(slowTimer);
  }
}

export function streamResearchTopic(
  topic: string,
  onEvent: (event: string, data: any) => void,
  onError: (errMessage: string) => void,
): () => void {
  const url = `${API_BASE}/research/stream?topic=${encodeURIComponent(topic)}`;
  let eventSource: EventSource | null = new EventSource(url);
  let isFinished = false;
  let stallTimer: ReturnType<typeof setTimeout> | null = null;
  const STALL_TIMEOUT_MS = 45000;

  const clearStallTimer = () => {
    if (stallTimer) {
      clearTimeout(stallTimer);
      stallTimer = null;
    }
  };

  const resetStallTimer = () => {
    clearStallTimer();
    stallTimer = setTimeout(() => {
      if (!isFinished && eventSource) {
        isFinished = true;
        eventSource.close();
        eventSource = null;
        onError(
          "Connection to the research backend stalled (no updates received for 45s). Please retry.",
        );
      }
    }, STALL_TIMEOUT_MS);
  };

  resetStallTimer();

  const events = [
    "search_started",
    "search_completed",
    "reader_started",
    "reader_completed",
    "writer_started",
    "writer_completed",
    "critic_started",
    "critic_completed",
    "heartbeat",
    "finished",
    "error",
  ];

  events.forEach((eventName) => {
    eventSource?.addEventListener(eventName, (e: MessageEvent) => {
      resetStallTimer();
      let parsed: any = e.data;
      try {
        parsed = JSON.parse(e.data);
      } catch {
        // Keep raw string if not JSON
      }

      if (eventName === "finished" || eventName === "error") {
        isFinished = true;
        clearStallTimer();
      }

      onEvent(eventName, parsed);

      if ((eventName === "finished" || eventName === "error") && eventSource) {
        eventSource.close();
        eventSource = null;
      }
    });
  });

  eventSource.onerror = () => {
    // Only fire error if stream closed unexpectedly before finished/error event
    if (!isFinished && eventSource) {
      isFinished = true;
      clearStallTimer();
      onError("Unable to connect to the backend research service. Please verify server status.");
      eventSource.close();
      eventSource = null;
    }
  };

  return () => {
    isFinished = true;
    clearStallTimer();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  };
}
