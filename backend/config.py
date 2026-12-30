"""Configuration module for Astera backend.

Contains all global constant values including provider priority, model settings,
Tavily search parameters, scraper configurations, and production CORS origins.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# Production CORS Allowed Origins
DEFAULT_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
]

# Parse extra custom origins from ALLOWED_ORIGINS env var (comma-separated)
extra_origins = os.getenv("ALLOWED_ORIGINS", "").split(",")
ALLOWED_ORIGINS = list(
    dict.fromkeys(DEFAULT_ALLOWED_ORIGINS + [o.strip() for o in extra_origins if o.strip()])
)

# Multi-Provider Configuration
PROVIDER_PRIORITY = ["groq", "gemini", "mistral", "openrouter"]

PROVIDER_MODELS = {
    "groq": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
    "gemini": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
    "mistral": os.getenv("MISTRAL_MODEL", "mistral-small-latest"),
    "openrouter": os.getenv("OPENROUTER_MODEL", "openrouter/free"),
}

PROVIDER_TIMEOUTS = {
    "groq": 20,
    "gemini": 25,
    "mistral": 25,
    "openrouter": 30,
}

MODEL_TEMPERATURE = 0.0
MODEL_MAX_TOKENS = 2200

# Failover & Retry Settings
MAX_ATTEMPTS = 2
INITIAL_RETRY_DELAY_SEC = 1.0
BACKOFF_FACTOR = 2.0
PROVIDER_COOLDOWN_SEC = 60.0  # 1 minute cooldown after repeated provider failures

# Tavily Search Configuration
TAVILY_MAX_RESULTS = 4
SEARCH_SNIPPET_MAX_LEN = 900

# Web Scraper Configuration
SCRAPER_TIMEOUT = 6
SCRAPER_USER_AGENT = "Mozilla/5.0"
SCRAPER_CONTENT_MAX_LEN = 1400

# Maximum combined research context chars passed to Writer (keeps total < ~5.5k tokens for 8k TPM free tiers)
MAX_RESEARCH_CONTEXT_CHARS = 10500
FOLLOWUP_CONTEXT_MAX_CHARS = 2500

# In-memory TTL cache & per-IP rate limiting for free-tier protection
CACHE_TTL_SEC = 600.0
CACHE_MAX_ENTRIES = 50
RATE_LIMIT_COOLDOWN_SEC = 5.0
RATE_LIMIT_WINDOW_SEC = 600.0  # 10-minute sliding window
MAX_REQUESTS_PER_WINDOW = 10  # Max research/follow-up requests per IP per window
