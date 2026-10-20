"""Domain models for Nest.

Pure dataclasses with no dependency on the web or storage layers, so the scoring
engine and NYC rules can be tested in isolation and the whole core can be mutated
without touching FastAPI or SQLite.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------
# A rejected listing becomes a "fossil" (status == "rejected") but is never
# deleted, because conditions change and a place may become relevant again.
LISTING_STATUSES = ("active", "liked", "saved", "undecided", "rejected", "off_market", "replaced")
# Tidy (2026-10-20): a listing that left the market, or that a newer listing of the same apartment
# replaced, rests on the Off market shelf. A status, never a delete (I6); nest/tidy.py moves it.
RETIRED_STATUSES = ("off_market", "replaced")
FEEDBACK_KINDS = ("like", "save", "undecided", "reject")
PREFERENCE_TIERS = ("must", "nice", "deal_breaker")
# G6 Alyssa->maker suggestion triage. 'archived' is a STATUS, never a delete (I6).
SUGGESTION_STATUSES = ("new", "read", "archived")
# G7 mixed feedback form: hand-picked category tags (NOT an LLM classifier). Stored in
# the flexible payload, so this set can grow with no schema migration.
SUGGESTION_TAGS = ("bug", "idea", "listing-data", "design", "other")

# How feedback maps to a listing's stored status.
FEEDBACK_TO_STATUS = {
    "like": "liked",
    "save": "saved",
    "undecided": "undecided",
    "reject": "rejected",
}


def utcnow_iso() -> str:
    """Timezone-aware UTC timestamp, second precision, for all records."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Listing:
    """A place Alyssa is considering.

    The explicit columns are the NYC-aware fields the domain rules reason about.
    Softer, preference-only signals (dishwasher, natural light, bedroom window,
    subway walk minutes, ...) live in ``attributes`` so new preferences can be
    added without a schema migration.
    """

    title: str = ""
    address: str = ""
    neighborhood: str = ""
    unit_type: str = ""              # studio / 1BR / 2BR ...
    bedrooms: float = 0.0
    sqft: Optional[int] = None
    rent: float = 0.0                # monthly USD
    # Fee / deposit / stabilization are TRI-STATE: None = unknown (unverified).
    # A discovery stub leaves them None so the UI and scorer never fabricate a
    # "no fee" or an understated move-in cost; capture / paste / manual set them
    # only when the value is actually known (honesty, I2).
    is_no_fee: Optional[bool] = None
    tenant_broker_fee: Optional[float] = None
    tenant_hired_broker: Optional[bool] = None  # did SHE hire the broker? (FARE Act nuance)
    is_rent_stabilized: Optional[bool] = None
    floor: Optional[int] = None
    walkup_or_elevator: str = "unknown"   # walkup / elevator / unknown
    laundry: str = "unknown"              # in_unit / in_building / none / unknown
    nearest_subway: str = ""
    subway_lines: str = ""                # comma-separated, e.g. "L, G"
    security_deposit: Optional[float] = None
    application_fee: Optional[float] = None
    utilities_included: str = ""          # free text, e.g. "heat, hot water"
    lease_length_months: Optional[int] = 12
    source: str = "manual"
    url: str = ""
    notes: str = ""
    attributes: dict = field(default_factory=dict)  # flexible feature flags
    status: str = "active"
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)


@dataclass
class Preference:
    """One editable, weighted preference, in one of the three tiers.

    ``params`` is a small data-driven spec the scoring engine interprets, so the
    set of preferences can grow/change from the UI without code changes. See
    ``scoring.weighted_rule_scorer`` for the supported param shapes.
    """

    key: str
    label: str
    tier: str                        # must / nice / deal_breaker
    weight: float
    params: dict = field(default_factory=dict)
    active: bool = True
    rationale: str = ""              # why this matters — shown in the UI (honesty)
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)
    updated_at: str = field(default_factory=utcnow_iso)


@dataclass
class FeedbackEvent:
    """A reaction to a listing. This is what teaches the preference model."""

    listing_id: int
    kind: str                        # like / save / undecided / reject
    reason: str = ""
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)


@dataclass
class Score:
    """A scoring result for a listing, kept fully explainable.

    ``breakdown`` is a per-dimension list (what added points and why), ``flags``
    are surfaced risks/red flags, and ``metrics`` carries derived NYC numbers
    (upfront cost, income status, ...).
    """

    listing_id: int
    total: float
    blocked: bool = False            # a deal-breaker was triggered
    breakdown: list = field(default_factory=list)   # list[dict]
    flags: list = field(default_factory=list)       # list[dict]
    metrics: dict = field(default_factory=dict)
    engine_version: str = ""
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)


@dataclass
class DecisionLog:
    """Append-only memory. Every feedback, weight change and re-score is logged
    here so the system's evolution is always traceable (the "fossil record")."""

    event_type: str                  # feedback / weight_change / score / intake / preference_edit
    summary: str
    listing_id: Optional[int] = None
    payload: dict = field(default_factory=dict)
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)


@dataclass
class Suggestion:
    """Alyssa's suggestion to THE MAKER about the app itself.

    This is DELIBERATELY NOT a ``FeedbackEvent``: a FeedbackEvent is her reaction to
    a LISTING (which teaches the preference model); a Suggestion is her message to the
    person who builds Nest, and it NEVER touches scoring or the preference model (I1).
    Kept form-agnostic from day one — ``kind`` + ``payload`` let a future input form
    (a rating, chosen options, tags) slot in with no schema migration; v1 is a single
    free-text ``body`` with ``kind == "note"``. One-way for now: ``reply`` /
    ``replied_at`` are a reserved seam, built but unused and never surfaced as an
    affordance (the copy never promises a reply)."""

    body: str                                        # her message, stored VERBATIM (I2/I7)
    kind: str = "note"                               # form-agnostic: note now; later rating / choice / ...
    payload: dict = field(default_factory=dict)      # flexible bag for any future form (no migration)
    context: dict = field(default_factory=dict)      # auto-captured: route, optional listing_id, app gen
    status: str = "new"                              # maker triage: new / read / archived (never deleted, I6)
    reply: Optional[str] = None                      # reserved reply seam (built, unused — one-way)
    replied_at: Optional[str] = None                 # reserved
    id: Optional[int] = None
    created_at: str = field(default_factory=utcnow_iso)


def get_field(listing: Listing, name: str) -> Any:
    """Read a listing value by name, falling back to the flexible ``attributes``
    bag. This lets preferences reference either a real column or a soft feature
    flag uniformly."""
    if hasattr(listing, name):
        return getattr(listing, name)
    return listing.attributes.get(name)
