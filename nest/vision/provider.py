"""OpenAI GPT-5 vision adapter — the single logged choke-point for G10 (North Star v1.4).

Mirrors ``nest/sources/llm.py`` (the G8 text adapter), now for pixels. Three gates by
construction:

- **I3 (transparency floor).** EVERY vision call is logged to ``decision_log`` AT SEND
  TIME through this ONE choke-point (``event_type="outbound_vision"``), so a call that
  leaves and then fails is still recorded. The key and the raw image bytes are NEVER
  echoed — only which listing/photo, the purpose, the model, and the image count.
- **I1 (mission fidelity).** Only image bytes + an analysis prompt leave the machine, to
  serve *her* search. No Listing/Preference/settings object is shippable through here.
- **Graceful degrade.** ``available()`` is False without a key, so the whole vision path
  no-ops. A network/API/parse error is caught and returns None; Nest never crashes and
  never fabricates a result.

The image is read from the LOCAL archive (``data/media/``) — offline, no StreetEasy
contact (the hard boundary).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os

from ..config import get_secret
from ..models import DecisionLog

VISION_KEY = "openai_api_key"           # shared with the G8 text adapter
MODEL_SETTING = "vision_model"
DEFAULT_MODEL = "gpt-5"                  # director: gpt-5 default, gpt-5-mini switchable in the Lab
ALT_MODEL = "gpt-5-mini"
SUPPORTED_MODELS = (DEFAULT_MODEL, ALT_MODEL)

_MIME = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".png": "image/png", ".gif": "image/gif"}


def image_content_hash(path):
    """SHA-256 of the image bytes — the cache key (each image analyzed once per
    engine+model). None if the file is unreadable (an honest gap, not a crash)."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except Exception:
        return None


def _data_uri(path):
    ext = os.path.splitext(path)[1].lower()
    mime = _MIME.get(ext, "image/webp")
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _is_url(ref):
    return isinstance(ref, str) and ref.lower().startswith(("http://", "https://"))


def _image_content_url(ref):
    """The image payload for the API: a LOCAL file -> a base64 data: URI (offline,
    preferred); an http(s) URL -> used directly (OpenAI fetches it — needed when the
    local archive is absent on this host, e.g. the Railway deploy). Local-first."""
    return ref if _is_url(ref) else _data_uri(ref)


def available_vision(settings=None) -> bool:
    return get_secret(VISION_KEY, settings) is not None


class NullVisionProvider:
    """No key — every call no-ops so the vision path degrades cleanly."""

    name = "null"
    model = DEFAULT_MODEL

    def available(self, settings=None) -> bool:
        return False

    def complete_vision(self, *a, **k):
        return None


