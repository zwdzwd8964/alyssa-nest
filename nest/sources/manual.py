"""Manual entry: normalize a submitted form into Listing field values."""
from __future__ import annotations

from .base import (
    ATTRIBUTE_BOOL_FIELDS,
    ATTRIBUTE_NUM_FIELDS,
    ListingSource,
    to_float,
    to_int,
    to_tristate,
)

# The scalar (non-attribute) Listing columns a manual form can set.
_TEXT_FIELDS = (
    "title", "address", "neighborhood", "unit_type",
    "walkup_or_elevator", "laundry", "nearest_subway", "subway_lines",
    "utilities_included", "url", "notes",
)
_FLOAT_FIELDS = ("bedrooms", "rent", "tenant_broker_fee", "security_deposit", "application_fee")
_INT_FIELDS = ("sqft", "floor", "lease_length_months")
# Tri-state in the UI (unknown / yes / no) -> None / True / False, so a value the
# user did not assert is stored as unknown rather than fabricated as False (I2).
_TRISTATE_FIELDS = ("is_no_fee", "tenant_hired_broker", "is_rent_stabilized")


class ManualEntrySource(ListingSource):
    name = "manual"
    label = "Manual entry"

    def build(self, raw: dict) -> dict:
        fields: dict = {"source": self.name}

        for f in _TEXT_FIELDS:
            if raw.get(f) is not None:
                fields[f] = str(raw[f]).strip()
        for f in _FLOAT_FIELDS:
            if raw.get(f) not in (None, ""):   # blank stays unknown (None), never fabricated 0
                fields[f] = to_float(raw.get(f))
        for f in _INT_FIELDS:
            if raw.get(f) not in (None, ""):
                fields[f] = to_int(raw.get(f))
        for f in _TRISTATE_FIELDS:
            fields[f] = to_tristate(raw.get(f))

        # If she confirmed there is no broker fee, the amount is $0. Otherwise leave
        # the amount as entered (None = unknown) — never fabricate a $0 fee (I2).
        if fields.get("is_no_fee") is True:
            fields["tenant_broker_fee"] = 0.0

        # Soft attribute flags.
        attributes: dict = {}
        for f in ATTRIBUTE_BOOL_FIELDS:
            tri = to_tristate(raw.get(f))
            if tri is not None:
                attributes[f] = tri
        for f in ATTRIBUTE_NUM_FIELDS:
            if raw.get(f) not in (None, ""):
                attributes[f] = to_int(raw.get(f))
        if attributes:
            fields["attributes"] = attributes

        return fields
