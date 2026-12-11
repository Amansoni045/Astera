import { getCustomApiKeys, hasAnyCustomKey } from "./apiKeys";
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
    const customKeys = getCustomApiKeys();
    const response = await fetch(`${API_BASE}/research`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        topic,
        api_keys: hasAnyCustomKey(customKeys) ? customKeys : undefined,
      }),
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

export interface StreamFollowupContext {
  previousTopic?: string;
  previousReport?: string;
}

export function isLimitErrorMessage(message?: string | null): boolean {
  if (!message) return false;
  return /out of limit|rate limit|too many requests|quota|resource_exhausted|429|free-tier limit|wait ~?\d+/i.test(
    message,
  );
}

export function streamResearchTopic(
  topic: string,
  onEvent: (event: string, data: any) => void,
  onError: (errMessage: string, isRateLimit?: boolean) => void,
  followupContext?: StreamFollowupContext,
): () => void {
  const url = `${API_BASE}/research/stream`;
  const controller = new AbortController();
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
      if (!isFinished) {
        isFinished = true;
        controller.abort();
        onError(
          "Connection to the research backend stalled (no updates received for 45s). Please retry.",
        );
      }
    }, STALL_TIMEOUT_MS);
  };

  resetStallTimer();

  const dispatchSseBlock = (block: string) => {
    const lines = block.split(/\r?\n/);
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) return;
    resetStallTimer();

    const rawData = dataLines.join("\n");
    let parsed: any = rawData;
    try {
      parsed = JSON.parse(rawData);
    } catch {
      // Keep raw string if not JSON
    }

    if (eventName === "finished" || eventName === "error") {
      isFinished = true;
      clearStallTimer();
    }

    onEvent(eventName, parsed);

    if (eventName === "finished" || eventName === "error") {
      controller.abort();
    }
  };

  (async () => {
    try {
      const customKeys = getCustomApiKeys();
      const response = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify({
          topic,
          previous_topic: followupContext?.previousTopic || undefined,
          previous_report: followupContext?.previousReport
            ? followupContext.previousReport.slice(0, 3500)
            : undefined,
          api_keys: hasAnyCustomKey(customKeys) ? customKeys : undefined,
        }),
        signal: controller.signal,
      });

      if (!response.ok) {
        clearStallTimer();
        isFinished = true;
        const raw = await response.text().catch(() => "");
        let detail = `Backend returned HTTP ${response.status}.`;
        try {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === "object" && "detail" in parsed && parsed.detail) {
            detail = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
          }
        } catch {
          if (raw.trim()) detail = raw.trim();
        }
        onError(detail, response.status === 429 || isLimitErrorMessage(detail));
        return;
      }

      if (!response.body) {
        clearStallTimer();
        isFinished = true;
        onError("Streaming is not supported in this browser response.");
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (!isFinished) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() || "";

        for (const block of parts) {
          if (block.trim()) {
            dispatchSseBlock(block);
          }
          if (isFinished) break;
        }
      }

      if (!isFinished && buffer.trim()) {
        dispatchSseBlock(buffer);
      }

      if (!isFinished) {
        clearStallTimer();
        isFinished = true;
        onError("Connection to the research backend closed unexpectedly. Please retry.");
      }
    } catch (err: any) {
      clearStallTimer();
      if (isFinished || err?.name === "AbortError") {
        return;
      }
      isFinished = true;
      onError("Unable to connect to the backend research service. Please verify server status.");
    }
  })();

  return () => {
    isFinished = true;
    clearStallTimer();
    controller.abort();
  };
}
