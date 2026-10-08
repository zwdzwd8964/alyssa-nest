"""NYC rental rules (system prompt §5), encoded as heuristics.

These reflect NYC rules as understood at build time, but laws change. Where a
finding is legally significant, the returned flag carries a ``verify_hint`` so
the UI can tell Alyssa to confirm with an official source (e.g. NYC DCWP). This
is decision support, **not** legal advice — and honesty is a hard limit, so every
red flag here is meant to be surfaced, never hidden.
"""
from __future__ import annotations

import math
from typing import Optional

from .. import normalize

# FARE Act took effect 2025-06-11: a tenant-paid broker fee is now the exception.
FARE_ACT_EFFECTIVE = "2025-06-11"

# Heuristic thresholds (soft — tune as the law/market shifts).
INCOME_RENT_MULTIPLE = 40          # landlords typically want ~40x monthly rent (annual)
GUARANTOR_RENT_MULTIPLE = 80       # guarantors typically need ~80x monthly rent (annual)
APPLICATION_FEE_CAP = 20           # NY caps application/credit-check fees around $20
WALKUP_FLOOR_LIMIT = 5             # a 5th-floor (or higher) walk-up is a real cost

# Keywords that often signal a broker fee relabeled to dodge the FARE Act.
_DISGUISED_FEE_HINTS = ("admin fee", "administrative fee", "processing fee", "move-in fee", "amenity fee")


def _flag(level: str, code: str, message: str, verify_hint: str = "") -> dict:
    """level: 'red' (likely problem / illegal) | 'warn' (caution) | 'info' (fyi)."""
    return {"level": level, "code": code, "message": message, "verify_hint": verify_hint}


# ---------------------------------------------------------------------------
# Named rules referenced by preferences (see scoring.weighted_rule_scorer).
# ---------------------------------------------------------------------------
def _known_number(value) -> Optional[float]:
    """A finite number, or None for a missing / boolean / non-numeric value (never a guess)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def is_high_walkup(listing, config: Optional[dict] = None) -> Optional[bool]:
    """True / False / None(unknown) — is this a walk-up at or above the floor limit?

    G18 (D13): this used to answer False whenever the building type or floor was unknown,
    so the deal-breaker read "Clear — not triggered" for listings we knew nothing about
    (I2). Tri-state now, decided in this order:
      1. an elevator building -> False;
      2. a known floor below the limit -> False, whatever the building type (a 1st-4th
         floor unit can never be a 5th-floor walk-up);
      3. a walk-up on a known floor at or above the limit -> True;
      4. anything else -> None, so the scorer says "Could not verify ..." like every other
         unknown deal-breaker."""
    limit = _known_number((config or {}).get("walkup_floor_limit"))
    if limit is None:
        limit = WALKUP_FLOOR_LIMIT
    kind = getattr(listing, "walkup_or_elevator", None)
    floor = _known_number(getattr(listing, "floor", None))
    if kind == "elevator":
        return False
    if floor is not None and floor < limit:
        return False
    if kind == "walkup" and floor is not None:
        return True
    return None


def tenant_owes_broker_fee(listing) -> Optional[bool]:
    """True / False / None(unknown) — is the tenant on the hook for a broker fee?
    An unverified stub leaves ``tenant_broker_fee`` as None, which is 'unknown',
    NOT 'no fee'. That distinction is the whole point of honesty (I2)."""
    fee = listing.tenant_broker_fee
    if fee is None:
        return None
    return fee > 0


# ---------------------------------------------------------------------------
# G18 (D21): New York law only inside New York City.
# ---------------------------------------------------------------------------
# The FARE Act, the one-month deposit cap, the $20 application-fee cap and the DHCR
# wording are New York rules. 29% of the archive's descriptions are New Jersey listings,
# where a 1.5-month deposit or a $50 application fee is lawful, so those flags fire only
# in the five boroughs. The facts themselves are still stored and still count toward the
# move-in total; an UNKNOWN locality keeps the old behaviour (the flags fire).
LABEL_RENT_STAB_OUTSIDE_NYC = "listing says rent-stabilized — verify with the local rent office"


def in_five_boroughs(listing) -> Optional[bool]:
    """True (one of the five boroughs) / False (a known place outside NYC) / None (unknown),
    from the listing's G16 locality (its StreetEasy building slug, else its neighborhood)."""
    return normalize.in_five_boroughs(getattr(listing, "url", None),
                                      getattr(listing, "neighborhood", None))


