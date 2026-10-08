# G18 note-evidence gold codebook (v2, 2026-10-07)

*v2 = v1 (the version the labellers and the adjudicator used; its sha256 is recorded in the local
`data_test/g18/split_meta.json`) + the Human's spot-check rulings R1 and R2 (§8, decisions D25 and
D26), which supersede the lines marked below.*

This codebook tells a labeller and the adjudicator how to turn one listing description into gold labels
for G18. It encodes the approved design (`evolution/G18-note-evidence.md`): the §3.3 target table,
the §3.2 listing-level pre-gates, decisions **D2, D4, D6, D7, D8, D10, D21, D23, D24** and the **§5
defaults**. When the codebook and intuition disagree, the codebook wins. When the codebook does not cover
a case, label it `"unknown"` and write the question in `note`; the adjudicator turns recurring questions
into a codebook default (never into a Human spot-check item, §3.13).

Scope of the gold: the 13 scored targets in §4 and the two listing-level flags in §3. Display-only
fields (`utilities_included`, `monthly_utility_fee`, `other_move_in_fees`, `nearest_subway`,
`subway_lines`, `is_no_fee`) are **not** labelled; mention them in `note` only if useful.

---

## 1. What a label looks like

One JSON object per item (one line in the label file):

```json
{"item_id": "W4013",
 "non_residential": {"value": false, "quote": null},
 "other_unit": {"value": null, "quote": null},
 "facts": {
   "walkup_or_elevator": {"value": "walkup", "quote": "6th floor walk up. No elevator.", "inferred": false, "label": null, "note": null},
   "floor": {"value": 6, "quote": "6th floor walk up.", "inferred": false, "label": null, "note": null},
   "subway_walk_min": {"value": "unknown", "quote": null, "inferred": false, "label": null, "note": "no minutes stated"}
 }}
```

- Every one of the 13 targets appears in `facts`. A target the text does not settle has
  `"value": "unknown"` and `"quote": null`.
- **Value types:** `walkup_or_elevator` ∈ {`"elevator"`, `"walkup"`}; `floor` = positive int;
  `laundry` ∈ {`"in_unit"`, `"in_building"`, `"none"`}; `tenant_broker_fee` and `application_fee` =
  number of dollars (`0` allowed); `security_deposit` = `{"months": x}` or `{"dollars": y}` exactly as
  stated (never converted); `cat_friendly`, `good_light`, `dishwasher`, `is_rent_stabilized`,
  `has_bedroom_window`, `ground_floor_busy_street` = JSON `true`/`false` (never the strings);
  `subway_walk_min` = positive int.
- **`quote`** is copied character for character from the item's `text` (curly quotes, dashes, typos and
  capitals kept). It is the shortest sentence, bullet or clause that by itself proves the value. If two
  places are needed, quote the decisive one and name the other in `note`.
- **`inferred`** is `true` only for the three approved inferences (D6 pets → cats, D23 approval hedge,
  D24 bedroom light → window); `label` then holds the display wording given in §4.
- **`note`** is free text for the adjudicator: why a tempting phrase was *not* used, a conflict, a
  below-grade unit, a room share, an amount that could not be labelled.

---

## 2. General rules (apply to every target)

- **G1 Stated facts only (I2).** A value needs words in this text that state it. Silence is
  `"unknown"`, never "no". Do not use photos, the ad title (`listings.title`), the address, the price,
  the neighbourhood or your knowledge of the building. A headline line *inside* the description is text
  and counts.
- **G2 Explicit negatives count (D2).** "No elevator", "No pets", "no dishwasher", "not rent
  stabilized", "Laundry located 1.5 blocks away" are known values (`walkup`, `false`, `false`, `false`,
  `none`). A negative needs its own words; the absence of a positive is not a negative.
- **G3 This unit or its building.** The fact must be about the advertised apartment or the building it is
  in. Optional, upgrade, "select homes", "some units", other buildings and "nearby" places yield
  `"unknown"` — with one exception: laundry `none` under D7 (§4.3).
