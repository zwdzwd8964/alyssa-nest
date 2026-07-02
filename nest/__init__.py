"""Nest — a self-evolving apartment finder that learns what "home" means to Alyssa.

This package is intentionally split into isolated layers so each can evolve on
its own (the "ecological niche" idea):

- data layer        : ``config``, ``models``, ``db``, ``repository``
- domain knowledge  : ``domain`` (NYC rules — the local intelligence)
- scoring layer     : ``scoring`` (a pluggable, replaceable scoring engine)
- sources           : ``sources`` (adapter pattern for listing intake)
- feedback loop     : ``feedback`` (feedback nudges the preference model)
- presentation      : ``web`` (FastAPI + Jinja2 + HTMX)

Everything here is English-only and local-only, by design.
"""

__version__ = "0.1.0"
CODENAME = "Nest"