def nyc_law_applies(listing) -> bool:
    """Whether the NYC-law flags may fire: everywhere except a listing KNOWN to be outside
    the five boroughs (an unknown locality keeps today's behaviour)."""
    return in_five_boroughs(listing) is not False


def dhcr_applies(listing) -> bool:
    """Whether "verify with DHCR" / the DHCR building signal may be shown for this listing.
    DHCR is New York's rent agency; it says nothing about a New Jersey apartment."""
    return nyc_law_applies(listing)


def rent_stab_text_label(listing) -> str:
    """The D8 caveat for a rent-stabilized claim read from the listing's own text: the DHCR
    wording in New York City (or an unknown locality), a neutral one outside it."""
    if dhcr_applies(listing):
        from ..enrichment.note_evidence import LABEL_RENT_STAB
        return LABEL_RENT_STAB
    return LABEL_RENT_STAB_OUTSIDE_NYC


RULES = {
    "high_walkup": is_high_walkup,
    "tenant_owes_broker_fee": lambda l, cfg=None: tenant_owes_broker_fee(l),
}


def check_rule(name: str, listing, config: Optional[dict] = None) -> Optional[bool]:
    fn = RULES.get(name)
    if fn is None:
        return None
    res = fn(listing, config)
    return None if res is None else bool(res)


# ---------------------------------------------------------------------------
# Cost math
# ---------------------------------------------------------------------------
def legitimate_broker_fee(listing) -> float:
    """Post-FARE, a broker fee is only legitimately owed if Alyssa herself hired
    the broker. Otherwise it should not be part of her move-in cost. An unknown
    fee (None) contributes 0 to the *known* cost; honesty about the unknown is
    carried by the ``fees_unverified`` flag, not by pretending the fee is zero.

    G18 (D21): the FARE Act is a New York City law. Outside the five boroughs a broker fee
    charged to the tenant is owed, so it counts toward the move-in total (leaving it out
    would make a New Jersey listing look falsely cheap)."""
    if not listing.tenant_broker_fee:
        return 0.0
    if listing.tenant_hired_broker or not nyc_law_applies(listing):
        return float(listing.tenant_broker_fee)
    return 0.0


def other_move_in_fees(listing) -> list:
    """The listing's OTHER required move-in lines from its captured fee schedule
    (attributes.other_move_in_fees, written by the detail parser): [{label, amount, refundable}]
    with ``amount`` None when the schedule gives no flat dollar figure. [] when none are known."""
    raw = (getattr(listing, "attributes", None) or {}).get("other_move_in_fees")
    out = []
    for fee in raw if isinstance(raw, list) else []:
        if not isinstance(fee, dict):
            continue
        amt = fee.get("amount")
        amt = float(amt) if isinstance(amt, (int, float)) and not isinstance(amt, bool) else None
        out.append({"label": str(fee.get("label") or "fee"), "amount": amt,
                    "refundable": bool(fee.get("refundable"))})
    return out


def upfront_cost(listing) -> dict:
    """The real barrier to moving in: first month + deposit + legitimate fees.

    Post-FARE this normally excludes a broker fee. If a fee is charged but she did
    not hire the broker, it is reported separately as ``contested_broker_fee``.

    Honesty (I2): components that are unknown (None) are NOT silently counted as
    $0 — that would understate the move-in cost of an unverified stub and make it
    look falsely cheap. ``total`` sums only the KNOWN components; ``complete`` says
    whether anything is still missing, and ``unknown_components`` lists what.

    G15.3: the schedule's other required lines (a move-in fee or deposit, a credit check,
    an administration fee) are counted too, as ``other_listed_fees``; one without a flat
    dollar amount leaves the total incomplete ("other_listed_fees" is unknown).
    """
    first_month = float(listing.rent or 0)
    deposit = listing.security_deposit
    app_fee = listing.application_fee
    broker_fee = listing.tenant_broker_fee
    legit_broker = legitimate_broker_fee(listing)

    total = first_month
    unknown: list = []
    if deposit is None:
        unknown.append("security_deposit")
    else:
        total += float(deposit)
    if app_fee is None:
        unknown.append("application_fee")
    else:
        total += float(app_fee)
    if broker_fee is None:
        unknown.append("broker_fee")
    else:
        total += legit_broker
    contested = 0.0 if broker_fee is None else float(broker_fee) - legit_broker
    other = other_move_in_fees(listing)
    other_known = sum(f["amount"] for f in other if f["amount"] is not None)
    total += other_known
    if any(f["amount"] is None for f in other):
        unknown.append("other_listed_fees")

    return {
        "first_month": first_month,
        "security_deposit": None if deposit is None else float(deposit),
        "application_fee": None if app_fee is None else float(app_fee),
        "legitimate_broker_fee": legit_broker,
        "other_listed_fees": round(other_known, 2) if other else None,
        "other_listed_fee_labels": [f["label"] for f in other],
        "total": round(total, 2),
        "contested_broker_fee": round(contested, 2),
        "complete": len(unknown) == 0,
        "unknown_components": unknown,
    }


