"""Provider Manager and Failover orchestrator for Astera."""

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Type, Union, cast
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult, ChatGeneration
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from config import (
    PROVIDER_PRIORITY,
    PROVIDER_MODELS,
    PROVIDER_TIMEOUTS,
    MODEL_TEMPERATURE,
    MAX_RETRIES_PER_PROVIDER,
    INITIAL_RETRY_DELAY_SEC,
    BACKOFF_FACTOR,
    PROVIDER_COOLDOWN_SEC,
)
from models.providers.base import BaseProvider
from models.providers.groq_provider import GroqProvider
from models.providers.gemini_provider import GeminiProvider
from models.providers.mistral_provider import MistralProvider
from models.providers.openrouter_provider import OpenRouterProvider

logger = logging.getLogger(__name__)


class RateLimitError(RuntimeError):
    """Raised when LLM providers fail due to rate limits, quotas, or token caps."""


def is_limit_error(exc: Exception) -> bool:
    """Check if exception is caused by rate limiting, quota exhaustion, or token caps."""
    msg = str(exc).lower()
    return any(
        term in msg
        for term in [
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
        ]
    )


def is_retryable_error(exc: Exception) -> bool:
    """Check if exception is a retryable network / rate-limit / server error."""
    if isinstance(exc, (TimeoutError, FuturesTimeoutError)):
        return True
    msg = str(exc).lower()
    if any(non_retry in msg for non_retry in ["413", "request too large", "context_length", "context length", "404", "401", "403"]):
        return False
    return any(
        err in msg
        for err in [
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
        ]
    )


def _extract_non_empty_text(res: ChatResult) -> str:
    """Extract clean text from a ChatResult, stripping any <think> blocks."""
    if not res or not res.generations:
        return ""
    msg = res.generations[0].message
    content = getattr(msg, "content", "")
    if isinstance(content, list):
        text = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    else:
        text = str(content or "")
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return cleaned


class _ProviderFactory(Protocol):
    """Protocol matching concrete BaseProvider subclass constructors."""

    def __call__(
        self,
        model_name: str,
        temperature: float = ...,
        timeout: int = ...,
        api_key_override: Optional[str] = ...,
    ) -> BaseProvider: ...


