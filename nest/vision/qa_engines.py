"""G20 §3.11 — the five tournament sub-methods. Each returns the SAME per-photo contract
(``questionnaire.normalize``); they differ only in how they obtain it:

- ``vision_qa_single_v1``     one call per photo: class and questionnaire together.
- ``vision_qa_triage_v1``     a class call, then a questionnaire asked only of that class.
- ``vision_qa_listing_v1``    all photos of a listing in one call, then a single-photo check of
                              every answer that could fill a field.
- ``vision_qa_refute_v1``     a generous pass, then an adversarial re-look that can only demote.
- ``vision_qa_ledger_v1``     text-only reasoning over the existing Ledger evidence; a vision call
                              only for a photo the evidence cannot settle.

All calls go through the logged provider (``outbound_vision`` + the ``api_usage`` ledger); the
purpose string starts with ``vision:<engine>`` so the tournament can price each method. The Human
picks the survivor (Pick, D11); the rest become fossils with their scores.
"""
from __future__ import annotations

import json

from . import questionnaire as qa
from .answers import aggregate as answers_aggregate
from .engines import VisionEngine, _image_ref, register

LEDGER_ENGINE = "vision_ledger_v1"

VERIFY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["class_ok", "verdicts"],
    "properties": {
        "class_ok": {"type": "boolean"},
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


def _apply_verdicts(result, verdict, media_id, who):
    """Demote-only: a rejected class -> 'unclear' (all answers drop); a rejected claim -> not_in_view.
    Never adds or upgrades anything."""
    if not isinstance(verdict, dict):
        return result                              # a failed check changes nothing (it was logged)
    raw = _raw(result)
    if verdict.get("class_ok") is False:
        raw.update(photo_class="unclear", room=qa.NO_ROOM, answers=[])
        raw["summary"] = (raw["summary"] + " | %s: class not confirmed" % who).strip(" |")
        return qa.normalize(raw, media_id)
    rejected = {v.get("question"): v.get("cue") or "" for v in verdict.get("verdicts") or []
                if isinstance(v, dict) and v.get("confirmed") is False}
    for a in raw["answers"]:
        if a["question"] in rejected and a["answer"] in ("present", "absent"):
            a["answer"] = "not_in_view"
            a["cue"] = (a["cue"] + " | %s: not confirmed — %s" % (who, rejected[a["question"]])).strip(" |")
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
                "(class_ok) and on each answer (confirmed true/false, with your own cue). You can only "
                "confirm or reject; you cannot add anything."
                % (c, (" / " + room) if room else "",
                   json.dumps([{"question": f["name"], "answer": f["value"]} for f in claims]) if claims else "[]",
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
    version = "1"
    description = "G20 sub-method: one call per photo — class and questionnaire together."

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        if not path:
            return qa.normalize(None, media.get("id"))
        return self._single(provider, repo, media, path, _ASK_ALL)


@register
class TriageFirstQA(QuestionnaireEngine):
    name = "vision_qa_triage_v1"
    version = "1"
    description = "G20 sub-method: a class call, then a questionnaire asked only of that class."

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        if not path:
            return qa.normalize(None, media.get("id"))
        tri = provider.complete_vision(
            repo, self._purpose("triage"), [path], self.system_prompt(),
            "Only classify this photo (photo_class, room) and write a one-sentence literal summary. "
            "Do not answer any question yet. Return JSON.",
            qa.TRIAGE_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
        if not isinstance(tri, dict) or not tri.get("photo_class"):
            return qa.normalize(None, media.get("id"))
        base = qa.normalize(dict(tri, answers=[]), media.get("id"))
        c, room = qa.parse_room_type(base["room_type"])
        questions = qa.applicable(c, room)
        if not questions:
            return base                              # render, graphic, plan, unclear: nothing to ask
        got = provider.complete_vision(
            repo, self._purpose("ask"), [path], self.system_prompt(),
            "This photo is %s%s. Answer exactly these questions and no others: %s. Return JSON."
            % (c, (" / " + room) if room else "", ", ".join(questions)),
            qa.ANSWERS_SCHEMA, listing_id=media.get("listing_id"), media_id=media.get("id"))
        answers = got.get("answers") if isinstance(got, dict) else []
        return qa.normalize(dict(tri, answers=answers or []), media.get("id"))


@register
class WholeListingQA(QuestionnaireEngine):
    name = "vision_qa_listing_v1"
    version = "1"
    description = ("G20 sub-method: all photos of a listing in one call (cross-photo context), then a "
                   "single-photo check of every answer that could fill a field.")
    per_listing = True

    def analyze_media(self, provider, repo, media, model=None):
        return self.analyze_media_batch(provider, repo, [media], model=model)[0]

    def analyze_media_batch(self, provider, repo, media_list, model=None):
        refs = [(m, _image_ref(m)) for m in media_list]
        usable = [(m, p) for m, p in refs if p]
        if not usable:
            return [qa.normalize(None, m.get("id")) for m in media_list]
        n = len(usable)
        user = ("These are the listing's %d photos, in order: PHOTO 0 is the first image, PHOTO %d the last. "
                "First read them together: which photos show the same room, whether any laundry is inside the "
                "unit or in a shared room, which rooms are fully in frame. Then return one entry per photo "
                "index with its class, room, a one-sentence literal summary and every question that applies. "
                "Return JSON." % (n, n - 1))
        batch = provider.complete_vision(repo, self._purpose("listing"), [p for _, p in usable],
                                         self.system_prompt(), user, qa.listing_schema(n),
                                         listing_id=usable[0][0].get("listing_id"))
        entries = (batch.get("photos") if isinstance(batch, dict) else None) or []
        by_index = {e.get("photo_index"): e for e in entries if isinstance(e, dict)}
        out = {}
        for i, (m, p) in enumerate(usable):
            res = qa.normalize(by_index.get(i), m.get("id"))
            if res["parse_status"] == "analyzed":
                res = self._verify(provider, repo, m, p, res, adversarial=False)
            out[m.get("id")] = res
        return [out.get(m.get("id")) or qa.normalize(None, m.get("id")) for m in media_list]


@register
class ProposeRefuteQA(QuestionnaireEngine):
    name = "vision_qa_refute_v1"
    version = "1"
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
        return self._verify(provider, repo, media, path, first, adversarial=True)


@register
class LedgerReuseQA(QuestionnaireEngine):
    name = "vision_qa_ledger_v1"
    version = "1"
    description = ("G20 sub-method: answer from the existing Ledger evidence by text alone; a vision call "
                   "only for a photo whose class or fill-relevant answers the evidence cannot settle.")

    _TEXT_SYSTEM = ("You fill a fixed photo questionnaire from a recorded evidence list about ONE listing photo. "
                    "You never see the photo. Answer only what the evidence states outright; for anything it "
                    "does not settle, answer \"unresolved\". English only.\n\n" + qa.CODEBOOK)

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
    def _settled(raw):
        """True when the text reading fixes the class and every applicable fill-relevant answer."""
        if not isinstance(raw, dict):
            return False
        c = str(raw.get("photo_class") or "")
        if c not in qa.CLASSES or c == "unclear":
            return False
        room = str(raw.get("room") or "")
        if (c == "unit_room" and room not in qa.UNIT_ROOMS) or (c == "common_area" and room not in qa.COMMON_KINDS):
            return False
        given = {str(a.get("question")): str(a.get("answer")) for a in raw.get("answers") or []
                 if isinstance(a, dict)}
        need = [q for q in qa.applicable(c, room) if q in qa.FILL_QUESTIONS]
        return all(given.get(q) in qa.QUESTIONS[q][0] for q in need)

    def analyze_media(self, provider, repo, media, model=None):
        path = _image_ref(media)
        ledger = self._ledger_row(repo, media.get("id")) if repo is not None else None
        if ledger:
            try:
                feats = json.loads(ledger.get("features_json") or "[]")
            except ValueError:
                feats = []
            evidence = {"ledger_room_type": ledger.get("room_type"), "caption": ledger.get("caption"),
                        "evidence": [{"name": f.get("name"), "value": f.get("value"), "basis": f.get("basis"),
                                      "cue": f.get("cue")} for f in feats if not f.get("_red")][:40]}
            text = provider.complete_text(
                repo, self._purpose("text"), self._TEXT_SYSTEM,
                "Evidence recorded for one photo: %s\nReturn ONLY a JSON object {\"photo_class\", \"room\", "
                "\"summary\", \"answers\": [{\"question\", \"answer\", \"cue\", \"confidence\"}]} where an "
                "answer the evidence does not settle is \"unresolved\"." % json.dumps(evidence),
                listing_id=media.get("listing_id"), media_id=media.get("id"))
            raw = qa.parse_json_text(text)
            if self._settled(raw):
                for a in raw.get("answers") or []:
                    if isinstance(a, dict):
                        a["cue"] = ("from the Ledger evidence: " + str(a.get("cue") or "")).strip()
                return qa.normalize(raw, media.get("id"))  # "unresolved" answers drop as off-enum
        if not path:
            return qa.normalize(None, media.get("id"))
        return self._single(provider, repo, media, path, _ASK_ALL, step="vision")


QA_ENGINES = ("vision_qa_single_v1", "vision_qa_triage_v1", "vision_qa_listing_v1",
              "vision_qa_refute_v1", "vision_qa_ledger_v1")