def total_cost_over_lease(listing) -> dict:
    """Compare places on the whole lease term, not just move-in — a 'no-fee' unit
    can carry higher rent that costs more over 12 months. Deposit is refundable, so
    it is reported but not folded into the rent total."""
    months = listing.lease_length_months or 12
    rent_total = float(listing.rent or 0) * months
    nonrefundable = (float(listing.application_fee or 0) + legitimate_broker_fee(listing)
                     + sum(f["amount"] for f in other_move_in_fees(listing)
                           if f["amount"] is not None and not f["refundable"]))
    return {
        "months": months,
        "rent_total": round(rent_total, 2),
        "nonrefundable_fees": round(nonrefundable, 2),
        "grand_total_ex_deposit": round(rent_total + nonrefundable, 2),
        "refundable_deposit": float(listing.security_deposit or 0),
    }


def income_qualification(listing, config: dict) -> dict:
    """Warn early when a listing likely exceeds what Alyssa would be approved for,
    so she doesn't fall for places she can't get."""
    rent = float(listing.rent or 0)
    income = config.get("income_annual")
    has_guarantor = bool(config.get("has_guarantor"))
    required_self = INCOME_RENT_MULTIPLE * rent          # annual income for ~40x
    required_guarantor = GUARANTOR_RENT_MULTIPLE * rent  # guarantor annual for ~80x

    result = {
        "required_income_40x": round(required_self, 2),
        "required_guarantor_80x": round(required_guarantor, 2),
        "income_annual": income,
        "has_guarantor": has_guarantor,
    }
    if income is None:
        result["status"] = "unknown"
        return result
    if income >= required_self:
        result["status"] = "ok"
    elif has_guarantor:
        result["status"] = "guarantor"
    else:
        result["status"] = "unlikely"
    return result


