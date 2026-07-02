"""Manual entry: normalize a submitted form into Listing field values."""
from __future__ import annotations

from .base import (
    ATTRIBUTE_BOOL_FIELDS,
    ATTRIBUTE_NUM_FIELDS,
    ListingSource,
    to_bool,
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
_BOOL_FIELDS = ("is_no_fee", "tenant_hired_broker", "is_rent_stabilized")


class ManualEntrySource(ListingSource):
    name = "manual"
    label = "Manual entry"

    def build(self, raw: dict) -> dict:
        fields: dict = {"source": self.name}

        for f in _TEXT_FIELDS:
            if raw.get(f) is not None:
                fields[f] = str(raw[f]).strip()
        for f in _FLOAT_FIELDS:
            if raw.get(f) is not None:
                fields[f] = to_float(raw.get(f))
        for f in _INT_FIELDS:
            if raw.get(f) not in (None, ""):
                fields[f] = to_int(raw.get(f))
        for f in _BOOL_FIELDS:
            fields[f] = to_bool(raw.get(f))

        # is_no_fee and the fee amount should stay consistent.
        if fields.get("is_no_fee"):
            fields["tenant_broker_fee"] = 0.0
        elif raw.get("tenant_broker_fee") in (None, ""):
            # Marked as fee'd but no amount given — leave the amount at 0 but keep the flag.
            fields.setdefault("tenant_broker_fee", 0.0)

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