- **G4 Hedges and boilerplate abstain.** "(if applicable)", "where applicable", "may", "select …",
  "available upgrade", "will be considered", fair-housing / source-of-income sentences → `"unknown"`.
  The only hedges that still give a value are the D23 pet-approval hedges (§4.7).
- **G5 A contradiction abstains.** If the text states two different values for the same target and no
  rule below orders them, label `"unknown"` and write `note: "conflict: '…' vs '…'"`. A positive cue
  that sits inside a negative phrase is not a contradiction: "No Pets allowed" is one negative.
- **G6 Word boundaries, not substrings.** "Sunnyside" is not "sunny", "co-op" is not "OP",
  "walk-down"/"walk-in" are not "walk-up", "Light Rail" is not light. Case does not matter.
- **G7 Generic disclaimers do not cancel facts.** "for illustrative purposes", "all info can vary",
  "photos of a similar unit", "virtually staged" do not change any label (at most a `note`).
- **G8 New Jersey and other non-NYC listings are labelled exactly like NYC ones (D21).** Deposits, fees
  and physical facts are facts everywhere; only NYC-law *flags* depend on jurisdiction, and flags are
  not part of the gold. A 1.5-month deposit in Union City is labelled `{"months": 1.5}`.
- **G9 Unit designators never set a floor.** "#2B", "Apt 3A", unit "93" say nothing about the floor;
  when the text states a floor, the text wins (W4013 unit #93 says "6th floor"; W4071 "Apt 3A is a
  2nd-floor walk-up" → floor 2). *Superseded in part by R1 (§8): a stated floor that disagrees with the
  floor a `<digits><letter>` unit implies is `"unknown"` (W4071 → `"unknown"`); a designator still never
  SETS a floor, and a purely numeric unit (#93) implies none.*
- **G10 Room shares** (e.g. "ROOM IN A 3 ROOM 1ST FLOOR APARTMENT", "Shared kitchen") are labelled
  normally; add `note: "room share"` (§5.6; listing-type handling is out of scope, §9).
- **G11 Listing-level pre-gates come first** (§3): a non-residential item gets `"unknown"` on every
  target; an other-unit item gets `"unknown"` on the unit-scoped targets.

---

## 3. Listing-level flags (§3.2 pre-gates)

### 3.1 `non_residential` (bool)

`true` when the advertised space itself is not a dwelling: "office space", "retail space", "commercial
space", "warehouse", "corner store", "your business", "Perfect For: Professional offices". Quote the
phrase. **Then every target is `"unknown"`** with `note: "non-residential"` (extract nothing).

`false` for residential ads that merely mention business words: "home office", "co-working spaces" or a
"business center" as a building amenity, "retail options" nearby, a residential unit above a commercial
ground floor.

Worked examples:
- A305 "Unit 403 offers 973 SF of bright, modern, flexible office space" … "Perfect For: Professional
  offices" → `true`; its "Elevator building" and "great natural light" are **not** labelled.
- A71 "one bedroom with home office" → `false`.
- W4080 "restaurants, transportation and retail options" → `false`.

### 3.2 `other_unit` (string or null)

The unit designator, as written, when the text describes **a different unit** than the listing's `unit`
field; otherwise `null`.

- Designators: "#2E", "Apt 3A", "Apartment 1D", "Unit 403". Compare case-insensitively after removing
  "#", "apt", "apartment", "unit", spaces and hyphens.
- Not designators: street numbers, bus routes (Bx19, Q19, B4), train lines, school names (P.S. 35),
  "14 unit walk up", "267-unit", "inquire about other available units", "photos of a similar unit".
- If the listing's `unit` is empty, `other_unit` is `null` (nothing to compare) — say so in `note` when
  the text names a unit.
- **Effect:** the unit-scoped targets — `is_rent_stabilized`, `floor`, `laundry` = `in_unit`,
  `dishwasher`, `good_light`, `has_bedroom_window` — are `"unknown"` with
  `note: "text describes unit #2E"`. Building-scoped facts (`walkup_or_elevator`, laundry
  `in_building`/`none`, `cat_friendly`, fees, deposit, `subway_walk_min`,
  `ground_floor_busy_street`) are labelled normally.

Worked examples:
- A157 (listing unit `4e`) "STUDIO – Rent-Stabilized 1019 SOUTHERN BLVD #2E" → `other_unit: "#2E"`;
  rent-stab and the light phrases → `"unknown"`; "convenient Bronx elevator building" → `elevator`
  still stands.
- W4071 (unit `3a`) "Apt 3A is a 2nd-floor walk-up alcove studio" → `null` (same unit).
- A305 (unit `403`) "Unit 403 offers …" → `null` (same unit; the item is non-residential anyway).

---

## 4. The 13 targets

### 4.1 `walkup_or_elevator` — `"elevator"` | `"walkup"`

- **`elevator`:** the building is said to have one: "elevator building", "Elevator building", a bullet
  "• Elevator" / "- Elevator" / "-Elevator" in a building list, "doorman and elevator", "Building
  amenities include … elevator", "high-speed elevators".
- **`walkup`:** "walk-up" / "walk up" / "walkup" describing this unit or building ("6th floor walk up",
  "2nd-floor walk-up", "classic prewar walk-up", "four-story walk up building", "14 unit walk up");
  "No elevator" (D2); "N flights" ("Walk-up 2 flights").
- **`"unknown"`:** "walk-down", "walk-in", "Walk in to a living room", "short walk", "walkable";
  "Elevator Building (if applicable)"; a building height alone ("5-story building"); "no stairs";
  "two family house"; "stairs" alone; both cues for the same building (G5).

Worked examples:
- W4013 "6th floor walk up. No elevator." → `walkup`.
- A240 "3RD FLOOR WALK UP, NO ELEVATOR" → `walkup`; A236 "well kept elevator building" → `elevator`.
- A405 "BRAND NEW WALK-DOWN 1 BDRM AVAILABLE!" → `"unknown"`; A575 "Elevator Building (if
  applicable)" → `"unknown"`.

### 4.2 `floor` — positive int

- **A value** when an ordinal or "ground floor" modifies **the unit/apartment** (or "located on the …
  floor"): "6th floor walk up" → 6; "First-floor studio" → 1; "located on the first floor" → 1;
  "Located on the 2nd floor" → 2; "1ST FLOOR APARTMENT" → 1; "ground floor" / "Ground-floor unit" → 1;
  "top floor of a four-story walk up" → 4 (top floor *and* the building height are both stated).
- **`"unknown"`:**
  - a room or amenity floor: "second-floor lounge", "2nd floor kitchen", "laundry facilities on every
    floor", "The gym, located on the Lobby floor";
  - "Walk-up 2 flights" (§5.1: NYC usage makes it the 3rd floor, which disagrees with unit numbers like
    #2B, so no floor is set);
  - garden-level, lower level, basement, walk-down (§5.1: shown as "at/below grade", floor unset —
    write `note: "below grade"`);
  - "upper floor location", "top floor"/"penthouse"/"high floor" with no building height, "parlor floor";
  - a unit designator (G9) or a building height alone; "hardwood floors", "floor-to-ceiling";
  - two different floors for this unit (G5).

Worked examples:
- W4013 "6th floor walk up." → 6; W4040 "First-floor studio" → 1. *(R1, §8: W4040's unit is 2A, so
  under R1 this reads `"unknown"`; the frozen dev gold still holds 1 — see §8 "Open".)*
- A403 "located on the top floor of a four-story walk up building" → 4; A406 "on the ground floor" → 1.
- W4070 "No elevator. Walk-up 2 flights." → `"unknown"` (§5.1); A47 "The second-floor lounge
  includes a pool table" → `"unknown"`; A189 "bright garden-level one-bedroom" → `"unknown"`,
  note "below grade".

### 4.3 `laundry` — `"in_unit"` | `"in_building"` | `"none"`

- **`in_unit`:** "in-unit washer and dryer", "in-home washer and dryer", "In-unit laundry", "washer and
  dryer in the apartment", a bare "Washer/dryer" in the **apartment's** feature list ("* Washer/dryer",
  "✔ Washer/dryer!").
- **`in_building`:** "laundry room", "on-site laundry", "Laundry on site", "Laundry on premises",
  "Laundry in building", "LAUNDRY IN THE BUILDING", "Laundry right in the basement", "Laundromat in
  building", "laundry facilities on every floor", "dedicated laundry room", laundry named as a feature
  of the building ("Doorman bullding w laundry").
- **`none` (D7, `laundry.nearby`):** a laundry noun (laundry, laundromat, laundry room) shares a clause
  with a proximity locative — next door, N blocks away, a block from, (close) proximity, nearby, around
  the corner, along <street>, N-minute walk — and **no** in-building locative for *this* building is
  stated anywhere. "Laundry in building next door" is `none`. Also explicit "No laundry (in building)".
  The quote must show why (it is shown as the reason the must is unmet).
- **Ordering when several are stated:** in-unit for this unit beats in-building; an in-building
  statement for this building beats a nearby laundromat.
- **`"unknown"`:** "In unit W/D is an available upgrade" alone (optional; becomes `in_building` only if
  building laundry is also stated); "W/D hookups"; "laundromat" alone (a neutral noun); a bare "LAUNDRY"
  in a heading; "no washer/dryer" alone (says nothing about the building); in-unit for another unit (§3.2).

Worked examples:
- W4003 "in-unit washer and dryer" → `in_unit`; A405 "* Washer/dryer" → `in_unit`.
- A68 "* Laundromat in building *" → `in_building`; A236 "Laundry right in the basement for your
  convenience." → `in_building`; A47 "large laundry room … In unit W/D is an available upgrade" →
  `in_building`.
- W4070 "Laundry located 1.5 blocks away" → `none`; A71 "Residents have access to Laundry in building
  next door." → `none`; A237 "Nearby Laundry along 18th Ave & New Utrecht Ave" → `none`.

### 4.4 `tenant_broker_fee` — dollars, `0` for "no fee"

- **`0`:** "NO BROKER FEE!!", "NO BROKER'S FEE", "no brokers fee", "no broker fee", "No fee" / "No Fee"
  (§5.5: `is_no_fee` follows; it is not labelled separately); "owner pays" / "OP" **only** with "broker"
  or "fee" in the same clause; an explicit FARE disclosure that the renter is not charged — "fee shall
  be paid by the party that hired the broker", "will not charge or collect fees to a prospective
  renter" → `0`, `label: "per FARE disclosure"`.
- **An amount:** a broker fee stated in dollars ("$3,000 broker fee") → that number.
- **`"unknown"`:** "food co-op", "Co-op board approval", "COOP", "Co-op building", "Co-brokers
  welcome", "No brokers" alone (no co-broking), "Owner pays heat" / "Owner pays, heat/ hot water"; a
  fee list that merely omits a broker fee ("Required Fees (in accordance with the FARE Act): …" with no
  broker line); "Fee applies" (`note: "fee applies, amount not stated"`); a fee stated only in months or
  percent (`note` with the quantity).

Worked examples:
- W4013 "**NO BROKER FEE!!**" → 0; A294 "NO BROKER'S FEE" → 0.
- A394 "Any Broker and or agent fee shall be paid by the party that hired the broker and or agent" → 0,
  label "per FARE disclosure".
- A236 "food co-op" → `"unknown"`; A246 "Owner pays, heat/ hot water and cooking gas." → `"unknown"`;
  A227's FARE fee list (rent, deposit, $20) → `"unknown"`.

### 4.5 `application_fee` — dollars

- **A value:** a stated application, application-processing or credit/background-check fee: "$20
  application fee per applicant" → 20; "$50 Application Fee (Non-Refundable)" → 50; "$20 credit check"
  → 20 (the NYC cap covers that fee). Per-person / per-adult / "each" amounts → the stated per-person
  amount, **never multiplied**. "No application fee" → 0. *R2 (§8): several application-type fees, each
  with an amount → their sum, label "sum of listed application fees".*
- **`"unknown"`:** "APPLICATION FEE" with no amount; ~~several application-type fees with different
  amounts (`note` lists them; they are shown, not summed)~~ *(superseded by R2, §8)*; move-in, move-out,
  pet, key, board-processing or coordination fees (not application fees).

Worked examples:
- W4013 "$20 application fee per applicant." → 20; A294 "$50 Application Fee (Non-Refundable)" → 50.
- A240 "BOARD APPROVAL AND APPLICATION FEE" → `"unknown"`; A420 "Coop Application fees: $200.
  Application Processing Fee, $20." → ~~`"unknown"`~~ **220**, label "sum of listed application fees" (R2).

### 4.6 `security_deposit` — `{"months": x}` | `{"dollars": y}`

- Record the **stated quantity**, never converted: "one month security deposit" → `{"months": 1}`;
  "Security deposit: Equal to one month's Rent" → `{"months": 1}`; "1.5 Month's Rent" →
  `{"months": 1.5}`; "month and half security" → `{"months": 1.5}`; "$2,500 security" →
  `{"dollars": 2500}`; "Security Deposit- $1,750" → `{"dollars": 1750}`; "No security deposit" →
  `{"dollars": 0}`. (The app converts months to dollars at write time; the gold keeps the statement.)
- **`"unknown"`:** "security deposit" with no amount; alternatives ("one month or $0 with a guarantor
  service", `note`); pet, key, holding, "move-in coordination" or other non-security deposits.

Worked examples:
- W4013 "First month's rent and one month security deposit." → `{"months": 1}`.
- A294 "Security Deposit: 1.5 Month's Rent" → `{"months": 1.5}` (New Jersey, lawful there; still
  labelled, G8); A71 "Security Deposit- $1,750" → `{"dollars": 1750}`.
- W4001 "Fees: 1st month's rent, security deposit, and $20 credit check." → `"unknown"` (no amount).

### 4.7 `cat_friendly` — true | false

- **`true`, explicit:** "cats allowed", "cats welcome", "cat friendly", "cats OK".
- **`true`, inferred (D6):** "pet friendly", "Pet-friendly", "pets allowed", "pets welcome", "Pets are
  welcome", "pets OK", "small pets allowed", "Small pets OK" → `inferred: true`,
  `label: "inferred from 'pet friendly'"` (use the listing's own word in the label, e.g. "inferred from
  'pets allowed'").
- **`true`, approval hedge (D23):** "upon approval", "subject to landlord approval", "case by case" →
  `inferred: true`, `label: "with landlord approval"`.
- **`false` (D2):** "No pets", "NO PETS", "No pets of any kind", "No Pets allowed", "No pets
  permitted", "No Pets Sorry!", "no cats".
- **`"unknown"`:** "NO DOGS" alone; "dogs welcome" / "Large dogs welcome" alone; "dog run(s)"; "No Pet
  Fees"; "Pet Deposit (where applicable)"; "Pet Information (if applicable)"; a pet fee alone;
  **"will be considered"** — even when "landlord approval" follows ("Pets will be considered with
  landlord approval" → `"unknown"`).
- Mixed: when a dogs-only phrase sits next to a general pet phrase, label from the general phrase
  (W4071 below).

Worked examples:
- W4071 "Large dogs are welcome at 343 W 21st St, a Super Pet Friendly intimate, 14 unit walk up" →
  `true`, inferred, label "inferred from 'pet friendly'" (from "Pet Friendly", not from the dogs).
- A227 "Pets Allowed *upon approval only" → `true`, inferred, label "with landlord approval"; A294
  "Small Pets Allowed (Breed Restrictions Apply) Subject to Landlord Approval" → same.
- W4070 "No pets" → `false`; A420 "Sorry No smoking, No Pets allowed." → `false`; A240 "NO DOGS" →
  `"unknown"`; A189 "Pets will be considered with landlord approval" → `"unknown"`.

### 4.8 `good_light` — true | false

- **`true` (D4, the listing's own words):** "bright", "sunny", "great natural light", "natural light",
  "Natural Sunlight", "Abundance of light", "tons of natural light", "sun-drenched", "south-facing",
  "flood … with natural light" — describing **the apartment or its rooms** (headline lines count).
  "bright"/"sunny" alone counts (D4: light separates listings less, accepted).
- **`false`:** "little natural light", "no natural light", "dark", "no windows" (for the apartment).
- **`"unknown"`:** "light fixtures", "lighting", "LED lighting", "light cabinetry", "Light Rail",
  "light industrial", "Sunnyside", "sunsets"; "basement with 2 windows allowing some natural light"
  (hedged "some"); "Northern exposure (3) Windows", "eastern exposure" alone, "Large/oversized windows"
  alone; "bright" about something else ("bright future", a bright lobby); another unit's text (§3.2).

Worked examples:
- W4011 "this bright and inviting one-bedroom gem" → `true`; W4071 "great natural light" → `true`.
- A227 "basement with 2 windows allowing some natural light" → `"unknown"`; A420 "all new light
  fixtures" alone → no light value (A420's "large and bright studio apartment" does give `true`).
- A322 "Large studio apartment in sunnyside" → `"unknown"`; W4070 "Northern exposure (3) Windows" →
  `"unknown"`.

### 4.9 `dishwasher` — true | false

- **`true`:** "Dishwasher" / "-Dishwasher" in the apartment's features, "Microwave & Dishwasher",
  "stainless appliances including a dishwasher".
- **`false`:** "no dishwasher".
- **`"unknown"`:** "dishwasher tablets", "dishwasher cleaning tablets", "dishwasher-ready", "dishwasher
  hookups", "select units have dishwashers", "Dishwasher (if applicable)", another unit (§3.2).

Worked examples:
- W4074 "-Microwave & Dishwasher" → `true`; W4001 "stainless steel appliances (including a
  dishwasher)" → `true`.
- A54 "dishwasher cleaning tablets" → `"unknown"`.

### 4.10 `is_rent_stabilized` — true | false

- **`true` (D8):** a unit- or lease-scoped statement: "Rent Stabilized", "Rent stabilized lease",
  "rent stabilized apartment", "RENT STABILIZED STUDIO", a bare "Rent stabilized" bullet →
  `label: "listing says rent-stabilized — verify with DHCR"`.
- **`false`:** "not rent stabilized", "market-rate unit", "free market".
- **`"unknown"`:** "rent-stabilized building" alone (`note: "building only — unit not stated"`);
  income-restricted, workforce or affordable-lottery housing (not rent stabilisation); another unit's
  text (§3.2).

Worked examples:
- A406 "Rent stabilized lease!" → `true` (its "rent-stabilized elevator building" alone would not be
  enough); A71 "Spacious rent stabilized apartment" → `true`.
- A157 "STUDIO – Rent-Stabilized 1019 SOUTHERN BLVD #2E" (listing #4E) → `"unknown"`, note "text
  describes unit #2E"; A47 "JERSEY CITY WORKFORCE HOUSING program" → `"unknown"`.

### 4.11 `has_bedroom_window` — true | false

- **`true`, explicit:** "windowed bedroom", "bedroom window(s)", a bedroom described with "its own
  window" / "a window".
- **`true`, inferred (D24):** "bedroom with … natural light", "a sunny bedroom", "Large bedroom with
  tons of natural light!" → `inferred: true`, `label: "inferred from 'sunny bedroom'"` (use the
  listing's words).
- **`false`:** "windowless bedroom", "interior bedroom", "bedroom has no window(s)" (a deal-breaker).
- **`"unknown"`:** windows in other rooms ("windowed kitchen", "Windowed bathroom", "Kitchen with
  window", a bathroom "with … a window"); "Many Windows", "Large windows", "Big windows" without the
  bedroom; "bedroom with no closet"; "Queen Size Bedroom" alone; a studio's windows (there is no
  separate bedroom) unless a bedroom/sleeping room window is stated; another unit (§3.2).

Worked examples:
- W4002 "A separate bedroom sits off the hall with a large closet, its own window" → `true` (explicit).
- A390 "a sunny bedroom" → `true`, inferred; A394 "Separate bedroom with plenty of Natural light" →
  `true`, inferred.
- A246 "A bedroom with no closet" → `"unknown"`; A575 "Large Windows with Natural Light" (studio) →
  `"unknown"`.

### 4.12 `ground_floor_busy_street` — true | false

- **`false`:** the unit is stated not to face the street: "Rear-facing apartment – not street-facing",
  "facing away from the street", "faces the courtyard", "courtyard-facing".
- **`true`:** only when **both** a ground-floor (or first-floor) unit **and** a busy-street frontage are
  stated ("ground-floor unit facing busy Flatbush Avenue").
- **`"unknown"`:** everything else — a ground floor alone, a busy street alone, "quiet block",
  "tree-lined street" (not facing statements), an upper floor (the gold does not derive this target from
  `floor`), a bus stop in front of the building.

Worked examples:
- W4040 "Rear-facing apartment – not street-facing" → `false`.
- A406 "on the ground floor — no stairs" with no frontage statement → `"unknown"`.
- A333 "Q19 Bus stop in front of the building!" → `"unknown"`.

### 4.13 `subway_walk_min` — positive int (D10, explicit minutes only)

- **A value** only when a minutes number and a **subway** line or station are in the same clause, with
  "walk" or "N minutes to <station/line>" and no vehicle word: "7-minute walk to the Briarwood–Van Wyck
  E & F subway station" → 7; "3 minutes to M/J/Z Myrtle Ave" → 3; "D Train (79th St Station) – Approx.
  0.4 miles / 7-minute walk" → 7 ("Approx." does not make a number vague). Several stations with minutes
  → the smallest.
- **`"unknown"`:**
  - vague distance: "steps from", "on the corner", "moments from", "a few blocks", "near", "0.4 miles"
    or "2 blocks" with no minutes (vague phrases are never turned into numbers, D10);
  - a destination that is not a subway station: parks ("Prospect Park … ~15-min walk"), Manhattan,
    airports, Union Square, shops;
  - "commute", "ride", "N stops", "35 min to …";
  - PATH, light rail, Metro-North, LIRR, ferry, bus (so New Jersey texts are almost always `"unknown"`);
  - a range ("5-10 minute walk", `note` the range);
  - minutes to a farther line when another station is described as nearer without minutes ("just a few
    blocks from the Ditmas Avenue F train and approximately a 15-minute walk to the Q line" → the nearest
    walk is not stated).

Worked examples:
- A406 "The Q (plus rush-hour B) at Cortelyou Road is about an 8-minute walk" → 8 (its "Prospect Park is
  about a mile north (~15-min walk or 2 stops on the Q)" is not used).
- A438 "3 minutes to M/J/Z Myrtle Ave" → 3; A237 "Approx. 0.4 miles / 7-minute walk" → 7.
- A390 "approximately a 15-minute walk to the Q line" → `"unknown"`; W4070 "6 subway on corner" →
  `"unknown"`; A189 "the Grove Street PATH" → `"unknown"`.

---

## 5. How the gold is scored (§3.13)

- A produced fact is **correct** iff the gold holds the same value (numbers exactly; a deposit must match
  in both unit and quantity). A different value, or any value where the gold says `"unknown"`, is
  **wrong**. An abstention or silence only lowers recall.
- `inferred` and `label` are checked separately (a D6/D23/D24 fact must carry them); they do not change
  correctness.
- Held-out gates: rule precision ≥ 95%, hybrid precision ≥ 95%, zero wrong values on
  `walkup_or_elevator`, `laundry`, `cat_friendly` and `floor`; `good_light` reported separately; a
  target with fewer than 3 gold facts is "unmeasured — covered by synthetic fixtures".
- Must-catch recall pins for the rules half (dev): W4070 laundry `none`, `walkup`, cats `false`;
  W4013 `walkup`, floor 6.

## 6. Procedure

1. Two labellers label each item independently with this codebook, reading the whole `text`.
2. The adjudicator resolves every disagreement by the codebook; a case the codebook does not settle
   becomes `"unknown"` plus a proposed default for the next codebook version.
3. The held-out file (`texts_heldout.jsonl`) is sealed from the rule author until the lexicon is frozen
   at a commit; labellers and the adjudicator may read it.
4. The Human spot-checks exactly 10 adjudicated items (5 random held-out + 5 high-stakes: walk-up/floor,
   laundry, cats, fees).

## 7. Traceability

| Source | Where it is encoded |
|---|---|
| D2 explicit negatives count | G2; 4.1 "No elevator"; 4.3 `none`; 4.7 `false`; 4.9; 4.10 |
| D4 "bright"/"sunny" count | 4.8 |
| D6 pet friendly → cats, inferred | 4.7 |
| D7 laundry nearby → `none` | 4.3 |
| D8 rent-stab scored, "listing says … verify with DHCR" | 4.10 |
| D10 explicit minutes only; vague phrases not numbers | 4.13 |
| D21 NYC flags only in five boroughs; facts still stored | G8 |
| D23 approval-hedged pets → cats, "with landlord approval"; "will be considered" stays unknown | 4.7 |
| D24 bedroom light → bedroom window, inferred | 4.11 |
| §3.2 non-residential and other-unit pre-gates | §3 |
| §3.3 target table (values, false friends) | §4 |
| §5.1 "2 flights" sets no floor; garden/lower/basement unset | 4.2 |
| §5.4 manual notes and ad titles are not evidence | G1 (the splits already exclude manual notes) |
| §5.5 "No fee" → fee 0 (is_no_fee follows) | 4.4 |
| §5.6 non-residential skipped; room shares left as they are | §3.1, G10 |
| D25 (R1) a stated floor vs a `<digits><letter>` unit → unknown | §8, G9, 4.2 |
| D26 (R2) several application-type fees → their sum | §8, 4.5 |

---

## 8. The Human's spot-check rulings (2026-10-07) — decisions D25 and D26

The 20-item spot-check (two batches of 10, five fee items) passed with one overturn per batch. Each
overturn became a ruling; the gold was updated and frozen (`data_test/g18/spotcheck_results.json`).

- **R1 — floor vs the unit designator (D25).** A text-stated floor that disagrees with the floor a
  `<digits><letter>` unit designator implies ("3A" → 3, "12F" → 12) is `"unknown"`, and the
  disagreement is recorded as a conflict. A purely numeric unit ("#93") implies no floor, so its text
  floor stands. A designator never sets a floor by itself (G9). The designator is the listing's own unit
  (the `unit` field). Worked example: W4071 (unit `3a`) "Apt 3A is a 2nd-floor walk-up alcove studio" →
  `floor` `"unknown"` (spot-check batch 1, #8).
  - *How the app applies it:* the rules still read the stated floor; the reconciler turns any floor
    reading (rule, LLM or both) that disagrees with the unit's floor into a conflict — the field stays
    unknown and the facts panel shows "the description says floor 2, but unit 3A implies floor 3".
  - *Shapes:* one or more digits then ONE letter (`3a`, `12F`, `#3-A`). `5RW`, `1AA`, `PHC`, `A9`, `L1`
    and purely numeric units imply nothing.
- **R2 — several application-type fees (D26).** When several application-type fees are each stated with
  an amount (a co-op application fee, an application processing fee, a credit check / credit report),
  `application_fee` = their **sum**, labelled "sum of listed application fees". A single "$20 credit
  check" is still the application fee (W4001 → 20). The same kind of fee stated twice is one fee (never
  summed); one kind stated with two different amounts is a contradiction (G5, `"unknown"`). Worked
  example: A420 "Coop Application fees: $200. Application Processing Fee, $20." → 220 (spot-check batch 2,
  #4).

**Open (for the Human).** R1 is general, but only W4071 was re-labelled. On the dev split, W4040 (unit
`2a`, "First-floor studio") still holds `floor` = 1 in the frozen gold, while R1 makes it `"unknown"`.
The rules follow R1 (they abstain), which costs dev recall but no precision. Confirm R1 for W4040, or
narrow R1 (for example to a designator written in the text itself, as in W4071's "Apt 3A").
