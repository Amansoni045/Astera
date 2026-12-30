import type { HistoryEntry } from "./types";

const STORAGE_KEY = "astera_session_history";
const MAX_ENTRIES = 50;

/**
 * Returns transient history for anonymous users (sessionStorage only).
 * Automatically clears when browser tab/session is closed.
 */
export function getHistory(): HistoryEntry[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as HistoryEntry[]) : [];
  } catch {
    return [];
  }
}

export function addHistoryEntry(entry: HistoryEntry): void {
  if (typeof window === "undefined") return;
  const existing = getHistory().filter((e) => e.id !== entry.id);
  const updated = [entry, ...existing].slice(0, MAX_ENTRIES);
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(updated));
}
