"use client";

import { useEffect, useRef } from "react";
import { MessageBubble } from "./MessageBubble";
import { ReportView } from "@/components/report/ReportView";
import { ResearchProgress } from "@/components/chat/ResearchProgress";
import type { ChatTurn, PipelineStage } from "@/lib/types";

interface ChatContainerProps {
  turns: ChatTurn[];
  currentStage?: PipelineStage;
  completedStages?: Set<string>;
  statusDetail?: string | null;
  onNewResearch?: () => void;
}

export function ChatContainer({
  turns,
  currentStage = "idle",
  completedStages = new Set<string>(),
  statusDetail,
  onNewResearch,
}: ChatContainerProps) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, currentStage]);

  return (
    <div className="flex w-full flex-col gap-10 pb-12">
      {turns.map((turn, index) => (
        <div key={turn.id || index} className="flex w-full flex-col gap-6">
          {/* User Turn */}
          <MessageBubble content={turn.userPrompt} timestamp={turn.userTimestamp} />

          {/* Assistant Turn: Streaming state or Completed Report */}
          {turn.isStreaming ? (
            <div className="py-4">
              <ResearchProgress
                stage={currentStage}
                completedStages={completedStages}
                statusDetail={statusDetail}
              />
            </div>
          ) : turn.result ? (
            <div className="py-2">
              <ReportView result={turn.result} onNewResearch={onNewResearch} />
            </div>
          ) : null}
        </div>
      ))}
      <div ref={bottomRef} className="h-4" />
    </div>
  );
}
