"use client";

import { useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useSession, signOut } from "next-auth/react";
import { useTheme } from "next-themes";
import {
  X,
  Settings as SettingsIcon,
  User as UserIcon,
  Database,
  Info,
  KeyRound,
  Eye,
  EyeOff,
  Check,
  Sun,
  Moon,
  Laptop,
  Download,
  Trash2,
  ExternalLink,
  LogOut,
} from "lucide-react";
import { ConfirmModal } from "@/components/ConfirmModal";
import {
  clearCustomApiKeys,
  getCustomApiKeys,
  hasAnyCustomKey,
  saveCustomApiKeys,
  type CustomApiKeys,
} from "@/lib/apiKeys";
import { cn } from "@/lib/utils";

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
  initialTab?: TabType;
  onRefreshConversations?: () => void;
}

export type TabType = "general" | "api-keys" | "account" | "data" | "about";

const API_KEY_FIELDS: Array<{
  key: keyof CustomApiKeys;
  label: string;
  placeholder: string;
  hint: string;
}> = [
  {
    key: "groq",
    label: "Groq API Key",
    placeholder: "gsk_...",
    hint: "Fastest primary LLM (free or paid tier).",
  },
  {
    key: "gemini",
    label: "Google Gemini API Key",
    placeholder: "AIza...",
    hint: "High-context LLM fallback / primary.",
  },
  {
    key: "mistral",
    label: "Mistral API Key",
    placeholder: "Your Mistral key...",
    hint: "Mistral Small LLM fallback.",
  },
  {
    key: "openrouter",
    label: "OpenRouter API Key",
    placeholder: "sk-or-...",
    hint: "Works with free or paid OpenRouter models.",
  },
  {
    key: "tavily",
    label: "Tavily Search API Key",
    placeholder: "tvly-...",
    hint: "Optional web search key. Adding both an LLM key and Tavily key bypasses server rate limits.",
  },
];

