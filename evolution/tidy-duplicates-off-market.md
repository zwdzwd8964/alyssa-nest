# Tidy — duplicates and off-market listings, swept on a schedule

**Design doc and record (decided by the Human's questionnaire, 2026-10-20).** Parent: `feat/harvest-nj`
(`22e02d5`). Branch `feat/tidy-duplicates-off-market`. Mode: **Open / complement**: one capability, no
tournament (NORTH_STAR §5 v1.3). No generation number yet: the lineage entry and landing on `main` are
the Human's call (I7). Governed by NORTH_STAR v1.4 and DATA_COLLECTION_NORTH_STAR §6; no amendment.

## 0. Boundary

- **Nothing is deleted (I6).** "Removing" a listing changes its status to `off_market` or `replaced` and
  appends a `decision_log` row (`event_type='tidy'`). The listing, its scores, photos, history and
  feedback stay. Restore, keep and undo are more appended rows.
- **Every move can be reversed (I7).** It can be put back from the shelf, the listing page, the
  review page's recent moves, or a whole sweep's Undo. A person's "keep" or "put back" stops the same
  evidence from asking again; new evidence can still ask.
- **Honest (I2).** Strong evidence acts by itself; weaker cases wait for a person, and the page names
  why. The shelf shows the reason for every listing. "All places" still shows everything.
- **Local reads only (DATA_COLLECTION_NORTH_STAR §6).** The sweep reads this database and never opens
  StreetEasy. A listings-only Harvest run now skips shelved listings. A shelved listing that comes back
  shows up in a search run, and that brings it back.
- **No schema change, no new dependency.** Two new status values, one per-database setting
  (`tidy_state`), and `decision_log` rows.
- **English only (I8).**

## 1. Origin (the Human, 2026-10-20)

Rebuild the Duplicates page: periodic automatic or semi-automatic processing, batch buttons, and
removal of expired and duplicate listings. On the active dataset (726 listings) the page listed 151
"weak matches" that were all pairs already judged to be different apartments, each with an evidence
table, which buried the 2 pairs that needed a person.

## 2. The Human's decisions

| # | Question | Choice |
|---|---|---|
| D1 | What "removing" an expired listing does | move it to an **Off market shelf**: off the list, the map, Top Picks and the duplicate review; readable on its own page with the reason; one-click restore |
| D2 | What counts as expired | **StreetEasy's own history says it left the market** (rented, no longer available, delisted, in contract, temporarily off the market); **a newer listing of the same apartment replaced it**. *Not* "not seen for N days", *not* "on the market for long" |
| D3 | How automatic | **strong signals by themselves, the rest as proposals** applied in a batch |
| D4 | When the sweep runs | **after each Harvest run ends, and once a day** |
| D5 | A newer listing of the same apartment | **by itself, with guards**: the older one waits for a person when it holds something the newer lacks |
| D6 | A listing Alyssa reacted to (liked, saved, undecided) | **never by itself**: always a proposal |
| D7 | Where the shelf lives | **a Places tab** ("Off market"), readable by everyone; putting one back is the maker's (locked) |
| D8 | Two ads of one apartment that are live together (a cross-post) — asked after the review (§7) found that all 3 automatic "replaced" moves on the live data were cross-posts, not relists | **only a true relist goes to the shelf**; ads live together stay one folded card on the list (as before) and never move |

## 3. The rules (`nest/tidy.py`)

**Left the market.** A listing's own events are the `property_history` rows whose
`source_listing_ref` is its StreetEasy listing ID. Any detail page of the same apartment carries
them, so a sibling listing's capture can show that this one was rented. The newest event decides. On
one date, the row Nest learned later wins; within one capture, StreetEasy's own order (newest first)
decides. On the live dataset, 729 of 729 capture groups list their events newest first. When the
newest event is off-market, the listing moves. Two things override it:
- a **search sighting after Nest learned the event** (search results show only listings on the
  market). The listing is not moved, and a listing the sweep moved comes back;
- a **newer event that is not off-market** (StreetEasy relisted it under the same ID). A listing the
  sweep moved comes back; one the maker moved becomes a "back on the market?" proposal.

**Listed again (D5 as narrowed by D8).** Inside a fold from the duplicate review (the same StreetEasy
listing ID, the same unit, or a pair the maker merged), the newer listing is the one whose G16 live
window (on-market date or first sighting, to the last sighting) starts last. An older member is
"listed again" only when:
- the two were **never live together** (`dedup.live_together` is False: windows apart, and StreetEasy
  IDs not posted together). Live together means a cross-post or one ad seen twice, and the fold just
  stays one card;
- there is **proof the older one was gone**, read in search *sessions* (search sightings with no gap
  over 6 hours: one Harvest run, or one evening of runs). The older one was found by a search once,
  and a later session showed the newer one and not the older one. A gap between two sightings proves
  nothing by itself, because one run can last over an hour. Without that proof (sparse captures, the
  July backfill, an older listing only ever seen on its own page) nothing moves and nothing is asked;
- when Nest cannot tell the live windows, it asks. It also asks when both listings carry StreetEasy
  IDs that say the other way round, and when the older listing asked a higher rent (a later search's
  price limit may have left it out).
- if the newest listing itself left the market in the same sweep, nothing is "listed again" against it.

It then moves by itself unless one of these guards holds, and then it waits:
- Alyssa reacted to it;
- a person put it back or kept it before (for any newer listing; it holds until new evidence);
- only the older one knows a fact the fold card shows (fee, deposit, size, laundry, …);
- the older one has more photos, or the only description;
- the two disagree on a fact that is not a market value. Rent and fees changing is history, not a
  disagreement.

The photo guard came from the live data. In one of the 4 same-unit folds, the newer listing was a
Hotpads repost with 0 photos and the older one was the broker's own listing with 7.

**A person's choice holds (I7).** Putting a listing back records as kept every rule that would move it
at that moment (its off-market evidence, and "listed again" against any listing). Undoing a sweep
puts back what it moved and returns to the shelf what it put back. A move the maker made only turns
into a "back on the market?" question when evidence newer than that move appears; the sweep's own
moves come back by themselves.

**Proposals** (the page's "Waiting for you", each with a tick box and its own one-click buttons): left
the market but reacted to; listed again but guarded; possible duplicates (the review's medium pairs: apply = merge, keep = not the
same); back on the market? Weak matches can be kept apart in a batch. Pairs judged different (a
different unit, size or place) are listed folded away: nothing about them waits for a person.
`dedup.cluster` now returns them as `distinct`.

**Writes** are compare-and-set on the status the plan read, all in one transaction per batch. If Alyssa
clicks in between, her click wins and the move is skipped. `Repository.update_listing` gained
`write_status`. The three enrichment writers (a capture merge, the LLM features, the rent-stabilization
backfill) pass `False`, so a write holding an older copy of the row can no longer undo a status change.
That race already existed for her likes before Tidy.

## 4. The schedule

A daemon thread (`tidy.start_scheduler`, started in the app's lifespan) looks every 60 s, starting
120 s after startup, at the active dataset. A sweep is due when a Harvest run has finished since the
last sweep, or 24 h after the last sweep (at once on a dataset never swept). The per-database setting
`tidy_state` records the last sweep and the last Harvest run swept after. It is never copied into a
new dataset. A Harvest run counts as finished when its own status file says done or stopped, or after
15 minutes of quiet files (a run started from a terminal, or one that died). One lock serialises the scheduler and the buttons. Tests turn the thread off
(`tidy.AUTO_START = False` in `tests/conftest.py`).

## 5. The pages

- **Develop → Duplicates** (`/duplicates`, now "Duplicates & off market"): counts; the last sweep and
  the next one; **Sweep now**; "the next sweep will do this" (a preview of the strong moves); "Waiting
  for you" (tick boxes, select-all per group, **Apply** / **Keep**); folded groups (confirm / split, as
  before, with a note on what the sweep will do); weak matches; pairs judged different (collapsed);
  recent moves with **put back**; sweeps with **undo**.
- **Places → Off market** (`/off-market`): two sections ("Left the market", "Listed again"), each
  card with the reason, when, by whom, and a link to the newer listing. Open to all;
  **Put back on the list** is the maker's.
- **A listing page** on the shelf shows a banner with the reason and, for the maker, a put-back button.
  In "All places" a shelved card is greyed and badged.
- New routes, all in `ROUTE_POLICY`: `GET /off-market` (public); `POST /duplicates/sweep`, `/batch`,
  `/restore`, `/undo` (admin). `auth.classify` now locks every `POST /duplicates/*`. A viewer who is
  not logged in gets no form at all (G15.3): the tick boxes and the two batch buttons join one empty
  form through `form="tidybatch"`, which keeps the G17 dataset stamp (a `formaction` would skip it) and
  lets each row carry its own one-click forms without nesting. The per-row merge, like the batch Apply,
  is followed by a sweep.
- Elsewhere: the dataset card counts shelved listings as off the list, and the evaluation harness
  keeps a shelved reaction as the reaction it was.

## 6. Measured on copies of the real data ($0)

On `NYC + NJ under $2000 · Oct 2026` (726 listings), the plan takes 0.14 s and the page renders in about
0.3 s.
- **Moves by itself: 2 left the market.** #9376 was no longer available on 2026-10-19, and #9076
  was delisted on 2026-10-14.
- **Waits for the maker: 2 possible duplicates.** Each pair shares a unit number but has two sizes.
- **Stays one folded card: 4 cross-posts.** In 3 of them the second ad is a Hotpads repost of the
  broker's ad, and both are live. Before D8 these were shelved as "replaced".
- **Folded away: 151 pairs judged different apartments.**

On the archive (`nest.db`, July to October, 677 listings), nothing moves. Before the proof-of-gone rule,
3 listings would have moved as "listed again" only because the July backfill saw each listing once,
days apart. In one of those pairs the StreetEasy IDs showed the "newer" listing was the older ad.
6 G16 possible duplicates wait for the maker.

A demo server on a scratch copy showed the following:
- The scheduler's first daily sweep ran 2 minutes after startup.
- Undoing that sweep put everything back.
- A following sweep moved nothing again.

## 7. Review and tests

An independent adversarial review (one reviewer agent, read-only, on scratch copies) confirmed 10
findings by running code. The Human decided #1 (D8). The rest are fixed:
- **#1: shelving live cross-posts as "replaced".** Fixed by D8 and the proof-of-gone rule.
- **#2 and #3: a put-back, Undo or "keep both" overridden by the other rule, or by a third listing.**
  Fixed: a person's choice now covers every rule.
- **#4: newer and older inverted when IDs or dates are missing.** Fixed: the order now comes from
  the live windows, and the IDs must agree.
- **#5: a sweep's put-backs could not be undone.** Fixed.
- **#7: two status assumptions elsewhere.** Fixed.
- **#8: a Harvest run started from a terminal read as finished mid-run.** Fixed.
- **#9: two promises in the wording were false.** Fixed.
- **#10: two merge buttons behaved differently.** Fixed.
- **#6: a listed-again listing does not come back on its own.** Kept as is; the shelf now says so.

A second pass confirmed those fixes and found three more, all fixed:
- **Proof of gone.** It was a 1-hour gap, which two runs of one evening (62 and 77 minutes on the live
  data) could fake. It is now the search sessions above, plus the higher-rent question.
- **The "back on the market?" key.** It was tied to the move, so a Keep silenced newer evidence. It
  now carries the evidence's time.
- **A newest listing leaving the market.** Rule 2 no longer names it as the newer listing in the same
  sweep.

The regression run found 5 G15.3 failures, all fixed:
- 4 were a batch form shown to a logged-out viewer, and wording those tests pin.
- 1 was a CSS block appended after the narrow-nav block.

`tests/test_tidy.py` holds 53 tests. They cover:
- both signals and their overrides, including the event order within a date and an own detail page
  re-confirming the event;
- reactions only proposing; apply, restore and keep; the same evidence not asking again; a stale key
  skipped; her click between plan and write winning;
- each guard; a cross-post and one ad recorded twice staying folded; no proof of gone, no move; one
  evening of runs as one session; an older listing never found by a search; a higher older rent; IDs
  disagreeing with the sightings; unknown windows; no "listed again" against a rented newest listing;
  Keep on "back on the market?" asking again on newer evidence;
- a put-back surviving the other rule; "keep both" surviving a third listing; undo of moves and of
  put-backs;
- the evaluation label; an enrichment write not undoing a move;
- the schedule (daily, after Harvest, a run's own report or quiet) and the per-database setting;
- a listings-only Harvest skipping the shelf; the pages; the access lock; no locked form for a viewer.

The full suite: see the commit.

## 8. Open for the Human

- **Landing and deploying.** On the hub, the first daily sweep runs about 2 minutes after the deploy
  starts. On the hub's own data it moves whatever matches the strong rules, all of it recorded and
  undoable from the page.
- **A lineage entry** (EVOLUTION_LOG) and a generation number, if this is to be one.
- **Alyssa's reaction to the shelf.** It is a Places tab she can see, but she cannot put a listing back
  herself (D7).
