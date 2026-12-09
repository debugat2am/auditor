"""Provider-agnostic LLM adapter with confidentiality guardrail & offline mode.

Per AUreka UC2 Phase 3 Design Proposal (Section 8.2):
- Documents tagged INTERNAL_POLICY or RESTRICTED_EXPOSURE MUST NEVER leave the
  local environment (outbound calls to external cloud LLMs raise an error).
- Offline deterministic mode executes complete extraction/drafting workflows
  without requiring paid API keys.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import settings

RESTRICTED_TIERS = frozenset({"INTERNAL_POLICY", "RESTRICTED_EXPOSURE"})

# Version stamp folded into every cache key so a change to the extraction prompt/schema invalidates
# previously-cached public-filing results rather than silently reusing stale generations.
LLM_PROMPT_CACHE_VERSION = "phase2b-v1"


class ConfidentialityViolationError(PermissionError):
    """Raised when a restricted/internal document is routed to an external LLM."""


@dataclass(slots=True)
class LLMRequest:
    """Structured prompt payload with mandatory confidentiality classification."""

    prompt: str
    system_instruction: str = ""
    confidentiality: str = "PUBLIC_FILING"
    task_name: str = "general"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LLMResponse:
    """Normalized response returned by either offline or cloud adapters."""

    provider: str
    model: str
    mode: str
    text: str
    cached: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


class BaseLLMAdapter(ABC):
    """Abstract provider-agnostic LLM adapter."""

    provider_name: str = "base"

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return runtime status without disclosing secrets."""

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        """Execute inference or deterministic fallback."""

    @staticmethod
    def ensure_external_egress_allowed(confidentiality: str) -> None:
        """Block any external API call for INTERNAL_POLICY or RESTRICTED_EXPOSURE."""
        tier = confidentiality.strip().upper()
        if tier in RESTRICTED_TIERS:
            raise ConfidentialityViolationError(
                f"External LLM egress blocked for confidentiality tier '{tier}'. "
                "Local deterministic / rule engine processing is mandatory."
            )


class OfflineDeterministicAdapter(BaseLLMAdapter):
    """Zero-credential deterministic adapter for local runs and offline demos."""

    provider_name = "offline"

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "mode": "offline_deterministic",
            "external_egress": False,
            "sdk_installed": True,
            "api_key_configured": False,
        }

    def generate(self, request: LLMRequest) -> LLMResponse:
        digest = hashlib.sha256(request.prompt.encode("utf-8")).hexdigest()[:12]
        payload = {
            "mode": "offline_deterministic",
            "task": request.task_name,
            "confidentiality": request.confidentiality,
            "prompt_sha256_prefix": digest,
            "note": (
                "Generated deterministically in offline mode without external LLM "
                "API calls. Configure GEMINI_API_KEY and LLM_PROVIDER=gemini for "
                "cloud synthesis on PUBLIC_FILING inputs."
            ),
        }
        return LLMResponse(
            provider=self.provider_name,
            model="deterministic-local-v1",
            mode="offline_deterministic",
            text=json.dumps(payload, indent=2),
            cached=False,
            metadata={"confidentiality": request.confidentiality},
        )


class GeminiAdapter(BaseLLMAdapter):
    """Google Gemini adapter built on the official `google-genai` SDK."""

    provider_name = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = (api_key or settings.GEMINI_API_KEY or "").strip()
        self._model = model or settings.LLM_MODEL

    @staticmethod
    def sdk_installed() -> bool:
        return importlib.util.find_spec("google.genai") is not None

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self._model,
            "mode": "cloud_api" if (self._api_key and self.sdk_installed()) else "unconfigured",
            "external_egress": True,
            "sdk_installed": self.sdk_installed(),
            "api_key_configured": bool(self._api_key),
        }

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.ensure_external_egress_allowed(request.confidentiality)
        if not self._api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not configured. Use offline mode or supply GEMINI_API_KEY."
            )
        if not self.sdk_installed():
            raise RuntimeError("`google-genai` SDK is not installed.")

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self._api_key)
        config = types.GenerateContentConfig(
            temperature=settings.LLM_TEMPERATURE,
            system_instruction=request.system_instruction or None,
        )
        response = client.models.generate_content(
            model=self._model,
            contents=request.prompt,
            config=config,
        )
        return LLMResponse(
            provider=self.provider_name,
            model=self._model,
            mode="cloud_api",
            text=response.text or "",
            cached=False,
            metadata={"confidentiality": request.confidentiality},
        )


