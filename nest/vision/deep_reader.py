"""G20 — the deep photo reader (D30, the Human 2026-10-21): the strongest models read a whole listing at once.

The Human's observation: a web chat model, given a listing's photos, estimates area, scores and describes them
well, and the API readers did not. The difference is the setup, so this reader gives the model what the web
chat has:

- every lab photo of the listing in ONE conversation, at high resolution (1536 x 1152, not 533 x 400);
- a ``zoom`` tool: the model asks for any region of any photo and gets that crop at full resolution, several
  at a time, within a round limit (the web models crop and look again, too);
- the labeling handbook and the lab's labeling contract as its instructions, and the Human's own labels of
  OTHER listings (the photo and their words) as worked examples. A label of the listing being read is never
  an example (leave-one-listing-out), so a reading can be scored against the Human's labels honestly;
- the listing's facts (rent, rooms, the broker's text) as context it may cross-check, never in place of the
  photos;
- one strict ``submit_reading`` call that carries the whole reading in the lab's label format.

Two providers run behind one loop (Anthropic Claude Opus 5.5 and OpenAI GPT-6 Astra), so the lab can compare
them blind. Everything is written to the lab directory only, append-only:

- ``reader_calls.jsonl``: each call when it is sent, and its usage with an ESTIMATED cost when it returns;
- ``reader_labels.jsonl``: one line per photo;
- ``reader_listings.jsonl``: one line per listing.

It never writes the database and changes no score (D9: the judgments are display-only until validated).
A run stops before any call whose worst case would pass its spending cap.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import time
from pathlib import Path

from . import label_lab as ll
from . import questionnaire as qa

# USD per 1M tokens. ESTIMATES, never the bill. Anthropic: the published list price (cache writes 1.25x the input
# rate, cache reads $0.20). OpenAI GPT-6 Astra: third-party price lists (unverified); its cached input is priced
# at the full input rate, so the estimate can only run high.
READERS = {
    "claude-opus-5-5": {"provider": "anthropic", "in": 4.00, "out": 20.00, "cache_write": 5.00,
                        "cache_read": 0.20, "max_out": 32000},
    "gpt-6-astra": {"provider": "openai", "in": 10.00, "out": 50.00, "cache_write": 10.00,
                    "cache_read": 10.00, "max_out": 32000},
}
EFFORT = "high"
ZOOM_ROUNDS = 3             # rounds in which the model may ask for crops; the next round must submit
CROPS_PER_ROUND = 8
EXAMPLES_MAX = 14
EXAMPLE_PX = 768            # the Human's example photos are sent smaller: they teach style, not detail
CROP_PX = 1024
TOKENS_PER_PHOTO = 2400     # a 1536 x 1152 photo (estimate, for the spending cap only)
TOKENS_PER_EXAMPLE = 700
TOKENS_PER_CROP = 2400     # an upper bound: a crop is at most a full 1536 x 1152 photo
OUT_BASE = 8000            # the output allowance: a base and a share per photo (the pilot: ~1.2k a photo)
OUT_PER_PHOTO = 3000

CALLS_FILE = "reader_calls.jsonl"
LABELS_FILE = "reader_labels.jsonl"
LISTINGS_FILE = "reader_listings.jsonl"
VOTES_FILE = "blind_votes.jsonl"
BLIND_FILE = "blind.json"
VOTE_CHOICES = ("A", "B", "both_good", "both_poor")

HANDBOOK = Path(__file__).resolve().parents[2] / "evolution" / "G20-labeling-handbook.md"
ROOMS = qa.UNIT_ROOMS + qa.COMMON_KINDS


class SpendCapReached(RuntimeError):
    """The next call's worst case would pass the run's cap; nothing was sent."""


# --------------------------------------------------------------------------- #
#  The instructions                                                            #
# --------------------------------------------------------------------------- #
INTRO = """\
You are the photo reader for Nest, an apartment finder working for one renter, Alyssa, in New York City.
You read every photo of one rental listing and label each photo the way the Human (the person who runs Nest)
labels photos in the photo lab: what the photo shows, the questionnaire answers, scores against fixed anchors,
the building era, the area of the room, how much the photo is evidence about the unit at all, flags, and a plain
description. Then you judge the whole listing.

Work like a careful person with the photos in front of them:
- Look at all the photos together first: which show the same room, which show the building, which are noise.
- Use the zoom tool on anything small in the frame that decides an answer or a score: a dishwasher panel, a
  window, a radiator, the floor, a stain, a reflection, the text of a notice. Ask for several crops at once.
- Dare to judge. Give your best estimate and its basis; "cannot tell" is for a photo that truly shows nothing.
- Filter the junk: a notice, a logo, a stock picture or a render says nothing about this home. Say so briefly.
- Read the photo, not the broker. The listing text is context you may cross-check: say when you use it, and
  say when the photos contradict it. Never answer from it what the photos do not show.
- Every field is in English, except the *_zh fields, which carry the same content in natural Simplified
  Chinese for the Human.
