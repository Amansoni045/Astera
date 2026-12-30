import { getCustomApiKeys, hasAnyCustomKey } from "./apiKeys";
import type { ResearchResult } from "./types";

const url = process.env.NEXT_PUBLIC_API_URL?.trim().replace(/\/+$/, "") || "http://localhost:8000";
const API_BASE = /^https?:\/\//i.test(url) ? url : `https://${url}`;

export class ResearchError extends Error {
  constructor(
    message: string,
    public rateLimited = false,
  ) {
    super(message);
  }
}

// Render can take up to a minute to wake up after inactivity.
export async function ensureBackendAwake(signal: AbortSignal, onWaking: () => void) {
  const deadline = Date.now() + 75000;
  const timer = setTimeout(onWaking, 1500);
  try {
    while (Date.now() < deadline) {
      signal.throwIfAborted();
      try {
        const response = await fetch(`${API_BASE}/health`, {
          cache: "no-store",
          signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
        });
        if (response.ok) return;
      } catch {
        signal.throwIfAborted();
      }
      onWaking();
      await new Promise((resolve) => setTimeout(resolve, 3000));
    }
    throw new Error("Backend did not respond in time. Please retry.");
  } finally {
    clearTimeout(timer);
  }
}

export interface Progress {
  stage?: "searching" | "reading" | "writing";
  status?: string;
  found_sources?: number;
  total_pages?: number;
  scraped_pages?: number;
  elapsed?: number;
}

// A network chunk can contain half an event or several events.
async function* readEvents(body: ReadableStream<Uint8Array>) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += done ? decoder.decode() + "\n\n" : decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const lines = block.split(/\r?\n/);
        const event = lines
          .find((line) => line.startsWith("event:"))
          ?.slice(6)
          .trim();
        const json = lines
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5))
          .join("\n");
        if (event && json) yield { event, data: JSON.parse(json) };
      }
      if (done) return;
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function streamResearchTopic(
  topic: string,
  previous: ResearchResult | undefined,
  signal: AbortSignal,
  onProgress: (event: string, data: Progress) => void,
): Promise<ResearchResult> {
  const keys = getCustomApiKeys();
  const stall = new AbortController();
  const timeout = () => stall.abort();
  let timer = setTimeout(timeout, 45000);
  try {
    const response = await fetch(`${API_BASE}/research/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      signal: AbortSignal.any([signal, stall.signal]),
      body: JSON.stringify({
        topic,
        previous_topic: previous?.topic,
        previous_report: previous?.report.slice(0, 3500),
        api_keys: hasAnyCustomKey(keys) ? keys : undefined,
      }),
    });

    if (!response.ok) {
      const body = await response.json().catch(() => null);
      const message =
        typeof body?.detail === "string" ? body.detail : `Backend returned HTTP ${response.status}.`;
      throw new ResearchError(message, response.status === 429);
    }
    if (!response.body) throw new Error("Streaming is unavailable.");

    for await (const { event, data } of readEvents(response.body)) {
      clearTimeout(timer);
      if (event === "finished") return data;
      if (event === "error") throw new ResearchError(data.detail, data.code === "rate_limit");
      onProgress(event, data);
      timer = setTimeout(timeout, 45000);
    }
    throw new Error("The connection closed before the report arrived. Please retry.");
  } catch (error) {
    if (stall.signal.aborted) throw new Error("No updates for 45 seconds. Please retry.");
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