class OpenAIVisionProvider:
    name = "openai"

    def __init__(self, settings=None, model=None):
        self._settings = settings or {}
        self.model = model or self._settings.get(MODEL_SETTING) or DEFAULT_MODEL
        if self.model not in SUPPORTED_MODELS:
            self.model = DEFAULT_MODEL

    def available(self, settings=None) -> bool:
        s = settings if settings is not None else self._settings
        return get_secret(VISION_KEY, s) is not None

    def complete_vision(self, repo, purpose, image_paths, system, user_text,
                        schema=None, listing_id=None, media_id=None, image_labels=None):
        """Send one or more LOCAL images + a prompt to GPT-5 vision and return the
        parsed JSON dict (or None on degrade/error). Logs the attempt AT SEND TIME (I3).

        ``image_paths`` is a list of local file paths (the engine decides how many —
        single-image or whole-listing). ``image_labels`` (optional, G20) is one text label per
        image, sent immediately before it (e.g. ``"PHOTO 3"``), so a multi-image prompt can refer to
        each image by a label the model actually sees. Never raises."""
        labels = list(image_labels or [])
        pairs = [(p, labels[i] if i < len(labels) else None)
                 for i, p in enumerate(image_paths or []) if p]
        paths = [p for p, _ in pairs]
        n_url = sum(1 for p in paths if _is_url(p))
        key = get_secret(VISION_KEY, self._settings)
        if not key or not paths:
            return None                                 # nothing leaves the machine, so nothing is logged
        if repo is not None:
            repo.log_decision(DecisionLog(              # AT SEND TIME (before the request)
                event_type="outbound_vision",
                summary=f"Sent {len(paths)} photo(s) to OpenAI ({self.model}) for {purpose} "
                        f"({len(paths) - n_url} local, {n_url} via CDN url).",
                listing_id=listing_id,
                # never the key, never the image bytes — only what is auditable + safe
                payload={"provider": "openai", "model": self.model, "purpose": purpose,
                         "listing_id": listing_id, "media_id": media_id, "images": len(paths),
                         "images_local": len(paths) - n_url, "images_url": n_url},
            ))
        try:
            from openai import OpenAI

            content = [{"type": "text", "text": user_text}]
            for p, label in pairs:
                if label:
                    content.append({"type": "text", "text": label})
                content.append({"type": "image_url", "image_url": {"url": _image_content_url(p)}})
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": content})

            if schema is not None:
                response_format = {"type": "json_schema",
                                   "json_schema": {"name": "vision", "schema": schema, "strict": True}}
            else:
                response_format = {"type": "json_object"}

            # timeout + bounded retries so a stalled call degrades (caught below) instead
            # of hanging the analysis forever (G10 freeze fix). key -> OpenAI ONLY, never logged.
            client = OpenAI(api_key=key, timeout=120.0, max_retries=1)
            resp = client.chat.completions.create(
                model=self.model, messages=messages, response_format=response_format)
            raw = resp.choices[0].message.content
            _record_openai_usage(repo, "vision-analyze", self.model, resp, purpose,
                                 listing_id, len(paths), self._settings)
            return json.loads(raw) if raw else None
        except Exception:
            return None                                 # the attempt was logged; caller degrades

    def complete_text(self, repo, purpose, system, user_text, listing_id=None, media_id=None,
                      step="vision-caption"):
        """A TEXT-ONLY completion (no image leaves the machine) — used for the image-blind
        caption graft (render prose from the surviving features so it cannot outrun the
        evidence) and, under its own ``step`` (G20), for the Ledger entrant's text reading.
        Logged as an outbound_vision call with images=0. Returns text or None."""
        key = get_secret(VISION_KEY, self._settings)
        if not key or not (user_text or "").strip():
            return None                                 # nothing leaves the machine, so nothing is logged
        if repo is not None:
            repo.log_decision(DecisionLog(
                event_type="outbound_vision",
                summary=f"Text-only call ({self.model}, {step}) for {purpose} (no image sent).",
                listing_id=listing_id,
                payload={"provider": "openai", "model": self.model, "purpose": purpose, "step": step,
                         "listing_id": listing_id, "media_id": media_id, "images": 0},
            ))
        try:
            from openai import OpenAI

            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": user_text})
            client = OpenAI(api_key=key, timeout=120.0, max_retries=1)   # bounded (freeze fix)
            resp = client.chat.completions.create(model=self.model, messages=messages)
            _record_openai_usage(repo, step, self.model, resp, purpose, listing_id, 0, self._settings)
            return (resp.choices[0].message.content or "").strip() or None
        except Exception:
            return None


def _record_openai_usage(repo, step, model, resp, purpose, listing_id, images, settings):
    """Best-effort: settle the real token usage of a vision call into the api_usage ledger
    (G12 Track B). Never breaks the call it measures."""
    try:
        from ..costs import record_usage, usage_from_openai

        ti, to = usage_from_openai(resp)
        record_usage(repo, provider="openai", step=step, model=model, tokens_in=ti,
                     tokens_out=to, images=images, purpose=purpose, listing_id=listing_id,
                     settings=settings)
    except Exception:
        pass


def get_vision_provider(settings, model=None):
    """The active vision provider — OpenAI when a key is present, else a Null provider
    whose calls no-op (graceful degrade)."""
    if get_secret(VISION_KEY, settings) is not None:
        return OpenAIVisionProvider(settings, model=model)
    return NullVisionProvider()
