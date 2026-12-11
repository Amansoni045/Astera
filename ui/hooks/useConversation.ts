"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { useSession } from "next-auth/react";
import { ensureBackendAwake, isLimitErrorMessage, streamResearchTopic } from "@/lib/api";
import { getHistory, addHistoryEntry, clearHistory } from "@/lib/history";
import type {
  ConversationSummary,
  FullConversation,
  HistoryEntry,
  PipelineStage,
  ResearchResult,
} from "@/lib/types";
import type { ChatTurn } from "@/components/chat/ChatContainer";

export function useConversation() {
  const { data: session, status } = useSession();
  const isAuthenticated = status === "authenticated" && Boolean(session?.user?.id);

  // Authenticated state
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | undefined>();
  const [turns, setTurns] = useState<ChatTurn[]>([]);

  // Anonymous / Local state
  const [localEntries, setLocalEntries] = useState<HistoryEntry[]>([]);
  const [activeLocalId, setActiveLocalId] = useState<string | undefined>();

  // Active Research Streaming state
  const [stage, setStage] = useState<PipelineStage>("idle");
  const [completedStages, setCompletedStages] = useState<Set<string>>(new Set());
  const [statusDetail, setStatusDetail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLimitError, setIsLimitError] = useState(false);
  const cleanupRef = useRef<(() => void) | null>(null);
  const wakeAbortRef = useRef<AbortController | null>(null);
  const turnsRef = useRef<ChatTurn[]>(turns);

  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);

  const cleanupActiveRun = useCallback(() => {
    if (wakeAbortRef.current) {
      wakeAbortRef.current.abort();
      wakeAbortRef.current = null;
    }
    if (cleanupRef.current) {
      cleanupRef.current();
      cleanupRef.current = null;
    }
  }, []);

  // Fetch conversations for authenticated user
  const fetchConversations = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const res = await fetch("/api/conversations");
      if (res.ok) {
        const data = await res.json();
        setConversations(data);
      }
    } catch {
      // Silently handle fetch error
    }
  }, [isAuthenticated]);

  useEffect(() => {
    if (isAuthenticated) {
      fetchConversations();
    } else {
      setLocalEntries(getHistory());
    }
  }, [isAuthenticated, fetchConversations]);

  // Load a full conversation from server
  const loadConversation = useCallback(
    async (id: string) => {
      if (!isAuthenticated) return;
      try {
        const res = await fetch(`/api/conversations/${id}`);
        if (res.ok) {
          const full: FullConversation = await res.json();
          setActiveConversationId(full.id);
          setActiveLocalId(undefined);

          // Group messages into turns
          const loadedTurns: ChatTurn[] = [];
          for (let i = 0; i < full.messages.length; i++) {
            const msg = full.messages[i];
            if (msg.role === "user") {
              const assistantMsg = full.messages[i + 1];
              const resultData: ResearchResult | null = assistantMsg?.researchSession
                ? {
                    topic: assistantMsg.researchSession.topic,
                    search_results: assistantMsg.researchSession.searchResults,
                    scraped_content: assistantMsg.researchSession.scrapedContent,
                    report: assistantMsg.researchSession.report,
                    feedback: assistantMsg.researchSession.feedback,
                  }
                : null;

              loadedTurns.push({
                id: msg.id,
                userPrompt: msg.content,
                userTimestamp: msg.createdAt,
                result: resultData,
              });
            }
          }
          setTurns(loadedTurns);
          setStage("done");
        }
      } catch {
        setError("Failed to load conversation history.");
      }
    },
    [isAuthenticated],
  );

  // Select anonymous local history entry
  const selectLocalEntry = useCallback((entry: HistoryEntry) => {
    setActiveLocalId(entry.id);
    setActiveConversationId(undefined);
    setTurns([
      {
        id: entry.id,
        userPrompt: entry.topic,
        userTimestamp: entry.timestamp,
        result: entry.result,
      },
    ]);
    setStage("done");
  }, []);

  // Reset to New Research view
  const newResearch = useCallback(() => {
    cleanupActiveRun();
    setActiveConversationId(undefined);
    setActiveLocalId(undefined);
    setTurns([]);
    setStage("idle");
    setCompletedStages(new Set());
    setStatusDetail(null);
    setError(null);
    setIsLimitError(false);
  }, [cleanupActiveRun]);

  // Run research for a prompt (either brand new conversation or follow-up)
  const executeResearchPrompt = useCallback(
    async (prompt: string) => {
      cleanupActiveRun();
      setError(null);
      setIsLimitError(false);
      setStage("searching");
      setCompletedStages(new Set());
      setStatusDetail("Connecting to research backend...");

      const turnId = `turn-${Date.now()}`;
      const newTurn: ChatTurn = {
        id: turnId,
        userPrompt: prompt,
        userTimestamp: Date.now(),
        isStreaming: true,
      };

      // Instantly append turn to main workspace
      setTurns((prev) => [...prev, newTurn]);

      // OPTIMISTIC SIDEBAR CREATION (FLOW 2)
      let currentActiveId = activeConversationId;
      let currentLocalId = activeLocalId;

      if (!isAuthenticated && !currentLocalId) {
        const tempLocalId = `session-${Date.now()}`;
        const newLocalEntry: HistoryEntry = {
          id: tempLocalId,
          topic: prompt,
          timestamp: Date.now(),
          result: null as unknown as ResearchResult,
        };
        setLocalEntries((prev) => [newLocalEntry, ...prev]);
        setActiveLocalId(tempLocalId);
        currentLocalId = tempLocalId;
      } else if (isAuthenticated && !currentActiveId) {
        const tempConvId = `temp-${Date.now()}`;
        const newConvSummary: ConversationSummary = {
          id: tempConvId,
          userId: session?.user?.id || "temp-user",
          title: prompt,
          createdAt: new Date().toISOString(),
          updatedAt: new Date().toISOString(),
          isPinned: false,
          isArchived: false,
          messageCount: 1,
        };
        setConversations((prev) => [newConvSummary, ...prev]);
        setActiveConversationId(tempConvId);
        currentActiveId = tempConvId;
      }

      const wakeController = new AbortController();
      wakeAbortRef.current = wakeController;

      try {
        await ensureBackendAwake((elapsed) => {
          setStage("waking");
          setStatusDetail(
            `Waking up backend server (${elapsed}s)... Render free-tier servers can take 30-60s after sleeping.`,
          );
        }, wakeController.signal);
      } catch (wakeErr: any) {
        if (wakeErr?.name === "AbortError") return;
        setStage("error");
        setStatusDetail(null);
        setError(
          wakeErr?.message ||
            "Backend server did not respond. Please verify Render service status and retry.",
        );
        setTurns((prev) =>
          prev.map((t) => (t.id === turnId ? { ...t, isStreaming: false } : t)),
        );
        return;
      }

      if (wakeController.signal.aborted) return;
      setStage("searching");
      setStatusDetail("Starting research pipeline...");

      // Check if there is a substantive prior research turn for follow-up context
      const priorResearchTurn = [...turnsRef.current]
        .reverse()
        .find(
          (t) =>
            t.result?.report &&
            Boolean(t.result.search_results || t.result.scraped_content || t.result.report.length > 350),
        );

      const followupContext = priorResearchTurn?.result
        ? {
            previousTopic: priorResearchTurn.result.topic,
            previousReport: priorResearchTurn.result.report.slice(0, 3500),
          }
        : undefined;

      const closeStream = streamResearchTopic(
        prompt,
        async (eventName, data) => {
          switch (eventName) {
            case "search_started":
              setStage("searching");
              setStatusDetail(data?.status || "Planning search queries...");
              break;
            case "search_completed":
              setCompletedStages((prev) => new Set([...prev, "searching"]));
              setStatusDetail(
                typeof data?.found_sources === "number"
                  ? `Found ${data.found_sources} sources`
                  : null,
              );
              break;
            case "reader_started":
              setStage("reading");
              setStatusDetail(
                typeof data?.total_pages === "number"
                  ? `Reading top ${data.total_pages} sources...`
                  : "Reading sources...",
              );
              break;
            case "reader_completed":
              setCompletedStages((prev) => new Set([...prev, "reading"]));
              setStatusDetail(
                typeof data?.scraped_pages === "number"
                  ? `Extracted ${data.scraped_pages} pages`
                  : null,
              );
              break;
            case "writer_started":
              setStage("writing");
              setStatusDetail(data?.status || "Synthesizing report...");
              break;
            case "writer_completed":
              setCompletedStages((prev) => new Set([...prev, "writing"]));
              break;
            case "critic_started":
              setStage("checking");
              setStatusDetail("Reviewing completeness and accuracy...");
              break;
            case "critic_completed":
              setCompletedStages((prev) => new Set([...prev, "checking"]));
              break;
            case "heartbeat":
              if (typeof data?.elapsed === "number" && data.elapsed >= 12) {
                setStatusDetail(`Backend actively working (${data.elapsed}s elapsed)...`);
              }
              break;
            case "finished": {
              cleanupRef.current = null;
              setCompletedStages(new Set(["searching", "reading", "writing"]));
              setStage("done");
              setStatusDetail(null);

              const resultPayload = data as ResearchResult;

              // Update active turn in state
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === turnId
                    ? { ...t, result: resultPayload, isStreaming: false }
                    : t,
                ),
              );

              // Auto-save: Authenticated vs Anonymous
              if (isAuthenticated) {
                try {
                  const targetId = currentActiveId && !currentActiveId.startsWith("temp-")
                    ? currentActiveId
                    : null;

                  if (targetId) {
                    // Follow-up prompt in existing conversation
                    await fetch(`/api/conversations/${targetId}/messages`, {
                      method: "POST",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ prompt, result: resultPayload }),
                    });
                  } else {
                    // Brand new conversation
                    const res = await fetch("/api/conversations", {
                      method: "POST",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ prompt, result: resultPayload }),
                    });
                    if (res.ok) {
                      const created: FullConversation = await res.json();
                      setActiveConversationId(created.id);
                    }
                  }
                  fetchConversations();
                } catch {
                  // Fallback
                }
              } else {
                // Anonymous: session storage save
                const entry: HistoryEntry = {
                  id: currentLocalId || `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
                  topic: prompt,
                  timestamp: Date.now(),
                  result: resultPayload,
                };
                addHistoryEntry(entry);
                setLocalEntries(getHistory());
              }
              break;
            }
            case "error": {
              cleanupRef.current = null;
              setStage("error");
              setStatusDetail(null);
              const detailMsg =
                data?.detail ||
                (typeof data === "string" ? data : null) ||
                "We couldn't complete this research right now. Please try again in a few moments.";
              setIsLimitError(data?.code === "rate_limit" || isLimitErrorMessage(detailMsg));
              setError(detailMsg);
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === turnId ? { ...t, isStreaming: false } : t,
                ),
              );
              break;
            }
          }
        },
        (errMsg, isRateLimit) => {
          cleanupRef.current = null;
          setStage("error");
          setStatusDetail(null);
          setIsLimitError(Boolean(isRateLimit) || isLimitErrorMessage(errMsg));
          setError(errMsg || "We couldn't complete this research right now.");
          setTurns((prev) =>
            prev.map((t) =>
              t.id === turnId ? { ...t, isStreaming: false } : t,
            ),
          );
        },
        followupContext,
      );
      cleanupRef.current = closeStream;
    },
    [activeConversationId, activeLocalId, isAuthenticated, fetchConversations, cleanupActiveRun, session?.user?.id],
  );

  // Rename conversation
  const renameConversation = useCallback(
    async (id: string, newTitle: string) => {
      if (!isAuthenticated) return;
      try {
        setConversations((prev) =>
          prev.map((c) => (c.id === id ? { ...c, title: newTitle } : c)),
        );
        const res = await fetch(`/api/conversations/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: newTitle }),
        });
        if (res.ok) {
          fetchConversations();
        }
      } catch {
        // Silently handle error
      }
    },
    [isAuthenticated, fetchConversations],
  );

  // Pin conversation
  const pinConversation = useCallback(
    async (id: string, isPinned: boolean) => {
      if (!isAuthenticated) return;
      try {
        setConversations((prev) =>
          prev.map((c) => (c.id === id ? { ...c, isPinned } : c)),
        );
        const res = await fetch(`/api/conversations/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ isPinned }),
        });
        if (res.ok) {
          fetchConversations();
        }
      } catch {
        // Silently handle error
      }
    },
    [isAuthenticated, fetchConversations],
  );

  // Archive conversation
  const archiveConversation = useCallback(
    async (id: string, isArchived: boolean) => {
      if (!isAuthenticated) return;
      try {
        setConversations((prev) =>
          prev.map((c) => (c.id === id ? { ...c, isArchived } : c)),
        );
        const res = await fetch(`/api/conversations/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ isArchived }),
        });
        if (res.ok) {
          fetchConversations();
        }
      } catch {
        // Silently handle error
      }
    },
    [isAuthenticated, fetchConversations],
  );

  // Delete conversation (Flow 4: Optimistic deletion)
  const deleteConversation = useCallback(
    async (id: string) => {
      if (!isAuthenticated) return;
      try {
        // Optimistic UI update
        setConversations((prev) => prev.filter((c) => c.id !== id));
        if (activeConversationId === id) {
          newResearch();
        }

        const res = await fetch(`/api/conversations/${id}`, {
          method: "DELETE",
        });
        if (res.ok) {
          fetchConversations();
        }
      } catch {
        // Silently handle error
      }
    },
    [isAuthenticated, activeConversationId, newResearch, fetchConversations],
  );

  const clearLocal = useCallback(() => {
    clearHistory();
    setLocalEntries([]);
    newResearch();
  }, [newResearch]);

  return {
    isAuthenticated,
    conversations,
    localEntries,
    activeConversationId,
    activeLocalId,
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
    renameConversation,
    pinConversation,
    archiveConversation,
    deleteConversation,
    clearLocal,
  };
}
