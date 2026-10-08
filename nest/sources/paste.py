"""Paste parse: best-effort extraction from text copied off a listing page.

This is intentionally conservative — it only sets a field when it is reasonably
confident, and leaves everything else blank for Alyssa to hand-fill. It never
invents data (honesty hard limit). The original text is kept in ``notes`` so
nothing is lost. StreetEasy now shows an itemized cost breakdown, which makes
this paste-first approach both easy and legitimate.

G18 (§3.10, D15): the broker fee, rent stabilization, laundry, building type and floor are
read by the negation-aware rule reader (``intake_reader.read_text``), not by substrings —
"No elevator" is not an elevator, "in unit 4B" is not in-unit laundry, "not rent
stabilized" is not rent-stabilized, "1st floor commercial space" is not the unit's floor.
"""
from __future__ import annotations

import re

from .base import ListingSource
from .intake_reader import read_text

_MONEY = r"\$?\s*([\d]{1,3}(?:,\d{3})+|\d{3,6})(?:\.\d{2})?"


def _find_money(pattern: str, text: str):
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except (TypeError, ValueError, IndexError):
        return None


class PasteParseSource(ListingSource):
    name = "paste"
    label = "Paste from a listing"

    def build(self, raw: dict) -> dict:
        text = (raw.get("text") or "").strip()
        fields: dict = {"source": self.name, "notes": text}
        attributes: dict = {}
        if not text:
            return fields
        low = text.lower()
        stated = read_text(text)        # G18: what the text states, negation-aware

        # --- Rent (only when explicitly priced — never guess) -------------
        # We require a "/mo", "per month", or "rent:" cue. A bare number is left
        # blank for hand-fill rather than risk turning e.g. "1,200 sq ft" into a
        # fabricated rent (honesty hard limit: never invent data).
        rent = (
            _find_money(r"\$?\s*" + _MONEY.strip("()") + r"\s*(?:/\s*mo|/\s*month|per month|a month|monthly)", text)
            or _find_money(r"rent[:\s]*" + _MONEY, text)
        )
        if rent is not None:
            fields["rent"] = rent

        # --- Broker fee ---------------------------------------------------
        # "No fee" -> 0 + is_no_fee True; a stated amount -> that fee + is_no_fee False; "a
        # broker fee applies" with no amount -> is_no_fee False only. "Broker fee: none" is
        # no fee (the old substring rule read it as a fee).
        if stated.get("tenant_broker_fee") is not None:
            fields["tenant_broker_fee"] = float(stated["tenant_broker_fee"])
        if stated.get("is_no_fee") is not None:
            fields["is_no_fee"] = bool(stated["is_no_fee"])

        # --- Rent stabilized ---------------------------------------------
        # A unit- or lease-level statement only; "not rent stabilized" is a stated False, and
        # "a rent-stabilized building" alone says nothing about this unit (D8).
        if stated.get("is_rent_stabilized") is not None:
            fields["is_rent_stabilized"] = bool(stated["is_rent_stabilized"])

        # --- Unit type / bedrooms ----------------------------------------
        if re.search(r"\bstudio\b", low):
            fields["unit_type"], fields["bedrooms"] = "studio", 0.0
        else:
            mb = re.search(r"(\d+)\s*(?:br|bed|bedroom)", low)
            if mb:
                n = int(mb.group(1))
                fields["unit_type"], fields["bedrooms"] = f"{n}BR", float(n)

        # --- Square footage ----------------------------------------------
        sq = re.search(r"([\d,]{3,5})\s*(?:sq\.?\s?ft|sqft|square feet)", low)
        if sq:
            try:
                fields["sqft"] = int(sq.group(1).replace(",", ""))
            except ValueError:
                pass

        # --- Laundry ------------------------------------------------------
        if stated.get("laundry"):
            fields["laundry"] = stated["laundry"]

        # --- Walk-up / elevator + floor ----------------------------------
        # "No elevator" is a stated walk-up (D2); a room or amenity floor ("2nd floor
        # kitchen", "second-floor lounge", "1st floor commercial space") is not the unit's.
        if stated.get("walkup_or_elevator"):
            fields["walkup_or_elevator"] = stated["walkup_or_elevator"]
        if stated.get("floor") is not None:
            fields["floor"] = int(stated["floor"])

        # --- Subway -------------------------------------------------------
        ms = re.search(r"(?:near(?:est)?|steps to|close to)\s+the\s+([A-Z0-9/ ,\-]+?)\s+train", text, re.IGNORECASE)
        if ms:
            fields["nearest_subway"] = ms.group(1).strip()
            fields["subway_lines"] = ms.group(1).strip()
        mw = re.search(r"(\d+)\s*(?:min|minute)s?\s*(?:walk\s*)?to\s*(?:the\s*)?(?:subway|train)", low)
        if mw:
            attributes["subway_walk_min"] = int(mw.group(1))

        # --- Security deposit --------------------------------------------
        dep = _find_money(r"(?:security\s*)?deposit[:\s]*" + _MONEY, text)
        if dep is not None:
            fields["security_deposit"] = dep

        if attributes:
            fields["attributes"] = attributes
        return fields
