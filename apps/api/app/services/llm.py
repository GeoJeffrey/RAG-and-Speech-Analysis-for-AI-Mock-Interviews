from functools import lru_cache

from core.llm import LLMClient, load_config


@lru_cache
def get_llm() -> LLMClient:
    """One shared model client per process (config read once at startup)."""
    return LLMClient(load_config())