When you are done, call submit_reading once, with every photo.
"""


def handbook_text(worked=True) -> str:
    """The labeling handbook from section 0 on (the Human reviews it; the reader is taught from it). Its
    section 5 paraphrases the Human's readings of particular photos, so ``worked=False`` leaves it out: a
    listing the Human labeled must not be read with their answers in the prompt."""
    try:
        text = HANDBOOK.read_text(encoding="utf-8")
    except OSError:
        return ""
    at = text.find("## 0.")
    text = text[at:] if at >= 0 else text
    if not worked:
        cut = text.find("## 5.")
        text = text[:cut] if cut >= 0 else text
        # section 4 quotes the Human's descriptions as examples (in parentheses, in quotes) and section 2 one of
        # their photos: left out too. Only there: section 1's rule "(only presence counts as "present"; ...)" stays
        four = text.find("## 4.")
        if four >= 0:
            text = text[:four] + re.sub(r'\s*\([^()]*"[^()]*\)', "", text[four:])
        text = text.replace(" (a bathroom squeezed into two parts)", "")
    return "THE LABELING HANDBOOK\n\n" + text.strip() + "\n"


def contract_text() -> str:
    """The lab's labeling contract, generated from the questionnaire and the lab's judgment tables."""
    distinctions = "\n".join(line for line in qa.DISTINCTIONS_TEXT.splitlines()
                             if "collage" not in line and "LARGEST panel" not in line
                             and "ignore the smaller panels" not in line)
    rules = "\n".join(line for line in qa.RULES_TEXT.splitlines() if "Confidence is a word" not in line)
    lines = [qa.CLASSES_TEXT, distinctions,
             "- A collage, or one image showing clearly separate rooms, is SPLIT into panels: label every panel "
             "(its own class, rooms, area, description). The photo's own class is that of the largest or most "
             "informative panel, its rooms every room of that class the image shows, and it is flagged collage. "
             "Never read a collage as one big room.", "", rules,
             "QUESTIONS: answer every question that applies to the photo's class and rooms (only those). Each "
             "value is one of the options, or skip when this photo cannot answer it. Give the cue for each.",
             qa.questions_text(),
             "STUDIO RULE: in a studio_main photo, dishwasher and bedroom_window are presence-only: present or "
             "not_in_view, never absent.", "",
             "SCORES: score EVERY dimension for EVERY photo: an integer 1-5 against these anchors, or 0 only when "
             "this photo cannot show it (storage in a lobby photo). Shared spaces are scored too (a dirty laundry "
             "room is cleanliness 1-2). Each score has a short note naming what in the photo shows it."]
    for dim, (name, anchors) in ll.SCORE_DIMS.items():
        lines.append("- %s (%s): %s" % (dim, name, "; ".join("%d = %s" % kv for kv in sorted(anchors.items()))))
    lines += ["", "BUILDING ERA: " + "; ".join("%s = %s" % kv for kv in ll.ERA_TEXT.items()),
              "EVIDENCE: " + "; ".join("%s = %s" % kv for kv in ll.EVIDENCE_TEXT.items()),
              "FLAGS (every one that applies): " + "; ".join("%s = %s" % kv for kv in ll.FLAG_TEXT.items()),
              "AREA (the Human's ruling, D32): give two ranges. area_seen_m2 = [low, high] in square metres for "
              "the part of the room this photo shows; area_m2 = the WHOLE room, an estimate where walls are out of "
              "view (say so in area_basis, and widen the range). area_basis names the reference objects. Both [] "
              "when there is no room to measure (an exterior, a notice), and both [] for a collage: give each "
              "panel's area instead.",
              "PANELS: [] unless the image is a collage or shows clearly separate rooms.",
              "VERDICT: one sentence on what this photo says about living here.",
              "THE LISTING: total_area_m2 is the whole unit, from all the photos together (and the listing's "
              "facts as a cross-check, said so in area_basis); building_era with its cue; finish and light 1-5 "
              "(0 when the photos cannot show it); a verdict of one to three sentences on what this home is "
              "really like, and what the photos leave unknown."]
    return "\n".join(lines) + "\n"


def system_text(worked=True) -> str:
    return INTRO + "\n" + handbook_text(worked) + "\n" + contract_text()


def human_labeled(directory, items, batch, listing_id) -> bool:
    """Whether the Human labeled any photo of this listing (then it is read without the worked readings)."""
    labels = ll.latest_labels(directory)
    return any(i["key"] in labels for i in listing_items(items, batch, listing_id))


# --------------------------------------------------------------------------- #
#  The tools                                                                   #
# --------------------------------------------------------------------------- #
def _obj(props, desc=None):
    out = {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    if desc:
        out["description"] = desc
    return out


_S = {"type": "string"}
_AREA = {"type": "array", "items": {"type": "number"}, "description": "[low, high] square metres, or []"}

ZOOM_SCHEMA = _obj({
    "photo": {"type": "integer", "description": "the PHOTO number"},
    "box": {"type": "array", "items": {"type": "number"},
            "description": "[left, top, right, bottom] in thousandths of the photo's width and height (0-1000)"},
    "why": {"type": "string", "description": "what you want to check"}})


def submit_schema() -> dict:
    answer = _obj({"question": {"type": "string", "enum": list(qa.QUESTION_ORDER)},
                   "value": {"type": "string", "enum": sorted(set(qa.ALL_ANSWERS) | {ll.SKIP})},
                   "cue": {"type": "string", "description": "what in this photo shows it, and where"}})
    # every dimension is a required property: an array of scores let a reader leave them all out (pilot 1)
    score = _obj({"score": {"type": "integer", "description": "1-5 against the anchors, 0 = cannot show it"},
                  "note": {"type": "string", "description": "what in the photo shows it"}})
    scores = _obj({dim: score for dim in ll.SCORE_DIMS}, "every dimension, scored 1-5 or 0")
    rooms = {"type": "array", "items": {"type": "string", "enum": list(ROOMS)}}
    panel = _obj({"name": {"type": "string", "description": "left / right / top / bottom / inset"},
                  "photo_class": {"type": "string", "enum": list(qa.CLASSES)}, "rooms": rooms, "area_m2": _AREA,
                  "description": _S, "description_zh": _S})
    photo = _obj({
        "photo": {"type": "integer", "description": "the PHOTO number"},
        "photo_class": {"type": "string", "enum": list(qa.CLASSES)}, "rooms": rooms,
        "answers": {"type": "array", "items": answer},
        "scores": scores,
        "era": {"type": "string", "enum": list(ll.ERAS)}, "era_cue": _S,
        "area_m2": _AREA,
        "area_seen_m2": {"type": "array", "items": {"type": "number"},
                         "description": "[low, high] square metres of the part of the room this photo shows, or []"},
        "area_basis": _S,
        "evidence": {"type": "string", "enum": list(ll.EVIDENCE)},
        "flags": {"type": "array", "items": {"type": "string", "enum": list(ll.FLAGS)}},
        "panels": {"type": "array", "items": panel},
        "description": _S, "description_zh": _S, "verdict": _S, "verdict_zh": _S,
        "note": {"type": "string", "description": "anything else the Human should know, or ''"}})
    listing = _obj({"total_area_m2": _AREA, "area_basis": _S, "building_era": {"type": "string", "enum": list(ll.ERAS)},
                    "era_cue": _S, "finish": {"type": "integer", "description": "1-5, 0 = cannot tell"},
                    "light": {"type": "integer", "description": "1-5, 0 = cannot tell"},
                    "verdict": _S, "verdict_zh": _S})
    return _obj({"listing": listing, "photos": {"type": "array", "items": photo}})


ZOOM_DESC = ("Look closer: returns the region of a photo at full resolution. Ask for several regions in one "
             "turn when you need them.")
SUBMIT_DESC = "Submit the finished reading of every photo and of the listing. Call it exactly once, at the end."


# --------------------------------------------------------------------------- #
#  Images                                                                      #
# --------------------------------------------------------------------------- #
def _jpeg(img, quality=88) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def photo_bytes(path):
    """(bytes, media type) of a lab photo, sent as stored (the high-resolution copy)."""
    data = Path(path).read_bytes()
    ext = Path(path).suffix.lower()
    return data, {".webp": "image/webp", ".png": "image/png"}.get(ext, "image/jpeg")


def small_bytes(path, px=EXAMPLE_PX):
    from PIL import Image

    with Image.open(path) as img:
        img.thumbnail((px, px))
        return _jpeg(img), "image/jpeg"


def crop(path, box, px=CROP_PX):
    """The region ``box`` ([left, top, right, bottom] in thousandths) of a photo, enlarged up to 3x so its long
    side is about ``px``: (jpeg bytes, the box actually used). Raises ValueError on a box with no area."""
    from PIL import Image

    try:
        x0, y0, x1, y1 = [min(1000.0, max(0.0, float(v))) for v in list(box)[:4]]
    except (TypeError, ValueError):
        raise ValueError("box must be four numbers [left, top, right, bottom] in 0-1000")
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    if x1 - x0 < 20 or y1 - y0 < 20:
        raise ValueError("the box is too small; use at least 20 thousandths on each side")
    with Image.open(path) as img:
        w, h = img.size
        part = img.crop((int(x0 * w / 1000), int(y0 * h / 1000), int(x1 * w / 1000), int(y1 * h / 1000)))
        long_side = max(part.size)
        scale = min(3.0, px / float(long_side)) if long_side else 1.0
        if scale > 1.0:
            part = part.resize((int(part.size[0] * scale), int(part.size[1] * scale)), Image.LANCZOS)
        return _jpeg(part), [round(x0), round(y0), round(x1), round(y1)]


# --------------------------------------------------------------------------- #
#  The conversation content (provider-neutral parts)                           #
# --------------------------------------------------------------------------- #
def listing_items(items, batch, listing_id) -> list:
    out = [i for i in items if i.get("batch") == batch and i.get("listing_id") == listing_id]
    return sorted(out, key=lambda i: (i.get("position") or 0, i.get("media_id") or 0))


JUDGMENT_TOUCHES = ("era", "area", "area_seen", "evidence", "flags", "panels", "verdict") + tuple(
    "j_" + d for d in ll.SCORE_DIMS)


def human_examples(directory, items, exclude, limit=EXAMPLES_MAX) -> list:
    """The Human's labels to show as worked examples: labels whose description they wrote themselves, of
    photos outside the listing ``exclude`` ((batch, listing_id)): [(item, human label)]. Labels in which the
    Human set judgments themselves (a score, the era, the area...) come first, newest first, since those are
    the skills the reader most needs to learn; then the others, oldest first."""
    by_key = {i["key"]: i for i in items}
    first = {}
    for rec in ll.label_history(directory):
        first.setdefault(rec["key"], rec.get("saved_at") or "")
    judged, plain = [], []
    for key, rec in ll.latest_labels(directory).items():
        item = by_key.get(key)
        human = rec.get("human") or {}
        if item is None or (item.get("batch"), item.get("listing_id")) == tuple(exclude):
            continue
        touched = set(human.get("touched") or [])
        if human.get("unusable") or "description" not in touched:
            continue
        if not (human.get("description") or "").strip() or not (item.get("image") or {}).get("local"):
            continue
        (judged if touched & set(JUDGMENT_TOUCHES) else plain).append((rec.get("saved_at") or "", first.get(key, ""),
                                                                        item, human))
    judged.sort(key=lambda x: x[0], reverse=True)
    plain.sort(key=lambda x: x[1])
    return [(item, human) for _s, _f, item, human in judged + plain][:limit]


def example_parts(examples) -> list:
    parts = [("text", EXAMPLES_INTRO)]
    for n, (item, human) in enumerate(examples, 1):
        data, mime = small_bytes(item["image"]["local"])
        parts += [("text", "EXAMPLE %d" % n), ("image", data, mime),
                  ("text", json.dumps(example_shown(human), ensure_ascii=False))]
    return parts


EXAMPLES_INTRO = ("WORKED EXAMPLES: photos from OTHER listings, labeled by the Human in the photo lab. The Human "
                  "writes mostly in Chinese. Learn what they look at, how firmly they judge and how they write; "
                  "their words are not about the listing you are reading.")


def example_shown(human) -> dict:
    """What an example shows of the Human's label. Only what they set themselves is presented as theirs (the
    lab records it in ``touched``): their words and notes always; the class and rooms marked as kept from the
    pre-fill when they did not change them; answers and judgments only when they set them. A pre-filled value
    they saved unchanged was an earlier reader's, not the Human's (review finding, 2026-10-21)."""
    touched = set(human.get("touched") or [])
    mine, kept = {}, {}
    (mine if "class" in touched else kept)["photo_class"] = human.get("photo_class")
    (mine if "room" in touched or "class" in touched else kept)["rooms"] = ll.human_rooms(human)
    answers = {q: v for q, v in (human.get("answers") or {}).items() if "q_" + q in touched}
    if answers:
        mine["answers"] = answers
    j = human.get("judgments") or {}
    scores = {d: s for d, s in (j.get("scores") or {}).items()
              if "j_" + d in touched and isinstance(s, dict) and s.get("score")}
    if scores:
        mine["scores"] = scores
    for field, touch in (("era", "era"), ("area_m2", "area"), ("area_seen_m2", "area_seen"), ("area_basis", "area"),
                         ("evidence", "evidence"), ("flags", "flags")):
        if touch in touched and j.get(field) not in (None, "", [], {}):
            mine[field] = j[field]
    if "panels" in touched and human.get("panels"):
        mine["panels"] = human["panels"]
    # what the Human typed beside a judgment is always theirs (the boxes are never pre-filled), touched or not
    typed = {"score notes": {d: s.get("note") for d, s in (j.get("scores") or {}).items()
                             if isinstance(s, dict) and str(s.get("note") or "").strip()},
             "era cue": (j.get("era") or {}).get("cue") if isinstance(j.get("era"), dict) else None,
             "area basis": j.get("area_basis")}
    typed = {k: v for k, v in typed.items() if v}
    if typed:
        mine["notes on judgments"] = typed
    shown = {"description (the Human's own words)": human.get("description"), "set by the Human": mine}
    if kept:
        shown["kept as pre-filled by an earlier reader (the Human did not change it)"] = kept
    notes = {k: v for k, v in (human.get("notes") or {}).items() if v}
    if notes:
        shown["the Human's notes"] = notes
    if human.get("note"):
        shown["the Human's note"] = human["note"]
    if "verdict" in touched and human.get("verdict"):
        shown["the Human's verdict"] = human["verdict"]
    return shown


def listing_parts(litems) -> list:
    first = litems[0]
    lst = first.get("listing") or {}
    beds = lst.get("bedrooms")
    facts = ["THE LISTING TO READ (lab listing %s:%s): %s%s." % (
        first.get("batch"), first.get("listing_id"), lst.get("address") or "address unknown",
        ", " + lst["neighborhood"] if lst.get("neighborhood") else "")]
    if beds is not None:
        facts.append("Bedrooms: %s%s." % (beds, " (a studio)" if beds == 0 else ""))
    if lst.get("rent"):
        facts.append("Rent: $%s a month." % lst["rent"])
    facts.append("The gallery has %d photos; you get the %d the lab samples, numbered PHOTO 1 to PHOTO %d." % (
        len(lst.get("photos") or []) or len(litems), len(litems), len(litems)))
    if (lst.get("description") or "").strip():
        facts.append("The broker's text (context to cross-check, never in place of the photos):\n<<<\n%s\n>>>"
                     % lst["description"].strip())
    parts = [("text", "\n".join(facts))]
    for n, item in enumerate(litems, 1):
        data, mime = photo_bytes(item["image"]["local"])
        parts += [("text", "PHOTO %d" % n), ("image", data, mime)]
    return parts


# --------------------------------------------------------------------------- #
#  Providers (one turn each; the loop is shared)                               #
# --------------------------------------------------------------------------- #
class Turn:
    def __init__(self, calls, stop, usage):
        self.calls = calls          # [(call_id, tool name, input dict or None when unparseable)]
        self.stop = stop            # tool_use | end | refusal | max_tokens | error
        self.usage = usage          # {in, out, cache_write, cache_read}


class AnthropicReader:
    provider = "anthropic"

    def __init__(self, model, client=None):
        self.model = model
        self.client = client
        self.messages = []
        self.system = None
        self.tools = [
            {"name": "zoom", "description": ZOOM_DESC, "input_schema": ZOOM_SCHEMA, "strict": True},
            # not strict: Anthropic refuses this schema in strict mode ("the compiled grammar is too large"); the
            # submission is checked here instead, and an incomplete one is sent back once (``incomplete``)
            {"name": "submit_reading", "description": SUBMIT_DESC, "input_schema": submit_schema()}]

    def _client(self):
        if self.client is None:
            import anthropic

            key = os.environ.get("NEST_ANTHROPIC_API_KEY", "").strip()
            if not (key or os.environ.get("ANTHROPIC_API_KEY", "").strip()
                    or os.environ.get("ANTHROPIC_AUTH_TOKEN", "").strip()):
                # the SDK would only fail when the request is built, inside send(): stop before any send line
                raise RuntimeError("no Anthropic credentials (NEST_ANTHROPIC_API_KEY or ANTHROPIC_API_KEY)")
            # without a Nest key the SDK resolves its own credentials (ANTHROPIC_API_KEY): the Human's choice
            # max_retries=0: an SDK retry would be a second billed attempt the cap never saw (review C3)
            self.client = anthropic.Anthropic(api_key=key, timeout=1800.0, max_retries=0) if key else \
                anthropic.Anthropic(timeout=1800.0, max_retries=0)
        return self.client

    @staticmethod
    def _content(parts, cache_last=False):
        out = []
        for p in parts:
            if p[0] == "text":
                out.append({"type": "text", "text": p[1]})
            else:
                out.append({"type": "image", "source": {"type": "base64", "media_type": p[2],
                                                        "data": base64.b64encode(p[1]).decode("ascii")}})
        if cache_last and out:
            out[-1]["cache_control"] = {"type": "ephemeral"}
        return out

    def start(self, system, example_parts_, listing_parts_):
        self.system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        content = self._content(example_parts_, cache_last=True) + self._content(listing_parts_, cache_last=True)
        self.messages = [{"role": "user", "content": content}]

    def send(self, max_out, final=False):
        with self._client().messages.stream(
                model=self.model, max_tokens=max_out, system=self.system, tools=self.tools,
                messages=self.messages, thinking={"type": "adaptive"},
                output_config={"effort": EFFORT}) as stream:
            msg = stream.get_final_message()
        self.messages.append({"role": "assistant", "content": msg.content})
        u = msg.usage
        usage = {"in": u.input_tokens or 0, "out": u.output_tokens or 0,
                 "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
                 "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0}
        calls = [(b.id, b.name, b.input if isinstance(b.input, dict) else None)
                 for b in msg.content if b.type == "tool_use"]
        stop = {"tool_use": "tool_use", "end_turn": "end", "refusal": "refusal",
                "max_tokens": "max_tokens"}.get(msg.stop_reason, "end")
        return Turn(calls, stop, usage)

    def force_submit(self):
        """Claude cannot be forced to call a tool: it is told, at the end of the request about to be sent."""
        last = self.messages[-1]
        if last.get("role") == "user" and isinstance(last.get("content"), list):
            last["content"].append({"type": "text", "text": "Do not zoom: call submit_reading now with the full "
                                                            "reading of every photo."})

    def reply(self, results, nudge=None):
        """``results``: [(call_id, text, image parts or [], is_error)], all in ONE user message (parallel calls)."""
        content = []
        for call_id, text, images, is_error in results:
            block = {"type": "tool_result", "tool_use_id": call_id,
                     "content": self._content([("text", text)] + list(images))}
            if is_error:
                block["is_error"] = True
            content.append(block)
        if nudge:
            content.append({"type": "text", "text": nudge})
        self.messages.append({"role": "user", "content": content})


class OpenAIReader:
    provider = "openai"

    def __init__(self, model, client=None):
        self.model = model
        self.client = client
        self.input = []
        self.instructions = None
        self.tools = [
            {"type": "function", "name": "zoom", "description": ZOOM_DESC, "parameters": ZOOM_SCHEMA, "strict": True},
            {"type": "function", "name": "submit_reading", "description": SUBMIT_DESC, "parameters": submit_schema(),
             "strict": True}]

    def _client(self):
        if self.client is None:
            from openai import OpenAI

            from ..config import get_secret

            key = get_secret("openai_api_key")
            if not key:
                raise RuntimeError("no OpenAI key (NEST_OPENAI_API_KEY)")
            # no retries (each attempt must pass the cap); a 32k-token reply takes ~11 minutes at the pilot's pace
            self.client = OpenAI(api_key=key, timeout=1800.0, max_retries=0)
        return self.client

    @staticmethod
    def _content(parts):
        out = []
        for p in parts:
            if p[0] == "text":
                out.append({"type": "input_text", "text": p[1]})
            else:
                out.append({"type": "input_image", "detail": "high",
                            "image_url": "data:%s;base64,%s" % (p[2], base64.b64encode(p[1]).decode("ascii"))})
        return out

    def start(self, system, example_parts_, listing_parts_):
        self.instructions = system
        self.input = [{"role": "user", "content": self._content(example_parts_ + listing_parts_)}]

    def send(self, max_out, final=False):
        resp = self._client().responses.create(
            model=self.model, instructions=self.instructions, input=self.input, tools=self.tools,
            tool_choice={"type": "function", "name": "submit_reading"} if final else "auto",
            reasoning={"effort": EFFORT}, max_output_tokens=max_out, store=False,
            include=["reasoning.encrypted_content"])
        self.input += [o.model_dump(exclude_none=True) for o in resp.output]
        u = resp.usage
        cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
        usage = {"in": (u.input_tokens or 0) - cached, "out": u.output_tokens or 0, "cache_write": 0,
                 "cache_read": cached}
        calls = []
        refused = False
        for o in resp.output:
            if o.type == "function_call":
                try:
                    args = json.loads(o.arguments or "")
                except ValueError:
                    args = None
                calls.append((o.call_id, o.name, args if isinstance(args, dict) else None))
            elif o.type == "message":
                refused = refused or any(getattr(c, "type", "") == "refusal" for c in (o.content or []))
        if resp.status == "incomplete":
            stop = "max_tokens"
        elif calls:
            stop = "tool_use"
        else:
            stop = "refusal" if refused else "end"
        return Turn(calls, stop, usage)

    def force_submit(self):
        """The request about to be sent forces submit_reading (``final``): nothing to add."""

    def reply(self, results, nudge=None):
        images = []
        for call_id, text, imgs, is_error in results:
            note = ("ERROR: " if is_error else "") + text + (" (the image follows in the next message)" if imgs else "")
            self.input.append({"type": "function_call_output", "call_id": call_id, "output": note})
            images += [("text", text)] + list(imgs) if imgs else []
        extra = images + ([("text", nudge)] if nudge else [])
        if extra:
            self.input.append({"role": "user", "content": self._content(extra)})


def make_reader(model, client=None):
    spec = READERS.get(model)
    if spec is None:
        raise ValueError("unknown reader model %r (known: %s)" % (model, ", ".join(READERS)))
    return (AnthropicReader if spec["provider"] == "anthropic" else OpenAIReader)(model, client)


# --------------------------------------------------------------------------- #
#  Costs and the log                                                           #
# --------------------------------------------------------------------------- #
def cost(model, usage) -> float:
    r = READERS[model]
    return round((usage.get("in", 0) * r["in"] + usage.get("out", 0) * r["out"]
                  + usage.get("cache_write", 0) * r["cache_write"] + usage.get("cache_read", 0) * r["cache_read"])
                 / 1e6, 6)


def max_out(model, n_photos) -> int:
    """The output allowance of one call: a base and a share per photo, never above the model's ceiling."""
    return min(READERS[model]["max_out"], OUT_BASE + OUT_PER_PHOTO * n_photos)


