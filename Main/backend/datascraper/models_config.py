"""
Model configuration for FinGPT backend.
Central configuration for all supported LLM models.
"""
import os
from collections.abc import Mapping

MODELS_CONFIG = {
    "FinGPT-Light": {
        "provider": "openai",
        "model_name": "gpt-6-luna",
        "supports_mcp": True,
        "supports_advanced": True,
        "max_tokens": 128000,
        "streaming": True,
        "tracing": True,
        "description": "Fast and efficient light-weight model"
    },
    "FinGPT": {
        "provider": "google",
        "model_name": "gemini-3-flash-preview",
        "supports_mcp": True,
        "supports_advanced": True,
        "max_tokens": 1048576,
        "streaming": False,
        "tracing": False,
        "description": "State-of-the-art financial model"
    },
    "Buffet-Agent": {
        "provider": "buffet",
        "model_name": "Buffet-Agent",
        "endpoint_url": "https://l7d6yqg7nzbkumx8.us-east-1.aws.endpoints.huggingface.cloud",
        "direct": True,
        "persona": "buffett",
        "supports_mcp": True,
        "supports_advanced": True,
        "max_tokens": 400000,
        "streaming": True,
        "tracing": True,
        "description": "The power of the Warren, in the palm of my hands"
    },
    "FinSearch-Trader": {
        "provider": "google",
        "model_name": "gemini-3-flash-preview",
        "direct": True,
        "persona": "trader",
        "supports_mcp": False,
        "supports_advanced": False,
        "max_tokens": 1048576,
        "streaming": False,
        "tracing": False,
        "description": "Professional trader persona - direct path, no tools (backtest-safe)"
    },


}


def self_hosted_models(env: Mapping[str, str]) -> dict:
    """The self-hosted Granite entry, or {} when GRANITE_BASE_URL is unset.

    The server speaks the OpenAI chat-completions API (e.g. vLLM). Without an
    address the model is neither listed nor selectable.
    """
    base_url = env.get("GRANITE_BASE_URL", "").strip()
    if not base_url:
        return {}
    return {
        "Granite": {
            "provider": "self_hosted",
            "model_name": env.get("GRANITE_MODEL_NAME", "").strip() or "ibm-granite/granite-4.1-30b",
            "base_url": base_url,
            "temperature": 0.0,
            "supports_mcp": True,
            "supports_advanced": False,
            "max_tokens": 131072,
            "streaming": True,
            # traces upload to OpenAI; prompts to our own server stay there
            "tracing": False,
            "description": "Self-hosted Granite"
        }
    }


MODELS_CONFIG.update(self_hosted_models(os.environ))

# Fallback when a client omits `models`; must be a MODELS_CONFIG key.
DEFAULT_MODEL = "FinGPT"

# Small OpenAI model for internal utility calls (page compression in
# url_tools._smart_compress) and the default for the openai_search helpers,
# whose callers always pass a model explicitly.
UTILITY_MODEL = "gpt-6-luna"

PROVIDER_CONFIGS = {
    "openai": {
        "base_url": None,
        "env_key": "OPENAI_API_KEY",
        "client_class": "OpenAI"
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "env_key": "DEEPSEEK_API_KEY",
        "client_class": "OpenAI"
    },
    "anthropic": {
        "base_url": None,
        "env_key": "ANTHROPIC_API_KEY",
        "client_class": "Anthropic"
    },
    "google": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "env_key": "GOOGLE_API_KEY",
        "client_class": "OpenAI"
    },
    "buffet": {
        "base_url": "https://l7d6yqg7nzbkumx8.us-east-1.aws.endpoints.huggingface.cloud",
        "env_key": "BUFFET_AGENT_API_KEY",
        "client_class": None
    }
}

def get_model_config(model_id: str) -> dict:
    """Get configuration for a specific model."""
    return MODELS_CONFIG.get(model_id, None)

def get_provider_config(provider: str) -> dict:
    """Get configuration for a specific provider."""
    return PROVIDER_CONFIGS.get(provider, None)

def get_available_models() -> list[str]:
    """Get list of all available model IDs."""
    return list(MODELS_CONFIG.keys())

def get_models_by_provider(provider: str) -> list[str]:
    """Get list of model IDs for a specific provider."""
    return [
        model_id 
        for model_id, config in MODELS_CONFIG.items() 
        if config["provider"] == provider
    ]

def validate_model_support(model_id: str, feature: str) -> bool:
    """Check if a model supports a specific feature (e.g., mcp, advanced).

    Accepts either a display name ('FinGPT') or a resolved model name
    ('gpt-6-luna', 'gemini-3-flash-preview'). When a model_name is
    shared by several entries, resolution fails SAFE onto a `direct` (no-tools)
    entry — see the reverse-lookup note below.
    """
    config = get_model_config(model_id)
    if not config:
        # Reverse lookup: model_id may be a resolved model_name. When a name is
        # shared by more than one entry (e.g. 'gemini-3-flash-preview', used by
        # both FinGPT and the direct/no-tools FinSearch-Trader), prefer a
        # `direct` entry so an ambiguous identifier reports the restrictive
        # capability set instead of the first (possibly tool-enabled) match —
        # the same fail-safe policy _direct_dispatch_target applies at routing.
        matches = [cfg for cfg in MODELS_CONFIG.values()
                   if cfg.get("model_name") == model_id]
        config = next((cfg for cfg in matches if cfg.get("direct")),
                      matches[0] if matches else None)
    if not config:
        return False
    return config.get(f"supports_{feature}", False)

RESEARCH_CONFIG = {
    "planner_model": "gpt-6-luna",
    # Also the web-search fallback for models without Responses API support
    # (datascraper._prepare_advanced_search_inputs). OpenAI retires *-chat-latest
    # aliases without notice (5.1 and 5.2 both 404'd 2026-11) — re-verify with a
    # real call, since models.list still shows retired names.
    "research_model": "gpt-5.4-mini",
    "max_iterations": 3,
    "max_sub_questions": 5,
    "parallel_searches": True,
}


def get_research_config() -> dict:
    """Return a copy of the research configuration (safe to mutate)."""
    return dict(RESEARCH_CONFIG)