class ProviderManager:
    """Orchestrates provider selection, priority failover, smart retries, and cooldowns."""

    def __init__(
        self,
        api_keys: Optional[Dict[str, str]] = None,
        custom_only: bool = False,
    ):
        self._provider_registry: Dict[str, BaseProvider] = {}
        self._cooldown_until: Dict[str, float] = {}
        self._custom_keys: Dict[str, str] = {
            k.lower(): v.strip()
            for k, v in (api_keys or {}).items()
            if isinstance(v, str) and v.strip()
        }
        self._custom_only = custom_only
        self._register_default_providers()

    def _register_default_providers(self):
        provider_classes: Dict[str, _ProviderFactory] = {
            "groq": GroqProvider,
            "gemini": GeminiProvider,
            "mistral": MistralProvider,
            "openrouter": OpenRouterProvider,
        }

        for name in PROVIDER_PRIORITY:
            override_key = self._custom_keys.get(name)
            if self._custom_only and not override_key:
                continue

            cls = provider_classes.get(name)
            if cls:
                model_name = PROVIDER_MODELS.get(name, "")
                timeout = PROVIDER_TIMEOUTS.get(name, 30)
                provider = cls(
                    model_name=model_name,
                    temperature=MODEL_TEMPERATURE,
                    timeout=timeout,
                    api_key_override=override_key,
                )
                self._provider_registry[name] = provider

    def get_candidate_providers(self) -> List[BaseProvider]:
        """Returns ordered list of available providers not currently in cooldown."""
        now = time.time()
        candidates = []
        cooled_down = []

        for name in PROVIDER_PRIORITY:
            provider = self._provider_registry.get(name)
            if not provider:
                continue

            if not provider.is_available():
                logger.debug(f"Skipping {provider.name}: missing API key")
                continue

            cooldown_time = self._cooldown_until.get(name, 0.0)
            if now < cooldown_time:
                remaining = int(cooldown_time - now)
                logger.debug(f"Provider {provider.name} in cooldown for {remaining}s")
                cooled_down.append((cooldown_time, provider))
                continue

            candidates.append(provider)

        # If all configured providers are in cooldown from prior requests,
        # try the ones whose cooldown expires soonest rather than failing immediately.
        if not candidates and cooled_down:
            cooled_down.sort(key=lambda pair: pair[0])
            candidates = [pair[1] for pair in cooled_down]

        return candidates

    def mark_failed(self, provider_name: str, reason: str):
        """Mark provider as failed and set cooldown timestamp."""
        key = provider_name.lower()
        cooldown_until = time.time() + PROVIDER_COOLDOWN_SEC
        self._cooldown_until[key] = cooldown_until
        logger.warning(
            f"Provider '{provider_name}' failed ({reason}). "
            f"Placed in cooldown for {int(PROVIDER_COOLDOWN_SEC)}s."
        )

    def invoke_with_failover(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        tools: Optional[Sequence[Any]] = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Executes LLM call with priority failover across available providers."""
        candidates = self.get_candidate_providers()
        if not candidates:
            raise RateLimitError(
                "Out of limit: All LLM providers are unavailable (missing API keys or in cooldown)."
            )

        last_exception: Optional[Exception] = None

        for provider in candidates:
            logger.info(f"Using provider: {provider.name} ({provider.model_name})")

            base_llm = provider.get_llm()
            bound_llm = base_llm.bind_tools(tools) if tools else None

            delay = INITIAL_RETRY_DELAY_SEC

            for attempt in range(1, MAX_RETRIES_PER_PROVIDER + 1):
                executor = ThreadPoolExecutor(max_workers=1)
                try:
                    def _call_llm() -> ChatResult:
                        if bound_llm is not None:
                            run_cfg: Optional[RunnableConfig] = (
                                RunnableConfig(callbacks=cast(Any, run_manager))
                                if run_manager is not None
                                else None
                            )
                            output_msg = bound_llm.invoke(messages, stop=stop, config=run_cfg, **kwargs)
                            return ChatResult(generations=[ChatGeneration(message=output_msg)])
                        return cast(Any, base_llm)._generate(
                            messages=messages,
                            stop=stop,
                            run_manager=run_manager,
                            **kwargs,
                        )

                    future = executor.submit(_call_llm)
                    res = future.result(timeout=provider.timeout + 5)

                    # Guard against reasoning-only / truncated empty responses
                    msg = res.generations[0].message if res and res.generations else None
                    has_tool_calls = bool(getattr(msg, "tool_calls", None)) if msg else False
                    if not has_tool_calls and not _extract_non_empty_text(res):
                        raise ValueError(
                            f"{provider.name} returned an empty response (likely reasoning token exhaustion)"
                        )
                    return res
                except FuturesTimeoutError:
                    last_exception = TimeoutError(
                        f"{provider.name} timed out after {provider.timeout + 5}s"
                    )
                    logger.warning(
                        f"{provider.name} attempt {attempt}/{MAX_RETRIES_PER_PROVIDER} timed out after {provider.timeout + 5}s"
                    )
                    if attempt == MAX_RETRIES_PER_PROVIDER:
                        break
                    time.sleep(delay)
                    delay *= BACKOFF_FACTOR
                except Exception as exc:
                    last_exception = exc
                    logger.warning(
                        f"{provider.name} attempt {attempt}/{MAX_RETRIES_PER_PROVIDER} failed: {exc}"
                    )

                    if not is_retryable_error(exc) or attempt == MAX_RETRIES_PER_PROVIDER:
                        break

                    time.sleep(delay)
                    delay *= BACKOFF_FACTOR
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)

            # Provider failed all retries — failover to next candidate
            next_candidates = [p for p in candidates if p.name != provider.name]
            next_name = next_candidates[0].name if next_candidates else "None"
            logger.warning(f"Switching from {provider.name} to {next_name} due to failure.")
            self.mark_failed(provider.name, str(last_exception))

        if last_exception and is_limit_error(last_exception):
            raise RateLimitError(
                "Out of limit: Free-tier AI rate or token limit reached across providers. "
                "Please wait a minute and try again."
            )
        raise RuntimeError(f"All LLM providers failed. Last error: {last_exception}")


class MultiProviderChatModel(BaseChatModel):
    """LangChain BaseChatModel wrapper providing transparent multi-provider failover."""

    manager: ProviderManager
    bound_tools: Optional[Sequence[Any]] = None

    def __init__(self, manager: Optional[ProviderManager] = None, bound_tools: Optional[Sequence[Any]] = None, **kwargs: Any):
        mgr = manager or ProviderManager()
        init_data: Dict[str, Any] = {"manager": mgr, "bound_tools": bound_tools, **kwargs}
        super().__init__(**init_data)

    @property
    def _llm_type(self) -> str:
        return "multi_provider_chat_model"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self.manager.invoke_with_failover(
            messages=messages,
            stop=stop,
            run_manager=run_manager,
            tools=self.bound_tools,
            **kwargs,
        )

    def bind_tools(
        self,
        tools: Sequence[Union[Dict[str, Any], Type, Callable, BaseTool]],
        **kwargs: Any,
    ) -> "MultiProviderChatModel":
        return MultiProviderChatModel(manager=self.manager, bound_tools=tools, **kwargs)
