import type { ChatTurn, Message } from "./types";

// Each question is followed by its answer, unless research was interrupted.
export function messagesToTurns(messages: Message[]): ChatTurn[] {
  const turns: ChatTurn[] = [];
  for (const [index, message] of messages.entries()) {
    if (message.role !== "user") continue;
    const next = messages[index + 1];
    const session = next?.role === "assistant" ? next.researchSession : null;
    turns.push({
      id: message.id,
      userPrompt: message.content,
      userTimestamp: message.createdAt,
      result: session
        ? {
            topic: session.topic,
            search_results: session.searchResults,
            scraped_content: session.scrapedContent,
            report: session.report,
            feedback: session.feedback,
          }
        : null,
    });
  }
  return turns;
}

export function previousResearch(turns: ChatTurn[]) {
  for (const turn of [...turns].reverse()) {
    const result = turn.result;
    if (
      result?.report &&
      (result.search_results || result.scraped_content || result.report.length > 350)
    ) {
      return result;
    }
  }
}
