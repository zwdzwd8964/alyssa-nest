"""G6 — Alyssa -> maker feedback channel (isolated from the listing-feedback loop).

A ``Suggestion`` is Alyssa's message to THE MAKER about the app itself. This module
is the ONLY code path that writes suggestions. It imports neither ``feedback`` nor
the scoring engine, and a suggestion NEVER touches the preference model (I1). The
naming discipline is load-bearing: this is not ``feedback_events``.

``submit_suggestion`` STORES FIRST — her words are safe in the inbox before any email
is attempted — then logs the submission (I6), then best-effort emails the maker. Every
outbound-email attempt (sent / dormant / failed) is logged to ``decision_log`` (the
I3 transparency floor) and never swallowed silently; a dormant or failed send can
never lose her words or crash her submit. The confirmation copy shown to Alyssa
asserts ONLY the always-true storage fact and never the email outcome, so it is
honest-by-construction regardless of the email state returned here.
"""
from __future__ import annotations

from typing import Optional

from .config import get_secret
from .models import DecisionLog, Suggestion

# Stamped into a suggestion's context so it is anchored to the app version she used.
APP_GENERATION = "G6"


class MakerMailer:
    """Best-effort outbound email to the maker via stdlib SMTP (zero new dependency).

    Ships DORMANT: with no SMTP secret configured, ``available()`` is False and no
    send is attempted — the inbox stays the source of truth. When the maker later sets
    the SMTP secrets (env ``NEST_SMTP_HOST`` / ``_SMTP_USER`` / ``_SMTP_PASS`` or the
    settings table), the SAME code path lights up. The password is NEVER logged.
    """

    def __init__(self, settings: Optional[dict] = None):
        self._settings = settings

    def available(self, settings: Optional[dict] = None) -> bool:
        s = settings if settings is not None else self._settings
        return bool(
            get_secret("smtp_host", s)
            and get_secret("smtp_user", s)
            and get_secret("smtp_pass", s)
        )

    def send(self, settings: dict, to_addr: str, subject: str, body: str) -> None:
        """Send one plaintext email; raises on failure (the caller catches). Only
        invoked when ``available()`` is True."""
        import smtplib
        from email.message import EmailMessage

        host = get_secret("smtp_host", settings)
        port = int(get_secret("smtp_port", settings) or 587)
        user = get_secret("smtp_user", settings)
        password = get_secret("smtp_pass", settings)
        mail_from = get_secret("mail_from", settings) or user
        msg = EmailMessage()
        msg["From"] = mail_from
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.send_message(msg)


def _email_body(suggestion: Suggestion, context: dict) -> str:
    where = context.get("route") or "an unknown page"
    lines = ["Alyssa sent a note about Nest:", "", suggestion.body, "", f"— from: {where}"]
    if context.get("listing_id"):
        lines.append(f"— listing: #{context['listing_id']}")
    if context.get("dataset"):
        lines.append(f"— dataset: {context['dataset']}")
    if context.get("filed_in"):
        lines.append(f"— filed in: {context['filed_in']} (sent from a page of {context.get('dataset')})")
    lines.append(f"— app: {context.get('app_generation', '?')}")
    return "\n".join(lines)


def _log_email(repo, state: str, to_addr: Optional[str], detail: str) -> None:
    """I3 transparency floor: record every outbound-email attempt. NO credential and
    NO message body in the payload (the body already lives, once, in the suggestion)."""
    repo.log_decision(DecisionLog(
        event_type="outbound_email",
        summary=f"Maker email {state}: {detail}.",
        payload={"channel": "maker_notification", "state": state,
                 "to": to_addr, "detail": detail},
    ))


def submit_suggestion(repo, body: str, kind: str = "note",
                      payload: Optional[dict] = None,
                      context: Optional[dict] = None,
                      mailer: Optional[MakerMailer] = None) -> dict:
    """Store the suggestion, log it, then best-effort notify the maker.

    Returns an honest summary ``{suggestion, stored, email}`` where ``email`` is one of
    ``sent`` / ``dormant`` / ``failed`` (for the maker inbox + logs, NOT for Alyssa's
    confirmation copy, which never speaks about delivery)."""
    body = (body or "").strip()
    context = dict(context or {})
    context.setdefault("app_generation", APP_GENERATION)
    suggestion = Suggestion(body=body, kind=(kind or "note"),
                            payload=dict(payload or {}), context=context)

    # 1) STORE FIRST — her words are safe in the inbox before any email is attempted.
    suggestion.id = repo.add_suggestion(suggestion)

    # 2) Log the submission itself (I6 append-only memory).
    repo.log_decision(DecisionLog(
        event_type="suggestion",
        summary=f"Alyssa sent the maker a suggestion (#{suggestion.id}).",
        payload={"suggestion_id": suggestion.id, "kind": suggestion.kind, "context": context},
    ))

    # 3) Best-effort email the maker. The store already happened, so a dormant or
    #    failed send can never lose her words or 500 her submit. Every attempt is
    #    logged (I3 floor); dormant / failed are logged too, never swallowed.
    settings = repo.get_settings()
    to_addr = (settings.get("maker_email") or "").strip()
    mailer = mailer or MakerMailer(settings)
    if not to_addr:
        email_state = "dormant"
        _log_email(repo, "dormant", None, "no maker_email set")
    elif not mailer.available(settings):
        email_state = "dormant"
        _log_email(repo, "dormant", to_addr, "email transport not configured")
    else:
        try:
            mailer.send(settings, to_addr,
                        subject=f"Nest — a note from Alyssa (#{suggestion.id})",
                        body=_email_body(suggestion, context))
            email_state = "sent"
            _log_email(repo, "sent", to_addr, "notification delivered")
        except Exception as exc:                       # never crash her submit
            email_state = "failed"
            _log_email(repo, "failed", to_addr, f"send error: {type(exc).__name__}")

    return {"suggestion": suggestion, "stored": True, "email": email_state}
