"""Provider registry for Nexus LLM brain."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .providers.base import BaseLLMProvider
from .providers.ollama import OllamaProvider
from .providers.openai_provider import OpenAIProvider
from .providers.anthropic_provider import AnthropicProvider
from .providers.groq_provider import GroqLLMProvider
from .providers.xai_provider import XAIProvider
from .providers.xkiro_provider import XKiroProvider
from .providers.openrouter_provider import OpenRouterProvider
from .providers.nvidia_provider import NvidiaNIMProvider
from .providers.cohere_provider import CohereProvider
from .types import NexusProviderInfo

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = ROOT / "config.json"


class NexusRegistry:
    """Manages LLM providers, settings persistence, and routing policies."""

    def __init__(self) -> None:
        self.providers: dict[str, BaseLLMProvider] = {}
        self.active_provider_id: str = "ollama"
        self.allow_fallback: bool = True
        self._load_from_config()

    def _load_from_config(self) -> None:
        """Instantiate all providers and populate settings from config.json."""
        config: dict[str, Any] = {}
        if CONFIG_PATH.is_file():
            try:
                config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                config = {}

        nexus_cfg = config.get("nexus", {})
        self.active_provider_id = nexus_cfg.get("active_provider") or config.get("default_nexus_provider", "ollama")
        self.allow_fallback = bool(nexus_cfg.get("allow_fallback", config.get("allow_fallback", True)))
        prov_cfgs = nexus_cfg.get("providers", {})

        def _pcfg(pid: str) -> dict[str, Any]:
            return prov_cfgs.get(pid, {})

        # Register all supported providers
        self.providers["ollama"] = OllamaProvider(
            current_model=_pcfg("ollama").get("model", "llama3.2:1b"),
            online_enabled=bool(_pcfg("ollama").get("online_enabled", False)),
        )
        self.providers["openai"] = OpenAIProvider(
            current_model=_pcfg("openai").get("model", "gpt-4o-mini"),
            online_enabled=bool(_pcfg("openai").get("online_enabled", False)),
        )
        self.providers["anthropic"] = AnthropicProvider(
            current_model=_pcfg("anthropic").get("model", "claude-3-5-haiku-20241022"),
            online_enabled=bool(_pcfg("anthropic").get("online_enabled", False)),
        )
        self.providers["groq"] = GroqLLMProvider(
            current_model=_pcfg("groq").get("model", "llama-3.3-70b-versatile"),
            online_enabled=bool(_pcfg("groq").get("online_enabled", False)),
        )
        self.providers["xai"] = XAIProvider(
            current_model=_pcfg("xai").get("model", "grok-2-mini"),
            online_enabled=bool(_pcfg("xai").get("online_enabled", False)),
        )
        self.providers["xkiro"] = XKiroProvider(
            current_model=_pcfg("xkiro").get("model", "kiro-1"),
            online_enabled=bool(_pcfg("xkiro").get("online_enabled", False)),
        )
        self.providers["openrouter"] = OpenRouterProvider(
            current_model=_pcfg("openrouter").get("model", "meta-llama/llama-3.3-70b-instruct"),
            online_enabled=bool(_pcfg("openrouter").get("online_enabled", False)),
        )
        self.providers["nvidia"] = NvidiaNIMProvider(
            current_model=_pcfg("nvidia").get("model", "meta/llama-3.3-70b-instruct"),
            online_enabled=bool(_pcfg("nvidia").get("online_enabled", False)),
        )
        # Cohere doubles as the brain AND as the query-classification router
        # (see NLUI/query_classification.py). Registering it here lets the
        # dashboard pick Command models like any other provider.
        self.providers["cohere"] = CohereProvider(
            current_model=_pcfg("cohere").get("model", "command-a-03-2025"),
            online_enabled=bool(_pcfg("cohere").get("online_enabled", False)),
        )

    def save_settings(self) -> None:
        """Save non-secret Nexus settings to config.json. Never write API keys."""
        config: dict[str, Any] = {}
        if CONFIG_PATH.is_file():
            try:
                config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                config = {}

        nexus_cfg = config.setdefault("nexus", {})
        nexus_cfg["active_provider"] = self.active_provider_id
        nexus_cfg["allow_fallback"] = self.allow_fallback
        prov_dict = nexus_cfg.setdefault("providers", {})

        for pid, provider in self.providers.items():
            existing = prov_dict.setdefault(pid, {})
            existing["model"] = provider.current_model
            existing["online_enabled"] = provider.online_enabled
            # Secrets and endpoints live in .env.local, never here.
            existing.pop("api_key", None)
            existing.pop("base_url", None)

        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def get_provider(self, provider_id: str | None) -> BaseLLMProvider | None:
        if not provider_id:
            provider_id = self.active_provider_id
        return self.providers.get(provider_id)

    def set_active_provider(self, provider_id: str) -> bool:
        if provider_id in self.providers:
            self.active_provider_id = provider_id
            self.save_settings()
            return True
        return False

    def update_provider_settings(
        self,
        provider_id: str,
        *,
        model: str | None = None,
        online_enabled: bool | None = None,
    ) -> tuple[bool, str | None]:
        provider = self.providers.get(provider_id)
        if not provider:
            return False, f"Unknown provider: {provider_id}"

        advisory_msg = None
        if model is not None:
            clean_model = model.strip()
            if clean_model:
                valid, msg = provider.validate_model(clean_model)
                if not valid:
                    return False, msg
                advisory_msg = msg
                provider.current_model = clean_model

        if online_enabled is not None:
            provider.online_enabled = bool(online_enabled)

        self.save_settings()
        return True, advisory_msg

    def get_all_providers_info(self) -> list[NexusProviderInfo]:
        results: list[NexusProviderInfo] = []
        for provider in self.providers.values():
            results.append(provider.get_info())
        return results

    def resolve_routing(self, requested_provider_id: str | None = None) -> tuple[BaseLLMProvider | None, bool, str | None]:
        """Resolve which provider to use according to online/offline state and fallback policy.

        Returns (provider, is_fallback, routing_reason).
        """
        target_id = requested_provider_id or self.active_provider_id
        provider = self.providers.get(target_id)
        if not provider:
            return None, False, f"Provider '{target_id}' does not exist."

        # If it's an online provider, check if online_enabled is True and has API key
        if provider.is_online:
            if not provider.online_enabled:
                # Online provider is turned off.
                if self.allow_fallback:
                    fallback_prov = self.providers.get("ollama")
                    if fallback_prov and fallback_prov.is_ready():
                        return fallback_prov, True, f"Online provider '{provider.name}' is disabled; routed to offline local provider '{fallback_prov.name}'."
                    return None, False, f"Online provider '{provider.name}' is turned off, and offline fallback (Ollama) is not running."
                return None, False, f"Online provider '{provider.name}' is turned off, and offline fallback is disabled."

            # Online provider is enabled, verify readiness
            if not provider.is_ready():
                missing = provider.missing_requirement()
                if self.allow_fallback:
                    fallback_prov = self.providers.get("ollama")
                    if fallback_prov and fallback_prov.is_ready():
                        return fallback_prov, True, f"Online provider '{provider.name}' is not ready ({missing}); routed to offline local provider '{fallback_prov.name}'."
                return None, False, f"Online provider '{provider.name}' is not ready: {missing}"

            # Successfully using active online provider
            return provider, False, None

        # Offline provider (e.g. Ollama)
        return provider, False, None


# Shared singleton instance
nexus_registry = NexusRegistry()