export function SettingsModal({
  isOpen,
  onClose,
  initialTab = "general",
  onRefreshConversations,
}: SettingsModalProps) {
  const { data: session } = useSession();
  const { theme, setTheme } = useTheme();
  const [activeTab, setActiveTab] = useState<TabType>(initialTab);
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [apiKeys, setApiKeys] = useState<CustomApiKeys>({});
  const [visibleKeys, setVisibleKeys] = useState<Record<string, boolean>>({});
  const [keysSaved, setKeysSaved] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setActiveTab(initialTab);
      setApiKeys(getCustomApiKeys());
      setKeysSaved(false);
    }
  }, [isOpen, initialTab]);

  if (!isOpen) return null;

  const hasSavedKeys = hasAnyCustomKey(apiKeys);

  const handleSaveApiKeys = () => {
    const cleaned = saveCustomApiKeys(apiKeys);
    setApiKeys(cleaned);
    setKeysSaved(true);
    setTimeout(() => setKeysSaved(false), 2500);
  };

  const handleClearApiKeys = () => {
    clearCustomApiKeys();
    setApiKeys({});
    setKeysSaved(false);
  };

  const handleExportData = () => {
    window.open("/api/user/data", "_blank");
  };

  const handleDeleteAllConversations = async () => {
    setIsDeleting(true);
    try {
      const res = await fetch("/api/user/data", { method: "DELETE" });
      if (res.ok) {
        onRefreshConversations?.();
      }
    } catch {
      // Handle delete error
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <>
      <AnimatePresence>
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6">
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="fixed inset-0 bg-black/60 backdrop-blur-sm"
          />

          {/* Modal Container */}
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 10 }}
            transition={{ type: "spring", stiffness: 350, damping: 25 }}
            className={cn(
              "relative w-full max-w-2xl overflow-hidden rounded-2xl shadow-2xl border flex flex-col md:flex-row min-h-[480px] max-h-[85vh]",
              "border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-zinc-900 dark:text-zinc-100",
            )}
          >
            {/* Close Button */}
            <button
              onClick={onClose}
              className="absolute top-4 right-4 z-20 p-1.5 text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 rounded-lg"
              aria-label="Close settings"
            >
              <X className="h-4 w-4" />
            </button>

            {/* Left Navigation Tabs */}
            <div className="w-full md:w-52 border-b md:border-b-0 md:border-r border-zinc-200/80 dark:border-zinc-800/80 p-3 bg-zinc-50/50 dark:bg-zinc-950/50 flex md:flex-col gap-1 flex-shrink-0">
              <div className="px-3 py-2 hidden md:block">
                <p className="text-xs font-semibold text-zinc-400 dark:text-zinc-500 uppercase tracking-wider">
                  Settings
                </p>
              </div>

              <button
                onClick={() => setActiveTab("general")}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors w-full text-left",
                  activeTab === "general"
                    ? "bg-zinc-200/80 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100"
                    : "text-zinc-500 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800/50",
                )}
              >
                <SettingsIcon className="h-4 w-4 text-zinc-500" />
                <span>General</span>
              </button>

              <button
                onClick={() => setActiveTab("api-keys")}
                className={cn(
                  "flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-xs font-medium transition-colors w-full text-left",
                  activeTab === "api-keys"
                    ? "bg-zinc-200/80 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100"
                    : "text-zinc-500 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800/50",
                )}
              >
                <span className="flex items-center gap-2.5">
                  <KeyRound className="h-4 w-4 text-zinc-500" />
                  <span>API Keys</span>
                </span>
                {hasSavedKeys && (
                  <span
                    className="h-1.5 w-1.5 rounded-full bg-emerald-500 flex-shrink-0"
                    title="Custom API keys active"
                  />
                )}
              </button>

              <button
                onClick={() => setActiveTab("account")}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors w-full text-left",
                  activeTab === "account"
                    ? "bg-zinc-200/80 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100"
                    : "text-zinc-500 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800/50",
                )}
              >
                <UserIcon className="h-4 w-4 text-zinc-500" />
                <span>Account</span>
              </button>

              <button
                onClick={() => setActiveTab("data")}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors w-full text-left",
                  activeTab === "data"
                    ? "bg-zinc-200/80 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100"
                    : "text-zinc-500 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800/50",
                )}
              >
                <Database className="h-4 w-4 text-zinc-500" />
                <span>Data</span>
              </button>

              <button
                onClick={() => setActiveTab("about")}
                className={cn(
                  "flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium transition-colors w-full text-left",
                  activeTab === "about"
                    ? "bg-zinc-200/80 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100"
                    : "text-zinc-500 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800/50",
                )}
              >
                <Info className="h-4 w-4 text-zinc-500" />
                <span>About</span>
              </button>
            </div>

            {/* Right Content View */}
            <div className="flex-1 p-6 overflow-y-auto">
              {activeTab === "general" && (
                <div className="flex flex-col gap-6">
                  <div>
                    <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                      General Settings
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Customize app appearance and system theme mode.
                    </p>
                  </div>

                  <div className="flex flex-col gap-3">
                    <label className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
                      Theme Mode
                    </label>
                    <div className="grid grid-cols-3 gap-2.5">
                      <button
                        onClick={() => setTheme("light")}
                        className={cn(
                          "flex flex-col items-center justify-center gap-2 rounded-xl border p-3 text-xs font-medium transition-all",
                          theme === "light"
                            ? "border-indigo-500 bg-indigo-50/50 dark:bg-indigo-950/30 text-indigo-600 dark:text-indigo-400"
                            : "border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800/40 text-zinc-600 dark:text-zinc-400",
                        )}
                      >
                        <Sun className="h-4 w-4" />
                        <span>Light</span>
                      </button>

                      <button
                        onClick={() => setTheme("dark")}
                        className={cn(
                          "flex flex-col items-center justify-center gap-2 rounded-xl border p-3 text-xs font-medium transition-all",
                          theme === "dark"
                            ? "border-indigo-500 bg-indigo-50/50 dark:bg-indigo-950/30 text-indigo-600 dark:text-indigo-400"
                            : "border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800/40 text-zinc-600 dark:text-zinc-400",
                        )}
                      >
                        <Moon className="h-4 w-4" />
                        <span>Dark</span>
                      </button>

                      <button
                        onClick={() => setTheme("system")}
                        className={cn(
                          "flex flex-col items-center justify-center gap-2 rounded-xl border p-3 text-xs font-medium transition-all",
                          theme === "system"
                            ? "border-indigo-500 bg-indigo-50/50 dark:bg-indigo-950/30 text-indigo-600 dark:text-indigo-400"
                            : "border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800/40 text-zinc-600 dark:text-zinc-400",
                        )}
                      >
                        <Laptop className="h-4 w-4" />
                        <span>System</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {activeTab === "api-keys" && (
                <div className="flex flex-col gap-5">
                  <div>
                    <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                      Your API Keys (BYOK)
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5 leading-relaxed">
                      Add your own paid or free-tier keys. Keys stay strictly in your browser&apos;s
                      localStorage and are never saved in Astera&apos;s database. Leave blank to use
                      Astera&apos;s built-in free tier.
                    </p>
                  </div>

                  <div className="flex flex-col gap-3.5">
                    {API_KEY_FIELDS.map(({ key, label, placeholder, hint }) => {
                      const isShown = Boolean(visibleKeys[key]);
                      return (
                        <div key={key} className="flex flex-col gap-1">
                          <label className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
                            {label}
                          </label>
                          <div className="relative flex items-center">
                            <input
                              type={isShown ? "text" : "password"}
                              value={apiKeys[key] || ""}
                              onChange={(e) =>
                                setApiKeys((prev) => ({ ...prev, [key]: e.target.value }))
                              }
                              placeholder={placeholder}
                              autoComplete="off"
                              spellCheck={false}
                              className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950/60 px-3 py-2 pr-9 text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 dark:placeholder:text-zinc-600 focus:outline-none focus:border-indigo-500"
                            />
                            <button
                              type="button"
                              onClick={() =>
                                setVisibleKeys((prev) => ({ ...prev, [key]: !prev[key] }))
                              }
                              className="absolute right-2.5 text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-300"
                              aria-label={isShown ? `Hide ${label}` : `Show ${label}`}
                            >
                              {isShown ? (
                                <EyeOff className="h-3.5 w-3.5" />
                              ) : (
                                <Eye className="h-3.5 w-3.5" />
                              )}
                            </button>
                          </div>
                          <p className="text-[11px] text-zinc-400">{hint}</p>
                        </div>
                      );
                    })}
                  </div>

                  <div className="flex items-center justify-between gap-3 pt-2 border-t border-zinc-200/80 dark:border-zinc-800/80">
                    <button
                      type="button"
                      onClick={handleClearApiKeys}
                      disabled={!hasSavedKeys}
                      className="rounded-xl border border-zinc-200 dark:border-zinc-800 px-3 py-2 text-xs font-medium text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors disabled:opacity-40"
                    >
                      Clear All
                    </button>
                    <button
                      type="button"
                      onClick={handleSaveApiKeys}
                      className="flex items-center gap-1.5 rounded-xl bg-zinc-900 dark:bg-zinc-100 text-white dark:text-zinc-900 px-4 py-2 text-xs font-semibold hover:bg-zinc-800 dark:hover:bg-zinc-200 transition-colors"
                    >
                      {keysSaved ? (
                        <>
                          <Check className="h-3.5 w-3.5 text-emerald-500" />
                          <span>Saved</span>
                        </>
                      ) : (
                        <span>Save Keys</span>
                      )}
                    </button>
                  </div>
                </div>
              )}

              {activeTab === "account" && (
                <div className="flex flex-col gap-6">
                  <div>
                    <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                      Account & Profile
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Manage your active identity and authentication.
                    </p>
                  </div>

                  {session?.user ? (
                    <div className="flex flex-col gap-4">
                      <div className="flex items-center gap-4 rounded-xl border border-zinc-200 dark:border-zinc-800 p-4">
                        {session.user.image ? (
                          <img
                            src={session.user.image}
                            alt=""
                            className="h-12 w-12 rounded-full object-cover border border-zinc-200 dark:border-zinc-700"
                          />
                        ) : (
                          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-indigo-600 text-white font-bold text-base">
                            {(session.user.name || session.user.email || "U").charAt(0).toUpperCase()}
                          </div>
                        )}
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                            {session.user.name || "Authenticated User"}
                          </p>
                          <p className="text-xs text-zinc-400 truncate">{session.user.email}</p>
                          <span className="inline-flex items-center mt-1 px-2 py-0.5 rounded text-[10px] font-medium bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                            Google Connected
                          </span>
                        </div>
                      </div>

                      <button
                        onClick={() => signOut({ callbackUrl: "/" })}
                        className="flex items-center gap-2 rounded-xl border border-rose-200 dark:border-rose-900/60 bg-rose-50/50 dark:bg-rose-950/20 px-4 py-2.5 text-xs font-medium text-rose-600 dark:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-950/40 transition-colors"
                      >
                        <LogOut className="h-4 w-4" />
                        <span>Sign Out</span>
                      </button>
                    </div>
                  ) : (
                    <p className="text-xs text-zinc-400">
                      You are currently browsing in anonymous mode. Sign in to save research history across devices.
                    </p>
                  )}
                </div>
              )}

              {activeTab === "data" && (
                <div className="flex flex-col gap-6">
                  <div>
                    <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                      Data Management
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Export or clear your personal research data.
                    </p>
                  </div>

                  <div className="flex flex-col gap-4">
                    {/* Export */}
                    <div className="flex items-center justify-between gap-4 rounded-xl border border-zinc-200 dark:border-zinc-800 p-4">
                      <div>
                        <p className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                          Export Research Data
                        </p>
                        <p className="text-[11px] text-zinc-400 mt-0.5">
                          Download a JSON file containing all your conversations, messages, and reports.
                        </p>
                      </div>
                      <button
                        onClick={handleExportData}
                        disabled={!session?.user}
                        className="flex items-center gap-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-700 transition-colors disabled:opacity-40"
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>Export</span>
                      </button>
                    </div>

                    {/* Delete All Conversations (Shown ONLY to authenticated users) */}
                    {session?.user && (
                      <div className="flex items-center justify-between gap-4 rounded-xl border border-rose-200/80 dark:border-rose-900/60 p-4 bg-rose-50/30 dark:bg-rose-950/10">
                        <div>
                          <p className="text-xs font-semibold text-rose-600 dark:text-rose-400">
                            Delete All Conversations
                          </p>
                          <p className="text-[11px] text-zinc-400 mt-0.5">
                            Permanently delete all research history associated with your account.
                          </p>
                        </div>
                        <button
                          onClick={() => setIsDeleteConfirmOpen(true)}
                          disabled={isDeleting}
                          className="flex items-center gap-1.5 rounded-lg bg-rose-600 text-white px-3 py-1.5 text-xs font-medium hover:bg-rose-700 transition-colors disabled:opacity-40"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span>Delete All</span>
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeTab === "about" && (
                <div className="flex flex-col gap-6">
                  <div>
                    <h3 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
                      About Astera
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Autonomous deep research workspace & evidence engine.
                    </p>
                  </div>

                  <div className="flex flex-col gap-3 text-xs text-zinc-600 dark:text-zinc-400 leading-relaxed">
                    <p>
                      <strong className="text-zinc-900 dark:text-zinc-100">Version:</strong> 1.0.0 Production Release
                    </p>
                    <p>
                      <strong className="text-zinc-900 dark:text-zinc-100">License:</strong> MIT Open Source License
                    </p>
                  </div>

                  <div className="flex items-center gap-3 pt-2">
                    <a
                      href="https://github.com/amansoni/Astera"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      <span>GitHub Repository</span>
                    </a>
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        </div>
      </AnimatePresence>

      {/* Confirmation Modal for Delete All Conversations */}
      <ConfirmModal
        isOpen={isDeleteConfirmOpen}
        onClose={() => setIsDeleteConfirmOpen(false)}
        onConfirm={handleDeleteAllConversations}
        title="Delete All Conversations?"
        description="Are you sure you want to permanently delete all your research history? This action cannot be undone."
        confirmLabel="Delete All"
        isDestructive
      />
    </>
  );
}
