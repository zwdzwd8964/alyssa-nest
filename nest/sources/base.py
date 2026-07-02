"""The listing-source adapter interface.

Adding a real platform later (StreetEasy, Zillow, ...) means writing a new
``ListingSource`` — never touching the core. Each source turns some raw input
into a dict of ``Listing`` field values (partial is fine; unknown fields are left
for hand-filling, honoring "leave them hand-fillable").

Data-access practice (North Star M3, mutable — the former immutable I4 was removed in
v1.2): a source may actively acquire data from major platforms, but only within a
lawful, personal-use, non-abusive floor — no CAPTCHA/anti-bot evasion, no credential
abuse, no high-frequency or distributed crawling that burdens a platform. That floor
is a hard line the assistant holds above the constitution, not an I4 gate. Prefer
browser-assisted capture and official APIs. Sources: manual entry, paste parse, and
browser-assisted capture.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

# The soft, preference-only feature flags that live in Listing.attributes.
# Tri-state selects in the UI map to True / False / None(unknown).
ATTRIBUTE_BOOL_FIELDS = (
    "has_bedroom_window",
    "ground_floor_busy_street",
    "dishwasher",
    "good_light",
    "cat_friendly",
)
ATTRIBUTE_NUM_FIELDS = ("subway_walk_min",)


def to_float(value, default=0.0):
    try:
        if value in (None, ""):
            return default
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return default


def to_int(value, default=None):
    try:
        if value in (None, ""):
            return default
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return default


def to_bool(value) -> bool:
    """Checkbox / string -> bool. Missing or empty means False."""
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "on", "yes", "y")


def to_tristate(value):
    """yes/no/unknown -> True / False / None. Used for soft attribute flags."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("yes", "true", "1", "y"):
        return True
    if v in ("no", "false", "0", "n"):
        return False
    return None


class ListingSource(ABC):
    name: str = "base"
    label: str = "Base source"

    @abstractmethod
    def build(self, raw: dict) -> dict:
        """Return a dict of ``Listing`` field values from raw input."""
        raise NotImplementedError


class DiscoverySource(ABC):
    """A search/discovery adapter (G2): turn generic criteria (price / area / beds)
    into a list of candidate listing STUBS — each a partial ``Listing``-field dict.

    A stub carries ONLY what the source can honestly supply (rent / beds / address /
    a URL). The decisive NYC fields — broker-fee / no-fee / deposit / rent-stabilized —
    are LEFT UNSET (None = unknown); the bookmarklet capture fills them from the page
    the user actually opens. A discovery source must NEVER fabricate them (I2).

    Discovery runs only on an explicit, user-initiated search (per-use consent, I3);
    the query carries generic criteria only — never Alyssa's private model or notes.
    """

    name: str = "base_discovery"
    label: str = "Base discovery"
    cost_tier: str = "free"        # free | free_tier | paid
    requires_key: bool = False
    key_name: str = ""             # secret name, e.g. "brave_api_key" (see config.get_secret)
    # True: stubs carry enough (rent/beds/address) to save + score as unverified
    # listings. False: a lead-only source (URLs) — shown for the user to open and
    # capture, never saved as a scored listing (so a rent-less lead is never $0/mo).
    saves_listings: bool = True

    def available(self, settings: dict) -> bool:
        """True when this provider can run (no key needed, or a key is present)."""
        if not self.requires_key:
            return True
        from ..config import get_secret
        return get_secret(self.key_name, settings) is not None

    @abstractmethod
    def discover(self, criteria: dict, settings: dict) -> list:
        """Return a list of stub dicts. Never raise on a provider error — return []."""
        raise NotImplementedError
