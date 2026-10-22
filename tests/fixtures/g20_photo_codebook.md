# G20 photo codebook — how a gold label is written

The gold set for G20 (`data_test/g20/`, local, never committed) labels each photo with the same
contract the tournament sub-methods return (`nest/vision/questionnaire.py`). A label describes **what
the photo shows**, never what NYC apartments usually have. When in doubt, choose `unclear` or
`not_in_view` — a wrong confident label costs more than a cautious one.

## 1. Class (exactly one)

| Class | Use it when | `room` |
|---|---|---|
| `unit_room` | the photo is inside the apartment for rent | `kitchen`, `bathroom`, `bedroom`, `living_room`, `dining`, `studio_main` (a studio's one main room holding the bed and the living space), `hall_or_closet` |
| `common_area` | inside the building but shared | `lobby`, `hallway`, `laundry_room`, `elevator`, `gym`, `roof`, `other_common` |
| `exterior` | the building from outside: facade, entrance, stoop | `none` |
| `window_view` | the outside seen through a window is the subject | `none` |
| `street` | the block or neighbourhood, no building in focus | `none` |
| `floor_plan` | a plan drawing of the unit | `none` |
| `render` | a 3D rendering or drawing of a space, not a photograph of it | `none` |
| `graphic_or_map` | a logo, text card, amenity icon, map or icon collage | `none` |
| `unclear` | you cannot tell | `none` |

Distinctions that decide real cases:

- Several washers side by side, coin boxes, commercial machines or posted laundry rules → a shared
  laundry room: `common_area` / `laundry_room`. One household washer or dryer inside the apartment →
  `unit_room` with `residential_washer_or_dryer = present`.
- A building exterior is `exterior` even when a panel or caption on the image mentions amenities.
- An icon or overlay saying "laundry room" or "elevator" is `graphic_or_map`.
- A laundry basket is not a washer or dryer.
- A virtually staged photo (a real room with furniture added by computer) is that real room: label it
  as the room. Staging changes furniture, not windows, walls or appliances. Only a 3D render or a
  drawing is `render`. (Decided by the Human, 2026-10-16.)
- A collage of several pictures: label it by its LARGEST panel and answer only from that panel.
  (Decided by the Human, 2026-10-16.)
- A kitchen corner inside a studio's main room → `studio_main` when the bed or the living space is the
  main subject, `kitchen` when the kitchen is.

## 2. Questions (only those that apply to the class and room)

| Applies to | Question | Answers |
|---|---|---|
| any `unit_room` | `room_in_full` | `most_of_room` · `part_of_room` · `unclear` |
| `kitchen`, `studio_main` | `dishwasher` | `present` · `absent` · `not_in_view` (`studio_main`: only `present` · `not_in_view`) |
| `bedroom`, `studio_main` | `bedroom_window` | `present` · `absent` · `not_in_view` (`studio_main`: only `present` · `not_in_view`) |
| any `unit_room` | `residential_washer_or_dryer` | `present` · `absent` · `not_in_view` |
| `living_room`, `bedroom`, `studio_main` | `windows` | `0` · `1` · `2` · `3_plus` · `unclear` |
| `living_room`, `bedroom`, `studio_main`, `window_view` | `outlook` | `wall_close` · `building_across` · `trees` · `open_sky` · `unclear` |
| `living_room`, `bedroom`, `studio_main` | `daytime_lights_on` | `yes` · `no` · `unclear` |
| `living_room`, `bedroom`, `studio_main` | `natural_light` | `bright` · `moderate` · `dim` · `unclear` |
| `common_area` | `shared_laundry` | `present` · `not_in_view` |
| `common_area` | `elevator` | `present` · `not_in_view` |
| `exterior`, `window_view` | `unit_floor` | `ground` · `low` · `high` · `unclear` |
| `exterior`, `window_view`, `street` | `street` | `busy_avenue` · `quiet_street` · `courtyard_or_rear` · `unclear` |

Rules:

- A studio's main room never proves an absence: in a `studio_main` photo, `dishwasher` and
  `bedroom_window` are only `present` or `not_in_view` — the kitchenette or the window wall may be
  behind the camera. (Decided by the Human, 2026-10-16, D17.)
- `absent` only when most of the room is in frame **and** the thing is not there. Otherwise
  `not_in_view`.
- `windows` counts windows visible in this photo of this room.
- `daytime_lights_on = yes` needs daylight visible outside (or through a window) while ceiling or lamp
  lights are on.
- `natural_light` judges the light the photo shows, not the broker's words.

## 3. The label line (one JSON object per photo)

```json
{"media_id": 3757, "photo_class": "common_area", "room": "laundry_room",
 "answers": {"shared_laundry": "present", "elevator": "not_in_view"},
 "note": "three front-loaders in a row, stacked dryers, a folding table"}
```

`answers` holds every applicable question, keyed by name. `note` is one short sentence on what decided
the class.

An **adjudicated** gold line (two labellers merged) may also carry:

- `"skip": [questions]` — the answers the labellers could not settle. Neither the gold nor an engine is
  scored on a skipped question for that photo (`nest/vision/qa_eval.py`).
- `"room_disputed": true` — the labellers did not agree on the room type (an empty room, a half-kitchen
  half-main-room shot). Only the questions BOTH labellers answered are scored for that photo, so an engine
  that picks the other plausible room is neither charged nor credited for the room-dependent questions.
  Writing `"room"` or `"photo_class"` into `skip` means the same thing.
