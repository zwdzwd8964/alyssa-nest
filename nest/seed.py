"""Seed data: NYC placeholder settings, the default preference set (from the
system-prompt §0 tiers), and a few sample listings for demoing the heart loop.

Placeholders are deliberately reasonable-but-generic — the whole premise is that
Alyssa's true preferences surface while she reacts to real listings, so this does
not need to be precise on day one. Run ``python -m nest.seed`` to seed a fresh
database and load the sample listings.
"""
from __future__ import annotations

from . import services
from .models import Listing, Preference
from .repository import Repository

# --- NYC placeholder settings (editable in-app) ----------------------------
DEFAULT_SETTINGS = {
    "project_codename": "Nest",
    "user": "Alyssa",
    "target_area": "New York City, NY",
    "budget_min": 2500,
    "budget_max": 3800,
    "living_setup": "solo",
    "commute_anchor": "Midtown Manhattan (placeholder — set Alyssa's real work/school address)",
    "unit_type": "1BR",
    "sqft_min": 450,
    "sqft_max": 750,
    "income_annual": 120000,
    "has_guarantor": False,
    "walkup_floor_limit": 5,
    "engine": "weighted_rule_v0",
    # G5 map + commute. Anchor coords are set by geocoding the commute_anchor text or
    # by a pin-drop; None until then. Online map/routing defaults ON (North Star v1.4
    # waiver) but is a visible toggle. Departure is the weekday morning commute.
    "commute_anchor_lat": None,
    "commute_anchor_lng": None,
    "commute_departure": "07:30",
    "map_online_enabled": True,
    "map_style": "nest-warm",
    # G6.1 T1: the selected commute travel mode (transit is the default + guaranteed).
    "commute_mode": "transit",
    # G6.1 T2: the styled vector Map ID for the Google map. DEMO_MAP_ID is Google's
    # placeholder — set a real styled Map ID (Google Cloud console) for the Nest palette.
    "map_id": "DEMO_MAP_ID",
    # G6.1 T3: cross-device capture goes to the Railway hub; the local instance pulls.
    # capture_endpoint drives the bookmarklet (switchable to localhost on the Capture
    # page); sync_hub_url is where "Sync now" pulls new captures from; last_sync_id is
    # the monotonic export cursor (the highest remote listing id already pulled).
    "capture_endpoint": "https://nest-production-10b7.up.railway.app/capture",
    "sync_hub_url": "https://nest-production-10b7.up.railway.app",
    "last_sync_id": 0,
    # G6 Alyssa->maker feedback channel. The maker (the director) is emailed on submit
    # IF an SMTP transport is configured (secrets smtp_host/smtp_user/smtp_pass); it
    # ships DORMANT — the inbox is the source of truth until then. Seeded to the
    # director's address, editable in Preferences.
    "maker_email": "zwdzwd1997@gmail.com",
    # G8 (the brain, phase 1). The active scoring engine ("engine", above) stays the
    # honest weighted_rule_v0 baseline until the director's Pick flips it (the humility
    # test). llm_model = the OpenAI model for GROUNDED feature extraction (a structured
    # small task — a mini tier is plenty); the key is a get_secret secret
    # (NEST_OPENAI_API_KEY / secret_openai_api_key).
    "llm_model": "gpt-5-mini",
}


# --- Default preferences (from §0 must / nice / deal_breaker tiers) ---------
def default_preferences() -> list:
    return [
        # must-haves
        Preference(
            key="no_broker_fee", label="No tenant-paid broker fee", tier="must", weight=5.0,
            params={"mode": "condition", "cond": {"kind": "num_lte", "field": "tenant_broker_fee", "value": 0}},
            rationale="Post-FARE Act, a landlord's agent generally can't charge you a broker fee.",
        ),
        Preference(
            key="within_budget", label="Rent within budget", tier="must", weight=5.0,
            params={"mode": "condition", "cond": {"kind": "num_lte", "field": "rent", "value_from": "budget_max"}},
            rationale="Rent at or below your budget ceiling.",
        ),
        Preference(
            key="laundry", label="In-unit or in-building laundry", tier="must", weight=4.0,
            params={"mode": "category", "field": "laundry", "good": ["in_unit"], "ok": ["in_building"]},
            rationale="Laundry access — in-unit is best, in-building is acceptable.",
        ),
        # nice-to-haves
        Preference(
            key="near_subway", label="≤ 10 min walk to subway", tier="nice", weight=3.0,
            params={"mode": "condition", "cond": {"kind": "num_lte", "field": "subway_walk_min", "value": 10}},
            rationale="A short walk to the train.",
        ),
        Preference(
            key="elevator", label="Elevator building", tier="nice", weight=2.0,
            params={"mode": "condition", "cond": {"kind": "field_equals", "field": "walkup_or_elevator", "value": "elevator"}},
            rationale="No stairs to haul groceries up.",
        ),
        Preference(
            key="dishwasher", label="Dishwasher", tier="nice", weight=1.5,
            params={"mode": "condition", "cond": {"kind": "field_true", "field": "dishwasher"}},
            rationale="A dishwasher in the unit.",
        ),
        Preference(
            key="natural_light", label="Good natural light", tier="nice", weight=2.0,
            params={"mode": "condition", "cond": {"kind": "field_true", "field": "good_light"}},
            rationale="Bright, sunny space.",
        ),
        Preference(
            key="cat_friendly", label="Cat-friendly", tier="nice", weight=2.5,
            params={"mode": "condition", "cond": {"kind": "field_true", "field": "cat_friendly"}},
            rationale="The building allows cats.",
        ),
        Preference(
            key="rent_stabilized", label="Rent-stabilized", tier="nice", weight=2.0,
            params={"mode": "condition", "cond": {"kind": "field_true", "field": "is_rent_stabilized"}},
            rationale="Protected, limited increases — a long-term plus.",
        ),
        # deal-breakers (weight unused — these are gates, not points)
        Preference(
            key="high_walkup", label="5th-floor-or-higher walk-up", tier="deal_breaker", weight=0.0,
            params={"mode": "condition", "cond": {"kind": "rule", "rule": "high_walkup"}},
            rationale="A high-floor walk-up is exhausting day to day.",
        ),
        Preference(
            key="no_bedroom_window", label="No window in the bedroom", tier="deal_breaker", weight=0.0,
            params={"mode": "condition", "cond": {"kind": "field_false", "field": "has_bedroom_window"}},
            rationale="A windowless bedroom is a hard no.",
        ),
        Preference(
            key="ground_floor_busy_street", label="Ground floor facing a busy street", tier="deal_breaker", weight=0.0,
            params={"mode": "condition", "cond": {"kind": "field_true", "field": "ground_floor_busy_street"}},
            rationale="Noise and safety on a busy ground-floor unit.",
        ),
    ]


