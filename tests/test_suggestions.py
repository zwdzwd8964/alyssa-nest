"""G6 Track B — Alyssa->maker feedback (Suggestion) channel.

The load-bearing guarantees: a Suggestion is stored FIRST (a dormant/failed email can
never lose her words), every outbound-email attempt is logged (I3 floor), the input
form is deferred yet form-agnostic (kind+payload round-trip with no migration), the
channel is one-way (reply seam built but unused), it is append-only (archive != delete),
and it is FULLY ISOLATED from the listing-feedback / preference / scoring loop.
"""
import pytest
from fastapi.testclient import TestClient

from nest import config, suggestions
from nest.models import FeedbackEvent, Listing
from nest.repository import Repository


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


class FakeMailer:
    """Stand-in for MakerMailer so tests never hit SMTP."""

    def __init__(self, available=True, raise_on_send=False):
        self._avail = available
        self._raise = raise_on_send
        self.sent = []

    def available(self, settings=None):
        return self._avail

    def send(self, settings, to_addr, subject, body):
        if self._raise:
            raise RuntimeError("smtp down")
        self.sent.append((to_addr, subject, body))


# --- store + context + log --------------------------------------------------
def test_submit_stores_captures_context_and_logs(repo):
    res = suggestions.submit_suggestion(
        repo, "The Compare button is hard to find.", context={"route": "/map", "listing_id": 7})
    s = res["suggestion"]
    assert s.id and s.body == "The Compare button is hard to find."
    assert s.context["route"] == "/map" and s.context["listing_id"] == 7
    assert s.context["app_generation"] == "G6"           # anchored to the app version
    stored = repo.get_suggestion(s.id)
    assert stored.body == s.body and stored.status == "new"
    assert "suggestion" in [d.event_type for d in repo.list_decisions()]   # I6 memory


def test_body_is_stored_verbatim_never_edited(repo):
    raw = "  weird   spacing & <b>markup</b> kept as-is  "
    res = suggestions.submit_suggestion(repo, raw)
    # only outer whitespace is trimmed; the inner text is her exact words (I2/I7)
    assert repo.get_suggestion(res["suggestion"].id).body == raw.strip()


# --- deferred, form-agnostic seam ------------------------------------------
def test_deferred_form_seam_roundtrips_without_migration(repo):
    res = suggestions.submit_suggestion(repo, "loved it", kind="rating", payload={"stars": 4, "tags": ["ui"]})
    s = repo.get_suggestion(res["suggestion"].id)
    assert s.kind == "rating" and s.payload == {"stars": 4, "tags": ["ui"]}   # no schema change


# --- email: dormant / sent / failed — all logged, always stored -------------
def test_email_dormant_still_stores_and_logs(repo):
    res = suggestions.submit_suggestion(repo, "hi")          # no maker_email, no transport
    assert res["email"] == "dormant" and res["stored"]
    assert repo.count_suggestions() == 1
    oe = [d for d in repo.list_decisions() if d.event_type == "outbound_email"]
    assert oe and oe[0].payload["state"] == "dormant"


def test_email_sent_is_logged_without_secrets(repo):
    repo.set_setting("maker_email", "maker@example.com")
    fake = FakeMailer(available=True)
    res = suggestions.submit_suggestion(repo, "ship it", mailer=fake)
    assert res["email"] == "sent" and fake.sent and fake.sent[0][0] == "maker@example.com"
    oe = [d for d in repo.list_decisions() if d.event_type == "outbound_email"]
    assert oe[0].payload["state"] == "sent"
    # the log carries NO credential and NO message body
    blob = str(oe[0].payload).lower()
    assert "body" not in oe[0].payload and "password" not in blob and "ship it" not in blob


def test_email_failure_never_loses_the_suggestion(repo):
    repo.set_setting("maker_email", "maker@example.com")
    fake = FakeMailer(available=True, raise_on_send=True)
    res = suggestions.submit_suggestion(repo, "still save me", mailer=fake)
    assert res["email"] == "failed" and res["stored"]
    assert repo.count_suggestions() == 1                    # her words survived the failed send
    oe = [d for d in repo.list_decisions() if d.event_type == "outbound_email"]
    assert oe[0].payload["state"] == "failed"


