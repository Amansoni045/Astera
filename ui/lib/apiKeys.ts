export interface CustomApiKeys {
  groq?: string;
  gemini?: string;
  mistral?: string;
  openrouter?: string;
  tavily?: string;
}

const STORAGE_KEY = "astera_custom_api_keys_v1";

export function normalizeApiKeys(raw: CustomApiKeys): CustomApiKeys {
  const cleaned: CustomApiKeys = {};
  const fields: Array<keyof CustomApiKeys> = [
    "groq",
    "gemini",
    "mistral",
    "openrouter",
    "tavily",
  ];

  for (const field of fields) {
    const val = raw[field]?.trim();
    if (val) {
      cleaned[field] = val;
    }
  }
  return cleaned;
}

export function getCustomApiKeys(): CustomApiKeys {
  if (typeof window === "undefined") return {};
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (!stored) return {};
    const parsed = JSON.parse(stored);
    if (!parsed || typeof parsed !== "object") return {};
    return normalizeApiKeys(parsed as CustomApiKeys);
  } catch {
    return {};
  }
}

export function saveCustomApiKeys(keys: CustomApiKeys): CustomApiKeys {
  const cleaned = normalizeApiKeys(keys);
  if (typeof window !== "undefined") {
    try {
      if (Object.keys(cleaned).length === 0) {
        window.localStorage.removeItem(STORAGE_KEY);
      } else {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(cleaned));
      }
    } catch {
      // Ignore storage quota errors
    }
  }
  return cleaned;
}

export function clearCustomApiKeys(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

export function hasCustomLlmKey(keys: CustomApiKeys): boolean {
  return Boolean(keys.groq || keys.gemini || keys.mistral || keys.openrouter);
}

export function hasAnyCustomKey(keys: CustomApiKeys): boolean {
  return hasCustomLlmKey(keys) || Boolean(keys.tavily);
}
