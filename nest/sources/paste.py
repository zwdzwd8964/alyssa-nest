"""Paste parse: best-effort extraction from text copied off a listing page.

This is intentionally conservative — it only sets a field when it is reasonably
confident, and leaves everything else blank for Alyssa to hand-fill. It never
invents data (honesty hard limit). The original text is kept in ``notes`` so
nothing is lost. StreetEasy now shows an itemized cost breakdown, which makes
this paste-first approach both easy and legitimate.
"""
from __future__ import annotations

import re

from .base import ListingSource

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
        if "no fee" in low or "no broker fee" in low or "fee-free" in low:
            fields["is_no_fee"] = True
            fields["tenant_broker_fee"] = 0.0
        elif "broker fee" in low or "broker's fee" in low:
            fields["is_no_fee"] = False
            fee = _find_money(r"broker[’'`s ]*fee[:\s]*" + _MONEY, text)
            if fee is not None:
                fields["tenant_broker_fee"] = fee

        # --- Rent stabilized ---------------------------------------------
        if "rent stabilized" in low or "rent-stabilized" in low:
            fields["is_rent_stabilized"] = True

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
        if "in-unit" in low or "in unit" in low or "washer/dryer" in low or "washer / dryer" in low:
            fields["laundry"] = "in_unit"
        elif "laundry in building" in low or "laundry room" in low or "on-site laundry" in low:
            fields["laundry"] = "in_building"
        elif "no laundry" in low:
            fields["laundry"] = "none"

        # --- Walk-up / elevator + floor ----------------------------------
        if "elevator" in low:
            fields["walkup_or_elevator"] = "elevator"
        elif "walk-up" in low or "walkup" in low or "walk up" in low:
            fields["walkup_or_elevator"] = "walkup"
        mf = re.search(r"(\d+)(?:st|nd|rd|th)\s*floor", low)
        if mf:
            fields["floor"] = int(mf.group(1))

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
