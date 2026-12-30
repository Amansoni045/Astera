"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { AlertCircle, AlertTriangle, KeyRound, RefreshCw } from "lucide-react";
import { Sidebar } from "@/components/Sidebar";
import { SearchInput } from "@/components/chat/SearchInput";
import { ChatContainer } from "@/components/chat/ChatContainer";
import { SearchModal } from "@/components/SearchModal";
import { AuthModal } from "@/components/auth/AuthModal";
import { SettingsModal, type TabType } from "@/components/settings/SettingsModal";
import { ShareModal } from "@/components/ShareModal";
import { useConversation } from "@/hooks/useConversation";
import { cn } from "@/lib/utils";

export default function WorkspacePage() {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [isAuthOpen, setIsAuthOpen] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<TabType>("general");
  const [shareTarget, setShareTarget] = useState<{ id: string; title: string } | null>(null);

  const {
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
    deleteConversation,
    resetConversations,
  } = useConversation();

  const isIdle = turns.length === 0;
  const isStreaming = stage !== "idle" && stage !== "done" && stage !== "error";
  const isError = stage === "error";

  const handleOpenSettings = (tab: TabType = "general") => {
    setSettingsTab(tab);
    setIsSettingsOpen(true);
  };

  function handleRetry() {
    const lastTurn = turns.at(-1);
    if (lastTurn) executeResearchPrompt(lastTurn.userPrompt);
  }

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-white dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100">
      {/* Sidebar Component */}
      <Sidebar
        isOpen={sidebarOpen}
        onToggle={() => setSidebarOpen((prev) => !prev)}
        onNewResearch={newResearch}
        onOpenSearch={() => setIsSearchOpen(true)}
        onOpenAuthModal={() => setIsAuthOpen(true)}
        onOpenSettings={handleOpenSettings}
        pendingTopic={isStreaming && turns.length === 1 ? turns[0].userPrompt : undefined}
        isAuthenticated={isAuthenticated}
        conversations={conversations}
        localEntries={localEntries}
        activeConversationId={activeConversationId}
        activeLocalId={activeLocalId}
        onSelectConversation={loadConversation}
        onSelectLocalEntry={selectLocalEntry}
        onRenameConversation={renameConversation}
        onDeleteConversation={deleteConversation}
        onPinConversation={pinConversation}
        onShareConversation={(id, title) => setShareTarget({ id, title })}
      />

      {/* Main Content Workspace */}
      <main
        className={cn(
          "flex-1 flex flex-col h-full overflow-hidden transition-all duration-300 relative",
          sidebarOpen ? "md:ml-64" : "ml-0",
        )}
      >
        {/* Main Workspace Container */}
        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6 md:px-8 max-w-4xl w-full mx-auto flex flex-col justify-between">
          {error && (!isError || isIdle) && <p role="alert">{error}</p>}
          {/* Landing State when Idle */}
          {isIdle ? (
            <div className="flex-1 flex flex-col items-center justify-center my-auto min-h-[70vh] py-12 text-center">
              <motion.div
                initial={{ opacity: 0, y: 15 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.4 }}
                className="flex flex-col items-center gap-6 max-w-xl w-full"
              >
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-zinc-900 dark:bg-zinc-100 text-white dark:text-zinc-900 font-bold text-xl shadow-lg">
                  A
                </div>
                <div className="space-y-2">
                  <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-zinc-900 dark:text-zinc-100">
                    What would you like to research today?
                  </h1>
                  <p className="text-sm text-zinc-500 dark:text-zinc-400 max-w-md mx-auto leading-relaxed">
                    Astera searches the web, reads the most relevant pages, and writes a report with
                    links to the sources.
                  </p>
                </div>

                <div className="w-full mt-4">
                  <SearchInput
                    onSubmit={executeResearchPrompt}
                    disabled={isStreaming}
                    placeholder="Enter any research topic, question, or hypothesis…"
                    submitLabel="Research"
                  />
                </div>
              </motion.div>
            </div>
          ) : (
            /* Active Research Stream & Report View */
            <div className="flex-1 flex flex-col justify-between gap-6 min-h-[85vh]">
              {/* Chat Turn Stack & Reports */}
              <ChatContainer
                turns={turns}
                currentStage={stage}
                completedStages={completedStages}
                statusDetail={statusDetail}
                onNewResearch={newResearch}
              />

              {/* Error / Out-of-Limit Alert Display */}
              {isError && (
                <div
                  className={cn(
                    "rounded-xl border p-4 text-xs flex items-center justify-between gap-3 shadow-sm",
                    isLimitError
                      ? "border-amber-300/70 dark:border-amber-700/60 bg-amber-50/70 dark:bg-amber-950/30 text-amber-800 dark:text-amber-300"
                      : "border-rose-200 dark:border-rose-900/60 bg-rose-50/50 dark:bg-rose-950/20 text-rose-600 dark:text-rose-400",
                  )}
                >
                  <div className="flex items-start gap-2.5">
                    {isLimitError ? (
                      <AlertTriangle className="h-4 w-4 flex-shrink-0 mt-0.5" />
                    ) : (
                      <AlertCircle className="h-4 w-4 flex-shrink-0 mt-0.5" />
                    )}
                    <div className="flex flex-col gap-0.5">
                      {isLimitError && (
                        <span className="font-semibold">Out of limit — Usage limit reached</span>
                      )}
                      <span>{error || "An error occurred during research pipeline execution."}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    {isLimitError && (
                      <button
                        onClick={() => handleOpenSettings("api-keys")}
                        className="flex items-center gap-1.5 rounded-lg border border-amber-300 dark:border-amber-700 bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs font-medium hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
                      >
                        <KeyRound className="h-3 w-3" />
                        <span>Add API Key</span>
                      </button>
                    )}
                    <button
                      onClick={handleRetry}
                      className={cn(
                        "flex items-center gap-1.5 rounded-lg border bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs font-medium transition-colors",
                        isLimitError
                          ? "border-amber-300 dark:border-amber-700 hover:bg-amber-100 dark:hover:bg-amber-900/40"
                          : "border-rose-300 dark:border-rose-800 hover:bg-rose-100 dark:hover:bg-rose-900/40",
                      )}
                    >
                      <RefreshCw className="h-3 w-3" />
                      <span>Retry</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Bottom Multi-Turn Follow-Up Input */}
              <div className="sticky bottom-4 z-20 pt-4 bg-white/80 dark:bg-zinc-950/80 backdrop-blur-md">
                <SearchInput
                  onSubmit={executeResearchPrompt}
                  disabled={isStreaming}
                  placeholder="Ask a follow-up question or enter a topic to research…"
                  submitLabel="Send"
                />
              </div>
            </div>
          )}
        </div>
      </main>

      {/* Quick Search Modal (Cmd+K) */}
      <SearchModal
        isOpen={isSearchOpen}
        onToggle={() => setIsSearchOpen((open) => !open)}
        onClose={() => setIsSearchOpen(false)}
        conversations={conversations}
        localEntries={localEntries}
        onSelectConversation={loadConversation}
        onSelectLocalEntry={selectLocalEntry}
        isAuthenticated={isAuthenticated}
      />

      {/* Auth Modal */}
      <AuthModal isOpen={isAuthOpen} onClose={() => setIsAuthOpen(false)} />

      {/* Settings Modal */}
      {isSettingsOpen && (
        <SettingsModal
          onClose={() => setIsSettingsOpen(false)}
          initialTab={settingsTab}
          onRefreshConversations={resetConversations}
        />
      )}

      {/* Public Share Link Modal */}
      {shareTarget && (
        <ShareModal
          key={shareTarget.id}
          onClose={() => setShareTarget(null)}
          conversationId={shareTarget.id}
          conversationTitle={shareTarget.title}
        />
      )}
    </div>
  );
}
