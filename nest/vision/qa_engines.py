"""G20 §3.11 — the photo-reading method that won the tournament (D18, the Human's pick, 2026-10-16):
``vision_qa_refute_v1`` — a generous first pass that answers the shared questionnaire, then an adversarial
re-look at the class, the room and every fill-relevant answer that can only DEMOTE.

It won because it never invented a presence: zero false "present" answers on the gold set and in the
blind audit of all 112 pilot photos — and a "present" fills a field without review, so a false one is the
costliest error. The four other entrants (single pass, triage-first, whole listing, Ledger reuse) are
fossils with their scores and reasons in evolution/G20-photo-answers.md §8; their code is on branch
``g20-tournament-fossils`` (I6, NORTH_STAR §6).

Fail closed: a refuter that does not answer leaves the photo ``raw_only`` so it is retried, never an
unverified reading stored as final. A claim the refuter does not explicitly confirm (or both confirms and
rejects) becomes ``not_in_view``; a class or a unit room it does not confirm makes the photo ``unclear``; an
unconfirmed common-area kind only becomes ``other_common``. Nothing is ever added or upgraded.

All calls go through the logged provider (``outbound_vision`` + the ``api_usage`` ledger); the purpose
string starts with ``vision:<engine>``.
"""
from __future__ import annotations

import json

from . import questionnaire as qa
from .answers import aggregate as answers_aggregate
from .engines import VisionEngine, _image_ref, register

VERIFY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["class_ok", "room_ok", "verdicts"],
    "properties": {
        "class_ok": {"type": "boolean"},
        "room_ok": {"type": "boolean", "description": "the room (or common-area kind) is right; true when the class has none"},
        "verdicts": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["question", "confirmed", "cue"],
            "properties": {"question": {"type": "string", "enum": list(qa.QUESTION_ORDER)},
                           "confirmed": {"type": "boolean"},
                           "cue": {"type": "string"}}}},
    },
}


def _raw(result):
    """A normalized result back to the raw shape ``normalize`` reads (for re-normalizing after edits)."""
    c, room = qa.parse_room_type(result.get("room_type"))
    return {"photo_class": c, "room": room or qa.NO_ROOM, "summary": result.get("caption") or "",
            "answers": [{"question": f["name"], "answer": f["value"], "cue": f.get("cue") or "",
                         "confidence": f.get("confidence")} for f in result.get("features") or []]}


def _claims(result):
    """The answers a verifier re-checks: every fill-relevant presence / absence."""
    return [f for f in result.get("features") or []
            if f.get("name") in qa.FILL_QUESTIONS and f.get("value") in ("present", "absent")]


def _with_note(summary, note, cap=300):
    """Append a verifier note so that normalize's 300-character cap can never cut it off (the scorer
    reads it: a room-only demotion is not a class miss)."""
    tail = " | " + note
    return ((summary or "")[:cap - len(tail)].rstrip() + tail).strip(" |")


def _apply_verdicts(result, verdict, media_id, who):
    """Demote-only and fail-closed. A verdict that is not a well-formed answer leaves the photo
    raw_only (retried). A class, or a unit room, not explicitly confirmed -> 'unclear' (every answer drops:
    the unit room decides which questions apply, so a wrong room could fill the wrong field); an
    unconfirmed common-area kind only becomes 'other_common' (no question depends on it). A claim not
    explicitly confirmed — or both confirmed and rejected — -> not_in_view. Nothing is ever added or
    upgraded."""
    if not isinstance(verdict, dict) or not isinstance(verdict.get("class_ok"), bool)             or not isinstance(verdict.get("room_ok"), bool):
        return qa.normalize(None, media_id)
    raw = _raw(result)
    if verdict["class_ok"] is True and verdict["room_ok"] is not True and raw["photo_class"] == "common_area":
        # every common-area kind is asked the same questions, so an unconfirmed kind decides nothing:
        # keep the class and its answers, drop only the kind
        raw["room"] = "other_common"
        raw["summary"] = _with_note(raw["summary"], "%s: kind not confirmed" % who)
    elif verdict["class_ok"] is not True or verdict["room_ok"] is not True:
        what = "class" if verdict["class_ok"] is not True else "room"
        raw.update(photo_class="unclear", room=qa.NO_ROOM, answers=[])
        raw["summary"] = _with_note(raw["summary"], "%s: %s not confirmed" % (who, what))
        return qa.normalize(raw, media_id)
    yes, no, cues = set(), set(), {}
    for v in verdict.get("verdicts") or []:
        if not isinstance(v, dict):
            continue
        if v.get("confirmed") is True:
            yes.add(v.get("question"))
        else:
            no.add(v.get("question"))
            cues[v.get("question")] = v.get("cue") or ""
    confirmed = yes - no                           # a verifier that says both has not confirmed
    for a in raw["answers"]:
        if a["question"] in qa.FILL_QUESTIONS and a["answer"] in ("present", "absent") \
                and a["question"] not in confirmed:
            a["answer"] = "not_in_view"
            a["cue"] = (a["cue"] + " | %s: not confirmed %s" % (who, cues.get(a["question"], ""))).strip(" |")
    return qa.normalize(raw, media_id)