def worst_case(model, est_in, out_tokens=None) -> float:
    """The most a call can cost: every input token at the full input rate (cache writes at their rate) and
    the whole output allowance."""
    r = READERS[model]
    out_tokens = r["max_out"] if out_tokens is None else out_tokens
    return round((est_in * max(r["in"], r["cache_write"]) + out_tokens * r["out"]) / 1e6, 6)


class Budget:
    def __init__(self, cap):
        self.cap = float(cap)
        self.spent = 0.0

    def check(self, worst):
        if self.spent + worst > self.cap:
            raise SpendCapReached("spent $%.2f; the next call could cost up to $%.2f; the cap is $%.2f"
                                  % (self.spent, worst, self.cap))


def stamp() -> str:
    """A UTC time to the microsecond, strictly increasing: a reveal and a reading are always ordered."""
    return ll.now_stamp()


def _append(directory, name, rec):
    directory = Path(directory)
    ll.refuse_data_dir(directory)
    with open(directory / name, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def _lines(directory, name) -> list:
    path = Path(directory) / name
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    return out


# --------------------------------------------------------------------------- #
#  Reading one listing                                                         #
# --------------------------------------------------------------------------- #
def _scores(raw) -> dict:
    """{dim: {score, note}} from the submission's scores object (or a list of {dim, score, note})."""
    if isinstance(raw, list):
        return {s.get("dim"): s for s in raw if isinstance(s, dict)}
    return {d: s for d, s in raw.items() if isinstance(s, dict)} if isinstance(raw, dict) else {}


def to_label(item, p) -> dict:
    """One photo of a submission -> a lab label (validated like Claude's labels), with the answers' cues."""
    p = p if isinstance(p, dict) else {}
    answers = {a.get("question"): a.get("value") for a in p.get("answers") or [] if isinstance(a, dict)}
    raw = {"photo_class": p.get("photo_class"), "rooms": p.get("rooms") or [], "answers": answers,
           "description": p.get("description"), "description_zh": p.get("description_zh"),
           "judgments": {"scores": _scores(p.get("scores")),
                         "era": {"value": p.get("era"), "cue": p.get("era_cue")}, "area_m2": p.get("area_m2"),
                         "area_seen_m2": p.get("area_seen_m2"),
                         "area_basis": p.get("area_basis"), "evidence": p.get("evidence"), "flags": p.get("flags"),
                         "verdict": p.get("verdict"), "verdict_zh": p.get("verdict_zh")},
           "panels": p.get("panels") or [], "note": p.get("note")}
    label = ll.clean_claude_label(item, raw)
    label["cues"] = {a.get("question"): ll._clean(a.get("cue"), ll.NOTE_TEXT_MAX) for a in p.get("answers") or []
                     if isinstance(a, dict) and a.get("question") in label["answers"]}
    return label


def to_summary(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    era = raw.get("building_era") if raw.get("building_era") in ll.ERAS else "unknown"
    out = ll.clean_listing_summary({"total_area_m2": raw.get("total_area_m2"), "area_basis": raw.get("area_basis"),
                                    "building_era": era, "finish": raw.get("finish"), "light": raw.get("light"),
                                    "verdict": raw.get("verdict"), "verdict_zh": raw.get("verdict_zh")})
    out["era_text"] = ll._clean(raw.get("era_cue"), ll.NOTE_TEXT_MAX)
    return out


def _photo_map(submission, n_photos):
    """({n: the first entry for PHOTO n}, {duplicated n}, [problems with entries that name no valid photo])."""
    photos = submission.get("photos") if isinstance(submission, dict) else None
    if not isinstance(photos, list):
        return {}, set(), ["photos must be a list of photo readings"]
    by_n, dupes, bad = {}, set(), []
    for p in photos:
        if not isinstance(p, dict):
            bad.append("a photo entry is not an object")
            continue
        n = p.get("photo")
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= n_photos:
            bad.append("photo number %r is not one of 1-%d" % (n, n_photos))
            continue
        if n in by_n:
            dupes.add(n)
            continue
        by_n[n] = p                                         # the first copy: the one checked and saved
    return by_n, dupes, bad


def photo_problems(p, n) -> list:
    """What one photo entry lacks to be saved as a reading: a valid class, a description and every score."""
    if not isinstance(p, dict):
        return ["PHOTO %d is not an object" % n]
    out = []
    if p.get("photo_class") not in qa.CLASSES:
        out.append("PHOTO %d has no valid photo_class" % n)
    sc = p.get("scores") if isinstance(p.get("scores"), dict) else {}
    miss = [d for d in ll.SCORE_DIMS if not isinstance(sc.get(d), dict) or isinstance(sc[d].get("score"), bool)
            or not isinstance(sc[d].get("score"), int)]
    if miss:
        out.append("PHOTO %d has no score for %s" % (n, ", ".join(miss)))
    if not str(p.get("description") or "").strip():
        out.append("PHOTO %d has no description" % n)
    return out


def incomplete(submission, n_photos) -> list:
    """What a submission leaves out: photos, classes, descriptions, score dimensions, the listing part ([] when
    complete). The first copy of a duplicated photo is the one checked, as it is the one saved."""
    if not isinstance(submission, dict):
        return ["the submission is not an object"]
    by_n, dupes, out = _photo_map(submission, n_photos)
    for n in range(1, n_photos + 1):
        if n not in by_n:
            out.append("PHOTO %d is missing" % n)
            continue
        if n in dupes:
            out.append("PHOTO %d appears more than once" % n)
        out += photo_problems(by_n[n], n)
    if not isinstance(submission.get("listing"), dict):
        out.append("the listing part is missing")
    return out


def _vocab(out, where, value, allowed):
    if isinstance(value, (list, dict)) or value not in allowed:
        out.append("%s: %r is not one of %s" % (where, value, ", ".join(map(str, allowed))))


def _strings(out, where, value):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        out.append("%s must be a list of strings" % where)
        return []
    return value


def _area_ok(out, where, value, field="area_m2") -> bool:
    """Whether ``value`` is [] or a [low, high] range in m2; a problem names the field it is about (patrol
    2026-11-23: area_seen_m2's problem said area_m2, so a fix could land on the wrong field)."""
    ok = isinstance(value, list) and (value == [] or (len(value) == 2 and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in value) and value[0] <= value[1]))
    if not ok:
        out.append("%s: %s must be [] or [low, high] in square metres" % (where, field))
    return ok


def _area_conflict(p, n) -> list:
    """The part a photo shows cannot be larger than its whole room (D32): a problem only for a clear
    contradiction (the part's low end above the room's high end), and only between two well-formed ranges."""
    if not isinstance(p, dict):
        return []
    whole, seen = p.get("area_m2"), p.get("area_seen_m2")
    if not (_area_ok([], "", whole) and _area_ok([], "", seen) and whole and seen) or seen[0] <= whole[1]:
        return []
    return ["PHOTO %d: area_seen_m2 %s starts above the whole room's area_m2 %s: the part shown is never larger "
            "than the room" % (n, seen, whole)]


def area_conflicts(submission, n_photos) -> list:
    """``_area_conflict`` for every photo of a submission (the API reader sends these back too, as cc-check
    reports them; patrol 2026-11-24)."""
    if not isinstance(submission, dict):
        return []
    by_n, _dupes, _bad = _photo_map(submission, n_photos)
    return [pr for n, p in sorted(by_n.items()) for pr in _area_conflict(p, n)]


def _text_ok(out, where, value):
    if not isinstance(value, str) or not value.strip():
        out.append("%s is empty" % where)


def _photo_extra(p, n) -> list:
    """One photo's problems beyond ``photo_problems``: every value the cleaning would drop or change."""
    out = []
    where = "PHOTO %d" % n
    cls = p.get("photo_class")
    allowed = ll._rooms(cls) if isinstance(cls, str) and cls in qa.CLASSES else ()
    rooms = _strings(out, where + " rooms", p.get("rooms"))
    if allowed:
        if not rooms:
            out.append("%s: a %s photo names its room(s), one or more of %s" % (where, cls, ", ".join(allowed)))
        for r in rooms:
            _vocab(out, where + " room", r, allowed)
    elif rooms:
        out.append("%s: a %s photo has no rooms: rooms must be []" % (where, cls))
    asked = set(ll.asked_questions(cls, [r for r in rooms if r in allowed])) if allowed or cls in qa.CLASSES else set()
    answers = p.get("answers")
    if not isinstance(answers, list):
        out.append(where + ": answers must be a list")
        answers = []
    for a_ in answers:
        if not isinstance(a_, dict):
            out.append(where + ": an answer is not an object")
            continue
        q, v = a_.get("question"), a_.get("value")
        if not isinstance(q, str) or q not in qa.QUESTIONS:
            out.append("%s: %r is not a question" % (where, q))
        elif q not in asked:
            out.append("%s: %s is not asked for this class and these rooms: leave it out" % (where, q))
        elif not isinstance(v, str) or (v != ll.SKIP and v not in qa.QUESTIONS[q][0]):
            out.append("%s: %r is not an answer to %s (one of %s, or skip)" % (where, v, q, ", ".join(qa.QUESTIONS[q][0])))
    sc = p.get("scores")
    for dim, s_ in (sc.items() if isinstance(sc, dict) else ()):
        _vocab(out, where + " score dimension", dim, tuple(ll.SCORE_DIMS))
        if isinstance(s_, dict) and (isinstance(s_.get("score"), bool) or s_.get("score") not in (0, 1, 2, 3, 4, 5)):
            out.append("%s %s: score must be an integer 0-5" % (where, dim))
    _vocab(out, where + " era", p.get("era"), ll.ERAS)
    _vocab(out, where + " evidence", p.get("evidence"), ll.EVIDENCE)
    for f in _strings(out, where + " flags", p.get("flags")):
        _vocab(out, where + " flag", f, ll.FLAGS)
    _area_ok(out, where, p.get("area_m2"))
    _area_ok(out, where, p.get("area_seen_m2"), "area_seen_m2")
    out += _area_conflict(p, n)                 # only between two well-formed ranges
    panels = p.get("panels")
    if not isinstance(panels, list):
        out.append(where + ": panels must be a list")
        panels = []
    for k, pn in enumerate(panels, 1):
        pw = "%s panel %d" % (where, k)
        if not isinstance(pn, dict):
            out.append(pw + " is not an object")
            continue
        pc = pn.get("photo_class")
        _vocab(out, pw + " class", pc, qa.CLASSES)
        proom = ll._rooms(pc) if isinstance(pc, str) and pc in qa.CLASSES else ()
        for r in _strings(out, pw + " rooms", pn.get("rooms")):
            if r not in proom:
                out.append("%s: %r is not a room of %s" % (pw, r, pc))
        _area_ok(out, pw, pn.get("area_m2"))
    for field in ("description_zh", "verdict", "verdict_zh"):
        _text_ok(out, "%s %s" % (where, field), p.get(field))
    return out


def photo_check(p, n) -> list:
    """Everything wrong with one photo's reading ([] when it can be saved exactly as written)."""
    if not isinstance(p, dict):
        return ["PHOTO %d is not an object" % n]
    return photo_problems(p, n) + _photo_extra(p, n)


def check_submission(submission, n_photos) -> list:
    """Every way a submission breaks the submit_reading schema or the lab's own rules ([] when it is clean): what
    ``incomplete`` finds, plus every value the cleaning would drop or change: a class without its rooms, a room
    of another class, an answer to a question not asked for those rooms or not one of its options, a panel room
    of another class, a malformed area. Never raises (a strict schema cannot be enforced outside an API call)."""
    out = incomplete(submission, n_photos)
    if not isinstance(submission, dict):
        return out
    by_n, _dupes, _bad = _photo_map(submission, n_photos)
    for n, p in sorted(by_n.items()):
        out += _photo_extra(p, n)
    lst = submission.get("listing")
    if isinstance(lst, dict):
        _vocab(out, "listing building_era", lst.get("building_era"), ll.ERAS)
        _area_ok(out, "listing total", lst.get("total_area_m2"), "total_area_m2")
        for k in ("finish", "light"):
            if isinstance(lst.get(k), bool) or lst.get(k) not in (0, 1, 2, 3, 4, 5):
                out.append("listing %s must be an integer 0-5" % k)
        for k in ("verdict", "verdict_zh"):
            _text_ok(out, "listing " + k, lst.get(k))
    return out


_CJK_RE = re.compile("[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")


def _text_tokens(text) -> int:
    """A generous token count: a CJK character can be a token or more, other text about 3 characters a token."""
    cjk = len(_CJK_RE.findall(text or ""))
    return int(cjk * 1.5) + (len(text or "") - cjk) // 3 + 1


def _estimate_in(parts) -> int:
    return sum(TOKENS_PER_PHOTO if p[0] == "image" else _text_tokens(p[1]) for p in parts)


def _free_failure(e) -> bool:
    """A failure that cannot have been billed: the API answered with an error status (the request was refused
    before any generation), or the connection was never made. A timeout, a dropped stream or an error inside a
    stream that had started may have been billed."""
    code = getattr(e, "status_code", None)
    if isinstance(code, int) and code >= 400:
        return True
    if isinstance(e, TypeError) and "authentication" in str(e).lower():
        return True                     # the SDK refused to build the request: nothing left the machine
    cause = e.__cause__ or e.__context__
    return type(e).__name__ == "APIConnectionError" and type(cause).__name__ in ("ConnectError", "ConnectTimeout")


def read_listing(directory, items, batch, listing_id, model, *, run, budget, client=None, log=print,
                 zoom_rounds=ZOOM_ROUNDS) -> dict:
    """Read one listing with ``model``; write its labels and summary to the lab directory. Returns a summary
    of the attempt ({status, photos, missing, rounds, crops, cost, incomplete}). Raises SpendCapReached
    before a call that could pass the cap (nothing is sent then).

    A submission that leaves something out is sent back once; the best one seen is kept, and saved with what
    it still lacks (status ``kept_incomplete``) when no complete one follows, whatever ends the conversation:
    the cap, an error, or the run being stopped (then the call in flight is logged as interrupted)."""
    litems = [i for i in listing_items(items, batch, listing_id) if (i.get("image") or {}).get("local")]
    if not litems:
        return {"status": "no_photos", "photos": 0, "cost": 0.0}
    reader = make_reader(model, client)
    reader._client()                    # a missing key stops here: nothing sent, nothing logged (review r2 C13)
    examples = human_examples(directory, items, (batch, listing_id))
    system = system_text(worked=not human_labeled(directory, items, batch, listing_id))
    ex_parts, li_parts = example_parts(examples), listing_parts(litems)
    reader.start(system, ex_parts, li_parts)
    allowance = max_out(model, len(litems))
    est_in = (_text_tokens(system) + _estimate_in(li_parts) + len(examples) * TOKENS_PER_EXAMPLE
              + _estimate_in([p for p in ex_parts if p[0] == "text"]) + _text_tokens(json.dumps(reader.tools)) + 2000)
    spent, rounds, crops, zooms = 0.0, 0, 0, []
    base = {"run": run, "reader": model, "provider": READERS[model]["provider"], "batch": batch,
            "listing_id": listing_id}
    held, held_problems, status = None, None, "no_submission"
    nudged = sent_back = forced = False
    inflight = None                     # (uid, worst) of the call being made

    def keep(sub, problems):
        nonlocal held, held_problems
        if isinstance(sub, dict) and (held is None or len(problems) < len(held_problems)):
            held, held_problems = sub, problems

    try:
        while rounds <= zoom_rounds + 2:    # zoom rounds, one to submit, one nudge or send-back: then it stops
            final = forced or rounds >= zoom_rounds
            worst = worst_case(model, est_in, allowance)
            if not final:
                # a zoom round is worth paying only with room for the submission after it; otherwise this round
                # submits, so the cap never strands paid zoom rounds (review C4, r2 C12). Claude cannot be forced
                # (it may zoom or answer in text once more): its zoom round also keeps room for that extra call,
                # reserved here, before anything of the listing is paid (review r3 C10, r4 C1)
                after_in = est_in + allowance + 4000 + CROPS_PER_ROUND * TOKENS_PER_CROP
                after = worst_case(model, after_in, allowance)
                if reader.provider == "anthropic":
                    after += worst_case(model, after_in + allowance + 5000, allowance)
                if budget.spent + worst + after > budget.cap and budget.spent + worst <= budget.cap:
                    final = forced = True
                    reader.force_submit()
                    if reader.provider == "anthropic" and rounds == 0:
                        # nothing paid yet: start only with room for the told submission and one more call
                        budget.check(worst + worst_case(model, est_in + allowance + 5000, allowance))
            budget.check(worst)
            uid = secrets.token_hex(6)
            _append(directory, CALLS_FILE, dict(base, event="send", at=ll.now_iso(), uid=uid, round=rounds,
                                                final=final, photos=len(litems), examples=len(examples),
                                                worst_usd=worst,
                                                **({"example_keys": [i["key"] for i, _h in examples]}
                                                   if rounds == 0 else {})))
            inflight = (uid, worst)
            try:
                turn = reader.send(allowance, final=final)
            except Exception as e:
                # refused or never connected: nothing billed. Otherwise it may have been: its worst case is charged
                charge = 0.0 if _free_failure(e) else worst
                inflight = None
                budget.spent += charge
                spent += charge
                _append(directory, CALLS_FILE, dict(base, event="error", at=ll.now_iso(), uid=uid, round=rounds,
                                                    error="%s: %s" % (type(e).__name__, str(e)[:300]),
                                                    status_code=getattr(e, "status_code", None), cost_usd_max=charge,
                                                    cost_known=charge == 0.0))
                status = "error"
                break
            inflight = None
            c = cost(model, turn.usage)
            budget.spent += c
            spent += c
            _append(directory, CALLS_FILE, dict(base, event="done", at=ll.now_iso(), uid=uid, round=rounds,
                                                stop=turn.stop, usage=turn.usage, cost_usd=c,
                                                tool_calls=[n for _, n, _ in turn.calls]))
            log("  %s %s:%s round %d: %s, %s calls, $%.3f" % (model, batch, listing_id, rounds, turn.stop,
                                                             len(turn.calls), c))
            rounds += 1
            # the next request resends this turn's output too (thinking, reasoning, the tool input) (review C5)
            est_in = sum(turn.usage.values()) + 4000
            submit = [cl for cl in turn.calls if cl[1] == "submit_reading"]
            if submit:
                sub = submit[-1][2]
                problems = incomplete(sub, len(litems)) + area_conflicts(sub, len(litems))
                cut = turn.stop == "max_tokens"
                if cut:
                    problems = problems + ["the reading was cut off at the output limit"]
                # the model's words are on disk the moment they arrive: a killed process loses nothing (r3 C5)
                _append(directory, CALLS_FILE, dict(base, event="submission", at=ll.now_iso(), uid=uid,
                                                    round=rounds - 1, problems=problems, submission=sub))
                keep(sub, problems)
                if not problems:
                    status = "ok"
                    break
                if sent_back or rounds > zoom_rounds + 1:   # sent back once already, or no turn left to reply
                    break
                sent_back = True
                why = ("Your reading was cut off at the output limit: keep every note and description short, "
                       "and submit the whole reading again. " if cut else "")
                reader.reply([(cid, why + "Not accepted: %s. Call submit_reading again with the complete "
                                     "reading of every photo." % "; ".join(problems[:12]) if cid == submit[-1][0]
                               else "not run: the reading was submitted", [], True) for cid, _n, _a in turn.calls])
                est_in += 1000
                continue
            if turn.stop in ("refusal", "max_tokens"):
                status = turn.stop
                break
            if not turn.calls:
                if nudged:
                    break
                nudged = True
                reader.reply([], nudge="Call submit_reading now with the full reading of every photo.")
                continue
            results = []
            for call_id, name, args in turn.calls:
                if name != "zoom" or not isinstance(args, dict):
                    results.append((call_id, "unknown tool or malformed input", [], True))
                    continue
                if final or crops >= CROPS_PER_ROUND * zoom_rounds or \
                        sum(1 for r in results if r[2]) >= CROPS_PER_ROUND:
                    results.append((call_id, "no more zooming: submit the reading now", [], True))
                    continue
                try:
                    n = int(args.get("photo"))
                    item = litems[n - 1] if 1 <= n <= len(litems) else None
                    if item is None:
                        raise ValueError("there is no PHOTO %s" % args.get("photo"))
                    data, used = crop(item["image"]["local"], args.get("box") or [])
                except (TypeError, ValueError) as e:
                    results.append((call_id, str(e), [], True))
                    continue
                crops += 1
                zooms.append({"photo": n, "media_id": item.get("media_id"), "box": used,
                              "why": ll._clean(args.get("why"), 300)})
                results.append((call_id, "PHOTO %d, region %s" % (n, used), [("image", data, "image/jpeg")], False))
                est_in += TOKENS_PER_CROP
            nudge = None
            if rounds >= zoom_rounds:
                nudge = "That was the last zoom round. Call submit_reading now with the full reading of every photo."
            reader.reply(results, nudge=nudge)
    except BaseException:
        # the cap, or the run stopped (Ctrl+C, a closed terminal): the call in flight may still be billed, and a
        # paid reading already held is never lost (review C1, r2 C10)
        if inflight is not None:
            budget.spent += inflight[1]
            spent += inflight[1]
            _append(directory, CALLS_FILE, dict(base, event="interrupted", at=ll.now_iso(), uid=inflight[0],
                                                round=rounds, cost_usd_max=inflight[1], cost_known=False))
        if held is not None:
            _save_reading(directory, litems, batch, listing_id, model, run, held, held_problems, "kept_incomplete",
                          zooms, rounds, crops, spent, examples)
        raise
    out = {"status": status, "photos": len(litems), "rounds": rounds, "crops": crops, "cost": round(spent, 4),
           "examples": len(examples), "missing": [], "incomplete": []}
    if held is not None:
        out["status"] = "ok" if status == "ok" else "kept_incomplete"
        out["incomplete"] = held_problems
        out["missing"] = _save_reading(directory, litems, batch, listing_id, model, run, held, held_problems,
                                       out["status"], zooms, rounds, crops, spent, examples)
    return out


def _save_reading(directory, litems, batch, listing_id, model, run, submission, problems, status, zooms, rounds,
                  crops, spent, examples) -> list:
    """Write a submission: the listing line first (with the model's own words, I2), then one line per photo the
    model finished (a valid class, a description, every score); a photo it did not finish is listed as missing,
    its raw words kept in the listing line (review r2 C11). Returns the keys of the photos not saved."""
    by_n, _dupes, _bad = _photo_map(submission, len(litems))
    labels, missing = {}, []
    for n, item in enumerate(litems, 1):
        if n not in by_n or photo_problems(by_n[n], n):
            missing.append(item["key"])
            continue
        try:
            labels[n] = to_label(item, by_n[n])
        except Exception:                                   # the raw words are in the listing line
            missing.append(item["key"])
    at = stamp()
    try:
        summary = to_summary(submission.get("listing"))
    except Exception as e:                                  # the raw submission is kept even so
        summary = to_summary({})
        problems = list(problems) + ["the listing part could not be read: %s" % e]
    _append(directory, LISTINGS_FILE, {
        "key": "%s:listing:%s" % (batch, listing_id), "batch": batch, "listing_id": listing_id,
        "labeled_at": at, "reader": model, "provider": READERS[model]["provider"], "run": run, "status": status,
        "summary": summary, "rounds": rounds, "crops": crops, "cost_usd": round(spent, 4), "photos": len(litems),
        "missing": missing, "examples": len(examples), "example_keys": [i["key"] for i, _h in examples],
        "incomplete": problems, "submission": submission})
    for n, item in enumerate(litems, 1):
        if n in labels:
            _append(directory, LABELS_FILE, {
                "key": item["key"], "batch": batch, "media_id": item.get("media_id"), "listing_id": listing_id,
                "labeled_at": at, "reader": model, "provider": READERS[model]["provider"], "run": run,
                "status": status, "label": labels[n], "zooms": [z for z in zooms if z["photo"] == n]})
    return missing


def plan(items, listings, models, examples_per_call=EXAMPLES_MAX) -> dict:
    """What a run would send, and a rough cost range per model (no call)."""
    photos = sum(len(listing_items(items, b, l)) for b, l in listings)
    sys_tokens = len(system_text()) // 3
    out = {"listings": len(listings), "photos": photos, "models": {}}
    for m in models:
        r = READERS[m]
        first_in = len(listings) * (sys_tokens + examples_per_call * TOKENS_PER_EXAMPLE) + photos * TOKENS_PER_PHOTO
        low = (first_in * r["in"] + len(listings) * 8000 * r["out"]) / 1e6
        high = (first_in * 3 * r["in"] + len(listings) * 20000 * r["out"] + photos * 2500 * r["out"]) / 1e6
        out["models"][m] = [round(low, 2), round(high, 2)]
    return out


# --------------------------------------------------------------------------- #
#  The lab's view: the newest readings, blind A / B, the Human's votes         #
# --------------------------------------------------------------------------- #
def latest_readings(directory) -> dict:
    """{photo key: {model: the newest reader label line}}."""
    out = {}
    for rec in _lines(directory, LABELS_FILE):
        if rec.get("key") and rec.get("reader") and isinstance(rec.get("label"), dict):
            out.setdefault(rec["key"], {})[rec["reader"]] = rec
    return out


def latest_reader_listings(directory) -> dict:
    """{(batch, listing_id): {model: the newest listing line}}."""
    out = {}
    for rec in _lines(directory, LISTINGS_FILE):
        if rec.get("reader") and isinstance(rec.get("summary"), dict):
            out.setdefault((rec.get("batch"), rec.get("listing_id")), {})[rec["reader"]] = rec
    return out


def _salt(directory) -> str:
    """The secret that shuffles the sides, created once: exactly one creator wins (exclusive create), and a page
    that reads the file while it is being written reads it again, so two first visits never see two salts."""
    path = Path(directory) / BLIND_FILE
    for _attempt in range(100):
        try:
            salt = json.loads(path.read_text(encoding="utf-8")).get("salt")
            if salt:
                return salt
        except FileNotFoundError:
            ll.refuse_data_dir(Path(directory))
            try:
                with open(path, "x", encoding="utf-8") as fh:
                    salt = secrets.token_hex(16)
                    fh.write(json.dumps({"salt": salt}))
                return salt
            except FileExistsError:
                pass
        except (OSError, ValueError, AttributeError):
            pass
        time.sleep(0.02)
    raise RuntimeError("the blind salt file cannot be read: %s (never re-salted: the sides would move)" % path)


def _t(stamp_text) -> str:
    """A time string in one comparable form: second-resolution stamps ('...:48Z') sort with microsecond ones."""
    s_ = str(stamp_text or "")
    return s_[:-1] + ".000000Z" if s_.endswith("Z") and "." not in s_ else s_


def blind_pair(directory, key, models, epoch=0, salt=None) -> dict:
    """{"A": model, "B": model} for two models, shuffled per photo (or listing) by a secret salt kept in the lab
    directory, so the side never tells which model wrote it; a pair written after a reveal is shuffled anew
    (``epoch``: the reveals before its oldest reading). None unless exactly two models."""
    models = sorted(models)
    if len(models) != 2:
        return None
    salt = salt or _salt(directory)
    seed = "%s|%s" % (salt, key) if not epoch else "%s|%s|%d" % (salt, key, epoch)
    flip = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 2
    return {"A": models[flip], "B": models[1 - flip]}


def reading_id(rec, salt) -> str:
    """Which reading a vote judged, as an opaque token: stable per reading, naming neither the model nor the run
    (review r2 C20)."""
    rec = rec or {}
    raw = "%s|%s|%s|%s" % (salt, rec.get("reader"), rec.get("run"), rec.get("labeled_at"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def reveal_times(directory) -> list:
    return sorted(_t(rec.get("at")) for rec in _lines(directory, VOTES_FILE) if rec.get("event") == "reveal")


class View:
    """What the blind views read, parsed once per page or tally (review r2 C22)."""

    def __init__(self, directory):
        self.directory = directory
        self.salt = _salt(directory)
        self.readings = latest_readings(directory)
        self.times = reveal_times(directory)
        self.written = {}               # {(line key, model): [every time a reading of it was written]}
        for name in (LABELS_FILE, LISTINGS_FILE):
            for rec in _lines(directory, name):
                if rec.get("key") and rec.get("reader"):
                    self.written.setdefault((rec["key"], rec["reader"]), []).append(_t(rec.get("labeled_at")))

    def pair(self, key):
        """(pair, {"A": reading, "B": reading}, {"A": id, "B": id}) for a photo, or (None, None, None)."""
        readings = self.readings.get(key) or {}
        if len(readings) != 2:
            return None, None, None
        oldest = min(_t(r.get("labeled_at")) for r in readings.values())
        epoch = sum(1 for t in self.times if t < oldest)
        pair = blind_pair(self.directory, key, list(readings), epoch=epoch, salt=self.salt)
        recs = {side: readings[pair[side]] for side in "AB"}
        return pair, recs, {side: reading_id(recs[side], self.salt) for side in "AB"}

    def revealed(self, recs) -> bool:
        """Whether this pair is shown named: one of its readings was in a pair (the other model had a reading
        of the same photo too) when the Human revealed. A reading alone at the reveal was never shown, so its
        pair formed later is blind (review r2 C17, r3 C6)."""
        recs = [r for r in recs if r]
        models = {r.get("reader") for r in recs}
        for r in recs:
            at, key = _t(r.get("labeled_at")), r.get("key")
            others = [t for m in models - {r.get("reader")} for t in self.written.get((key, m), [])]
            for t in self.times:
                if at <= t and any(o <= t for o in others):
                    return True
        return False


def current_pair(directory, key, view=None):
    return (view or View(directory)).pair(key)


def is_revealed(directory, recs, view=None) -> bool:
    """Whether a pair is shown named (see ``View.revealed``): a pair written after the reveal, or formed after it
    around a reading that was alone then, is blind, its sides shuffled anew (review C13, r2 C17, r3 C6)."""
    return (view or View(directory)).revealed(list(recs))


def revealed(directory) -> bool:
    """Whether the Human has revealed at least once."""
    return bool(reveal_times(directory))


def reveal(directory) -> None:
    _append(directory, VOTES_FILE, {"event": "reveal", "at": stamp()})


def complete(rec) -> bool:
    """Whether a reading line is a whole reading (not one the harness kept incomplete)."""
    return (rec or {}).get("status", "ok") == "ok"


def save_vote(directory, key, choice, note, pair, ids, blind, prefill_visible=False) -> dict:
    """A vote line, tied to the readings it judged (``ids``), naming the sides' models as they were then, and
    saying whether the sides were still hidden and whether the page showed Claude's pre-fill (a vote cast with
    it visible is never blind: the pre-fill can match one side, D35)."""
    if choice not in VOTE_CHOICES:
        raise ll.LabError(ll.VOTE_PICK)
    rec = {"key": key, "at": stamp(), "choice": choice, "note": ll._clean(note, ll.NOTE_MAX),
           "a": (pair or {}).get("A"), "b": (pair or {}).get("B"), "a_id": (ids or {}).get("A"),
           "b_id": (ids or {}).get("B"), "blind": bool(blind) and not prefill_visible,
           "prefill_visible": bool(prefill_visible)}
    _append(directory, VOTES_FILE, rec)
    return rec


def _judged(vote, recs, ids) -> bool:
    """Whether a vote judged these readings. A line without ids (written before they existed) judged them when it
    was cast after both were written."""
    if vote.get("a_id") or vote.get("b_id"):
        return vote.get("a_id") == ids["A"] and vote.get("b_id") == ids["B"]
    return all(_t(r.get("labeled_at")) <= _t(vote.get("at")) for r in recs.values())


def _was_blind(vote, times) -> bool:
    if "blind" in vote:
        return bool(vote["blind"])
    return not any(t <= _t(vote.get("at")) for t in times)


def latest_votes(directory) -> dict:
    out = {}
    for rec in _lines(directory, VOTES_FILE):
        if rec.get("key") and rec.get("choice") in VOTE_CHOICES:
            out[rec["key"]] = rec
    return out


def vote_for(directory, key, recs, ids):
    """(the Human's newest vote on THESE readings or None, whether an older vote judged other readings)."""
    mine, stale = None, False
    for rec in _lines(directory, VOTES_FILE):
        if rec.get("key") != key or rec.get("choice") not in VOTE_CHOICES:
            continue
        if _judged(rec, recs, ids):
            mine = rec
        else:
            stale = True
    return mine, stale and mine is None


PREFILL_EVENT = "prefill_visible"


def _prefill_rule(directory, lines):
    """Whether a vote was cast with a pre-fill on its page. A vote says so itself (``prefill_visible``, written
    since the patrol of 2026-11-23). An older vote cast after the Human's D35 marker (an ``event:
    prefill_visible`` line: from then on the lab showed Claude's pre-fill) counts as cast with it when Claude had
    labeled that photo or its listing before the vote."""
    since = min((_t(r.get("at")) for r in lines if r.get("event") == PREFILL_EVENT), default=None)
    first = {}
    for name, keyf in ((ll.CLAUDE_FILE, lambda r: r.get("key")),
                       (ll.CLAUDE_LISTINGS, lambda r: ("listing", r.get("batch"), r.get("listing_id")))):
        for r in _lines(directory, name):
            k, t = keyf(r), _t(r.get("labeled_at"))
            if k is not None and (k not in first or t < first[k]):
                first[k] = t
    listing_of = {i["key"]: ("listing", i.get("batch"), i.get("listing_id"))
                  for i in ll.load_items(directory)} if since is not None else {}

    def rule(vote) -> bool:
        if "prefill_visible" in vote:
            return bool(vote["prefill_visible"])
        at = _t(vote.get("at"))
        if since is None or at < since:
            return False
        key = vote.get("key")
        return any(first.get(k) is not None and first[k] <= at for k in (key, listing_of.get(key)))

    return rule


def tally(directory, view=None) -> dict:
    """The Human's BLIND votes on the readings shown now: per photo, the newest vote cast while its sides were
    hidden. Votes cast after the reveal ('sighted'), votes cast with Claude's pre-fill on the page
    ('with_prefill'), votes on earlier readings ('stale') and votes on a pair with an incomplete reading
    ('incomplete') are counted apart, never in the result. A model is named only for pairs already revealed
    ('hidden' counts the decided votes whose pair is not), by the names the vote recorded."""
    v = view or View(directory)
    out = {"models": {}, "both_good": 0, "both_poor": 0, "n": 0, "hidden": 0, "sighted": 0, "stale": 0,
           "incomplete": 0, "with_prefill": 0}
    blind_votes, sighted, stale, partial, prefilled = {}, set(), set(), set(), set()
    pairs = {}
    lines = _lines(directory, VOTES_FILE)
    with_prefill = _prefill_rule(directory, lines)
    for rec in lines:
        key = rec.get("key")
        if not key or rec.get("choice") not in VOTE_CHOICES:
            continue
        if key not in pairs:
            pairs[key] = v.pair(key)
        pair, recs, ids = pairs[key]
        if pair is None or not _judged(rec, recs, ids):
            stale.add(key)
            continue
        if not all(complete(r) for r in recs.values()):
            partial.add(key)
            continue
        if with_prefill(rec):                    # never blind, kept apart like a sighted vote (D35)
            prefilled.add(key)
            continue
        if not _was_blind(rec, v.times):
            sighted.add(key)
            continue
        blind_votes[key] = rec
    for key, rec in blind_votes.items():
        out["n"] += 1
        if rec["choice"] in ("both_good", "both_poor"):
            out[rec["choice"]] += 1
            continue
        pair, recs, _ids = pairs[key]
        if not v.revealed(recs.values()):
            out["hidden"] += 1
            continue
        a, b = rec.get("a") or pair["A"], rec.get("b") or pair["B"]
        win, lose = (a, b) if rec["choice"] == "A" else (b, a)
        out["models"].setdefault(win, {"won": 0, "lost": 0})["won"] += 1
        out["models"].setdefault(lose, {"won": 0, "lost": 0})["lost"] += 1
    out["sighted"] = len(sighted - set(blind_votes))
    out["with_prefill"] = len(prefilled - set(blind_votes))
    out["stale"] = len(stale - set(blind_votes))
    out["incomplete"] = len(partial)
    return out


def unrevealed_pairs(directory, view=None) -> int:
    """How many photos show a pair whose sides are still hidden."""
    v = view or View(directory)
    n = 0
    for key in v.readings:
        pair, recs, _ids = v.pair(key)
        if pair is not None and not v.revealed(recs.values()):
            n += 1
    return n


def _rooms_set(rooms) -> set:
    return {r for r in rooms or [] if r and r != qa.NO_ROOM}


def label_before(history, key, when):
    """The newest Human label of ``key`` saved before ``when`` (a label saved after a reading was shown could
    lean on it, so it is no ground truth for that reading), or None."""
    best = None
    for rec in history:
        if rec["key"] == key and _t(rec.get("saved_at")) < _t(when):
            best = rec
    return best


def compare_with_human(lab, human) -> dict:
    """One reading against one Human label, field by field: {field: [agree, compared]} for what the Human set
    themselves ('mine') and, apart, for the pre-filled values they saved unchanged ('kept': an earlier
    reader's choice, never presented as the Human's)."""
    touched = set(human.get("touched") or [])
    out = {"mine": {"class": [0, 0], "rooms": [0, 0], "answers": [0, 0]},
           "kept": {"class": [0, 0], "rooms": [0, 0], "answers": [0, 0]}}

    def count(bucket, field, ok):
        out[bucket][field][1] += 1
        out[bucket][field][0] += bool(ok)

    count("mine" if "class" in touched else "kept", "class", lab.get("photo_class") == human.get("photo_class"))
    count("mine" if touched & {"class", "room"} else "kept", "rooms",
          _rooms_set(lab.get("rooms")) == _rooms_set(ll.human_rooms(human)))
    for q, v in (human.get("answers") or {}).items():
        w = (lab.get("answers") or {}).get(q)
        if v in (None, ll.SKIP) or w in (None, ll.SKIP):
            continue
        count("mine" if "q_" + q in touched else "kept", "answers", v == w)
    return out


def truth_agreement(directory, view=None) -> dict:
    """Each model's readings against the Human's labels: per model, the photos compared and {field: [agree,
    compared]} for what the Human set themselves ('mine') and for pre-filled values they kept ('kept').

    One cut-off per photo for every model: the Human's newest label saved before ANY reading of that photo was
    written (review C15, r2 C24). A photo is compared only when both models finished it and its pair is revealed,
    so both rows cover the same photos and no blind side is named ('hidden' / 'not_compared' count the rest);
    a label the Human made over one model's own pre-fill is left out ('over_prefill': its untouched fields would
    count against that model only) (review r2 C14, C19, r3 C7, C8)."""
    v = view or View(directory)
    history = ll.label_history(directory)
    first = {}
    for rec in _lines(directory, LABELS_FILE):
        if rec.get("key"):
            at = _t(rec.get("labeled_at"))
            first[rec["key"]] = min(first.get(rec["key"], at), at)
    out = {"hidden": 0, "not_compared": 0, "over_prefill": 0}
    for key, by_model in v.readings.items():
        prior = label_before(history, key, first.get(key))
        human = (prior or {}).get("human")
        if not human or human.get("unusable"):
            continue
        pair, recs, _ids = v.pair(key)
        if pair is None or not all(complete(r) for r in recs.values()):
            out["not_compared"] += 1
            continue
        if not v.revealed(recs.values()):
            out["hidden"] += 1
            continue
        if prior.get("shown_source") == "claude" and (prior.get("shown") or {}).get("model") in by_model:
            out["over_prefill"] += 1
            continue
        for model, rec in by_model.items():
            if not complete(rec):
                continue
            s_ = out.setdefault(model, {"photos": 0, "mine": {"class": [0, 0], "rooms": [0, 0], "answers": [0, 0]},
                                        "kept": {"class": [0, 0], "rooms": [0, 0], "answers": [0, 0]}})
            s_["photos"] += 1
            c = compare_with_human(rec["label"], human)
            for bucket in ("mine", "kept"):
                for field, (a, n) in c[bucket].items():
                    s_[bucket][field][0] += a
                    s_[bucket][field][1] += n
    return out


def spend(directory) -> dict:
    """{run: {model: {"known": USD, "unknown_max": USD}}} from the call log: the estimated cost of the calls that
    came back, and apart the worst case of the calls whose cost is unknown (sent and never answered, failed after
    sending, or interrupted). Calls pair by their uid; older lines without one pair by run, model, listing and
    round, and a send that replaces one still pending keeps the old one's worst case (review C9, r2 C9)."""
    out = {}
    pending = {}

    def slot(rec):
        return out.setdefault(rec.get("run"), {}).setdefault(rec.get("reader"), {"known": 0.0, "unknown_max": 0.0})

    def call_id(rec):
        return rec.get("uid") or (rec.get("run"), rec.get("reader"), rec.get("batch"), rec.get("listing_id"),
                                  rec.get("round"))

    for rec in _lines(directory, CALLS_FILE):
        ev = rec.get("event")
        if ev == "send":
            old = pending.pop(call_id(rec), None)
            if old is not None:                             # a resumed run re-sent it: the first stays unknown
                slot(old)["unknown_max"] += float(old.get("worst_usd") or 0)
            pending[call_id(rec)] = rec
            slot(rec)
        elif ev == "done":
            pending.pop(call_id(rec), None)
            slot(rec)["known"] += float(rec.get("cost_usd") or 0)
        elif ev in ("error", "interrupted"):
            sent = pending.pop(call_id(rec), None)
            worst = rec.get("cost_usd_max", rec.get("worst_usd"))
            if worst is None and "Error code: 4" in str(rec.get("error") or ""):
                worst = 0.0                             # an older line: the API refused the request (4xx)
            if worst is None and sent is not None:
                worst = sent.get("worst_usd")
            slot(rec)["unknown_max"] += float(worst or 0)
    for rec in pending.values():                            # sent, and nothing came back
        slot(rec)["unknown_max"] += float(rec.get("worst_usd") or 0)
    for by_model in out.values():
        for v in by_model.values():
            v["known"], v["unknown_max"] = round(v["known"], 4), round(v["unknown_max"], 4)
    return out


def run_spent(directory, run) -> float:
    """What a run has already cost, at most: known estimates plus the worst case of the unknown calls."""
    return round(sum(v["known"] + v["unknown_max"] for v in spend(directory).get(run, {}).values()), 4)