# --- Sample listings (demo only) -------------------------------------------
def sample_listings() -> list:
    return [
        Listing(
            title="Sunny 1BR in Park Slope", address="7th Ave near 9th St",
            neighborhood="Park Slope, Brooklyn", unit_type="1BR", bedrooms=1, sqft=650,
            rent=3200, is_no_fee=True, tenant_broker_fee=0, is_rent_stabilized=True,
            floor=3, walkup_or_elevator="elevator", laundry="in_building",
            nearest_subway="7th Ave (F/G)", subway_lines="F, G",
            security_deposit=3200, application_fee=20, utilities_included="heat, hot water",
            lease_length_months=12, source="manual", url="",
            notes="Bright corner unit, quiet block.",
            attributes={"has_bedroom_window": True, "dishwasher": True, "good_light": True,
                        "cat_friendly": True, "subway_walk_min": 6},
        ),
        Listing(
            title="Renovated Studio near Union Sq", address="E 17th St",
            neighborhood="Gramercy, Manhattan", unit_type="studio", bedrooms=0, sqft=420,
            rent=3600, is_no_fee=False, tenant_broker_fee=3600, tenant_hired_broker=False,
            is_rent_stabilized=False, floor=2, walkup_or_elevator="elevator", laundry="in_building",
            nearest_subway="14 St-Union Sq", subway_lines="L, N, Q, R, 4, 5, 6",
            security_deposit=7200, application_fee=75, utilities_included="",
            lease_length_months=12, source="manual", url="",
            notes="Agent listed for the landlord; charges a one-month broker fee and asks two months' deposit.",
            attributes={"has_bedroom_window": True, "dishwasher": False, "good_light": True,
                        "cat_friendly": False, "subway_walk_min": 4},
        ),
        Listing(
            title="Cheap 1BR in East Village", address="Ave A near E 7th St",
            neighborhood="East Village, Manhattan", unit_type="1BR", bedrooms=1, sqft=500,
            rent=2700, is_no_fee=True, tenant_broker_fee=0, is_rent_stabilized=False,
            floor=5, walkup_or_elevator="walkup", laundry="none",
            nearest_subway="1st Ave (L)", subway_lines="L",
            security_deposit=2700, application_fee=20, utilities_included="",
            lease_length_months=12, source="manual", url="",
            notes="Great price, but it's a 5th-floor walk-up with no laundry.",
            attributes={"has_bedroom_window": True, "dishwasher": False, "good_light": False,
                        "cat_friendly": True, "subway_walk_min": 8},
        ),
    ]


# --- Seeding operations ----------------------------------------------------
def ensure_seeded(repo: Repository) -> None:
    """Seed settings (only missing keys) and the default preferences (only if there
    are none). Safe to call on every startup — never clobbers Alyssa's edits."""
    existing = repo.get_settings()
    for key, value in DEFAULT_SETTINGS.items():
        if key not in existing:
            repo.set_setting(key, value)
    if repo.count_preferences() == 0:
        for pref in default_preferences():
            repo.upsert_preference(pref)


def load_samples(repo: Repository) -> int:
    """Insert and score the demo listings. Skips any whose title already exists so
    it can be run more than once without duplicating."""
    existing_titles = {l.title for l in repo.list_listings()}
    count = 0
    config = services.get_config(repo)
    for listing in sample_listings():
        if listing.title in existing_titles:
            continue
        listing.id = repo.add_listing(listing)
        services.score_and_store(repo, listing, config=config)
        count += 1
    return count


def main() -> None:
    repo = Repository()
    ensure_seeded(repo)
    added = load_samples(repo)
    print(f"Nest seeded: {repo.count_preferences()} preferences, "
          f"{repo.count_listings()} listings (+{added} sample(s) this run).")


if __name__ == "__main__":
    main()
