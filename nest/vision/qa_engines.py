"""G20 §3.11 — the five tournament sub-methods. Each returns the SAME per-photo contract
(``questionnaire.normalize``); they differ only in how they obtain it:

- ``vision_qa_single_v1``     one call per photo: class and questionnaire together.
- ``vision_qa_triage_v1``     a short class call, then a questionnaire asked only of that class, each
                              with its own shorter prompt.
- ``vision_qa_listing_v1``    all photos of a listing in one labelled call, then a single-photo check of
                              every answer that could fill a field.
- ``vision_qa_refute_v1``     a generous pass, then an adversarial re-look that can only demote.
- ``vision_qa_ledger_v1``     text-only reasoning over the existing Ledger evidence; a vision call only
                              for the questions the evidence cannot settle.

Fail closed (round-1 review): a step that fails — a second call that returns nothing, a verifier that
does not answer — leaves the photo ``raw_only`` so it is retried, never an unverified reading stored as
final. A verifier can only DEMOTE: a claim it does not explicitly confirm becomes ``not_in_view``, a
class it does not confirm becomes ``unclear``; it can never add or upgrade anything.

All calls go through the logged provider (``outbound_vision`` + the ``api_usage`` ledger); the purpose
string starts with ``vision:<engine>`` so the tournament can price each method. The Human picks the
survivor (Pick, D11); the rest become fossils with their scores.
"""
from __future__ import annotations

import json

from . import questionnaire as qa
from .answers import aggregate as answers_aggregate
from .engines import VisionEngine, _gallery_media, _image_ref, register

LEDGER_ENGINE = "vision_ledger_v1"
LEDGER_CUE = "from the Ledger evidence: "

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
class SinglePassQA(QuestionnaireEngine):
    name = "vision_qa_single_v1"
    version = "4"
    description = "G20 sub-method: one call per photo — class and questionnaire together."

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        if not path:
            return qa.normalize(None, media.get("id"))
        return self._single(provider, repo, media, path, _ASK_ALL)


