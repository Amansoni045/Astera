"""Multi-provider LLM interface module for Astera."""

import logging
from typing import Dict, Optional
from dotenv import load_dotenv
from config import PROVIDER_PRIORITY
from models.provider_manager import MultiProviderChatModel, ProviderManager

load_dotenv()

logger = logging.getLogger(__name__)

_singleton_model: Optional[MultiProviderChatModel] = None


def get_llm() -> MultiProviderChatModel:
    """Retrieves or initializes the shared MultiProviderChatModel instance.

    Returns:
        MultiProviderChatModel: Chat model supporting priority failover across free-tier providers.
    """
    global _singleton_model
    if _singleton_model is None:
        logger.info("Initializing Astera Multi-Provider LLM architecture.")
        manager = ProviderManager()
        _singleton_model = MultiProviderChatModel(manager=manager)
    return _singleton_model


def get_custom_llm(api_keys: Optional[Dict[str, str]]) -> Optional[MultiProviderChatModel]:
    """Build an isolated per-request MultiProviderChatModel using user-supplied LLM keys."""
    if not api_keys:
        return None
    llm_keys = {
        k.lower(): v.strip()
        for k, v in api_keys.items()
        if k.lower() in PROVIDER_PRIORITY and isinstance(v, str) and v.strip()
    }
    if not llm_keys:
        return None
    manager = ProviderManager(api_keys=llm_keys, custom_only=True)
    return MultiProviderChatModel(manager=manager)
