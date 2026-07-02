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