class QuestionnaireEngine(VisionEngine):
    """Base for the G20 sub-methods: the shared contract and its listing rollup (answers.py)."""

    contract = "questionnaire"

    def system_prompt(self):
        return qa.SYSTEM

    def rollup(self, per_image):
        return answers_aggregate(per_image)

    def _purpose(self, step=""):
        return "vision:%s%s" % (self.name, ":" + step if step else "")

    def _single(self, provider, repo, media, path, user_text, step=""):
        raw = provider.complete_vision(repo, self._purpose(step), [path], self.system_prompt(), user_text,
                                       qa.PHOTO_SCHEMA, listing_id=media.get("listing_id"),
                                       media_id=media.get("id"))
        return qa.normalize(raw, media.get("id"))

    def _verify(self, provider, repo, media, path, result, adversarial):
        claims = _claims(result)
        c, room = qa.parse_room_type(result.get("room_type"))
        if not claims and c not in ("unit_room", "common_area"):
            return result                          # nothing that could fill a field rests on this photo
        stance = ("Assume some of these readings are WRONG. Locate each thing yourself; under any doubt, "
                  "reject." if adversarial else "Check each reading against this photo alone.")
        user = ("Another reader said this photo is %s%s and gave these answers: %s. %s Rule on the class "
                "(class_ok), on the room (room_ok) and on each answer (confirmed true/false, with your own "
                "cue). You can only "
                "confirm or reject; you cannot add anything."
                % (c, (" / " + room) if room else "",
                   json.dumps([{"question": f["name"], "answer": f["value"]} for f in claims]),
                   stance))
        verdict = provider.complete_vision(repo, self._purpose("refute" if adversarial else "check"), [path],
                                           self.system_prompt(), user, VERIFY_SCHEMA,
                                           listing_id=media.get("listing_id"), media_id=media.get("id"))
        return _apply_verdicts(result, verdict, media.get("id"), "refuter" if adversarial else "check")


_ASK_ALL = ("Classify this photo (photo_class, room), write a one-sentence literal summary, and answer every "
            "question that applies to its class and room — no others. Return JSON.")


@register
class ProposeRefuteQA(QuestionnaireEngine):
    name = "vision_qa_refute_v1"
    version = "4"
    description = ("G20 sub-method: a generous first pass, then an adversarial re-look of the class and of "
                   "every fill-relevant answer that can only demote.")

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        if not path:
            return qa.normalize(None, media.get("id"))
        first = self._single(provider, repo, media, path,
                             _ASK_ALL + " Be generous: a skeptic will re-check every presence and absence.",
                             step="propose")
        if first["parse_status"] != "analyzed":
            return first
        c, _ = qa.parse_room_type(first.get("room_type"))
        if not _claims(first) and c not in ("unit_room", "common_area"):
            return first                             # nothing a skeptic needs to rule on
        return self._verify(provider, repo, media, path, first, adversarial=True)


QA_ENGINES = ("vision_qa_refute_v1",)
