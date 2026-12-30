"""Choose a model for each request, retry transient failures and switch providers."""

import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import cache

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_mistralai import ChatMistralAI
from langchain_openai import ChatOpenAI

from . import config

logger = logging.getLogger(__name__)


class RateLimitError(RuntimeError):
    """The configured providers ran out of capacity."""


def is_limit_error(error: Exception) -> bool:
    message = str(error).lower()
    return isinstance(error, RateLimitError) or any(
        term in message
        for term in (
            "429",
            "rate limit",
            "too many requests",
            "quota",
            "resource_exhausted",
            "tokens per minute",
            "tpm",
            "413",
            "request too large",
            "limit reached",
            "cooldown",
        )
    )


def is_retryable(error: Exception) -> bool:
    message = str(error).lower()
    if any(
        term in message
        for term in (
            "413",
            "request too large",
            "context_length",
            "context length",
            "404",
            "401",
            "403",
        )
    ):
        return False
    return isinstance(error, TimeoutError) or any(
        term in message
        for term in (
            "429",
            "rate limit",
            "too many requests",
            "quota",
            "timeout",
            "timed out",
            "500",
            "502",
            "503",
            "504",
            "service unavailable",
            "overloaded",
        )
    )


def create_client(name: str, key: str):
    model = config.PROVIDER_MODELS[name]
    timeout = config.PROVIDER_TIMEOUTS[name]
    tokens = config.MODEL_MAX_TOKENS
    temperature = config.MODEL_TEMPERATURE
    if name == "gemini":
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=key,
            temperature=temperature,
            max_output_tokens=tokens,
            request_timeout=timeout,
            max_retries=1,
        )

    options = {"api_key": key, "timeout": timeout, "temperature": temperature, "max_retries": 0}
    if name == "groq":
        if "gpt-oss" in model.lower() or "qwen" in model.lower():
            options.update(reasoning_effort="low", reasoning_format="hidden")
        return ChatGroq(model=model, max_tokens=tokens, **options)
    if name == "mistral":
        return ChatMistralAI(model_name=model, max_tokens=tokens, **options)
    if name == "openrouter":
        return ChatOpenAI(
            model=model,
            base_url="https://openrouter.ai/api/v1",
            max_completion_tokens=tokens,
            **options,
        )
    raise ValueError(f"Unknown provider: {name}")


def read_text(content: str | list) -> str:
    # Some providers split the reply into text and reasoning blocks.
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()


class Model:
    def __init__(self, keys: dict[str, str]):
        self.keys = {name: keys[name] for name in config.PROVIDER_PRIORITY if keys.get(name)}
        self.clients = {}
        self.cooldowns = {name: 0.0 for name in self.keys}

    def candidates(self) -> list[str]:
        now = time.monotonic()
        ready = [name for name in self.keys if self.cooldowns[name] <= now]
        # When every provider failed recently, try the earliest to recover first.
        return ready or sorted(self.keys, key=self.cooldowns.__getitem__)

    def ask(self, messages: list) -> str:
        if not self.keys:
            raise RateLimitError("No AI provider configured. Add an API key in Settings.")

        last_error = None
        for name in self.candidates():
            for attempt in range(config.MAX_ATTEMPTS):
                try:
                    if name not in self.clients:
                        self.clients[name] = create_client(name, self.keys[name])
                    return self._request(name, messages)
                except Exception as error:  # noqa: BLE001 - each SDK defines its own exceptions
                    last_error = error
                    logger.warning("%s attempt %d failed: %s", name, attempt + 1, type(error).__name__)
                    if not is_retryable(error) or attempt + 1 == config.MAX_ATTEMPTS:
                        break
                    time.sleep(config.INITIAL_RETRY_DELAY_SEC * config.BACKOFF_FACTOR**attempt)
            self.cooldowns[name] = time.monotonic() + config.PROVIDER_COOLDOWN_SEC

        if last_error and is_limit_error(last_error):
            raise RateLimitError(
                "AI rate or token limit reached. Please retry in a minute."
            ) from last_error
        raise RuntimeError("All AI providers failed. Check your API keys and try again.") from last_error

    def _request(self, name: str, messages: list) -> str:
        # Enforce an overall deadline even when the SDK retries internally.
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(self.clients[name].invoke, messages)
            response = future.result(timeout=config.PROVIDER_TIMEOUTS[name] + 5)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        text = read_text(response.content)
        if not text:
            raise ValueError("Empty model response")
        return text


@cache
def server_model() -> Model:
    return Model(
        {
            "groq": os.getenv("GROQ_API_KEY", ""),
            "gemini": os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY", ""),
            "mistral": os.getenv("MISTRAL_API_KEY") or os.getenv("MISTRALAI_API_KEY", ""),
            "openrouter": os.getenv("OPENROUTER_API_KEY", ""),
        }
    )


def get_model(keys: dict[str, str]) -> Model:
    # Only server credentials may reuse clients and cooldowns across requests.
    if any(keys.get(name) for name in config.PROVIDER_PRIORITY):
        return Model(keys)
    return server_model()
