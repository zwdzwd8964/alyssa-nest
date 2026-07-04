"""LLM provider adapter (G8 — the brain, phase 1; North Star v1.4).

Mirrors ``nest/sources/routing.py``. Online LLM feature-extraction for scoring.
Provider: OpenAI (GPT-5, model configurable in settings). Three hard gates live here:

- **I5 (explainability).** The LLM NEVER emits a ranking number. This adapter returns
  grounded FEATURES + draft prose only; the transparent scoring function decides the
  ``total``. There is no method here that produces a score.
- **I3 (transparency floor).** EVERY call is logged to ``decision_log`` AT SEND TIME
  (before the request is issued), through ONE choke-point, so a call that leaves and
  then fails is still recorded. ``event_type="outbound_llm"``; the key and the full text
  are NEVER echoed into the log.
- **I1 (mission fidelity).** The choke-point accepts ONLY the text to analyze + a JSON
  schema — a Listing / Preference / settings object can never be passed in, so income /
  weights / feedback are structurally unshippable. G8 extraction needs only listing text.

Graceful degrade: ``available()`` is False without a key, so the whole LLM path no-ops
and Nest falls back to ``weighted_rule_v0``. A network / API error is caught; Nest never
crashes on this path. Low determinism risk: a strict JSON schema (structured outputs).
"""
from __future__ import annotations

import json

from ..config import get_secret
from ..models import DecisionLog

LLM_KEY = "openai_api_key"          # env NEST_OPENAI_API_KEY or setting secret_openai_api_key
MODEL_SETTING = "llm_model"
DEFAULT_MODEL = "gpt-5"


class LLMProvider:
    name = "base"

    def available(self, settings=None) -> bool:
        return False

    def complete_json(self, repo, purpose, listing_id, system, user_text, schema):
        """Return a parsed dict from a structured-output completion, or None."""
        return None


class NullLLMProvider(LLMProvider):
    """No key / no provider — every call no-ops so the caller uses the rule scorer."""

    name = "null"


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, settings=None):
        self._settings = settings or {}

    def available(self, settings=None) -> bool:
        s = settings if settings is not None else self._settings
        return get_secret(LLM_KEY, s) is not None

    def _model(self) -> str:
        return self._settings.get(MODEL_SETTING) or DEFAULT_MODEL

    # -- the ONE logged choke-point (all OpenAI traffic passes through it) ----
    def complete_json(self, repo, purpose, listing_id, system, user_text, schema):
        model = self._model()
        if repo is not None:
            repo.log_decision(DecisionLog(          # AT SEND TIME (before the request)
                event_type="outbound_llm",
                summary=f"Sent listing text to OpenAI for {purpose}.",
                listing_id=listing_id,
                # never the key, never the full text — only what is auditable + safe
                payload={"provider": "openai", "model": model, "purpose": purpose,
                         "listing_id": listing_id, "chars": len(user_text or "")},
            ))
        key = get_secret(LLM_KEY, self._settings)
        if not key or not (user_text or "").strip():
            return None
        try:
            from openai import OpenAI

            client = OpenAI(api_key=key)            # key goes to OpenAI ONLY, never logged
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user_text}],
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "extraction", "schema": schema, "strict": True}},
            )
            content = resp.choices[0].message.content
            return json.loads(content) if content else None
        except Exception:
            return None                             # the attempt was logged; caller degrades


def get_provider(settings) -> LLMProvider:
    """The active LLM provider — OpenAI when a key is present, else a Null provider whose
    calls no-op so the caller uses the transparent rule scorer (graceful degrade)."""
    if get_secret(LLM_KEY, settings) is not None:
        return OpenAIProvider(settings)
    return NullLLMProvider()
