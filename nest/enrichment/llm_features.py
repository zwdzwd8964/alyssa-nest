"""G8 — LLM grounded feature extraction (the brain's data foundation, §2).

Turns a listing's OWN TEXT into structured, GROUNDED soft features — the qualities that
live in prose (light, quiet, renovated, outdoor space, …) that the rule baseline is blind
to. The one rule that keeps it honest (I2): every feature must carry a ``source_quote``
that ACTUALLY APPEARS in the listing text. A feature with no quote — or a quote not in the
text — is DROPPED to unknown. Nothing is guessed. The LLM does NOT score; it only surfaces
grounded readings the transparent engine will weigh (I5).

Features are written into ``listing.attributes`` (so the existing ``get_field`` fallback
consumes them with NO schema change), each with provenance. Extraction is cached by a hash
of the source text, so it runs once per listing and re-scores are free.
"""
from __future__ import annotations

# Hand-picked observable soft features (NOT an open-ended classifier). Each is stated in
# its POSITIVE form; ``value`` is a 0..1 grounded reading of how strongly the text supports
# it. These are the axes the rule baseline cannot see; the scoring engine (tournament
# winner) decides how to weigh them.
FEATURE_VOCAB = [
    "natural_light",     # bright / sunny / south-facing / big windows
    "quiet",             # quiet street / block / away from traffic
    "renovated",         # renovated / gut-reno / brand-new / updated
    "outdoor_space",     # balcony / terrace / private yard / roof access
    "pet_friendly",      # pets / cats / dogs welcome
    "dishwasher",        # in-unit dishwasher
    "in_unit_laundry",   # washer/dryer in the unit
]

# Strict JSON schema for structured outputs — the LLM returns ONLY this shape. ``value``
# is a 0..1 grounded reading (1 = strongly present/positive, 0 = strongly absent/negative);
# it is a FEATURE the LLM reports, NOT a score.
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
                    "value": {"type": "number"},
                    "confidence": {"type": "number"},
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
    "(e.g. natural_light: 1=very bright/sunny, 0=explicitly dark; quiet: 1=very quiet, "
    "0=explicitly loud; renovated: 1=newly/gut renovated, 0=explicitly dated/needs work); "
    "confidence = 0..1 how sure you are; source_quote = the exact verbatim substring of the "
    "text. You are NOT scoring the apartment overall — you only surface grounded readings "
    "the app's transparent scorer will weigh."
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
            try:
                value = max(0.0, min(1.0, float(f.get("value"))))
            except (TypeError, ValueError):
                continue
            out[name] = {"value": value, "confidence": f.get("confidence"), "source_quote": quote}
    return out