def test_real_mailer_is_dormant_by_default(repo):
    # No SMTP secrets configured -> the shipped adapter attempts no send.
    assert suggestions.MakerMailer(repo.get_settings()).available(repo.get_settings()) is False


# --- one-way + append-only --------------------------------------------------
def test_reply_seam_reserved_unused_and_archive_is_not_delete(repo):
    sid = suggestions.submit_suggestion(repo, "note")["suggestion"].id
    s = repo.get_suggestion(sid)
    assert s.reply is None and s.replied_at is None          # reserved seam, unused (one-way)
    repo.set_suggestion_status(sid, "archived")              # archive = a status change...
    assert repo.get_suggestion(sid).status == "archived"     # ...the row and her words remain (I6)
    assert repo.count_suggestions() == 1
    assert not hasattr(repo, "delete_suggestion")            # there is no delete path


# --- isolation from the listing-feedback / preference / scoring loop ---------
def test_suggestion_does_not_touch_feedback_or_preferences(repo):
    lid = repo.add_listing(Listing(address="X", rent=3000))
    repo.add_feedback(FeedbackEvent(listing_id=lid, kind="like"))
    before_fb = len(repo.list_feedback(lid))
    before_prefs = repo.count_preferences()
    suggestions.submit_suggestion(repo, "unrelated app note")
    assert len(repo.list_feedback(lid)) == before_fb         # feedback_events untouched
    assert repo.count_preferences() == before_prefs          # preferences untouched
    # the submission logs a 'suggestion', never a listing 'feedback' event
    assert "feedback" not in [d.event_type for d in repo.list_decisions()]


def test_suggestions_module_never_couples_to_feedback(repo):
    # Structural isolation: the module must not IMPORT the feedback loop or CALL into
    # it (the docstring may name feedback_events to document the discipline — that's
    # exactly the separation being asserted, so it is not a coupling).
    src = open(suggestions.__file__, encoding="utf-8").read()
    assert "from .feedback" not in src and "import feedback" not in src
    assert "apply_feedback" not in src
    assert "INSERT INTO feedback_events" not in src and "add_feedback" not in src


# --- web: the two-tier nav + the channel end to end -------------------------
def test_nav_is_two_tier_places_vs_develop(client):
    home = client.get("/").text
    assert "layerbands" in home and 'data-group="places"' in home
    assert 'class="lens"' in home                            # Places tier-2 = List<->Map lens
    for g in ("Places", "Add", "Develop", "Preferences"):
        assert g in home
    assert "Tell the maker" in home
    dev = client.get("/duplicates").text
    assert 'data-group="develop"' in dev
    assert "Inbox" in dev and "Fossils" in dev and "Memory" in dev   # Develop tier-2 sub-pages


def test_feedback_channel_web_flow_is_honest_and_one_way(client):
    r = client.post("/suggestions", data={"body": "The map is gorgeous.", "from_path": "/map"},
                    headers={"hx-request": "true"})
    assert r.status_code == 200
    assert "Sent to the maker" in r.text and "What the maker will see" in r.text
    assert "The map is gorgeous." in r.text                  # verbatim echo (I2 visible)
    ib = client.get("/develop/inbox").text
    assert "The map is gorgeous." in ib and "dormant" in ib  # stored + honest email state
    assert "Reply" not in ib                                 # one-way: no reply affordance exists


def test_inbox_archive_keeps_the_row(client):
    client.post("/suggestions", data={"body": "note one", "from_path": "/"},
                headers={"hx-request": "true"})
    sid = Repository().list_suggestions()[0].id
    client.post(f"/develop/inbox/{sid}/status", data={"status": "archived"}, follow_redirects=False)
    assert Repository().get_suggestion(sid).status == "archived"
    assert Repository().count_suggestions() == 1             # not deleted
