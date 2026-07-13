# Change Request — architect · design doc `evolution/G14-vision-to-product.md` §2

**From:** coder (T-003 / G14) · **Date:** 2026-07-13 · **Branch:** `feature/T-003-vision-to-product`
**Type:** design-doc correction (coder cannot edit design docs — filing this per the role contract).

## What happened

Design §2 specifies a **SOFT reliability-aware relevance-weight model** (`weight = NEUTRAL + trust·
(anchor − NEUTRAL)`) as the discernment mechanic, with revisable anchors the Human calibrates on the
corpus. On implementation + independent tester verification this proved to be a **dead mechanic on the
real data**, so — with the Human's explicit approval (Pick: "cut + disclose") — it was **cut before
ship**.

## Why it was cut (evidence)

- The production corpus runs a **single engine** (`vision_ledger_v1`) and `room_type` carries **no
  per-photo confidence**, so `trust` had no input and degenerated to a constant (0.5) → the weight
  became a **static category lookup**.
- **No surface consumed it**: room ordering is the fixed `INTERIOR` tuple; `other` muting is an explicit
  rule; hero selection stayed broker order. `grep room_weight nest/` = only the def. The tournament
  red-team (S8) and the tester (finding 1) both flagged it as vestigial / dead code.
- Keeping it would make the Human's "calibrate the anchors" action **change nothing** — a map/territory
  gap.

## What actually shipped for §2's intent (qu-wei-cun-zhen / interior-discernment)

The coverage **hero** ("Real interior seen / Not clearly shown") + **per-photo room labels + grounded
captions** + the suppressible coverage **marker**. Discernment is expressed as *honest coverage*, not an
active weight model.

## Requested doc change

Update `evolution/G14-vision-to-product.md` §2 (and the §10 "weight anchors = Human's Pick" line) to
record that the soft-weight model was **deferred/cut on a single unconfidenced engine**, and that a
future **confidenced / multi-engine** setup is the gate to reintroduce weights behind a real `trust`
signal. Code carries a `NOTE (G14)` at the former anchors block pointing here.

(The EVOLUTION_LOG G14 entry — archivist — should reflect the same, and the "qu-wei-cun-zhen" framing is worth
naming for what shipped: a coverage/label read, not an active detector; the marker fires on ~0.9% of the
corpus by honest design.)
