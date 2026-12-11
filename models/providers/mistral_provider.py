"""Mistral LLM provider implementation."""

from typing import Optional
from langchain_mistralai import ChatMistralAI
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import SecretStr
from config import MODEL_MAX_TOKENS
from models.providers.base import BaseProvider


class MistralProvider(BaseProvider):
    """Mistral Provider implementation."""

    def __init__(
        self,
        model_name: str,
        temperature: float = 0.0,
        timeout: int = 30,
        api_key_override: Optional[str] = None,
    ):
        super().__init__(
            name="Mistral",
            env_key_names=["MISTRAL_API_KEY", "MISTRALAI_API_KEY"],
            model_name=model_name,
            temperature=temperature,
            timeout=timeout,
            api_key_override=api_key_override,
        )

    def create_llm(self) -> BaseChatModel:
        api_key = self.get_api_key()
        return ChatMistralAI(
            model_name=self.model_name,
            temperature=self.temperature,
            max_tokens=MODEL_MAX_TOKENS,
            timeout=self.timeout,
            max_retries=0,
            api_key=SecretStr(api_key) if api_key else None,
        )
