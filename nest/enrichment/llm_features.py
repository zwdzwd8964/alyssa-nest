"""G8 — LLM grounded feature extraction (the brain's data foundation).

Turns a listing's OWN TEXT into structured, GROUNDED features for the scoring engine.
The one rule that keeps it honest (I2): every feature must carry a ``source_quote`` that
ACTUALLY APPEARS in the listing text. A feature with no quote — or a quote not present in
the text — is DROPPED to unknown. Nothing is guessed. The LLM does NOT score; it only
surfaces features + evidence, which the transparent engine then weighs (I5).

Features are written into ``listing.attributes`` (so the existing ``get_field`` fallback
and preference specs consume them with NO schema change), each with provenance. Extraction
is cached by a hash of the source text, so it runs once per listing and re-scores are free.
"""
from __future__ import annotations

# A compact, hand-picked feature vocabulary (NOT an open-ended classifier). G8 starts
# NARROW — the 3 densest-signal, highest-Alyssa-relevance soft axes (the lean-minimal
# lesson: concentrate the model so any harness lift is cleanly attributable and sparse
# StreetEasy copy is not over-read). Broadening (outdoor / dishwasher / transit / …) is a
# future generation. The LLM may only return features from this set, each grounded.
FEATURE_VOCAB = [
    "natural_light",     # bright / sunny / south-facing / big windows
    "quiet",             # quiet street / block / away from traffic
    "renovated",         # renovated / gut-reno / brand-new / updated (vs dated / needs work)
]

# Strict JSON schema for structured outputs — the LLM returns ONLY this shape. ``value``
# is a 0..1 grounded reading of how strongly the text supports the POSITIVE form of the
# axis (1 = strongly present/positive, 0 = strongly absent/negative). It is a FEATURE the
# LLM reports, NOT a score — the transparent engine turns it into points (I5).
EXTRACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["features"],
    "properties": {
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "value", "confidence", "source_quote"],
                "properties": {
                    "name": {"type": "string", "enum": FEATURE_VOCAB},
                    "value": {"type": "number", "minimum": 0, "maximum": 1},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "source_quote": {"type": "string"},
                },
            },
        }
    },
}

SYSTEM_PROMPT = (
    "You extract structured, GROUNDED features from a NYC apartment listing's own text. "
    "Return ONLY features you can support with a short verbatim quote copied from the text. "
    "If the text does not clearly support a feature, DO NOT return it — never guess, never "
    "infer beyond the words. Use only the allowed feature names. For each feature give: "
    "value = a number 0..1 for how strongly the text supports the POSITIVE form of the axis "
    "(natural_light: 1=very bright, 0=dark; quiet: 1=very quiet, 0=loud; renovated: 1=newly "
    "renovated, 0=dated/needs work); confidence = 0..1 how sure you are; and source_quote = "
    "the exact verbatim substring of the text. You are NOT scoring the apartment overall — "
    "you only surface grounded readings the app's transparent scorer will weigh."
)


def source_text(listing) -> str:
    """The listing's own text the LLM is allowed to read (I1 — nothing else)."""
    attrs = listing.attributes or {}
    parts = [
        listing.title, listing.notes, listing.utilities_included,
        attrs.get("description", ""), attrs.get("detail_text", ""), attrs.get("summary", ""),
    ]
    return "\n".join(p for p in parts if p and str(p).strip()).strip()


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def is_grounded(quote: str, text: str) -> bool:
    """The grounding gate (I2): the quote must actually appear in the source text
    (case / whitespace insensitive). A non-empty, present quote passes; else it fails."""
    if not quote or not quote.strip():
        return False
    return _norm(quote) in _norm(text)


def extract(provider, repo, listing) -> dict:
    """Return grounded features ``{name: {value, confidence, source_quote}}`` for a
    listing. The GROUNDING GATE drops any feature whose quote is not in the source text
    (I2). Returns {} when there is no text or no LLM key (graceful degrade)."""
    text = source_text(listing)
    if not text or not provider.available():
        return {}
    raw = provider.complete_json(repo, "feature_extraction", listing.id,
                                 SYSTEM_PROMPT, text, EXTRACT_SCHEMA)
    out = {}
    for f in (raw or {}).get("features", []):
        name = (f.get("name") or "").strip()
        quote = f.get("source_quote") or ""
        if name in FEATURE_VOCAB and is_grounded(quote, text):   # GROUNDING GATE (I2)
            out[name] = {"value": f.get("value"), "confidence": f.get("confidence"),
                         "source_quote": quote}
    return out
