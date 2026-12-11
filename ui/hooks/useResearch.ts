"use client";

import { useCallback, useRef, useState } from "react";
import { ensureBackendAwake, isLimitErrorMessage, streamResearchTopic } from "@/lib/api";
import { addHistoryEntry } from "@/lib/history";
import type { PipelineStage, ResearchResult } from "@/lib/types";

interface UseResearchReturn {
  stage: PipelineStage;
  completedStages: Set<string>;
  statusDetail: string | null;
  result: ResearchResult | null;
  error: string | null;
  isLimitError: boolean;
  run: (topic: string) => void;
  reset: () => void;
}

export function useResearch(): UseResearchReturn {
  const [stage, setStage] = useState<PipelineStage>("idle");
  const [completedStages, setCompletedStages] = useState<Set<string>>(new Set());
  const [statusDetail, setStatusDetail] = useState<string | null>(null);
  const [result, setResult] = useState<ResearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLimitError, setIsLimitError] = useState(false);
  const closeStreamRef = useRef<(() => void) | null>(null);
  const wakeAbortRef = useRef<AbortController | null>(null);

  const cleanupStream = () => {
    if (wakeAbortRef.current) {
      wakeAbortRef.current.abort();
      wakeAbortRef.current = null;
    }
    if (closeStreamRef.current) {
      closeStreamRef.current();
      closeStreamRef.current = null;
    }
  };

  const reset = useCallback(() => {
    cleanupStream();
    setStage("idle");
    setCompletedStages(new Set());
    setStatusDetail(null);
    setResult(null);
    setError(null);
    setIsLimitError(false);
  }, []);

  const run = useCallback(async (topic: string) => {
    cleanupStream();
    setStage("searching");
    setCompletedStages(new Set());
    setStatusDetail("Connecting to research backend...");
    setResult(null);
    setError(null);
    setIsLimitError(false);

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
      setError(wakeErr?.message || "Backend server did not respond.");
      return;
    }

    if (wakeController.signal.aborted) return;
    setStage("searching");
    setStatusDetail("Starting research pipeline...");

    const closeStream = streamResearchTopic(
      topic,
      (eventName, data) => {
        switch (eventName) {
          case "search_started":
            setStage("searching");
            setStatusDetail(data?.status || "Planning search queries...");
            break;
          case "search_completed":
            setCompletedStages((prev) => new Set([...prev, "searching"]));
            break;
          case "reader_started":
            setStage("reading");
            setStatusDetail("Reading sources...");
            break;
          case "reader_completed":
            setCompletedStages((prev) => new Set([...prev, "reading"]));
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
            setStatusDetail("Reviewing report...");
            break;
          case "critic_completed":
            setCompletedStages((prev) => new Set([...prev, "checking"]));
            break;
          case "heartbeat":
            if (typeof data?.elapsed === "number" && data.elapsed >= 12) {
              setStatusDetail(`Backend actively working (${data.elapsed}s elapsed)...`);
            }
            break;
          case "finished":
            cleanupStream();
            setCompletedStages(new Set(["searching", "reading", "writing"]));
            setStage("done");
            setStatusDetail(null);
            setResult(data as ResearchResult);
            addHistoryEntry({
              id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
              topic,
              timestamp: Date.now(),
              result: data as ResearchResult,
            });
            break;
          case "error": {
            cleanupStream();
            setStage("error");
            setStatusDetail(null);
            const detailMsg =
              data?.detail ||
              (typeof data === "string" ? data : null) ||
              "We couldn't complete this research right now. Please try again in a few moments.";
            setIsLimitError(data?.code === "rate_limit" || isLimitErrorMessage(detailMsg));
            setError(detailMsg);
            break;
          }
        }
      },
      (errMsg, isRateLimit) => {
        cleanupStream();
        setStage("error");
        setStatusDetail(null);
        setIsLimitError(Boolean(isRateLimit) || isLimitErrorMessage(errMsg));
        setError(errMsg || "We couldn't complete this research right now. Please try again in a few moments.");
      },
    );

    closeStreamRef.current = closeStream;
  }, []);

  return { stage, completedStages, statusDetail, result, error, isLimitError, run, reset };
}
