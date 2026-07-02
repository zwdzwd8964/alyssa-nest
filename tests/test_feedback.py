"""The feedback loop — proving feedback actually moves the model and the ranking,
and that rejected listings are preserved as fossils (never deleted)."""
from nest import feedback, seed, services
from nest.models import Listing


def _base(**overrides) -> Listing:
    """A listing that satisfies everything except the two toggled features below."""
    data = dict(
        rent=3000, is_no_fee=True, laundry="in_unit", walkup_or_elevator="elevator",
        is_rent_stabilized=True,
        attributes={"subway_walk_min": 5, "good_light": True, "has_bedroom_window": True,
                    "ground_floor_busy_street": False, "cat_friendly": False, "dishwasher": False},
    )
    data.update(overrides)
    return Listing(**data)


def test_like_increases_satisfied_preference_weight(repo):
    seed.ensure_seeded(repo)
    listing = _base(title="Nice place")
    listing.id = repo.add_listing(listing)
    services.score_and_store(repo, listing)

    before = {p.key: p.weight for p in repo.list_preferences()}
    result = feedback.apply_feedback(repo, listing.id, "like", "")
    after = {p.key: p.weight for p in repo.list_preferences()}

    assert after["laundry"] > before["laundry"]        # a satisfied preference gets reinforced
    assert repo.get_listing(listing.id).status == "liked"
    assert result["rescored"] >= 1                      # everything is re-scored afterwards


def test_reject_keeps_listing_as_fossil_with_reason(repo):
    seed.ensure_seeded(repo)
    listing = _base(title="Too noisy", laundry="none")
    listing.id = repo.add_listing(listing)
    services.score_and_store(repo, listing)

    feedback.apply_feedback(repo, listing.id, "reject", "right over a loud bar")

    got = repo.get_listing(listing.id)
    assert got is not None                              # never hard-deleted
    assert got.status == "rejected"
    assert repo.latest_reject_reason(listing.id) == "right over a loud bar"


def test_feedback_changes_ranking(repo):
    seed.ensure_seeded(repo)
    # A wins on cat-friendly (weight 2.5); B wins on dishwasher (weight 1.5).
    a = _base(title="Cat place")
    a.attributes = {**a.attributes, "cat_friendly": True}
    b = _base(title="Dishwasher place")
    b.attributes = {**b.attributes, "dishwasher": True}
    a.id = repo.add_listing(a)
    b.id = repo.add_listing(b)
    services.score_and_store(repo, a)
    services.score_and_store(repo, b)

    first = services.ranked(repo)[0][0].title
    assert first == "Cat place"                         # cat_friendly outweighs dishwasher initially

    # Keep telling Nest the dishwasher matters (liking B, naming it) until it overtakes.
    for _ in range(5):
        feedback.apply_feedback(repo, b.id, "like", "the dishwasher is what sold me")

    assert services.ranked(repo)[0][0].title == "Dishwasher place"  # the model learned and re-ranked