@dataclass(slots=True)
class CachedGeneration:
    """Result of a cache-aware LLM generation: the response plus audit/telemetry metadata."""

    response: LLMResponse
    cache_hit: bool
    cache_key: str
    token_usage: dict[str, Any] | None = None


def _adapter_model(adapter: BaseLLMAdapter) -> str:
    return str(getattr(adapter, "_model", None) or adapter.status().get("model") or adapter.provider_name)


def compute_prompt_cache_key(
    request: LLMRequest, provider: str, model: str, prompt_version: str = LLM_PROMPT_CACHE_VERSION
) -> str:
    """Deterministic cache key over EVERY input that materially affects the result.

    Includes provider, model, prompt/schema version, system instruction, and the full prompt so a
    change to any of them yields a distinct key (never a stale reuse). Confidentiality tier is NOT
    part of the key because restricted tiers never reach this path (they are blocked upstream).
    """
    material = "|".join([provider, model, prompt_version, request.system_instruction or "", request.prompt])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _llm_cache_dir() -> Path:
    return Path(settings.STORAGE_ROOT) / "cache" / "llm"


def generate_with_cache(
    adapter: BaseLLMAdapter,
    request: LLMRequest,
    *,
    prompt_version: str = LLM_PROMPT_CACHE_VERSION,
    enabled: bool | None = None,
) -> CachedGeneration:
    """Generate via `adapter`, reusing a persistent disk cache for identical eligible prompts.

    Guarantees: restricted tiers never egress or get cached (the egress guard raises first); an
    identical prompt returns the stored result with `cache_hit=True` and makes NO external call;
    token usage is only recorded when the provider actually supplies it (never invented).
    """
    # Restricted documents must never reach an external LLM or the cache.
    adapter.ensure_external_egress_allowed(request.confidentiality)

    use_cache = settings.LLM_CACHE_ENABLED if enabled is None else enabled
    model = _adapter_model(adapter)
    key = compute_prompt_cache_key(request, adapter.provider_name, model, prompt_version)
    cache_file = _llm_cache_dir() / f"{key}.json"

    if use_cache and cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            resp = LLMResponse(
                provider=adapter.provider_name,
                model=model,
                mode=f"{data.get('mode', 'cloud_api')}_cached",
                text=data.get("text", ""),
                cached=True,
                metadata={"confidentiality": request.confidentiality, "cache_key": key},
            )
            return CachedGeneration(resp, True, key, data.get("token_usage"))
        except Exception:
            pass  # Corrupt/unreadable cache entry -> fall through and regenerate.

    resp = adapter.generate(request)
    token_usage = resp.metadata.get("token_usage") if isinstance(resp.metadata, dict) else None
    if use_cache:
        cache_dir = _llm_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({"text": resp.text, "mode": resp.mode, "token_usage": token_usage}, ensure_ascii=False),
            encoding="utf-8",
        )
    return CachedGeneration(resp, False, key, token_usage)


def get_llm_adapter(
    provider: str | None = None,
    api_key: str | None = None,
) -> BaseLLMAdapter:
    """Resolve configured LLM adapter; defaults safely to offline deterministic."""
    pref = (provider or settings.LLM_PROVIDER or "offline").lower().strip()
    key = (api_key if api_key is not None else settings.GEMINI_API_KEY) or ""
    if pref == "gemini" and key.strip():
        return GeminiAdapter(api_key=key.strip(), model=settings.LLM_MODEL)
    return OfflineDeterministicAdapter()


def probe_llm_adapter() -> dict[str, Any]:
    """Summarize LLM configuration and safeguard posture without leaking keys."""
    configured = (settings.LLM_PROVIDER or "offline").lower().strip()
    key_present = bool((settings.GEMINI_API_KEY or "").strip())
    active = get_llm_adapter()
    return {
        "configured_provider": configured,
        "active_provider": active.provider_name,
        "active_mode": active.status().get("mode"),
        "gemini_sdk_installed": GeminiAdapter.sdk_installed(),
        "gemini_api_key_configured": key_present,
        "restricted_tiers_blocked_externally": sorted(RESTRICTED_TIERS),
    }