# ---------------------------------------------------------------------------
# Full assessment (flags + costs) used by the scorer and the UI.
# ---------------------------------------------------------------------------
def assess_listing(listing, config: dict) -> dict:
    """Produce every NYC flag and derived number for a listing in one place."""
    flags: list = []
    rent = float(listing.rent or 0)

    # G18 (D21): the NYC-law flags fire only in the five boroughs (or an unknown locality).
    nyc_law = nyc_law_applies(listing)

    # --- Broker fee / FARE Act (only fires when the fee is actually known) -
    owes_broker = tenant_owes_broker_fee(listing) if nyc_law else None
    if owes_broker is True and not listing.tenant_hired_broker:
        flags.append(_flag(
            "red", "broker_fee_fare",
            f"This charges the tenant a ${listing.tenant_broker_fee:,.0f} broker fee, but the "
            f"FARE Act (effective {FARE_ACT_EFFECTIVE}) means a landlord's agent generally cannot "
            "charge the tenant. You'd only owe a fee for a broker YOU hired.",
            "Confirm with NYC DCWP before paying any tenant broker fee.",
        ))
    elif owes_broker is True and listing.tenant_hired_broker:
        flags.append(_flag(
            "info", "broker_fee_self_hired",
            f"A ${listing.tenant_broker_fee:,.0f} broker fee applies because you hired this broker "
            "to represent you. That is allowed under the FARE Act.",
        ))

    # --- Disguised fees ---------------------------------------------------
    haystack = f"{listing.notes} {listing.utilities_included}".lower()
    hit = next((h for h in _DISGUISED_FEE_HINTS if h in haystack), None)
    if hit:
        flags.append(_flag(
            "warn", "disguised_fee",
            f"Mentions a '{hit}'. "
            + ("Since the FARE Act, some listings relabel a broker fee as an " if nyc_law else
               "Some listings relabel a broker fee as an ")       # G18 (D21): FARE is an NYC law
            + "'administrative' or 'processing' fee. Check what this charge actually is.",
            "Ask for an itemized, written breakdown of every move-in charge.",
        ))

    # --- Security deposit cap (only when the deposit is known) -----------
    if (nyc_law and rent > 0 and listing.security_deposit is not None
            and listing.security_deposit > rent + 0.5):
        flags.append(_flag(
            "red", "deposit_over_cap",
            f"Security deposit is ${listing.security_deposit:,.0f}, more than one month's rent "
            f"(${rent:,.0f}). NY law generally caps residential deposits at one month.",
            "Deposits above one month's rent are generally not allowed — verify with NYC DCWP.",
        ))

    # --- Application / credit-check fee (only when known) ----------------
    if nyc_law and listing.application_fee is not None and listing.application_fee > APPLICATION_FEE_CAP:
        flags.append(_flag(
            "warn", "application_fee_high",
            f"Application fee is ${listing.application_fee:,.0f}. NY generally caps application / "
            f"credit-check fees around ${APPLICATION_FEE_CAP} with documentation.",
            "Ask for the receipt/documentation; anything much over $20 is a red flag.",
        ))

    # --- Income qualification --------------------------------------------
    income = income_qualification(listing, config)
    if income["status"] == "unlikely":
        flags.append(_flag(
            "warn", "income_unlikely",
            f"To qualify solo you'd typically need about ${income['required_income_40x']:,.0f}/yr "
            f"(~{INCOME_RENT_MULTIPLE}x rent), more than your current figure. Without a guarantor "
            "this application may be rejected.",
            f"A guarantor usually needs ~${income['required_guarantor_80x']:,.0f}/yr ({GUARANTOR_RENT_MULTIPLE}x).",
        ))
    elif income["status"] == "guarantor":
        flags.append(_flag(
            "info", "income_guarantor",
            f"Your income is below the ~{INCOME_RENT_MULTIPLE}x threshold "
            f"(~${income['required_income_40x']:,.0f}/yr), so you'd likely lean on your guarantor "
            f"(guarantors usually need ~${income['required_guarantor_80x']:,.0f}/yr).",
        ))

    # --- Budget (informational; the hard preference lives in scoring) -----
    budget_max = config.get("budget_max")
    if budget_max and rent > budget_max:
        flags.append(_flag(
            "warn", "over_budget",
            f"Rent ${rent:,.0f} is over your stated budget ceiling of ${budget_max:,.0f}.",
        ))

    # --- Positive signal --------------------------------------------------
    if listing.is_rent_stabilized:
        # G18 (D8): a value read from the listing's own text is the listing's claim, not a fact.
        from ..enrichment.evidence import text_held   # lazy: keeps the domain rules import-light
        if text_held(listing, "is_rent_stabilized"):
            flags.append(_flag(
                "info", "rent_stabilized",
                "Rent-stabilized (listing says) — a long-term plus, with protected, limited "
                "increases, once it is confirmed.",
                rent_stab_text_label(listing),
            ))
        else:
            flags.append(_flag(
                "info", "rent_stabilized",
                "Rent-stabilized — a long-term plus, with protected, limited increases.",
            ))

    # --- Fees not yet verified (honesty for unverified / discovery stubs) -
    # If the decisive fee fields are unknown (None), say so plainly rather than
    # letting $0 defaults imply a cheap, clean listing (I2).
    if listing.is_no_fee is None or listing.security_deposit is None or listing.tenant_broker_fee is None:
        flags.append(_flag(
            "warn", "fees_unverified",
            "Fee and deposit details aren't confirmed for this place yet, so the move-in cost below "
            "counts only what's known. Open the listing and use the capture bookmarklet to check the "
            + ("FARE-Act broker fee" if nyc_law else "broker fee")    # G18 (D21): FARE is an NYC law
            + ", security deposit, and no-fee status.",
            "Until then, treat the move-in total as a partial, best-known figure — not the full cost.",
        ))

    return {
        "flags": flags,
        "upfront_cost": upfront_cost(listing),
        "lease_cost": total_cost_over_lease(listing),
        "income": income,
        "has_red_flag": any(f["level"] == "red" for f in flags),
    }
