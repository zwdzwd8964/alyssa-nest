"""G4 Track A — dedup end-to-end over the repository + services fold layer.

Proves the honesty invariants hold through the real DB path: a genuine duplicate
folds, the adversarial pair only flags, nothing vanishes from the display, and a
dismissed pair stops folding (durable via the append-only decision_log)."""
from nest import services
from nest.models import Listing


def _add(repo, address, bedrooms, rent):
    listing = Listing(address=address, bedrooms=bedrooms, rent=rent, status="active")
    listing.id = repo.add_listing(listing)
    services.score_and_store(repo, listing, log=False)
    return listing.id


def test_fold_flags_and_dismiss_roundtrip(repo):
    d1 = _add(repo, "417 Gregory Ave #2", 1, 1650)     # genuine dup pair (unit "2")
    d2 = _add(repo, "417 Gregory Ave #2", 1, 1650)
    a1 = _add(repo, "207 39th Street", 0, 2000)        # adversarial: same bldg, same rent, NO unit
    a2 = _add(repo, "207 39th Street", 0, 2000)

    info = services.compute_dedup(repo)
    assert any(set(f) == {d1, d2} for f in info["folds"])            # the true dup folds
    assert not any(a1 in f or a2 in f for f in info["folds"])        # adversarial pair NEVER folds
    assert any({x, y} == {a1, a2} for x, y, *_ in info["suggestions"])  # ...it is only flagged

    rows = services.ranked_grouped(repo, statuses=["active", "liked", "saved", "undecided"])
    shown = set()
    for row in rows:
        if row.get("fold"):
            for mm in row["fold"]["members"]:
                shown.add(mm["listing"].id)
        else:
            shown.add(row["listing"].id)
    assert shown == {d1, d2, a1, a2}          # nothing vanishes
    assert len(rows) == 3                      # 4 listings -> 3 display rows (one fold)

    # Dismiss the fold pair -> it stops folding, durably (I6/I7). Nothing deleted.
    services.dedup_action(repo, "dismiss", pair=(d1, d2))
    info2 = services.compute_dedup(repo)
    assert not any(set(f) == {d1, d2} for f in info2["folds"])
    assert repo.count_listings() == 4          # the rows themselves are untouched


def test_merge_forces_a_flagged_pair_to_fold(repo):
    a1 = _add(repo, "207 39th Street", 0, 2000)   # only a flag by default (no unit)
    a2 = _add(repo, "207 39th Street", 0, 2000)
    assert not any(a1 in f for f in services.compute_dedup(repo)["folds"])
    services.dedup_action(repo, "merge", pair=(a1, a2))   # Alyssa confirms they're the same
    assert any(set(f) == {a1, a2} for f in services.compute_dedup(repo)["folds"])