@register
class TriageFirstQA(QuestionnaireEngine):
    name = "vision_qa_triage_v1"
    version = "4"
    description = ("G20 sub-method: a short class call, then a questionnaire asked only of that class, "
                   "each with its own shorter prompt.")

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        if not path:
            return qa.normalize(None, media.get("id"))
        tri = provider.complete_vision(
            repo, self._purpose("triage"), [path], qa.TRIAGE_SYSTEM,
            "Only classify this photo (photo_class, room) and write a one-sentence literal summary. "
            "Return JSON.",
            qa.TRIAGE_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
        base = qa.normalize(dict(tri, answers=[]) if isinstance(tri, dict) else None, media.get("id"))
        if base["parse_status"] != "analyzed":
            return base
        c, room = qa.parse_room_type(base["room_type"])
        questions = qa.applicable(c, room)
        if not questions:
            return base                              # render, graphic, plan, unclear: nothing to ask
        got = provider.complete_vision(
            repo, self._purpose("ask"), [path], qa.ask_system(questions),
            "This photo is %s%s. Answer exactly these questions and no others: %s. Return JSON."
            % (c, (" / " + room) if room else "", ", ".join(questions)),
            qa.ANSWERS_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
        if not isinstance(got, dict) or not isinstance(got.get("answers"), list):
            return qa.normalize(None, media.get("id"))   # fail closed: retried, never "read, no answers"
        return qa.normalize(dict(tri, answers=got["answers"]), media.get("id"))


@register
class WholeListingQA(QuestionnaireEngine):
    name = "vision_qa_listing_v1"
    version = "4"
    description = ("G20 sub-method: all photos of a listing in one labelled call (cross-photo context), then "
                   "a single-photo check of every answer that could fill a field.")
    per_listing = True

    def analyze_media(self, provider, repo, media, model=None):
        return self.analyze_media_batch(provider, repo, [media], model=model)[0]

    def _context(self, repo, media_list):
        """The listing's whole readable gallery as context — so a retried photo is still read alongside
        the others, as this entrant promises — with the requested photos guaranteed in it."""
        lid = media_list[0].get("listing_id") if media_list else None
        gallery = []
        if repo is not None and lid is not None:
            conn = repo._conn()
            try:
                gallery = _gallery_media(conn, lid)
            finally:
                conn.close()
        ids = {m.get("id") for m in gallery}
        return gallery + [m for m in media_list if m.get("id") not in ids]

    def analyze_media_batch(self, provider, repo, media_list, model=None):
        context = [(m, _image_ref(m)) for m in self._context(repo, media_list)]
        usable = [(m, p) for m, p in context if p]
        wanted = {m.get("id") for m in media_list}
        if not usable:
            return [qa.normalize(None, m.get("id")) for m in media_list]
        n = len(usable)
        user = ("These are all %d photos of one listing. Each image is preceded by its label, PHOTO 0 to "
                "PHOTO %d. First read them together: which photos show the same room, whether any laundry is "
                "inside the unit or in a shared room, which rooms are fully in frame. Then return one entry per "
                "photo, with photo_index = the number in its label, its class, room, a one-sentence literal "
                "summary and every question that applies. Return JSON." % (n, n - 1))
        batch = provider.complete_vision(repo, self._purpose("listing"), [p for _, p in usable],
                                         self.system_prompt(), user, qa.listing_schema(n),
                                         listing_id=usable[0][0].get("listing_id"),
                                         image_labels=["PHOTO %d" % i for i in range(n)])
        entries = (batch.get("photos") if isinstance(batch, dict) else None) or []
        by_index = {}
        for e in entries:
            if isinstance(e, dict) and isinstance(e.get("photo_index"), int):
                by_index.setdefault(e["photo_index"], []).append(e)
        if sorted(by_index) != list(range(n)) or any(len(v) != 1 for v in by_index.values()):
            # A shifted, partial or duplicated index set cannot be mapped back to photos with any
            # confidence: every photo of this call stays unread and is retried, never mis-attributed.
            by_index = {}
        out = {}
        for i, (m, p) in enumerate(usable):
            if m.get("id") not in wanted:
                continue                             # context only: not this call's to store
            hits = by_index.get(i) or []
            res = qa.normalize(hits[0] if hits else None, m.get("id"))
            if res["parse_status"] == "analyzed":
                res = self._verify(provider, repo, m, p, res, adversarial=False)
            out[m.get("id")] = res
        return [out.get(m.get("id")) or qa.normalize(None, m.get("id")) for m in media_list]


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


@register
class LedgerReuseQA(QuestionnaireEngine):
    name = "vision_qa_ledger_v1"
    version = "4"
    description = ("G20 sub-method: classify from the existing Ledger evidence and settle by text alone only what it "
                   "states present; ask the photo every other question in one targeted call.")

    # The text reader never sees the photo, so it cannot know what is out of frame, how bright a room is
    # or how many windows show: it may only report what the evidence states is there. Presence of a
    # fill-relevant thing is the one ANSWER text can settle; every other question goes to the photo. The
    # CLASS and ROOM, however, are taken from the text reading (the Ledger evidence's own classification,
    # re-read) and are not re-checked against the photo — that is what this entrant tests: whether the old
    # readings are good enough to classify by. When the text cannot settle the class, the photo is read
    # whole (the single-pass call).
    _TEXT_SYSTEM = ("You fill a fixed photo questionnaire from a recorded evidence list about ONE listing photo. "
                    "You never see the photo. Classify it, and for each presence question answer \"present\" "
                    "only when the evidence states the thing is there; otherwise answer \"unresolved\" — never "
                    "absent or not_in_view, because you cannot know what is out of frame. English only.\n\n"
                    + qa.CLASSES_TEXT + qa.DISTINCTIONS_TEXT + qa.questions_text())
    TEXT_ONLY_MARK = " | read from the Ledger evidence, not the photo"

    def _ledger_row(self, repo, media_id):
        conn = repo._conn()
        try:
            row = conn.execute(
                "SELECT room_type, caption, features_json FROM media_vision WHERE media_id=? AND engine=? "
                "AND parse_status='analyzed' ORDER BY id DESC LIMIT 1", (media_id, LEDGER_ENGINE)).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    @staticmethod
    def _class_settled(raw):
        """(class, room) when the text reading fixes a usable class and room, else None."""
        if not isinstance(raw, dict):
            return None
        c = str(raw.get("photo_class") or "").strip().lower()
        room = str(raw.get("room") or "").strip().lower()
        if c not in qa.CLASSES or c == "unclear":
            return None
        if (c == "unit_room" and room not in qa.UNIT_ROOMS) or (c == "common_area" and room not in qa.COMMON_KINDS):
            return None
        return c, (room if c in ("unit_room", "common_area") else "")

    @staticmethod
    def _settled_presence(raw, questions):
        """{question: answer} the text may settle: a fill question answered "present", and only when the
        text reader did not ALSO give it another answer (a self-contradiction settles nothing)."""
        given = {}
        answers = raw.get("answers") if isinstance(raw.get("answers"), list) else []
        for a in answers:
            if isinstance(a, dict):
                given.setdefault(str(a.get("question") or ""), []).append(a)
        out = {}
        for q, items in given.items():
            if q not in questions or q not in qa.FILL_QUESTIONS:
                continue
            if {str(i.get("answer") or "") for i in items} == {"present"}:
                out[q] = items[0]
        return out

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        ledger = self._ledger_row(repo, media.get("id")) if repo is not None else None
        complete_text = getattr(provider, "complete_text", None)
        raw = None
        if ledger and complete_text is not None:
            try:
                feats = json.loads(ledger.get("features_json") or "[]")
            except ValueError:
                feats = []
            evidence = {"ledger_room_type": ledger.get("room_type"), "caption": ledger.get("caption"),
                        "evidence": [{"name": f.get("name"), "value": f.get("value"), "basis": f.get("basis"),
                                      "cue": f.get("cue")} for f in feats if not f.get("_red")][:40]}
            text = complete_text(
                repo, self._purpose("text"), self._TEXT_SYSTEM,
                "Evidence recorded for one photo: %s\nReturn ONLY a JSON object {\"photo_class\", \"room\", "
                "\"summary\", \"answers\": [{\"question\", \"answer\", \"cue\", \"confidence\"}]}." % json.dumps(evidence),
                listing_id=media.get("listing_id"), media_id=media.get("id"), step="vision-qa-text")
            raw = qa.parse_json_text(text)
        settled_class = self._class_settled(raw)
        if settled_class is None:
            if not path:
                return qa.normalize(None, media.get("id"))
            return self._single(provider, repo, media, path, _ASK_ALL, step="vision")

        c, room = settled_class
        questions = qa.applicable(c, room)
        settled = self._settled_presence(raw, questions)
        merged = [{"question": q, "answer": "present", "confidence": a.get("confidence"),
                   "cue": LEDGER_CUE + (str(a.get("cue") or "").strip() or "stated in the evidence")}
                  for q, a in settled.items()]
        open_q = [q for q in questions if q not in settled]
        if open_q:
            if not path:
                return qa.normalize(None, media.get("id"))
            ask = sorted(set(open_q) | ({"room_in_full"} & set(questions)), key=qa.QUESTION_ORDER.index)
            got = provider.complete_vision(
                repo, self._purpose("vision"), [path], qa.ask_system(ask),
                "This photo is %s%s. Answer exactly these questions and no others: %s. Return JSON."
                % (c, (" / " + room) if room else "", ", ".join(ask)),
                qa.ANSWERS_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
            if not isinstance(got, dict) or not isinstance(got.get("answers"), list):
                return qa.normalize(None, media.get("id"))     # fail closed
            merged += [a for a in got["answers"] if isinstance(a, dict) and a.get("question") not in settled]
        summary = str(raw.get("summary") or "").strip()
        res = qa.normalize({"photo_class": c, "room": room or qa.NO_ROOM, "summary": summary,
                            "answers": merged}, media.get("id"))
        if not open_q:                              # disclosed: no pixel was read for this photo — the mark
            cap = 300 - len(self.TEXT_ONLY_MARK)     # is appended after the 300-char cap, never cut by it
            res["caption"] = res["caption"][:cap].rstrip() + self.TEXT_ONLY_MARK
        for f in res["features"]:                   # a text reading is never an observation of pixels
            if f["name"] in settled:
                f["basis"] = "inferred"
        return res


QA_ENGINES = ("vision_qa_single_v1", "vision_qa_triage_v1", "vision_qa_listing_v1",
              "vision_qa_refute_v1", "vision_qa_ledger_v1")
