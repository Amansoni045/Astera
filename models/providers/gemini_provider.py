"""Google Gemini LLM provider implementation."""

from typing import Optional
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.language_models.chat_models import BaseChatModel
from config import MODEL_MAX_TOKENS
from models.providers.base import BaseProvider


class GeminiProvider(BaseProvider):
    """Google Gemini Provider implementation."""

    def __init__(
        self,
        model_name: str,
        temperature: float = 0.0,
        timeout: int = 30,
        api_key_override: Optional[str] = None,
    ):
        super().__init__(
            name="Gemini",
            env_key_names=["GOOGLE_API_KEY", "GEMINI_API_KEY"],
            model_name=model_name,
            temperature=temperature,
            timeout=timeout,
            api_key_override=api_key_override,
        )

    def create_llm(self) -> BaseChatModel:
        api_key = self.get_api_key()
        return ChatGoogleGenerativeAI(
            model=self.model_name,
            google_api_key=api_key,
            temperature=self.temperature,
            max_output_tokens=MODEL_MAX_TOKENS,
            request_timeout=self.timeout,
            max_retries=1,
        )
