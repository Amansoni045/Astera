"use client";

import { useEffect, useRef, useState } from "react";
import { useSession } from "next-auth/react";
import { ensureBackendAwake, ResearchError, streamResearchTopic, type Progress } from "@/lib/api";
import { getHistory, addHistoryEntry } from "@/lib/history";
import { messagesToTurns, previousResearch } from "@/lib/turns";
import type {
  ChatTurn,
  ConversationSummary,
  FullConversation,
  HistoryEntry,
  PipelineStage,
  ResearchResult,
} from "@/lib/types";

export function useConversation() {
  const { data: session, status } = useSession();
  const userId = session?.user?.id;
  const isAuthenticated = status === "authenticated" && Boolean(userId);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [localEntries, setLocalEntries] = useState<HistoryEntry[]>([]);
  const [activeId, setActiveId] = useState<string>();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [stage, setStage] = useState<PipelineStage>("idle");
  const [completedStages, setCompletedStages] = useState<Set<string>>(new Set());
  const [statusDetail, setStatusDetail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLimitError, setIsLimitError] = useState(false);
  const activeRequest = useRef<AbortController | null>(null);

  function refreshConversations(signal?: AbortSignal) {
    return fetch("/api/conversations", { signal })
      .then((response) => {
        if (!response.ok) throw new Error();
        return response.json();
      })
      .then(setConversations)
      .catch(() => {
        if (!signal?.aborted) setError("Could not refresh conversations.");
      });
  }

  useEffect(() => {
    const controller = new AbortController();
    if (isAuthenticated) {
      refreshConversations(controller.signal);
    } else {
      // Read browser storage after hydration.
      queueMicrotask(() => {
        if (!controller.signal.aborted) setLocalEntries(getHistory());
      });
    }
    return () => {
      controller.abort();
      activeRequest.current?.abort();
    };
  }, [isAuthenticated, userId]);

  function newResearch() {
    activeRequest.current?.abort();
    setActiveId(undefined);
    setTurns([]);
    setStage("idle");
    setError(null);
    setIsLimitError(false);
  }

  async function loadConversation(id: string) {
    if (!isAuthenticated || id === activeId) return;
    const controller = new AbortController();
    activeRequest.current?.abort();
    activeRequest.current = controller;
    try {
      const response = await fetch(`/api/conversations/${id}`, { signal: controller.signal });
      if (!response.ok) throw new Error();
      const conversation: FullConversation = await response.json();
      if (controller.signal.aborted) return;
      setActiveId(id);
      setTurns(messagesToTurns(conversation.messages));
      setStage("done");
      setError(null);
    } catch {
      if (!controller.signal.aborted) {
        setStage("idle");
        setTurns((items) => items.filter((turn) => !turn.isStreaming));
        setError("Failed to load conversation history.");
      }
    }
  }

  function selectLocalEntry(entry: HistoryEntry) {
    activeRequest.current?.abort();
    setActiveId(entry.id);
    setTurns(
      entry.turns ?? [
        {
          id: entry.id,
          userPrompt: entry.topic,
          userTimestamp: entry.timestamp,
          result: entry.result,
        },
      ],
    );
    setStage("done");
    setError(null);
  }

  function showProgress(event: string, data: Progress) {
    const step = data.stage;
    if (step && event.endsWith("_started")) setStage(step);
    if (step && event.endsWith("_completed")) {
      setCompletedStages((previous) => new Set([...previous, step]));
    }
    if (data.status) setStatusDetail(data.status);
    if (data.found_sources !== undefined) setStatusDetail(`Found ${data.found_sources} sources`);
    if (data.total_pages !== undefined) setStatusDetail(`Reading top ${data.total_pages} sources...`);
    if (data.scraped_pages !== undefined) setStatusDetail(`Extracted ${data.scraped_pages} pages`);
    if (data.elapsed && data.elapsed >= 12) setStatusDetail(`Working for ${data.elapsed}s...`);
  }

  async function saveTurn(
    prompt: string,
    result: ResearchResult,
    updated: ChatTurn[],
    signal: AbortSignal,
  ) {
    if (!isAuthenticated) {
      const id = activeId ?? crypto.randomUUID();
      addHistoryEntry({
        id,
        topic: updated[0].userPrompt,
        timestamp: Date.now(),
        turns: updated,
      });
      setActiveId(id);
      setLocalEntries(getHistory());
      return;
    }
    const path = activeId ? `/api/conversations/${activeId}/messages` : "/api/conversations";
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, result }),
    });
    if (!response.ok) throw new Error("Failed to save");
    const saved: FullConversation = await response.json();
    if (!signal.aborted) setActiveId(saved.id);
    void refreshConversations();
  }

  async function executeResearchPrompt(prompt: string) {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const { signal } = controller;
    const turn = { id: crypto.randomUUID(), userPrompt: prompt, userTimestamp: Date.now() };
    const history = turns.filter((item) => item.result);
    setTurns([...history, { ...turn, isStreaming: true }]);
    setError(null);
    setIsLimitError(false);
    setStage("searching");
    setCompletedStages(new Set());
    setStatusDetail("Connecting to research backend...");

    try {
      await ensureBackendAwake(signal, () => {
        if (signal.aborted) return;
        setStage("waking");
        setStatusDetail("Starting the research server. This may take up to a minute.");
      });
      if (signal.aborted) return;
      setStage("searching");
      setStatusDetail("Starting research...");
      const result = await streamResearchTopic(prompt, previousResearch(history), signal, showProgress);
      if (signal.aborted) return;
      const updated = [...history, { ...turn, result }];
      setTurns(updated);
      try {
        await saveTurn(prompt, result, updated, signal);
      } catch {
        if (!signal.aborted) setError("Your report is ready, but we could not save it to history.");
      }
      if (!signal.aborted) setStage("done");
    } catch (failure) {
      if (signal.aborted) return;
      setStage("error");
      setError(failure instanceof Error ? failure.message : "Unable to complete research.");
      setIsLimitError(failure instanceof ResearchError && failure.rateLimited);
      setTurns([...history, turn]);
    }
  }

  async function changeConversation(id: string, changes?: { title?: string; isPinned?: boolean }) {
    if (!isAuthenticated) return;
    try {
      const response = await fetch(`/api/conversations/${id}`, {
        method: changes ? "PATCH" : "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes),
      });
      if (!response.ok) throw new Error();
      if (!changes && id === activeId) newResearch();
      await refreshConversations();
    } catch {
      setError("Could not update the conversation. Please try again.");
    }
  }

  return {
    isAuthenticated,
    conversations,
    localEntries,
    turns,
    stage,
    completedStages,
    statusDetail,
    error,
    isLimitError,
    newResearch,
    loadConversation,
    selectLocalEntry,
    executeResearchPrompt,
    activeConversationId: isAuthenticated ? activeId : undefined,
    activeLocalId: isAuthenticated ? undefined : activeId,
    renameConversation: (id: string, title: string) => changeConversation(id, { title }),
    pinConversation: (id: string, isPinned: boolean) => changeConversation(id, { isPinned }),
    deleteConversation: (id: string) => changeConversation(id),
    resetConversations: () => {
      setConversations([]);
      newResearch();
    },
  };
}
