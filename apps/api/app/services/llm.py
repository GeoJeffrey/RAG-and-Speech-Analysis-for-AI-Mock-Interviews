from functools import lru_cache

from core.llm import LLMClient, load_config


@lru_cache
def get_llm() -> LLMClient:
    """One shared model client per process (config read once at startup).
    Every call is recorded in model_calls (services/tracing.py)."""
    from .tracing import record_call

    client = LLMClient(load_config())
    client.on_call = record_call
    return client
