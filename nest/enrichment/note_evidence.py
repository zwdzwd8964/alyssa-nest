"""G18 — read the listing: grounded evidence from the description text (the PURE half).

The store keeps every captured description but nothing ever read it, so dimensions the
Note states ("6th floor walk up. No elevator.", "Laundry located 1.5 blocks away", "No
pets") still scored as unknown. This module turns ONE description into per-target
readings, each backed by a verbatim span of that text (I2/I5). It is pure: no database,
no network, no settings — the DB writer (``apply_note_evidence``), the LLM job and the UI
are built on the types defined here.

Design (evolution/G18-note-evidence.md §3.2–§3.5, decisions D1–D26):

- **Source text** (§3.2): the caller passes the capture's own description. Manual notes,
  the synthetic ``[from search]`` stubs and the seed demos are never evidence
  (``source_excluded``). Two listing-level pre-gates: a non-residential ad yields nothing
  (``non_residential``); text naming ANOTHER unit than the listing's own rejects the
  unit-scoped targets (``other_unit``).
- **Segmenter** (§3.3): sentences, bullets and list items — never a cut inside "1.5" or
  "$150.00", after an abbreviation, at a footnote ``*`` glued to its word, or at a prose
  dash; long run-on fragments use a +-8-token window for negation and both-cues checks.
- **Rule half** (§3.3): per target, positive / negative / hedge / scope / false-friend cue
  classes on word boundaries; a positive inside a negative span is masked first. Each
  target ends as a ``Fact``, an ``Abstained`` (with its reason) or silent (absent).
- **LLM half, pure pieces** (§3.4): the strict schema and prompt for purpose
  ``note_evidence``, quote -> segment snapping, the polarity / scope / boilerplate gates,
  typed coercion and the dissent classification. No call is made here.
- **Reconciler** (§3.5): rule x LLM per target. A disagreement adopts NEITHER (D1). The
  bedroom window (a deal-breaker inference) is adopted from the LLM only as a confirmation.

A missing mention is unknown, never "no" (D2). English only (I8).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional

# --------------------------------------------------------------------------- #
#  Versions (§3.14)                                                            #
# --------------------------------------------------------------------------- #
# RULES_VERSION covers the lexicon, segmenter, gates, coercion and reconciler; a change in
# rule OUTPUT without a bump fails the pinned digest test. PROMPT_VERSION covers the prompt,
# schema and LLM vocabulary; its hash is pinned too. A prompt bump never re-reads anything.
# v2 (2026-10-07): the Human's spot-check rulings — D25 (a text floor that disagrees with the
# floor a <digits><letter> unit implies is a conflict) and D26 (several application-type fees
# are summed) — and the codebook's "a nearer station named without minutes" (§4.13).
# v3 (2026-10-08, VERIFY V4-1/V4-2): negation that does not sit right before the cue ("does not
# have an elevator", "Washer/dryer not permitted", "Not pet friendly", "Rent stabilized: No",
# "This is not a no-fee apartment"), a polarity guard that abstains on any other negated
# positive cue, and gate 3's "a negator near the target's words" check for LLM-only readings.
# v4 (2026-10-08, VERIFY V6, the rehearsal's findings): an LLM bedroom window is adopted only
# when the rules read the same value; D24 needs a bedroom NOUN (never "one-bedroom", "three-
# bedroom", "1 bedroom apartment"); a move-in / pet / key / holding / coordination / admin
# deposit is never the security deposit (rules and gate 2); an LLM subway minute count may be
# scoped "nearby"; the non-residential gate reads hyphenated use lists ("Office-retail") and
# lets "residential" cancel a skip only when it describes the offered space.
# v5 (2026-10-16, found while building G20): "bedroom has a window", "bedroom with windows", "each
# bedroom has windows" read as NO bedroom window (the negative pattern took "has / with" before an
# optional article) and triggered the deal-breaker; "has / with" now count as negative only with "no".
RULES_VERSION = 5
PROMPT_VERSION = 1
LLM_PURPOSE = "note_evidence"

LONG_FRAGMENT = 300        # chars: past this, checks use a token window around the cue
WINDOW_TOKENS = 8

# --------------------------------------------------------------------------- #
#  Targets                                                                     #
# --------------------------------------------------------------------------- #
# Scored fields live in COLUMNS when the Listing has one (get_field reads columns first).
COLUMN_TARGETS = ("walkup_or_elevator", "floor", "laundry", "tenant_broker_fee", "is_no_fee",
                  "application_fee", "security_deposit", "is_rent_stabilized",
                  "utilities_included")
ATTRIBUTE_TARGETS = ("cat_friendly", "good_light", "dishwasher", "has_bedroom_window",
                     "ground_floor_busy_street", "subway_walk_min", "other_move_in_fees")
TARGETS = COLUMN_TARGETS + ATTRIBUTE_TARGETS
# Unscored facts shown beside the scored ones (never written to a scored field).
DISPLAY_TARGETS = ("below_grade", "rent_stabilized_building", "monthly_utility_fee")

CATEGORY_VALUES = {
    "walkup_or_elevator": ("elevator", "walkup"),
    "laundry": ("in_unit", "in_building", "none"),
}
TARGET_KIND = {
    "walkup_or_elevator": "category", "laundry": "category",
    "floor": "int", "subway_walk_min": "int",
    "tenant_broker_fee": "money", "application_fee": "money",
    "security_deposit": "deposit",
    "is_no_fee": "bool", "is_rent_stabilized": "bool", "cat_friendly": "bool",
    "good_light": "bool", "dishwasher": "bool", "has_bedroom_window": "bool",
    "ground_floor_busy_street": "bool",
    "utilities_included": "utilities",
    "other_move_in_fees": "fee_list",
}
INT_RANGE = {"floor": (1, 120), "subway_walk_min": (1, 30)}
MONEY_MAX = 1_000_000

# Facts about THIS apartment: rejected when the text describes another unit (§3.2).
# Laundry is unit-scoped only for in_unit (in_building / none are about the building).
UNIT_SCOPED = frozenset({"is_rent_stabilized", "floor", "dishwasher", "good_light",
                         "has_bedroom_window", "below_grade"})

# The three seed demo notes (nest/seed.py sample_listings) — never evidence. Kept as
# literals so this module stays import-light; a test pins them against the seed.
SEED_NOTES = frozenset({
    "Bright corner unit, quiet block.",
    "Agent listed for the landlord; charges a one-month broker fee and asks two months' deposit.",
    "Great price, but it's a 5th-floor walk-up with no laundry.",
})
FROM_SEARCH_PREFIX = "[from search]"

LABEL_RENT_STAB = "listing says rent-stabilized — verify with DHCR"
LABEL_APPROVAL = "with landlord approval"
LABEL_FARE = "per FARE disclosure"
LABEL_BELOW_GRADE = "at/below grade"
LABEL_RS_BUILDING = "listing says the building is rent-stabilized — unit not stated"
LABEL_APP_SUM = "sum of listed application fees"


# --------------------------------------------------------------------------- #
#  Data types                                                                  #
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Segment:
    """One sentence, bullet or list item. ``start``/``end`` index the ORIGINAL text
    (``text`` is that slice, the quotable span); ``nstart``/``nend`` index the global
    normalised text (``norm`` is that slice, used only for matching)."""

    index: int
    start: int
    end: int
    nstart: int
    nend: int
    text: str
    norm: str
    heading: Optional[str] = None      # the "X:" label a list item sits under, lower-cased


@dataclass(frozen=True)
class Fact:
    """A grounded reading of one target. ``quote`` is the original text of ``span`` (the
    supporting sentence/bullet, or contiguous ones merged); ``cue`` is the matched words
    inside it (the UI trims the quote around it). ``inferred`` marks D6/D23/D24 readings,
    whose ``label`` says how ("inferred from 'pet friendly'", "with landlord approval")."""

    target: str
    value: Any
    quote: str
    span: tuple
    cue: tuple
    rule: str
    inferred: bool = False
    label: Optional[str] = None
    detail: Optional[dict] = None
    spans: tuple = ()                  # every supporting segment span (highlighting)

    def to_dict(self) -> dict:
        return {"target": self.target, "value": self.value, "quote": self.quote,
                "span": list(self.span), "cue": list(self.cue), "rule": self.rule,
                "inferred": self.inferred, "label": self.label, "detail": self.detail,
                "spans": [list(s) for s in self.spans]}


@dataclass(frozen=True)
class Abstained:
    """The text mentions the target but the rules will not commit (hedge, scope, both
    cues, another unit). The reconciler treats it differently from silence (§3.5)."""

    target: str
    reason: str
    quote: str = ""
    span: Optional[tuple] = None

    def to_dict(self) -> dict:
        return {"target": self.target, "abstained": self.reason, "quote": self.quote,
                "span": list(self.span) if self.span else None}


@dataclass
class RuleReading:
    """The rule half's output for one text. ``results`` maps target -> Fact | Abstained;
    a silent target is absent. ``display`` holds unscored facts (DISPLAY_TARGETS).
    ``skipped`` is set (and everything else empty) for a non-residential ad;
    ``other_unit`` names the foreign unit designator when the text describes one;
    ``unit_floor`` = (designator, floor) when the listing's own unit implies a floor (D25 —
    the reconciler turns a floor reading that disagrees with it into a conflict)."""

    text: str
    results: dict = field(default_factory=dict)
    display: list = field(default_factory=list)
    segments: tuple = ()
    skipped: Optional[str] = None
    other_unit: Optional[str] = None
    unit_floor: Optional[tuple] = None

    def fact(self, target) -> Optional[Fact]:
        r = self.results.get(target)
        return r if isinstance(r, Fact) else None

    def facts(self) -> dict:
        return {t: r for t, r in self.results.items() if isinstance(r, Fact)}

    def to_dict(self) -> dict:
        return {"rules_version": RULES_VERSION, "skipped": self.skipped,
                "other_unit": self.other_unit,
                "unit_floor": list(self.unit_floor) if self.unit_floor else None,
                "results": {t: r.to_dict() for t, r in sorted(self.results.items())},
                "display": [f.to_dict() for f in self.display]}


# --------------------------------------------------------------------------- #
#  Normalisation (for matching only — the stored quote is always the original)  #
# --------------------------------------------------------------------------- #
# Built from code points so no invisible or look-alike character sits in the source.
_CHAR_MAP = {}
for _cp in (0x2018, 0x2019, 0x201A, 0x201B, 0x2032, 0x02BC, 0x0060, 0x00B4):
    _CHAR_MAP[chr(_cp)] = "'"                       # curly / prime / modifier apostrophes
for _cp in (0x201C, 0x201D, 0x201E, 0x201F, 0x2033):
    _CHAR_MAP[chr(_cp)] = '"'                       # curly double quotes
for _cp in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0xFE58, 0xFE63):
    _CHAR_MAP[chr(_cp)] = "-"                       # hyphens, en / em dashes, minus
for _cp in (0x00A0, 0x2002, 0x2003, 0x2007, 0x2009, 0x200A, 0x202F, 0x205F, 0x3000,
            0x09, 0x0B, 0x0C):
    _CHAR_MAP[chr(_cp)] = " "                       # non-breaking and other spaces, tabs
for _cp in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD):
    _CHAR_MAP[chr(_cp)] = ""                        # zero-width characters, soft hyphen
_CHAR_MAP[chr(0x0D)] = chr(0x0A)                    # CR -> newline
_CHAR_MAP[chr(0x2026)] = "."                        # an ellipsis character reads as a period
# Spaced compounds that must read as one word ("walk - down" -> "walk-down", "walk -in").
_JOIN_RE = re.compile(r"\b(?:walk|in)( *)-( *)(?=(?:up|down|in|unit|home|building)\b)")


class NormText:
    """A lower-cased, punctuation-normalised copy of a text plus a map back to it:
    ``map[i]`` is the original index of normalised char ``i``. Whitespace runs collapse
    to one space (one newline when the run held a line break)."""

    __slots__ = ("orig", "s", "map")

    def __init__(self, text: str):
        text = text or ""
        chars, idx = [], []
        for i, ch in enumerate(text):
            r = _CHAR_MAP.get(ch, ch)
            if r == "":
                continue
            low = r.lower()
            chars.append(low if len(low) == 1 else r)
            idx.append(i)
        out_c, out_i = [], []
        k, n = 0, len(chars)
        while k < n:
            c = chars[k]
            if c.isspace():
                j, newline = k, False
                while j < n and chars[j].isspace():
                    newline = newline or chars[j] == "\n"
                    j += 1
                out_c.append("\n" if newline else " ")
                out_i.append(idx[k])
                k = j
            else:
                out_c.append(c)
                out_i.append(idx[k])
                k += 1
        s = "".join(out_c)
        drop = set()
        for m in _JOIN_RE.finditer(s):
            for g in (1, 2):
                drop.update(range(m.start(g), m.end(g)))
        if drop:
            keep = [i for i in range(len(s)) if i not in drop]
            s = "".join(s[i] for i in keep)
            out_i = [out_i[i] for i in keep]
        self.orig = text
        self.s = s
        self.map = out_i

    def span(self, a: int, b: int) -> tuple:
        """Original (start, end) for the normalised range [a, b)."""
        if b <= a:
            p = self.map[a] if a < len(self.map) else len(self.orig)
            return (p, p)
        return (self.map[a], self.map[b - 1] + 1)


def normalize(text: str) -> str:
    """The matching form of a text (lower-case, straight quotes, ASCII dashes, collapsed
    whitespace, joined walk-up/-down/-in compounds). Never stored, never shown."""
    return NormText(text).s


def text_hash(text: str) -> str:
    """sha256 of the exact text read (the cache / currency key)."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
#  Segmenter (§3.3)                                                            #
# --------------------------------------------------------------------------- #
_BULLETS = frozenset(map(chr, (
    0x2022, 0x2023, 0x2043, 0x2219, 0x25AA, 0x25AB, 0x25CF, 0x25E6, 0x25A0, 0x25A1, 0x25C6,
    0x25BA, 0x2605, 0x2606, 0x2756, 0x27A4, 0x2192, 0x2714, 0x2713, 0x2705, 0x00B7,
    0x007C)))                       # bullets, check marks, arrows, middle dot and "|"
_CLOSERS = "\"')]*"
_ABBREV = frozenset({"approx", "st", "ave", "av", "apt", "no", "sq", "ft", "dr", "blvd", "rd",
                     "pl", "mt", "pkwy", "hwy", "ln", "ct", "bldg", "fl", "flr", "incl", "min",
                     "mins", "mo", "mos", "yr", "yrs", "ext", "vs", "mr", "mrs", "ms", "jr", "sr",
                     "e", "w", "n", "s", "est", "dept", "tel", "nr", "opp", "bet"})
# A street suffix can also END a sentence: "...dining on Cortelyou Road and Church Ave.
# Laundry right in the basement" (archive #236). It does when it follows a street name
# (a capitalised word or an ordinal) and the next word is capitalised; a prefix use
# ("on St. Nicholas Avenue") follows a lower-case word and stays joined.
_STREET_SUFFIX = frozenset({"st", "ave", "av", "blvd", "rd", "pl", "pkwy", "hwy", "ln", "ct",
                            "dr", "sq"})


def _abbrev_before(nt: NormText, i: int) -> bool:
    """Is the period at ``nt.s[i]`` the end of an abbreviation (Approx., St., Apt., ft.)
    rather than of a sentence?"""
    s = nt.s
    j = i
    while j > 0 and s[j - 1].isalpha():
        j -= 1
    word = s[j:i]
    if word not in _ABBREV or (j > 0 and s[j - 1].isalnum()):
        return False
    if word in _STREET_SUFFIX:
        prev = re.search(r"(\S+)\s+$", nt.orig[:nt.map[j]] if j < len(nt.map) else "")
        nxt = re.match(r"\s*[\"'(*]*(\S)", nt.orig[nt.map[i] + 1:])
        prev_is_name = bool(prev) and (prev.group(1)[:1].isupper() or
                                       re.fullmatch(r"\d+(?:st|nd|rd|th)", prev.group(1).lower()))
        if prev_is_name and nxt and nxt.group(1).isupper():
            return False
    return True


def _prev_nonspace(s: str, i: int) -> Optional[str]:
    j = i - 1
    while j >= 0 and s[j] == " ":
        j -= 1
    return None if j < 0 else s[j]


def _cut_points(nt: NormText) -> list:
    """Separator ranges ``(a, b)``: a segment ends at ``a`` and the next starts at ``b``."""
    s, orig, mp = nt.s, nt.orig, nt.map
    n = len(s)
    cuts = []
    dash_list = None            # the ORIGINAL dash char of an active "- item" list on this line
    i = 0
    while i < n:
        c = s[i]
        if c == "\n":
            cuts.append((i, i + 1))
            dash_list = None
            i += 1
            continue
        if c in _BULLETS:
            cuts.append((i, i + 1))
            i += 1
            continue
        if c in ".!?":
            j = i
            while j < n and s[j] in ".!?":
                j += 1
            k = j
            while k < n and s[k] in _CLOSERS:
                k += 1
            if (k == n or s[k] in " \n") and not (c == "." and j - i == 1 and _abbrev_before(nt, i)):
                cuts.append((k, k))
                i = k
                continue
            i = j
            continue
        if c == "*":
            j = i
            while j < n and s[j] == "*":
                j += 1
            before = s[i - 1] if i > 0 else "\n"
            after = s[j] if j < n else "\n"
            # A lone, spaced star is a list separator; "**" is bold; a star glued to the
            # next word ("Allowed *upon approval only") is a footnote that stays put.
            if j - i == 1 and before in " \n:" and after in " \n":
                cuts.append((i, j))
            i = j
            continue
        if c == "-":
            prev = _prev_nonspace(s, i)
            after = s[i + 1] if i + 1 < n else ""
            item_after = after == " " or after.isalnum() or after == "$"
            och = orig[mp[i]]
            line_start = prev is None or prev == "\n"
            if (line_start or prev in ":.!?") and item_after and (i == 0 or s[i - 1] in " \n:"):
                cuts.append((i, i + 1))
                if line_start or prev == ":":
                    dash_list = och
            elif (dash_list is not None and och == dash_list and i > 0 and s[i - 1] == " "
                  and item_after):
                cuts.append((i, i + 1))
            i += 1
            continue
        i += 1
    return cuts


_STRIP_LEAD = " \n*-:"
_STRIP_TAIL = " \n*"


def segments(text: str, nt: Optional[NormText] = None) -> tuple:
    """Split a description into ``Segment``s (sentences, bullets, list items)."""
    nt = nt or NormText(text)
    s = nt.s
    bounds, pos = [], 0
    for a, b in _cut_points(nt):
        bounds.append((pos, a))
        pos = b
    bounds.append((pos, len(s)))
    out, heading = [], None
    for a, b in bounds:
        while a < b and s[a] in _STRIP_LEAD:
            a += 1
        while b > a and s[b - 1] in _STRIP_TAIL:
            b -= 1
        if a >= b or not re.search(r"\w", s[a:b]):
            continue
        o0, o1 = nt.span(a, b)
        norm = s[a:b]
        out.append(Segment(index=len(out), start=o0, end=o1, nstart=a, nend=b,
                           text=nt.orig[o0:o1], norm=norm, heading=heading))
        if norm.endswith(":"):
            words = re.findall(r"[\w+&/-]+", norm[:-1])
            heading = " ".join(words[-4:]) or None
    return tuple(out)


def _tokens(norm: str) -> list:
    return [(m.start(), m.end()) for m in re.finditer(r"\S+", norm)]


def _region(seg: Segment, a: int, b: int) -> tuple:
    """The context of a cue at local [a, b): the whole segment, or +-8 tokens in a long one."""
    if len(seg.norm) <= LONG_FRAGMENT:
        return (0, len(seg.norm))
    toks = _tokens(seg.norm)
    first = next((k for k, (ts, te) in enumerate(toks) if te > a), 0)
    last = next((k for k in range(len(toks) - 1, -1, -1) if toks[k][0] < b), len(toks) - 1)
    lo = toks[max(0, first - WINDOW_TOKENS)][0]
    hi = toks[min(len(toks) - 1, last + WINDOW_TOKENS)][1]
    return (lo, hi)


# --------------------------------------------------------------------------- #
#  Source gates (§3.2)                                                         #
# --------------------------------------------------------------------------- #
def source_excluded(source, text) -> Optional[str]:
    """Why a stored note is NOT evidence, or None when it may be read: her own manual
    notes, the synthetic search-card stubs and the seed demos never count."""
    if str(source or "").strip().lower() == "manual":
        return "manual note"
    t = str(text or "").strip()
    if not t:
        return "no text"
    if t.lower().startswith(FROM_SEARCH_PREFIX):
        return "search-card stub"
    if t in SEED_NOTES:
        return "seed demo"
    return None


_COMMERCIAL_RE = re.compile(
    r"\b(?:office space|retail space|commercial space|warehouse|corner store|your business|"
    r"storefront|store front|"
    # v4 (VERIFY V6): a hyphenated use list ("Office-retail-professional space", "retail/office")
    r"(?:office|retail|commercial)(?:\s?[-/]\s?(?:office|retail|commercial|professional|medical))+"
    r"(?:\s+space)?)\b")
_COMMERCIAL_SUBJECT = re.compile(
    r"(?:\b(?:\d{1,2}(?:st|nd|rd|th)|first|second|ground|street|lobby)[- ]?(?:floor|level)?|"
    r"\bhome|\bco-?working|\bbelow|\bbuilding's|\bwith)\s*$")
# Words that offer residential space. "Residential" counts only when it describes the offered
# space ("residential unit", "for residential use") — never the surroundings ("residential
# buildings", "a mix of residential and retail activity", "a quiet, residential block"), v4.
_RESIDENTIAL_RE = re.compile(
    r"\b(?:bedrooms?|bdrms?|studios?|apartments?|apts?|residences?|\d ?br|"
    r"residential (?:units?|apartments?|rentals?|homes?|lease|living|use|space|tenants?)|"
    r"one-bedroom|1-bedroom|two-bedroom|2-bedroom|living room)\b")


def non_residential(text: str) -> Optional[str]:
    """The quote that marks a commercial ad (office / retail / warehouse), or None.
    A commercial mention that is a building feature of a residential listing ("1st floor
    commercial space", "home office space", "co-working space") does not count, and a
    text that offers residential space anywhere is never skipped."""
    nt = NormText(text)
    s = nt.s
    if _RESIDENTIAL_RE.search(s):
        return None
    for m in _COMMERCIAL_RE.finditer(s):
        if _COMMERCIAL_SUBJECT.search(s[max(0, m.start() - 20):m.start()]):
            continue
        for seg in segments(text, nt):
            if seg.nstart <= m.start() < seg.nend:
                return seg.text
        return text[slice(*nt.span(m.start(), m.end()))]
    return None


_DESIGNATOR_RES = (
    re.compile(r"#\s?([A-Za-z]{0,3}\d{1,4}[A-Za-z]{0,3}|[A-Za-z]{1,3})\b(?!\s+(?:choice|rated|"
               r"ranked|pick|in|best|spot|destination|selling)\b)"),
    re.compile(r"\b(?:[Aa]pt\.?|[Aa]partment|APARTMENT|[Uu]nit|UNIT|[Ss]uite|SUITE)\s*#?\s*"
               r"([A-Za-z]{0,2}\d{1,4}[A-Za-z]{0,2}|[A-Z]{1,2})\b(?![-'/])"),
)
_NOT_DESIGNATORS = frozenset({"a", "i", "is", "in", "on", "of", "at", "to", "an", "as", "by",
                              "or", "if", "it", "no", "so", "up", "we", "my", "be", "do", "go",
                              "me", "he", "us", "am", "pm", "ok"})


_NOT_A_UNIT_BEFORE = re.compile(r"\b(?:building|bldg|tower|phase|route|exit|lot|bus|line|"
                                r"school|district|pier|gate|platform)\.?\s*$", re.I)


def _unit_key(u) -> str:
    return re.sub(r"[^a-z0-9]", "", str(u or "").lower())


def other_unit(text: str, unit) -> Optional[str]:
    """The unit designator ("#2E", "Apt 3A", "Unit 403") the text names when it differs
    from the listing's own unit and the text never names that unit; else None. An
    unknown listing unit never triggers it (archive #157: listing #4E, ad for #2E)."""
    own = _unit_key(unit)
    if not own or str(unit).startswith("~"):
        return None
    seen, foreign = set(), None
    for rx in _DESIGNATOR_RES:
        for m in rx.finditer(text or ""):
            key = _unit_key(m.group(1))
            if not key or key in _NOT_DESIGNATORS:
                continue
            if _NOT_A_UNIT_BEFORE.search((text or "")[max(0, m.start() - 20):m.start()]):
                continue                    # "Building #2", "Exit #4", "Route #9"
            seen.add(key)
            if key != own and foreign is None:
                foreign = m.group(0).strip()
    if foreign is None or own in seen:
        return None
    return foreign


_UNIT_FLOOR_RE = re.compile(r"(\d{1,3})([a-z])")


def unit_floor(unit) -> Optional[tuple]:
    """D25 (the Human's ruling, 2026-10-07): ``(designator, floor)`` when the listing's unit is
    a ``<digits><letter>`` designator ("3A" -> ("3A", 3), "12F" -> ("12F", 12)); None for a
    purely numeric unit ("93" implies no floor), any other shape ("PHC", "5RW", "A9"), a seed
    unit ("~...") or no unit."""
    if unit is None or str(unit).startswith("~"):
        return None
    m = _UNIT_FLOOR_RE.fullmatch(_unit_key(unit))
    if not m:
        return None
    n = int(m.group(1))
    lo, hi = INT_RANGE["floor"]
    return (m.group(0).upper(), n) if lo <= n <= hi else None


def unit_floor_conflict(value, uf: tuple) -> str:
    """The reason a floor reading is not used (D25): it disagrees with the unit's floor."""
    return f"the description says floor {_fmt(value)}, but unit {uf[0]} implies floor {uf[1]}"


# --------------------------------------------------------------------------- #
#  Shared lexicon pieces                                                       #
# --------------------------------------------------------------------------- #
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
              "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
              "twelve": 12, "fifteen": 15, "twenty": 20}
_ORD_WORDS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
              "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
              "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
              "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
              "twentieth": 20, "ground": 1}
_MONEY = r"\$\s?(?P<usd>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<cents>\d{1,2}))?(?![\d,])"
_MONEY_RE = re.compile(_MONEY)
# Hedges that qualify what PRECEDES them ("Elevator Building (if applicable)", "Tenant pays
# if applicable") — they never reach forward into the next item ("Pet Information (if
# applicable) NO BROKER FEE") — and hedges that qualify their neighbourhood either way
# ("washer/dryer may be available", "possibly a dishwasher").
_HEDGE_LEFT_RE = re.compile(
    r"\b(?:if applicable|where applicable|when applicable|as applicable|may apply|may vary|"
    r"upon request|on request|tbd|to be determined|varies)\b")
_HEDGE_NEAR_RE = re.compile(r"\b(?:may be|might|possibly|may(?!\s+\d))\b")   # not "May 1st"
_APPLICABLE_RE = re.compile(r"\b(?:if|where|when|as) applicable\b")
_SCOPE_RE = re.compile(
    r"\b(?:select (?:homes|units|residences|apartments)|in select|some (?:units|apartments|homes|"
    r"residences)|other (?:available )?(?:units|apartments)|similar (?:unit|apartment)|"
    r"available upgrade|upgrade (?:available|option)|an? (?:available )?upgrade|optional|"
    r"certain (?:units|apartments)|model (?:unit|apartment))\b")
_BOILERPLATE_RE = re.compile(
    r"\b(?:discriminat\w*|fair housing|equal housing|equal opportunity|source of income)\b")
_NEGATOR = r"(?:no|not|non|without|never|zero|isn't|aren't|doesn't|does not|do not|don't)"
# v3: negation that does not sit right before the cue (V4-1). A negated verb before the noun
# ("does not have an elevator", "doesn't get much natural light", "lacks a dishwasher"), a
# negated permission ("do not allow pets"), and a negated predicate after the noun ("Washer/dryer
# not permitted", "Dishwasher not included"). "<label>: No" forms live in each lexicon.
_NEG_DO = r"(?:(?:does|do|did|will|can) not|doesn't|don't|didn't|won't|cannot|can't)"
_NEG_HAS = (rf"(?:{_NEG_DO}\s+(?:have|has|offer|include|feature|come with|provide|contain|get|"
            r"receive)|lacks?|lacking)")
_NEG_ALLOW = rf"(?:{_NEG_DO}\s+(?:allow|permit|accept|welcome))"
_NEG_AFTER = (r"\s*:?\s*(?:is |are )?(?:not|never)\s+(?:allowed|permitted|included|available|"
              r"provided|offered|accepted|installed)\b")
# A negating word, and what ends a clause (a negator past it speaks about something else:
# "stabilized rent, no broker fee"). "No fee" / "no smoking" / "no stairs" / "no pets" and the
# "non-" compounds ("non-smoking") negate their own noun, not a cue after them; "not only" /
# "not just" and the sales idioms ("Don't miss this sunny unit", "won't last", "cannot be beat")
# do not negate at all.
_NOT_IDIOM = (r"(?!\s+(?:only|just|miss|last|beat|be beat|wait|hesitate|find|disappoint\w*|"
              r"be disappointed|get better)\b)")
_NEG_WORD_RE = re.compile(r"\bno(?![- ](?:(?:broker'?s?|brokerage) )?fees?\b|[- ]smok|[- ]stairs\b|"
                          r"[- ]steps\b|[- ]pets?\b)\b|\bnon\b(?!-)|"
                          rf"(?:\b(?:not|cannot)|n't)\b{_NOT_IDIOM}|"
                          r"\b(?:none|without|never|lacks?|lacking|nor|neither|zero|hardly|"
                          r"barely)\b")
_CLAUSE_BREAK_RE = re.compile(r"[,;:.!?()\[\]]|\s-\s|\b(?:but|although|though|however|while|"
                              r"whereas|and)\b")
# The polarity guard (v3): a positive cue with a negator up to this many tokens before it in
# its clause ("No access to an elevator", "It is not a bright apartment", "No dogs or cats
# allowed"), or a bare "no" closing it ("Elevator - no."), is not read as a positive. The
# lexicon's negatives above give the stated "no" values; the guard only abstains, so a
# negation form the lexicon does not know can never become a wrong positive.
NEG_GUARD_TOKENS = 4
# A question answered "no" in the next segment ("Dishwasher? No.", "Elevator? None.").
_ANSWER_NO_RE = re.compile(r"^\W*(?:no|none|nope|not (?:allowed|permitted|available|included))\b")
_NEG_CLOSE_RE = re.compile(r"\s*(?:[:(]\s*|-\s+)?(?:no|none|not)\s*(?:[.,;!)]|$)")


def _negated_cue(work: str, a: int, b: int) -> Optional[str]:
    """The negated words around a positive cue at [a, b) of ``work`` (the guard), or None."""
    before = _tokens(work[:a])[-NEG_GUARD_TOKENS:]
    lo = before[0][0] if before else a
    for n in _NEG_WORD_RE.finditer(work, lo, a):
        if not _CLAUSE_BREAK_RE.search(work[n.end():a]):
            return work[n.start():b].strip()
    m = _NEG_CLOSE_RE.match(work, b)
    if m:
        return work[a:m.end()].strip(" .,;!")
    return None


def _money(m) -> float:
    """Dollars from a match of a pattern built on ``_MONEY`` (named groups usd/cents)."""
    whole = m.group("usd").replace(",", "")
    cents = m.group("cents") or ""
    return round(float(whole + ("." + cents if cents else "")), 2)


def _num(word: str) -> Optional[int]:
    w = (word or "").strip().lower()
    if w.isdigit():
        return int(w)
    return _NUM_WORDS.get(w)


def _ord(word: str) -> Optional[int]:
    w = (word or "").strip().lower()
    m = re.fullmatch(r"(\d{1,3})(?:st|nd|rd|th)", w)
    if m:
        return int(m.group(1))
    return _ORD_WORDS.get(w)


@dataclass(frozen=True)
class _Hit:
    """One cue matched in one segment (local offsets into ``seg.norm``)."""

    target: str
    value: Any
    seg: Segment
    a: int
    b: int
    rule: str
    kind: str = "fact"                 # fact | abstain | marker (a laundry sub-kind)
    reason: Optional[str] = None
    inferred: bool = False
    label: Optional[str] = None
    detail: Optional[dict] = None


def _overlaps(a, b, spans) -> bool:
    return any(a < e and s < b for s, e in spans)


def _mask(norm: str, patterns) -> str:
    """Blank out false-friend phrases (same length, so offsets are unchanged)."""
    chars = list(norm)
    for rx in patterns:
        for m in rx.finditer(norm):
            for k in range(m.start(), m.end()):
                chars[k] = " "
    return "".join(chars)


def _token_window(norm: str, a: int, b: int, n: int) -> tuple:
    """(lo, hi) covering the cue at [a, b) plus ``n`` tokens on each side."""
    toks = _tokens(norm)
    if not toks:
        return (0, len(norm))
    first = next((k for k, (ts, te) in enumerate(toks) if te > a), len(toks) - 1)
    last = next((k for k in range(len(toks) - 1, -1, -1) if toks[k][0] < b), first)
    return (toks[max(0, first - n)][0], toks[min(len(toks) - 1, last + n)][1])


HEDGE_TOKENS = 5


def _hedge_reason(norm: str, a: int, b: int) -> Optional[str]:
    """The hedge that binds to the words at [a, b) of ``norm``, as a reason, or None."""
    lo, hi = _token_window(norm, a, b, HEDGE_TOKENS)
    m = _HEDGE_LEFT_RE.search(norm, a, hi) or _HEDGE_NEAR_RE.search(norm, lo, hi)
    return f"hedged: '{m.group(0)}'" if m else None


def _hedged(seg: Segment, a: int, b: int, unit_scoped: bool) -> Optional[str]:
    """Why a cue is not a commitment: a hedge within +-5 tokens (a hedge binds to its own
    phrase — "Elevator Building (if applicable)" — not to a whole run-on bullet list), or,
    for a unit-scoped target, a scope breaker in the cue's context ("select homes")."""
    why = _hedge_reason(seg.norm, a, b)
    if why:
        return why
    if unit_scoped:
        lo, hi = _region(seg, a, b)
        m = _SCOPE_RE.search(seg.norm[lo:hi])
        if m:
            return f"scope: '{m.group(0)}'"
    return None


# --------------------------------------------------------------------------- #
#  Generic cue engine (boolean / category targets)                             #
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _Cue:
    rule: str
    rx: Any
    value: Any
    inferred: bool = False
    label: Optional[str] = None        # "{cue}" is replaced by the matched words


def _c(rule, pattern, value, inferred=False, label=None):
    return _Cue(rule, re.compile(pattern), value, inferred, label)


@dataclass(frozen=True)
class _Lex:
    target: str
    positives: tuple
    negatives: tuple = ()
    false_friends: tuple = ()
    hedges: tuple = ()                 # (regex, reason) target-specific -> abstain
    unit_scoped: bool = False
    approval: Any = None               # D23: an approval hedge near a positive -> inferred
    negated: tuple = ()                # v3: a negated cue that states no value ("Not a walk-up")


def _scan(seg: Segment, lex: _Lex) -> list:
    """All hits of one target in one segment: false friends masked, negated cues abstain and
    are masked, negative spans found first, positives inside a negative span dropped; each
    hit then checked for hedges, scope and an opposite cue in its context (-> abstain)."""
    work = _mask(seg.norm, lex.false_friends)
    hits, neg_spans = [], []
    for cue in lex.negated:
        for m in cue.rx.finditer(work):
            hits.append(_Hit(lex.target, None, seg, m.start(), m.end(), cue.rule, kind="abstain",
                             reason=f"negated: '{work[m.start():m.end()].strip()}'"))
    work = _mask(work, [cue.rx for cue in lex.negated])
    for cue in lex.negatives:
        for m in cue.rx.finditer(work):
            neg_spans.append((m.start(), m.end()))
            hits.append(_Hit(lex.target, cue.value, seg, m.start(), m.end(), cue.rule,
                             inferred=cue.inferred, label=_label(cue, seg, m)))
    for cue in lex.positives:
        for m in cue.rx.finditer(work):
            if _overlaps(m.start(), m.end(), neg_spans):
                continue
            if _overlaps(m.start(), m.end(), [(h.a, h.b) for h in hits if h.value == cue.value]):
                continue
            neg = _negated_cue(work, m.start(), m.end())
            if neg:
                hits.append(_Hit(lex.target, None, seg, m.start(), m.end(), cue.rule,
                                 kind="abstain", reason=f"negated: '{neg}'"))
                continue
            inferred, label = cue.inferred, _label(cue, seg, m)
            if lex.approval is not None:
                lo, hi = _token_window(work, m.start(), m.end(), WINDOW_TOKENS)
                if lex.approval.search(work[lo:hi]):
                    # "Pets Allowed *upon approval only": allowed, labelled as conditional.
                    label = f"{label}, {LABEL_APPROVAL}" if label else LABEL_APPROVAL
                    inferred = True
            hits.append(_Hit(lex.target, cue.value, seg, m.start(), m.end(), cue.rule,
                             inferred=inferred, label=label))
    return _settle(seg, hits, lex.hedges, lex.unit_scoped, work)


def _label(cue: _Cue, seg: Segment, m) -> Optional[str]:
    if not cue.label:
        return None
    return cue.label.replace("{cue}", seg.norm[m.start():m.end()].strip(" -*:"))


def _settle(seg: Segment, hits: list, hedges=(), unit_scoped=False, work=None) -> list:
    """Turn raw hits into fact / abstain hits: a target-specific or generic hedge, a scope
    breaker (unit-scoped targets) or an opposite-valued cue in the same context abstains."""
    out = []
    work = work if work is not None else seg.norm
    for h in hits:
        if h.kind != "fact":
            out.append(h)
            continue
        lo, hi = _region(seg, h.a, h.b)
        wlo, whi = _token_window(work, h.a, h.b, WINDOW_TOKENS)
        reason = None
        for rx, why in hedges:
            if rx.search(work[wlo:whi]):
                reason = why
                break
        reason = reason or _hedged(seg, h.a, h.b, unit_scoped)
        if reason is None:
            for o in hits:
                if o is not h and o.kind == "fact" and o.value != h.value and lo <= o.a < hi:
                    reason = (f"both '{_fmt(h.value)}' and '{_fmt(o.value)}' cues in one "
                              f"clause")
                    break
        if reason:
            out.append(_Hit(h.target, h.value, seg, h.a, h.b, h.rule, kind="abstain",
                            reason=reason))
        else:
            out.append(h)
    return out


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, dict) and "months" in v:
        return f"{_g(v['months'])} month(s)"
    if isinstance(v, dict) and "dollars" in v:
        return f"${_g(v['dollars'])}"
    if isinstance(v, float):
        return _g(v)
    return str(v)


def _g(x) -> str:
    return f"{x:g}" if isinstance(x, float) else str(x)


# --------------------------------------------------------------------------- #
#  Per-target lexicons                                                         #
# --------------------------------------------------------------------------- #
_ELEVATOR = _Lex(
    "walkup_or_elevator",
    positives=(
        _c("elevator.word", r"\belevators?\b", "elevator"),
    ),
    negatives=(
        _c("elevator.neg", rf"\b{_NEGATOR}[- ](?:an? |any |working )?elevators?\b"
                           r"|\bnon-?elevator\b|\belevators?\s*:\s*(?:no|none)\b"
                           rf"|\b{_NEG_HAS}\s+(?:an? |any |a working )?elevators?\b", "walkup"),
        _c("walkup.word", r"\bwalk-?ups?\b|\bwalk up\b(?!\s+(?:to|the|a|from|and|or|into|onto)\b)"
                          r"(?<!short walk up)(?<!quick walk up)(?<!easy walk up)", "walkup"),
        _c("walkup.flights", r"\b(?:\d|one|two|three|four|five|six)\s+flights?\b"
                             r"(?:\s+(?:up|of stairs))?", "walkup"),
    ),
    # "Not a walk-up" says what the building is not, and "Elevator not available" may be a
    # service note: neither is read as a value.
    negated=(
        _c("walkup.negated", r"\b(?:not|isn't|is not|never)\s+(?:a |an )?(?:walk-?ups?|walk up)\b|"
                             r"\bwalk-?ups?\s*:\s*(?:no|none)\b", None),
        _c("elevator.negated", rf"\belevators?{_NEG_AFTER}", None),
    ),
)

_PET_FALSE_FRIENDS = (
    re.compile(r"\bpets? (?:fees?|deposits?|rent|information|info|spa|wash(?:ing)?(?: station)?|"
               r"grooming|park|relief(?: area)?|run|policy|screening)\b"),
    re.compile(r"\bdog (?:runs?|parks?|walkers?|washing|spa)\b"),
)
_APPROVAL_RE = re.compile(
    r"\b(?:upon|on|with|after|pending|subject to)\s+(?:\w+\s+){0,2}approval\b|"
    r"\bcase[- ]by[- ]case\b|\bapproval (?:only|required)\b")
_CATS = _Lex(
    "cat_friendly",
    positives=(
        _c("cats.yes", r"\bcats? (?:are |is )?(?:allowed|ok|okay|welcome|welcomed|friendly|"
                       r"permitted|accepted)\b|\bcat[- ]friendly\b|\bcats only\b|"
                       r"\bcats and (?:small )?dogs (?:are )?(?:allowed|welcome|ok|okay)\b|"
                       r"\bcats?\s*:\s*(?:yes|allowed|ok|okay)\b", True),
        _c("pets.yes", r"\b(?:small |all )?pets? (?:are |is )?(?:allowed|ok|okay|welcome|welcomed|"
                       r"permitted|accepted)\b|\bpet[- ]friendly\b|"
                       r"\bpets?\s*:\s*(?:yes|allowed|ok|okay|welcome)\b|"
                       # "Pets will be considered" — a cue only so the hedge can abstain on it
                       r"\bpets? (?:will be |are |may be )?(?:considered|negotiable)\b", True,
           inferred=True, label="inferred from '{cue}'"),
    ),
    negatives=(
        _c("pets.no", rf"\b(?:no|zero)[- ](?:pets?|cats?|animals?)\b(?: of any kind)?|"
                      r"\b(?:pets?|cats?|animals?) (?:are |is )?(?:not|never) (?:allowed|permitted|"
                      r"accepted|welcome)\b|\bpet[- ]free\b|"
                      r"\b(?:pets?|cats?)\s*:\s*(?:no|none|not allowed)\b|"
                      r"\b(?:does|do) not (?:allow|accept|permit) (?:pets|cats|animals)\b|"
                      # v3: "Not pet friendly", "Pet friendly: No", "Pets allowed: No",
                      # "We don't allow pets", "Pets are prohibited"
                      r"\b(?:not|isn't|is not|aren't|are not|never)\s+(?:a |very )?(?:pet|cat)[- ]"
                      r"friendly\b|"
                      r"\b(?:pets?|cats?)(?:[- ]friendly| (?:are |is )?(?:allowed|ok|okay|welcome|"
                      r"permitted|accepted))\s*:\s*(?:no|none)\b|"
                      rf"\b{_NEG_ALLOW}\s+(?:any )?(?:pets|cats|animals)\b|"
                      r"\b(?:pets?|cats?|animals?) (?:are |is )?(?:prohibited|forbidden|banned)\b",
           False),
    ),
    false_friends=_PET_FALSE_FRIENDS,
    approval=_APPROVAL_RE,
    hedges=((re.compile(r"\bwill be considered\b|\bconsidered\b|\bnegotiable\b|"
                        r"\bask (?:us )?about pets\b|\bmay be allowed\b"), "hedged: pets considered"),),
)

_LIGHT_FALSE_FRIENDS = (
    re.compile(r"\blight (?:fixtures?|bulbs?|switch(?:es)?|rail|industrial|wood|colou?red|"
               r"cabinetry|cabinets|grey|gray|beige|oak|tones?|blue|green|pink)\b"),
    re.compile(r"\blight-(?:colou?red|wood|toned)\b"),
    re.compile(r"\bbright (?:red|blue|green|yellow|white|orange|pink|colou?rs?|future|lights?|side|"
               r"horizons)\b"),
)
_LIGHT = _Lex(
    "good_light",
    positives=(
        _c("light.bright", r"\bbright(?:ly lit)?\b", True, label="listing says '{cue}'"),
        _c("light.sunny", r"\bsunny\b|\bsun[- ]?(?:lit|drenched|filled|soaked|splashed|kissed)\b|"
                          r"\bsunlit\b|\blight[- ](?:filled|drenched)\b", True,
           label="listing says '{cue}'"),
        _c("light.natural", r"\bnatural (?:sun)?light\b|\bsunlight\b|"
                            r"\b(?:abundance|abundant|plenty|lots|tons|loads|full) of (?:natural )?"
                            r"(?:sun)?light\b|\b(?:great|good|excellent|amazing|incredible|beautiful|"
                            r"wonderful|strong|ample|abundant|lovely|fantastic) (?:natural )?light\b|"
                            r"\bflooded with (?:natural )?(?:sun)?light\b", True,
           label="listing says '{cue}'"),
        _c("light.south", r"\bsouth(?:ern)?[- ]facing\b|\bsouth(?:ern)? exposure\b", True,
           label="listing says '{cue}'"),
    ),
    negatives=(
        _c("light.neg", r"\b(?:little|limited|minimal|low|poor|no|not much|lacks?|lacking|"
                        r"without)\s+(?:natural\s+)?(?:sun)?light\b|"
                        r"\b(?:dark|dim)\s+(?:apartment|unit|studio|room|space|home)\b|"
                        r"\b(?:apartment|unit|studio|space) is (?:quite |very |a bit |rather )?dark\b|"
                        r"\b(?:not|isn't|aren't|wasn't) (?:very |that |so |too |particularly )?"
                        r"(?:bright|sunny)\b|"
                        # v3: "does not get much natural light", "doesn't get a lot of light"
                        rf"\b{_NEG_HAS}\s+(?:much |a lot of |lots of |tons of |a ton of |any |enough |"
                        r"great |good |direct |a great deal of )?(?:natural\s+)?(?:sun)?light\b",
           False),
    ),
    false_friends=_LIGHT_FALSE_FRIENDS,
    hedges=((re.compile(r"\bsome (?:natural )?(?:sun)?light\b"), "qualified: 'some light'"),),
    unit_scoped=True,
)

_DISHWASHER = _Lex(
    "dishwasher",
    positives=(_c("dishwasher.word", r"\bdish ?washers?\b(?![- ]?(?:ready|safe|friendly))", True),),
    negatives=(_c("dishwasher.neg", rf"\b{_NEGATOR} (?:a |an )?dish ?washers?\b|"
                                    r"\bdish ?washers?\s*:\s*(?:no|none)\b|"
                                    rf"\b{_NEG_HAS}\s+(?:a |an |any )?dish ?washers?\b|"
                                    rf"\bdish ?washers?{_NEG_AFTER}", False),),
    false_friends=(re.compile(r"\bdish ?washers? (?:cleaning )?(?:tablets?|pods?|pacs?|detergent|"
                              r"cleaner|salt|hook-?ups?)\b"),),
    unit_scoped=True,
)

_GFBS = _Lex(
    "ground_floor_busy_street",
    positives=(),
    negatives=(
        _c("street.rear", r"\brear[- ]facing\b|\bback[- ]facing\b|\bcourtyard[- ]facing\b|"
                          r"\bfac(?:es|ing) (?:the )?(?:rear|back|courtyard|garden|yard|backyard)\b|"
                          r"\bnot street[- ]facing\b|\bfacing away from the street\b|"
                          r"\b(?:at|in) the (?:rear|back) of the building\b", False),
    ),
    unit_scoped=True,
)
_BUSY_RE = re.compile(r"\b(?:busy|bustling|main|high-traffic|heavily trafficked|noisy) "
                      r"(?:street|avenue|road|boulevard|intersection|thoroughfare|corner)\b")


# --------------------------------------------------------------------------- #
#  Aggregation (segment hits -> one listing-level result per target)           #
# --------------------------------------------------------------------------- #
def _merge_quote(nt: NormText, hits: list, basis) -> tuple:
    """(quote, span, spans) for the supporting segments: contiguous segments merge into
    one quote ("6th floor walk up. No elevator."); the quote is the group holding the
    ``basis`` hit (so its cue always lies inside the quote), ``spans`` lists every group."""
    segs = sorted({h.seg.index: h.seg for h in hits}.values(), key=lambda s: s.index)
    groups, cur = [], [segs[0]]
    for sg in segs[1:]:
        if sg.index == cur[-1].index + 1:
            cur.append(sg)
        else:
            groups.append(cur)
            cur = [sg]
    groups.append(cur)
    spans = tuple((g[0].start, g[-1].end) for g in groups)
    primary = next(sp for g, sp in zip(groups, spans)
                   if any(sg.index == basis.seg.index for sg in g))
    return nt.orig[primary[0]:primary[1]], primary, spans


def _as_fact(nt: NormText, target, value, hits: list, detail=None) -> Fact:
    """One Fact from the agreeing hits of a target. An explicit statement outranks an
    inference ("Cats allowed" + "pet friendly" is a plain, uninferred fact); only when every
    hit is inferred is the fact inferred, with the D23 approval wording winning the label."""
    def order(h):
        return (h.seg.index, h.a)

    plain = [h for h in hits if not h.inferred]
    if plain:
        basis = min(plain, key=order)
        inferred, label = False, basis.label
    else:
        basis = min(hits, key=order)
        inferred, label = True, _combine_labels([h.label for h in hits])
    quote, span, spans = _merge_quote(nt, hits, basis)
    cue = nt.span(basis.seg.nstart + basis.a, basis.seg.nstart + basis.b)
    return Fact(target=target, value=value, quote=quote, span=span, cue=cue, rule=basis.rule,
                inferred=inferred, label=label, detail=detail, spans=spans)


def _combine_labels(labels) -> Optional[str]:
    """One label for several inferred hits: the approval wording wins when any hit is
    approval-hedged (D23), with the pets inference kept in front of it."""
    labels = [l for l in labels if l]
    if not labels:
        return None
    appr = [l for l in labels if LABEL_APPROVAL in l]
    return appr[0] if appr else labels[0]


def _abstain(nt: NormText, target, hits: list, reason=None) -> Abstained:
    h = min(hits, key=lambda x: (x.seg.index, x.a))
    return Abstained(target=target, reason=reason or h.reason or "ambiguous",
                     quote=h.seg.text, span=(h.seg.start, h.seg.end))


def _resolve(nt: NormText, target, hits: list):
    """Generic listing-level decision: agreeing facts -> Fact; disagreeing facts ->
    Abstained; only abstentions -> Abstained; nothing -> None (silent). A clear statement
    elsewhere outranks a hedged mention of the same target."""
    facts = [h for h in hits if h.kind == "fact"]
    if facts:
        values = []
        for h in facts:
            if h.value not in values:
                values.append(h.value)
        if len(values) > 1:
            return _abstain(nt, target, facts,
                            "the description says both " +
                            " and ".join(f"'{_fmt(v)}'" for v in values))
        return _as_fact(nt, target, values[0], facts)
    abst = [h for h in hits if h.kind == "abstain"]
    if abst:
        return _abstain(nt, target, abst)
    return None


# --------------------------------------------------------------------------- #
#  Laundry (§3.3, D7)                                                          #
# --------------------------------------------------------------------------- #
_W_D = r"(?:washers?(?:\s*(?:/|and|&|-)\s*dryers?)?|w/d|washer-dryer|laundry)"
_LAUNDRY_FALSE_FRIENDS = (
    re.compile(r"\b(?:w/d|washer(?:\s*(?:/|and|&)\s*dryer)?|dryer)\s+hook-?ups?\b"),
    re.compile(r"\bhook-?ups? for (?:a |your )?(?:washer|w/d)\b"),
    re.compile(r"\b(?:dish ?washers?|washing machine|washer) (?:cleaning )?(?:tablets?|pods?|"
               r"pacs?|detergent)\b"),
    re.compile(r"\blaundry (?:bag|basket|detergent|service|pick-?up|delivery)\b"),
)
_PROX = (r"(?:next door|(?:\d+(?:\.\d+)?|a|one|two|three|a few|few|couple of|a couple of) "
         r"blocks? (?:away|from here|down)|a block from|blocks? away|around the corner|"
         r"(?:in )?close proximity|nearby|near by|close by|down the (?:street|block)|"
         r"across the street|on the corner|steps away|\d+[- ]min(?:ute)?s? (?:walk|away)|"
         r"a short walk|within walking distance|along \w+ (?:street|st|avenue|ave)|"
         r"in the (?:building|one) next door|in the next building)")
# A laundry noun and a proximity locative in one clause, with no other laundry noun between
# them ("Laundry in the building and a laundromat nearby" pairs "laundromat" with "nearby").
_LAUNDRY_NEARBY_RE = re.compile(
    rf"\blaundr(?:y|omats?|ies)\b(?:(?!laundr)[^.;!?]){{0,40}}?\b{_PROX}|"
    rf"\b{_PROX}(?:(?!laundr)[^.;!?]){{0,20}}?\blaundr(?:y|omats?)\b")
_IN_UNIT_AFTER = r"(?:\s+in (?:the |your |this |each )?(?:unit|apartment|home))?"
_WD_NOUN = r"(?:washers?(?:\s*(?:/|and|&|-)\s*dryers?)?|w/d|washer-dryer|washing machines?)"
_LAUNDRY_NONE_RE = re.compile(
    r"\bno (?:on[- ]?site |in[- ]building |building |common |shared )?laundry\b"
    r"(?! in (?:the |your )?(?:unit|apartment|home))(?:\s+(?:room|facilities|in (?:the )?building|"
    r"on (?:site|premises)))?|"
    # v3: "Laundry in building: No", "Laundry room: none", "On-site laundry: no"
    r"\b(?:(?:on[- ]?site|in[- ]building|building|common|shared) )?laundry(?: rooms?| facilities)?"
    r"(?: in (?:the )?building| on[- ]?site| on (?:the )?premises)?\s*:\s*(?:none|no)\b|"
    # v3: "does not have laundry in the building", "Laundry is not available in the building"
    rf"\b{_NEG_HAS}\s+(?:any |a )?(?:on[- ]?site |in[- ]building |building |common |shared )?"
    r"laundry\b(?! in (?:the |your )?(?:unit|apartment|home))(?:\s+(?:room|facilities|"
    r"in (?:the )?building|on (?:site|premises)))?|"
    r"\blaundry(?: rooms?| facilities)? (?:is |are )?(?:not|never) (?:available|offered|provided|"
    r"included)\b(?! in (?:the |your )?(?:unit|apartment|home))")
_LAUNDRY_UNIT_NEG_RE = re.compile(
    rf"\bno (?:in[- ](?:unit|home) )?(?:washers?(?:\s*(?:/|and|&)\s*dryers?)?|w/d|washer-dryer)\b|"
    r"\bno (?:laundry|w/d|washer) in (?:the |your )?(?:unit|apartment|home)\b|"
    r"\bno in[- ](?:unit|home) (?:laundry|washer|w/d)\b|"
    # v3: "Washer/dryer not permitted", "Washers and dryers are not allowed in the apartment",
    # "doesn't have a washer/dryer", "W/D in unit: No"
    rf"\b(?:in[- ]unit )?{_WD_NOUN}(?:\s+in[- ](?:the )?(?:unit|apartment|home))?{_NEG_AFTER}"
    rf"{_IN_UNIT_AFTER}|"
    rf"\b(?:{_NEG_HAS}|{_NEG_ALLOW})\s+(?:a |an |any |its own |their own )?(?:in[- ]unit )?"
    rf"(?:{_WD_NOUN}|laundry){_IN_UNIT_AFTER}\b|"
    rf"\b(?:in[- ]unit (?:laundry|{_WD_NOUN})|{_WD_NOUN}(?: in[- ]unit)?)\s*:\s*(?:no|none)\b")
_LAUNDRY_UNIT_RES = (
    ("laundry.in_unit", re.compile(
        rf"\bin[- ](?:unit|home|apartment|residence|suite)\s+{_W_D}\b|"
        rf"\b(?:private|personal|your own) {_W_D}\b|"
        rf"\b{_W_D}\s*:?\s+(?:is |are )?(?:located )?(?:right )?in[- ]?(?:the |each |every |your |this )?"
        r"(?:unit|apartment|home|residence)\b(?!\s*#?\s*[a-z]?\d)")),
)
_LAUNDRY_BUILDING_RES = (
    ("laundry.room", re.compile(r"\blaundry (?:rooms?|facilities|facility|center|centre|area|"
                                r"lounge)\b")),
    ("laundry.onsite", re.compile(r"\b(?:on[- ]?site|in[- ]building|common|shared|building) "
                                  r"laundry\b|\blaundromat in (?:the )?building\b")),
    ("laundry.in_building", re.compile(
        r"\blaundr(?:y|omat)\b[^.;!?]{0,40}?\b(?:in|inside) (?:the |this |our )?(?:building|"
        r"basement|cellar|lobby)\b|"
        r"\blaundry (?:is )?(?:located )?(?:on|in) (?:the )?(?:premises|site|every floor|each floor|"
        r"lobby(?: level| floor)?|ground floor|basement|\w+ floor)\b|"
        r"\blaundry (?:facilities )?(?:right )?(?:downstairs|on[- ]premises|on[- ]site)\b|"
        r"\blaundry (?:and|&) [a-z -]{0,25}\bbuilding\b|"
        r"\b(?:building|bldg|bu[il]{1,3}ding)\s+(?:w/|w|with|has|offers|features|includes)\s+"
        r"(?:\w+\s+){0,2}laundry\b|"
        r"\bwashers? (?:and|&) dryers? (?:for (?:tenants|residents)|in the (?:building|basement|"
        r"laundry room))\b")),
)
_BARE_WD_RE = re.compile(r"^(?:a |the |full[- ]size |in[- ]unit )?(?:washers?\s*(?:/|and|&|-)\s*"
                         r"dryers?|w/d)\b")


def _laundry_hits(seg: Segment) -> list:
    work = _mask(seg.norm, _LAUNDRY_FALSE_FRIENDS)
    hits = []
    near_spans = []
    for m in _LAUNDRY_NEARBY_RE.finditer(work):
        near_spans.append((m.start(), m.end()))
        hits.append(_Hit("laundry", "none", seg, m.start(), m.end(), "laundry.nearby",
                         kind="marker", reason="nearby"))
    none_spans = []
    for m in _LAUNDRY_NONE_RE.finditer(work):
        none_spans.append((m.start(), m.end()))
        hits.append(_Hit("laundry", "none", seg, m.start(), m.end(), "laundry.neg",
                         kind="marker", reason="none"))
    uneg_spans = []
    for m in _LAUNDRY_UNIT_NEG_RE.finditer(work):
        if _overlaps(m.start(), m.end(), none_spans):
            continue
        uneg_spans.append((m.start(), m.end()))
        hits.append(_Hit("laundry", None, seg, m.start(), m.end(), "laundry.unit_neg",
                         kind="marker", reason="unit_neg"))
    blocked = near_spans + none_spans + uneg_spans

    def guarded(value, m, rule):
        neg = _negated_cue(work, m.start(), m.end())
        if neg:                              # v3 polarity guard: "Without a laundry room"
            blocked.append((m.start(), m.end()))
            return _Hit("laundry", value, seg, m.start(), m.end(), rule, kind="abstain",
                        reason=f"negated: '{neg}'")
        return _Hit("laundry", value, seg, m.start(), m.end(), rule)

    for rule, rx in _LAUNDRY_UNIT_RES:
        for m in rx.finditer(work):
            if _overlaps(m.start(), m.end(), blocked):
                continue
            hits.append(guarded("in_unit", m, rule))
    if not any(h.value == "in_unit" for h in hits):
        m = _BARE_WD_RE.match(work.strip())
        if m and len(_tokens(seg.norm)) <= 5 and not _overlaps(0, len(work), blocked):
            head = seg.heading or ""
            neg = _negated_cue(work.strip(), m.start(), m.end())
            if neg:                          # v3 polarity guard: "Washer/dryer - no."
                hits.append(_Hit("laundry", "in_unit", seg, 0, len(seg.norm), "laundry.unit_bare",
                                 kind="abstain", reason=f"negated: '{neg}'"))
            elif "building" in head or "amenit" in head and "apartment" not in head:
                hits.append(_Hit("laundry", "in_unit", seg, 0, len(seg.norm), "laundry.unit_bare",
                                 kind="abstain", reason="washer/dryer listed under building "
                                                        "amenities"))
            else:
                hits.append(_Hit("laundry", "in_unit", seg, 0, len(seg.norm), "laundry.unit_bare"))
    for rule, rx in _LAUNDRY_BUILDING_RES:
        for m in rx.finditer(work):
            if _overlaps(m.start(), m.end(), blocked):
                continue
            if any(h.value == "in_building" and _overlaps(m.start(), m.end(), [(h.a, h.b)])
                   for h in hits):
                continue
            hits.append(guarded("in_building", m, rule))
    # Hedge / scope on the in-unit claim ("In unit W/D is an available upgrade").
    out = []
    for h in hits:
        if h.kind == "fact" and h.value == "in_unit":
            why = _hedged(seg, h.a, h.b, unit_scoped=True)
            if why:
                h = _Hit("laundry", "in_unit", seg, h.a, h.b, h.rule, kind="abstain",
                         reason=f"in-unit laundry {why}", detail={"optional": True})
        elif h.kind == "fact":
            why = _hedged(seg, h.a, h.b, unit_scoped=False)
            if why:
                h = _Hit("laundry", h.value, seg, h.a, h.b, h.rule, kind="abstain", reason=why)
        out.append(h)
    return out


def _resolve_laundry(nt: NormText, hits: list, other: Optional[str]):
    """in_unit > in_building > none (a nearby laundromat says nothing once the building's
    own laundry is stated); an explicit 'no laundry' against a positive abstains."""
    if other:
        hits = [(_Hit("laundry", "in_unit", h.seg, h.a, h.b, h.rule, kind="abstain",
                      reason=f"text describes unit {other}")
                 if h.value == "in_unit" and h.kind == "fact" else h) for h in hits]
    unit = [h for h in hits if h.kind == "fact" and h.value == "in_unit"]
    bldg = [h for h in hits if h.kind == "fact" and h.value == "in_building"]
    none_x = [h for h in hits if h.kind == "marker" and h.reason == "none"]
    near = [h for h in hits if h.kind == "marker" and h.reason == "nearby"]
    uneg = [h for h in hits if h.kind == "marker" and h.reason == "unit_neg"]
    abst = [h for h in hits if h.kind == "abstain"]
    if unit:
        if none_x or uneg:
            return _abstain(nt, "laundry", unit + none_x + uneg,
                            "the description says both in-unit laundry and no laundry")
        return _as_fact(nt, "laundry", "in_unit", unit)
    if bldg:
        if none_x:
            return _abstain(nt, "laundry", bldg + none_x,
                            "the description says both laundry in the building and no laundry")
        return _as_fact(nt, "laundry", "in_building", bldg)
    if none_x or near:
        if abst:
            return _abstain(nt, "laundry", abst + none_x + near,
                            "laundry nearby, but " + (abst[0].reason or "an in-unit option"))
        return _as_fact(nt, "laundry", "none", none_x + near)
    if abst:
        return _abstain(nt, "laundry", abst)
    if uneg:
        return _abstain(nt, "laundry", uneg, "only says there is no in-unit washer/dryer")
    return None


# --------------------------------------------------------------------------- #
#  Floor + at/below grade (§3.3, §5.1)                                         #
# --------------------------------------------------------------------------- #
_FLOOR_RE = re.compile(r"\b(\d{1,3}(?:st|nd|rd|th)|" + "|".join(_ORD_WORDS) +
                       r")[- ]?(?:floor|fl\.?|flr\.?)\b")
_UNIT_NOUN = (r"(?:walk-?ups?|walk up|studios?|apartments?|apts?|units?|homes?|residences?|lofts?|"
              r"\d ?br|\d-?bed(?:room)?s?|one-bedroom|1-bedroom|bedroom|bdrm|flat|duplex|alcove|"
              r"rental|space|room)")
_UNIT_NOUN_RE = re.compile(rf"\b{_UNIT_NOUN}\b")
_SUBJECT_RE = re.compile(r"\b(?:apartment|apt|unit|studio|home|residence|loft|1br|bedroom|bdrm|"
                         r"this|it|flat|duplex|rental)\b")
_AMENITY_RE = re.compile(r"\b(?:laundry|gym|lounge|kitchen|roof|rooftop|storage|lobby|mailroom|"
                         r"mail|package|bike|fitness|pool|office|terrace|deck|parking|garage|"
                         r"commercial|retail|store|stores|shop|shops|restaurant|facilities|"
                         r"amenities|playroom|courtyard|spa|cafe|super)\b")
_FLOOR_AFTER_BAD = re.compile(r"^[\s-]*(?:\w+[\s-]+){0,1}(?:lounge|kitchen|laundry|gym|commercial|"
                              r"retail|office|storage|lobby|terrace|roof|deck|parking|garage|store|"
                              r"space|plan|plans|-to-ceiling|to ceiling|boards?|mats?|tiles?|"
                              r"amenit\w*|fitness|bathroom|bath)\b")
_FLOOR_BEFORE_BAD = re.compile(r"\b(?:every|each|all|per|other|upper|lower|which|any|"
                               r"some)\s+$")
_FLOOR_NUMBER_RE = re.compile(r"\bfloor\s*(?:#|no\.?|number)?\s*:?\s*(\d{1,2})\b"
                              r"(?!\s*(?:-|to|plans?|units?|%|x\b|ft|feet|'))")
_BELOW_GRADE_RE = re.compile(
    r"\b(?:garden|lower)[- ]level\b(?!\s+(?:gym|lounge|laundry|storage|parking|garage))|"
    r"\bbasement\W{0,3}\s*(?:unit|apartment|apt|studio|level|1br|bedroom|bdrm)\b|"
    r"\bbasement with (?:\w+ )?windows?\b|\bwalk-down\b|\bbelow (?:grade|street level)\b|"
    r"\bsemi-?basement\b|\bcellar (?:unit|apartment)\b")


def _floor_hits(seg: Segment) -> list:
    hits = []
    work = seg.norm
    for m in _FLOOR_RE.finditer(work):
        n = _ord(m.group(1))
        if n is None:
            continue
        before = work[max(0, m.start() - 40):m.start()]
        after = work[m.end():m.end() + 40]
        if _FLOOR_BEFORE_BAD.search(before) or _FLOOR_AFTER_BAD.match(after):
            continue
        pre = work[:m.start()]
        # An amenity noun earlier in the same clause, with no unit subject after it, owns
        # the floor ("Gym on the 2nd floor; ...", "Laundry facilities ... on the 2nd floor").
        clause_before = re.split(r"[,;:()]", pre)[-1]
        amen = list(_AMENITY_RE.finditer(clause_before))
        if amen and not _SUBJECT_RE.search(clause_before[amen[-1].end():]):
            continue
        after = re.split(r"[;:()]", after)[0]
        after_toks = re.findall(r"[\w/-]+", after)[:3]
        ok = any(_UNIT_NOUN_RE.fullmatch(t) or t in ("walk",) for t in after_toks)
        # A bullet that is nothing but the floor ("* 5th floor") describes the listing,
        # unless it sits under a building / amenities heading.
        head = seg.heading or ""
        ok = ok or (not re.sub(r"[\W_]+", "", work[:m.start()] + work[m.end():]) and
                    "building" not in head and "amenit" not in head)
        if not ok:
            pre_toks = re.findall(r"[\w/-]+", pre)
            near_before = pre_toks[-3:]
            if any(_UNIT_NOUN_RE.fullmatch(t) for t in near_before) and \
                    not any(_AMENITY_RE.fullmatch(t) for t in near_before):
                ok = True
            elif re.search(r"\b(?:on|onto) (?:the |a )?$", pre) or \
                    re.search(r"\b(?:located|situated|sits|is|placed) (?:on|at) (?:the )?$", pre):
                # "located on the 4th floor": the clause's subject must be the unit, with no
                # amenity noun between it and the floor ("Laundry ... on the 2nd floor").
                clause = re.split(r"[,;:]", pre)[-1]
                subj = list(_SUBJECT_RE.finditer(clause))
                if subj and not _AMENITY_RE.search(clause[subj[-1].end():]):
                    ok = True
                elif not subj and not _AMENITY_RE.search(clause) and \
                        re.search(r"\b(?:located|situated)\b", clause):
                    # "Located on the 5th floor." opening its own sentence describes the
                    # listing, unless an amenity noun follows ("..., the gym offers").
                    opens = not pre.strip(" -*") or pre.strip() == clause.strip()
                    ok = bool(_SUBJECT_RE.search(pre[-120:]) or opens) and \
                        not _AMENITY_RE.search(" ".join(after_toks + re.findall(
                            r"[\w/-]+", after)[3:4]))
        if ok:
            rule = "floor.ground" if m.group(1) == "ground" else "floor.ordinal"
            hits.append(_Hit("floor", n, seg, m.start(), m.end(), rule))
    # "Floor: 3", "on floor 4" in a details list.
    for m in _FLOOR_NUMBER_RE.finditer(work):
        n = int(m.group(1))
        before = work[max(0, m.start() - 30):m.start()]
        if _AMENITY_RE.search(before[-20:]) or _FLOOR_BEFORE_BAD.search(before) or \
                re.search(r"\b(?:the|top|lobby|ground)\s*$", before):
            continue
        hits.append(_Hit("floor", n, seg, m.start(), m.end(), "floor.number"))
    return _settle(seg, hits, unit_scoped=True)


def _grade_hits(seg: Segment) -> list:
    return [_Hit("below_grade", True, seg, m.start(), m.end(), "floor.below_grade",
                 label=LABEL_BELOW_GRADE) for m in _BELOW_GRADE_RE.finditer(seg.norm)]


# --------------------------------------------------------------------------- #
#  Broker fee (FARE) and the money targets                                     #
# --------------------------------------------------------------------------- #
_NO_FEE_RE = re.compile(
    r"(?:\b(?:no|zero|0)|\$0) (?:broker'?s?|brokers'|brokerage|brokers) fees?\b|"
    r"\bno[- ]fees?\b(?!\s+(?:for|to)\s+(?!(?:the )?(?:tenant|renter)))|"
    r"\bwithout (?:a |any )?(?:broker'?s? |brokerage )?fee\b|\bfee[- ]free\b|"
    r"\bbroker'?s? fees?\s*:\s*(?:none|no|\$0|0)\b")
_FARE_RE = re.compile(
    r"\bfees? (?:shall|will|is to|must) be paid by the (?:party|person|landlord|owner) "
    r"(?:that|who) (?:hired|engaged|retained) the (?:broker|agent)\b|"
    r"\b(?:tenants?|renters?|applicants?|you) (?:is |are |will )?(?:not|never) (?:be )?"
    r"(?:responsible|required|charged|asked)\b[^.;]{0,50}\b(?:broker|brokerage|agent)'?s?"
    r"(?: fees?)?\b")
_OWNER_PAYS_RE = re.compile(
    r"\b(?:owner|landlord|management)[- ](?:pays?|paid|covers?|will pay)\b[^.;]{0,25}\b"
    r"(?:broker|brokerage)'?s? fees?\b|\bowner[- ]paid (?:broker'?s? )?fees?\b")
_OP_RE = re.compile(r"(?<![\w-])OP(?![\w-])")
_FEE_AMOUNT_RES = (
    re.compile(_MONEY + r"\s+(?:tenant[- ]paid\s+)?(?:broker'?s?|brokerage) fee"),
    re.compile(r"\b(?:broker'?s?|brokerage) fee\s*(?:is|of|:|-)?\s*" + _MONEY),
)
_FEE_APPLIES_RE = re.compile(
    r"\b(?:broker'?s? )?fee applies\b|\b(?:\d+(?:\.\d+)?%|one month'?s?|1 month'?s?|"
    r"\d+ months?'?) (?:broker'?s? )?(?:fee|commission)\b")
# v3: "This is not a no-fee apartment" says a fee applies (no amount), never "no fee".
_NOT_NO_FEE_RE = re.compile(r"\b(?:not|isn't|is not|aren't|are not|never)\s+(?:a |an )?"
                            r"(?:no[- ](?:broker'?s? )?fees?|fee[- ]free)\b")
FEE_APPLIES_REASON = "a broker fee applies; amount not stated"


def _broker_hits(seg: Segment) -> list:
    hits, zero_spans = [], []
    for m in _NOT_NO_FEE_RE.finditer(seg.norm):
        hits.append(_Hit("tenant_broker_fee", None, seg, m.start(), m.end(), "fee.applies",
                         kind="abstain", reason=FEE_APPLIES_REASON))
    work = _mask(seg.norm, (_NOT_NO_FEE_RE,))
    for rule, rx, label in (("fee.no_fee", _NO_FEE_RE, None), ("fee.fare", _FARE_RE, LABEL_FARE),
                            ("fee.owner_pays", _OWNER_PAYS_RE, None)):
        for m in rx.finditer(work):
            zero_spans.append((m.start(), m.end()))
            hits.append(_Hit("tenant_broker_fee", 0.0, seg, m.start(), m.end(), rule,
                             label=label))
    for m in _OP_RE.finditer(seg.text):
        if re.search(r"\b(?:broker|fee)\b", work):
            hits.append(_Hit("tenant_broker_fee", 0.0, seg, 0, len(work), "fee.op"))
    for rx in _FEE_AMOUNT_RES:
        for m in rx.finditer(work):
            if _overlaps(m.start(), m.end(), zero_spans):
                continue
            amt = _money(m)
            hits.append(_Hit("tenant_broker_fee", amt, seg, m.start(), m.end(), "fee.amount"))
    for m in _FEE_APPLIES_RE.finditer(work):
        if not _overlaps(m.start(), m.end(), zero_spans):
            hits.append(_Hit("tenant_broker_fee", None, seg, m.start(), m.end(), "fee.applies",
                             kind="abstain", reason=FEE_APPLIES_REASON))
    return _settle(seg, hits)


_APP_LABEL = (r"(?:application|app|credit[- ]check|credit (?:and|&|/) background check|"
              r"background (?:and|&|/) credit check|screening|credit report)")
_CHECK_LABEL = (r"(?:credit[- ]check|credit (?:and|&|/) background check|"
                r"background (?:and|&|/) credit check|credit report)")
_APP_PREFIX = r"(?:(?:co-?op|condo|board) )?"     # "Coop Application fees: $200"
# An amount BEFORE the label needs the word "fee" ("$1,625 Application Requirements" is the
# rent), except a credit check, which is itself the charge ("$20 credit check"). The label
# (group ``lab``) names the kind of fee, for D26.
_APP_FEE_RES = (
    re.compile(_MONEY + r"\s+(?:\(?non-?refundable\)?\s+)?(?P<lab>" + _APP_PREFIX +
               r"(?:application|app|screening)(?: processing)? fees?|" + _CHECK_LABEL +
               r"(?: fees?)?)\b"),
    re.compile(r"\b(?P<lab>" + _APP_PREFIX + _APP_LABEL + r"(?: processing)?) fees?\s*"
               r"(?:\(?non-?refundable\)?\s*)?(?:is|of|:|-|,)?\s*"
               r"(?:\(?non-?refundable\)?\s*)?(?:only\s+)?" + _MONEY),
)
_APP_NEGATED_RE = re.compile(rf"\b{_NEGATOR}\s+$")   # "No application fee, $2,500 rent"


def _app_kind(label: str) -> str:
    """The kind of application-type fee a label names (D26): fees of different kinds are
    several fees; the same kind stated twice is one fee."""
    lab = re.sub(r"\s*\bfees?\b", "", label).strip()
    if re.search(r"\b(?:credit|background)\b", lab):
        return "credit check"
    if "screening" in lab:
        return "screening"
    if "processing" in lab:
        return "application processing"
    m = re.match(r"(co-?op|condo|board) ", lab)
    return f"{m.group(1).replace('-', '')} application" if m else "application"


def _app_fee_hits(seg: Segment) -> list:
    hits, seen = [], []
    for k, rx in enumerate(_APP_FEE_RES):
        for m in rx.finditer(seg.norm):
            if _overlaps(m.start(), m.end(), seen):
                continue
            seen.append((m.start(), m.end()))
            if k == 1 and _APP_NEGATED_RE.search(seg.norm[max(0, m.start() - 12):m.start()]):
                continue
            hits.append(_Hit("application_fee", _money(m), seg, m.start(), m.end(),
                             "app_fee.amount", detail={"kind": _app_kind(m.group("lab"))}))
    # D26: two fees of different kinds in one clause ("$200 co-op application fee, $20 credit
    # check") are two fees, not two readings of one — each is settled on its own hedges; the
    # same kind with two amounts abstains in ``_resolve_app_fee``.
    return [replace(x, detail=h.detail) for h in hits for x in _settle(seg, [h])]


def _resolve_app_fee(nt: NormText, hits: list):
    """D26 (the Human's ruling, 2026-10-07): several application-type fees, each stated with
    its own amount (a co-op application fee, an application processing fee, a credit check),
    give their SUM, labelled ``LABEL_APP_SUM``; one kind of fee (however often it is repeated)
    reads as before — a single "$20 credit check" is the application fee; one kind stated
    with two amounts abstains."""
    facts = [h for h in hits if h.kind == "fact"]
    kinds: dict = {}
    for h in sorted(facts, key=lambda x: (x.seg.index, x.a)):
        amounts = kinds.setdefault(h.detail["kind"], [])
        if h.value not in amounts:
            amounts.append(h.value)
    if len(kinds) < 2 or any(len(a) > 1 for a in kinds.values()):
        return _resolve(nt, "application_fee", facts or hits)
    items = [{"label": f"{kind} fee", "amount": a[0]} for kind, a in kinds.items()]
    total = round(sum(i["amount"] for i in items), 2)
    fact = _as_fact(nt, "application_fee", total, facts, detail={"items": items})
    return replace(fact, label=LABEL_APP_SUM)


_HALF = r"(?:1\.5|one and (?:a |one )?half|1 1/2|one-and-a-half)"
_QMONTHS = (rf"(?P<q>{_HALF}|\d+(?:\.\d+)?|one|two|three|a|an)[- ]months?'?(?:'?s)?(?: (?:of )?rent)?|"
            r"(?P<h>months?(?: and| &)? (?:a |one )?half)")
_DEP_WORD = r"(?:security(?: deposit)?|deposit)"
# Deposits that are NOT the security deposit (v4, VERIFY V6): a deposit qualified by move-in /
# pet / key / holding / coordination / admin wording ("$250 refundable move-in deposit", "$500.
# Move-in Coordination Deposit", "pet deposit: $300", "deposit for the keys"), masked together
# with the amount bound to it — by the rules before reading a deposit, and in an LLM's quote
# (gate 2) before checking that it mentions a deposit and writes the value.
_AMT = r"\$\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?![\d,])"
_DEP_QUAL = (r"(?:move[- ]?in|pets?|keys?|holding|coordination|admin(?:istrative|istration)?|"
             r"good[- ]faith|reservation|fob)")
_DEP_FALSE_RE = re.compile(
    rf"(?:{_AMT}\.?\s+)?(?:(?:non-?)?refundable\s+)?\b{_DEP_QUAL}"
    rf"(?:\s+(?:{_DEP_QUAL}|(?:non-?)?refundable))*\s+deposits?\b"
    rf"(?:\s*[:,=(-]?\s*(?:of\s+|is\s+)?{_AMT})?|"
    rf"\bdeposits?\s+(?:for|on)\s+(?:the\s+|your\s+|a\s+|any\s+)?{_DEP_QUAL}\b")
_DEP_RES = (
    ("deposit.months", re.compile(rf"\b(?:{_QMONTHS})\s+(?:as\s+)?{_DEP_WORD}\b")),
    ("deposit.months", re.compile(rf"\b{_DEP_WORD}\s*(?:deposit\s*)?(?::|-|is|of|equal to|equals|"
                                  rf"=)?\s*(?:equal to\s+|of\s+)?\(?(?:{_QMONTHS})")),
    ("deposit.dollars", re.compile(_MONEY + rf"\s+{_DEP_WORD}\b")),
    ("deposit.dollars", re.compile(rf"\b{_DEP_WORD}\s*(?:deposit\s*)?(?::|-|is|of|equal to|=)?\s*"
                                   + _MONEY + r"(?!\s*(?:application|app|credit|pet|move|broker|"
                                   r"processing|admin|key|amenity|holding))")),
)


def _deposit_value(m) -> Optional[dict]:
    gd = m.groupdict()
    if gd.get("h"):
        return {"months": 1.5}
    q = gd.get("q")
    if q is not None:
        ql = q.lower()
        if re.fullmatch(_HALF, ql):
            return {"months": 1.5}
        if ql in _NUM_WORDS:
            return {"months": float(_NUM_WORDS[ql])}
        try:
            v = float(ql)
        except ValueError:
            return None
        return {"months": v} if 0 < v <= 12 else None
    return {"dollars": _money(m)}


def _deposit_hits(seg: Segment) -> list:
    hits, seen = [], []
    work = _mask(seg.norm, (_DEP_FALSE_RE,))
    for rule, rx in _DEP_RES:
        for m in rx.finditer(work):
            if _overlaps(m.start(), m.end(), seen):
                continue
            val = _deposit_value(m)
            if val is None:
                continue
            seen.append((m.start(), m.end()))
            hits.append(_Hit("security_deposit", val, seg, m.start(), m.end(), rule,
                             detail=dict(val)))
    return _settle(seg, hits)


# --------------------------------------------------------------------------- #
#  Rent stabilisation (D8)                                                     #
# --------------------------------------------------------------------------- #
_RS = r"rent[- ]?stabili[sz](?:ed|ation)"
_RS_NEG_RE = re.compile(rf"\b(?:not|non|isn't|is not|no|never)[- ](?:a |an )?{_RS}\b|"
                        r"\bmarket[- ]rate (?:unit|apartment|lease|studio|rental|home)\b|"
                        r"\bfree[- ]market (?:unit|apartment|lease|rental)\b|"
                        rf"\b{_RS}\s*:\s*(?:no|none)\b")          # v3: "Rent stabilized: No"
# v3: "Rent stabilized: N/A" states no value either way.
_RS_NA_RE = re.compile(rf"\b{_RS}\s*:\s*n/?a\b")
_RS_RE = re.compile(rf"\b{_RS}\b")
_RS_BUILDING_AFTER = re.compile(r"^(?:\s+[\w-]+){0,2}?\s+(?:buildings?|complex|property|"
                                r"development|community)\b")


def _rent_stab_hits(seg: Segment) -> list:
    work = seg.norm
    hits, neg = [], []
    for m in _RS_NA_RE.finditer(work):
        neg.append((m.start(), m.end()))
        hits.append(_Hit("is_rent_stabilized", None, seg, m.start(), m.end(), "rent_stab.negated",
                         kind="abstain", reason=f"negated: '{work[m.start():m.end()]}'"))
    for m in _RS_NEG_RE.finditer(work):
        if _overlaps(m.start(), m.end(), neg):
            continue
        neg.append((m.start(), m.end()))
        hits.append(_Hit("is_rent_stabilized", False, seg, m.start(), m.end(), "rent_stab.neg"))
    for m in _RS_RE.finditer(work):
        if _overlaps(m.start(), m.end(), neg):
            continue
        after = work[m.end():m.end() + 40]
        before = work[max(0, m.start() - 25):m.start()]
        if _RS_BUILDING_AFTER.match(after) or re.search(r"\bbuilding is $", before):
            hits.append(_Hit("rent_stabilized_building", True, seg, m.start(), m.end(),
                             "rent_stab.building", kind="display", label=LABEL_RS_BUILDING))
            continue
        neg_words = _negated_cue(work, m.start(), m.end())
        if neg_words:                        # v3 polarity guard: "It has never been rent stabilized"
            hits.append(_Hit("is_rent_stabilized", None, seg, m.start(), m.end(),
                             "rent_stab.negated", kind="abstain", reason=f"negated: '{neg_words}'"))
            continue
        hits.append(_Hit("is_rent_stabilized", True, seg, m.start(), m.end(), "rent_stab.unit",
                         label=LABEL_RENT_STAB))
    settled = _settle(seg, [h for h in hits if h.kind != "display"], unit_scoped=True)
    return settled + [h for h in hits if h.kind == "display"]


# --------------------------------------------------------------------------- #
#  Bedroom window (D24) and ground floor on a busy street                      #
# --------------------------------------------------------------------------- #
# A bedroom NOUN, never the unit-type compound: no hyphen or count before it ("one-bedroom",
# "3-bedroom", "1 bedroom", "four bedroom", "1.5 bedroom"; "2BR" has no "bedroom" at all) and, where
# a pattern says so, no apartment noun after it ("bedroom apartment"). v4 (VERIFY V6): every
# count word up to six, and the "sunny bedroom" form uses it too.
_COUNTS = ("one", "two", "three", "four", "five", "six")
_BEDROOM = r"(?<![\w-])(?<!\d )" + "".join(f"(?<!{w} )" for w in _COUNTS) + "bedroom"
_NOT_APT_AFTER = r"(?!\s+(?:apartment|unit|home|residence|apt|flat|condo|co-?op|rental|layout|gem))"
_BEDWIN_NEG_RE = re.compile(
    # v5: "has" / "with" are negative ONLY with "no" ("has no window", "with no windows") — v4 also took
    # "has a window" / "with windows" as NO window, which triggered the deal-breaker on a stated window.
    rf"\b(?:windowless|interior|no[- ]window) bedroom\b|{_BEDROOM}s?{_NOT_APT_AFTER}\s+"
    r"(?:without |does not have |doesn't have )(?:a |any )?windows?\b|"
    rf"{_BEDROOM}s?{_NOT_APT_AFTER}\s+(?:has|with)\s+no\s+windows?\b|"
    rf"{_BEDROOM}s? windows?\s*:\s*(?:no|none)\b|"                   # v3: "Bedroom window: none"
    rf"{_BEDROOM}s?{_NOT_APT_AFTER}\s+{_NEG_HAS}\s+(?:a |an |any )?windows?\b")
_BEDWIN_POS_RE = re.compile(
    rf"\bwindowed bedrooms?\b|{_BEDROOM}s? windows?\b|"
    rf"{_BEDROOM}s?{_NOT_APT_AFTER}\s+(?:has|with|features|offers|boasts|gets)\s+(?:a |an |two |three |"
    r"\d+ |large |big |oversized |huge |its own |multiple |several |double |tall )*windows?\b|"
    rf"{_BEDROOM}{_NOT_APT_AFTER}\b[^.;:]{{0,60}}\bits own windows?\b")
# D24 needs the light stated about the bedroom itself: "a sunny bedroom", "bedroom with tons of
# natural light" — never "a bright one-bedroom", "sunny 1 bedroom apartment" (the apartment's light).
_BEDWIN_INFER_RE = re.compile(
    r"\b(?:sunny|bright|sun[- ]?(?:lit|filled|drenched)|light[- ]filled|sunlit)\s+"
    rf"{_BEDROOM}{_NOT_APT_AFTER}\b|"
    rf"{_BEDROOM}{_NOT_APT_AFTER}\s+(?:with|has|gets|enjoys|filled with|offers|boasts|is flooded "
    r"with)\s+(?:\w+\s+){0,3}?(?:natural (?:sun)?light|sunlight|sun|light)\b")
_OTHER_ROOM_RE = re.compile(r"\b(?:kitchen|bathroom|bath|living room|living area|dining)\b")


def _bedroom_window_hits(seg: Segment) -> list:
    work = seg.norm
    hits, neg = [], []
    for m in _BEDWIN_NEG_RE.finditer(work):
        neg.append((m.start(), m.end()))
        hits.append(_Hit("has_bedroom_window", False, seg, m.start(), m.end(), "bedroom_window.neg"))
    for m in _BEDWIN_POS_RE.finditer(work):
        if _overlaps(m.start(), m.end(), neg) or _OTHER_ROOM_RE.search(work[m.start():m.end()]):
            continue
        neg_words = _negated_cue(work, m.start(), m.end())
        if neg_words:                        # v3 polarity guard: "not a windowed bedroom"
            neg.append((m.start(), m.end()))
            hits.append(_Hit("has_bedroom_window", None, seg, m.start(), m.end(),
                             "bedroom_window.negated", kind="abstain",
                             reason=f"negated: '{neg_words}'"))
            continue
        hits.append(_Hit("has_bedroom_window", True, seg, m.start(), m.end(), "bedroom_window.yes"))
    for m in _BEDWIN_INFER_RE.finditer(work):
        if _overlaps(m.start(), m.end(), neg + [(h.a, h.b) for h in hits]):
            continue
        cue = work[m.start():m.end()]
        if _negated_cue(work, m.start(), m.end()):
            continue                         # v3 polarity guard: "not a sunny bedroom" infers nothing
        hits.append(_Hit("has_bedroom_window", True, seg, m.start(), m.end(),
                         "bedroom_window.light", inferred=True,
                         label=f"inferred from '{cue}'"))
    return _settle(seg, hits, unit_scoped=True)


# --------------------------------------------------------------------------- #
#  Subway minutes (D10): stated minutes on foot to a line or station           #
# --------------------------------------------------------------------------- #
_MIN = r"(?:minutes?|mins?\.?)"
_QUAL = r"(?:about |approx\.? |approximately |roughly |only |just |under |less than |around |~ ?)?"
_WALK_FORMS = (
    # "8-minute walk", "about an 8 min walk (to the Q)"
    re.compile(rf"\b{_QUAL}(?:a |an )?(?P<n>\d{{1,2}})[- ]?{_MIN}[- ](?:walk|walking)"
               r"(?:\s+(?:to|from)\s+(?P<obj>[^.;!?]{0,40}))?"),
    # "walk of about 5 minutes (to ...)", "walking distance: 5 min"
    re.compile(rf"\bwalk(?:ing)?(?: time| distance)?(?: of| is)?\s*{_QUAL}(?P<n>\d{{1,2}})[- ]?{_MIN}"
               r"(?:\s+(?:to|from)\s+(?P<obj>[^.;!?]{0,40}))?"),
    # "within a 5-minute walk of the subway"
    re.compile(rf"\bwithin (?:a )?(?P<n>\d{{1,2}})[- ]?{_MIN}[- ]walk (?:of|to|from) "
               r"(?P<obj>[^.;!?]{0,40})"),
)
_TO_FORM = re.compile(rf"\b{_QUAL}(?P<n>\d{{1,2}})[- ]?{_MIN}(?: away)? (?:to|from) "
                      r"(?P<obj>[^.;!?]{0,40})")
_DEST_RE = re.compile(r"\b(?:park|parks|manhattan|midtown|downtown|airport|jfk|laguardia|newark|"
                      r"city|beach|bridge|tunnel|hospital|university|college|school|campus|mall|"
                      r"highway|times square|wall street|financial district|brooklyn|queens|"
                      r"bronx|hoboken|jersey|shopping|restaurants?|supermarkets?|stores?|"
                      r"market|gym|waterfront|river|greenway|museum|center|centre)\b")
_VEHICLE_RE = re.compile(r"\b(?:bus|buses|express bus|shuttle|ferry|path|light rail|metro-north|"
                         r"metro north|lirr|nj transit|njt|drive|driving|car|ride|taxi|uber|bike|"
                         r"biking|cycling|commute|commuting|by train)\b")
_STATION_WORD_RE = re.compile(r"\b(?:subway|subways|train|trains|station|stations|stop|line|"
                              r"lines)\b")
_LINE_GROUP_RE = re.compile(r"(?<![\w$])[A-Z1-7](?:\s*(?:/|,|&|and)\s*[A-Z1-7])+(?![\w])|"
                            r"\b[Tt]he [A-Z1-7]\b(?!['\w])|\b[A-Z1-7] (?:train|line)s?\b")


def _is_line_ref(orig: str, norm: str) -> bool:
    return bool(_LINE_GROUP_RE.search(orig) or _STATION_WORD_RE.search(norm))


def _subway_hits(seg: Segment, nt: NormText) -> list:
    work = seg.norm
    hits, seen = [], []

    def orig_of(a, b):
        o0, o1 = nt.span(seg.nstart + a, seg.nstart + b)
        return nt.orig[o0:o1]

    def subject_before(a):
        clause = re.split(r"[.;:!?]", work[:a])[-1]
        return clause[-60:]

    candidates = []
    for rx in _WALK_FORMS:
        for m in rx.finditer(work):
            candidates.append((m, True))
    for m in _TO_FORM.finditer(work):
        candidates.append((m, False))
    for m, walked in candidates:
        if _overlaps(m.start(), m.end(), seen):
            continue
        n = int(m.group("n"))
        obj = m.group("obj") if "obj" in m.groupdict() else None
        lo, hi = _region(seg, m.start(), m.end())
        if _VEHICLE_RE.search(work[lo:hi]):
            continue
        if obj:
            obj_a = m.start("obj")
            obj_b = obj_a + len(re.split(r"\b(?:and|or|,)\b", obj)[0])
            target_norm, target_orig = work[obj_a:obj_b], orig_of(obj_a, obj_b)
        else:
            subj = subject_before(m.start())
            target_norm = subj
            target_orig = orig_of(m.start() - len(subj), m.start()) if subj else ""
            if not re.search(r"\b(?:is|are|'s)\s+(?:about |approx\.? |roughly |just |only )?"
                             r"(?:a |an )?$", subj):
                # A bare "N-minute walk" with no subject or object: the segment must name a
                # line or station and no destination at all.
                target_norm = work[lo:hi]
                target_orig = orig_of(lo, hi)
        if _DEST_RE.search(target_norm) or not _is_line_ref(target_orig, target_norm):
            continue
        if not walked and not _is_line_ref(target_orig, target_norm):
            continue
        if not (INT_RANGE["subway_walk_min"][0] <= n <= INT_RANGE["subway_walk_min"][1]):
            continue
        seen.append((m.start(), m.end()))
        hits.append(_Hit("subway_walk_min", n, seg, m.start(), m.end(),
                         "subway.walk" if walked else "subway.minutes_to",
                         detail={"object": bool(obj)}))
    return hits


# Codebook §4.13: a station described as NEARER without minutes ("just a few blocks from the
# Ditmas Avenue F train and approximately a 15-minute walk to the Q line") leaves the nearest
# walk unstated, so the stated minutes (to a farther line) are not the listing's subway walk.
_NEAR_STATION_RE = re.compile(
    r"\b(?:(?:a few|few|a couple(?: of)?|couple of|one|two|three|four|\d) blocks? (?:away )?from|"
    r"(?:a few )?steps (?:away )?from|around the corner from|across the street from|"
    r"(?:right )?next to|right by|close to|near)\s+(?P<obj>[^.;!?]{1,40})")
_OBJ_CUT_RE = re.compile(r"\s*(?:,|;|\band\b|\bor\b|\bwith\b|\d+[- ]?(?:minutes?|mins?)\b)")


def _near_station(seg: Segment, nt: NormText) -> list:
    """The vague proximity phrases of a segment whose object is a subway line or station, as
    original-text strings ("a few blocks from the Ditmas Avenue F train")."""
    out = []
    for m in _NEAR_STATION_RE.finditer(seg.norm):
        a = m.start("obj")
        cut = _OBJ_CUT_RE.search(seg.norm, a, m.end("obj"))
        b = cut.start() if cut else m.end("obj")
        obj = seg.norm[a:b]
        o0, o1 = nt.span(seg.nstart + a, seg.nstart + b)
        if obj.strip() and _is_line_ref(nt.orig[o0:o1], obj) and not _DEST_RE.search(obj) \
                and not _VEHICLE_RE.search(obj):
            p0, _ = nt.span(seg.nstart + m.start(), seg.nstart + b)
            out.append(nt.orig[p0:o1].strip())
    return out


# --------------------------------------------------------------------------- #
#  Utilities (display + move-in cost only)                                     #
# --------------------------------------------------------------------------- #
_UTIL_ITEMS = (
    ("cooking gas", r"cooking gas"),
    ("hot water", r"hot water"),
    ("heat", r"heat(?:ing)?(?!er)"),
    ("water", r"water"),
    ("gas", r"gas(?! (?:stove|range|oven|cooking|leak|fireplace|grill|line|station)s?\b)"),
    ("electricity", r"electric(?:ity|al)?(?! (?:stove|range|oven|fireplace|heat))"),
    ("internet", r"internet|wi-?fi|wireless"),
    ("cable", r"cable(?: tv)?"),
    ("trash", r"trash|garbage"),
    ("sewer", r"sewer"),
    ("utilities", r"utilit(?:i)?es"),
)
_ITEM_ALT = "|".join(f"(?:{p})" for _, p in _UTIL_ITEMS)
_ITEM_SEP = r"(?:\s*,\s*(?:and\s+|&\s+)?|\s*(?:&|and|/|\+|or)\s*)"
_ITEM_LIST = (rf"(?:(?:the|all|your|their own|own)\s+)?(?:{_ITEM_ALT})"
              rf"(?:{_ITEM_SEP}(?:the\s+)?(?:{_ITEM_ALT}))*")
_UTIL_INCLUDED_RES = (
    re.compile(rf"\b(?P<items>{_ITEM_LIST})\s*,?\s+(?:are |is )?(?:all |also )?(?:included|incl\.?|"
               r"free)\b"),
    re.compile(rf"\b(?:owner|landlord|management|building) (?:pays|covers|provides)(?: for)? "
               rf"(?P<items>{_ITEM_LIST})"),
    re.compile(rf"\brent includes (?P<items>{_ITEM_LIST})"),
    re.compile(r"\b(?P<items>all utilit(?:i)?es)\b"),
)
_UTIL_EXCLUDED_RES = (
    re.compile(rf"\b(?:tenants?|renters?|residents?|you) (?:pays?|to pay|is responsible for|are "
               rf"responsible for|responsible for|covers?|pay for)(?: for)?(?: (?:the|their|its)"
               rf"(?: own)?)?(?: utilities)?\s*:?\s*(?P<items>{_ITEM_LIST})"),
    re.compile(rf"\b(?P<items>{_ITEM_LIST})\s*:?\s+(?:is |are )?(?:paid by|on|by) (?:the )?"
               r"(?:tenants?|renters?|residents?)\b"),
    re.compile(rf"\b(?P<items>{_ITEM_LIST})\s*:?\s+(?:tenants?|renters?) (?:pays?|responsible)\b"),
    re.compile(rf"\b(?P<items>{_ITEM_LIST})\s+(?:are |is )?not included\b"),
    re.compile(r"\bseparate (?P<items>utilities)\b"),
)
_UTIL_FLAT_RE = re.compile(_MONEY + rf"\s*(?:/|per|a)\s*(?:month|monthly|mo)\w*\s+(?:flat )?"
                           rf"(?:utility )?fee for (?P<items>{_ITEM_LIST})")
_HHW_RE = re.compile(r"\bh/?hw\b|\bh ?& ?hw\b")     # "hhw", "h/hw", "h&hw": heat + hot water


_ITEM_RE = re.compile("|".join(rf"(?P<i{k}>\b(?:{p})\b)" for k, (_, p) in enumerate(_UTIL_ITEMS)))


def _items(text: str) -> list:
    """The canonical utility items a text names, in order ("all utilities" alone when it
    says all of them)."""
    out = []
    for m in _ITEM_RE.finditer(text):
        name = _UTIL_ITEMS[int(m.lastgroup[1:])][0]
        if name not in out:
            out.append(name)
    if "utilities" in out and re.search(r"\ball utilit", text):
        out = ["all utilities"]
    return out


def _utilities_hits(seg: Segment) -> list:
    work = seg.norm
    hits, seen = [], []
    for m in _UTIL_FLAT_RE.finditer(work):
        seen.append((m.start(), m.end()))
        hits.append(_Hit("utilities_included", "excluded", seg, m.start(), m.end(),
                         "utilities.flat_fee",
                         detail={"items": _items(m.group("items")), "monthly_fee": _money(m)}))
    for rule, rxs, kind in (("utilities.excluded", _UTIL_EXCLUDED_RES, "excluded"),
                            ("utilities.included", _UTIL_INCLUDED_RES, "included")):
        for rx in rxs:
            for m in rx.finditer(work):
                if _overlaps(m.start(), m.end(), seen):
                    continue
                items = _items(m.group("items"))
                if not items:
                    continue
                seen.append((m.start(), m.end()))
                hits.append(_Hit("utilities_included", kind, seg, m.start(), m.end(), rule,
                                 detail={"items": items}))
    for m in _HHW_RE.finditer(work):
        if not _overlaps(m.start(), m.end(), seen):
            hits.append(_Hit("utilities_included", "included", seg, m.start(), m.end(),
                             "utilities.hhw", detail={"items": ["heat", "hot water"]}))
    out = []
    for h in hits:
        why = _hedged(seg, h.a, h.b, unit_scoped=False)
        out.append(h if not why else _Hit(h.target, h.value, seg, h.a, h.b, h.rule,
                                          kind="abstain", reason=why))
    return out


def utilities_text(included, excluded, monthly_fee=None) -> str:
    """The display string written to ``utilities_included`` (a free-text column)."""
    parts = []
    if included:
        parts.append(", ".join(included))
    if excluded:
        parts.append("not included: " + ", ".join(excluded))
    text = "; ".join(parts)
    if monthly_fee is not None:
        text += f" (${monthly_fee:g}/month flat fee)"
    return text


def _resolve_utilities(nt: NormText, hits: list):
    facts = [h for h in hits if h.kind == "fact"]
    if not facts:
        abst = [h for h in hits if h.kind == "abstain"]
        return (_abstain(nt, "utilities_included", abst) if abst else None), None
    inc, exc, fee = [], [], None
    for h in sorted(facts, key=lambda x: (x.seg.index, x.a)):
        bucket = inc if h.value == "included" else exc
        for it in h.detail["items"]:
            if it not in bucket:
                bucket.append(it)
        if h.detail.get("monthly_fee") is not None:
            fee = h.detail["monthly_fee"]
    clash = [i for i in inc if i in exc]
    if clash:
        return _abstain(nt, "utilities_included", facts,
                        f"the description says '{clash[0]}' is both included and not"), None
    if "all utilities" in inc:
        inc = ["all utilities"]
    value = utilities_text(inc, exc, fee)
    fact = _as_fact(nt, "utilities_included", value, facts,
                    detail={"included": inc, "excluded": exc, "monthly_fee": fee})
    fee_fact = None
    if fee is not None:
        fh = [h for h in facts if h.detail.get("monthly_fee") is not None]
        fee_fact = _as_fact(nt, "monthly_utility_fee", fee, fh)
    return fact, fee_fact


# --------------------------------------------------------------------------- #
#  Other move-in fees                                                          #
# --------------------------------------------------------------------------- #
_FEE_LABEL_OK = re.compile(r"\b(?:move[- ]?in|processing|admin(?:istrative|istration)?|board|key|"
                           r"lease[- ](?:signing|preparation|prep)|holding|reservation|detectors?|"
                           r"window guards?|smoke|carbon monoxide|onboarding|amenity|one-time|"
                           r"building|community|facility|technology|service)\b")
_FEE_LABEL_BAD = re.compile(r"\b(?:application|app|credit|background|security|broker|brokerage|"
                            r"rent|pet|pets|parking|storage|garage|bike|late|replacement|"
                            r"move[- ]?out|utility|utilities|monthly|month|insurance|gift)\b")
_FEE_ITEM_RES = (
    # "$300 non-refundable board processing fee", "$250 refundable move-in deposit"
    re.compile(_MONEY + r"\s+(?P<ref>(?:non-?)?refundable\s+)?(?P<label>(?:[\w&/-]+\s+){0,4}?"
               r"(?:fee|deposit|charge))\b(?P<per>\s*[:(]*\s*(?:\(\s*)?(?:per|each|/)\s*\w+)?"),
    # "Carbon Monoxide & Smoke Detectors: $50 flat fee", "Gas Leak Detector: $25 each"
    re.compile(r"(?P<label>(?:[\w&/-]+\s+){0,4}[\w&/-]+)\s*:\s*" + _MONEY +
               r"(?P<ref>\s+(?:non-?)?refundable)?(?P<per>\s*(?:flat fee|each|per \w+|/\s*\w+))?"),
)


def _fee_hits(seg: Segment) -> list:
    work = seg.norm
    hits, seen = [], []
    lo_bad = re.compile(r"\b(?:move[- ]?out|during (?:the )?tenancy|replacement|per month|/month|"
                        r"monthly|a month)\b")
    for k, rx in enumerate(_FEE_ITEM_RES):
        for m in rx.finditer(work):
            if _overlaps(m.start(), m.end(), seen):
                continue
            label = re.sub(r"\s+", " ", m.group("label")).strip(" :-")
            if k == 1:
                label = re.split(r"[:|]", label)[-1].strip()
            if not label or _FEE_LABEL_BAD.search(label) or not _FEE_LABEL_OK.search(label):
                continue
            if lo_bad.search(work[max(0, m.start() - 15):m.end() + 15]):
                continue
            if _hedged(seg, m.start(), m.end(), unit_scoped=False):
                continue
            seen.append((m.start(), m.end()))
            amount = _money(m)
            ref = (m.group("ref") or "").strip()
            refundable = None if not ref else not ref.startswith("non")
            per = (m.group("per") or "").strip(" :(")
            per_unit = re.search(r"\b(?:each|per \w+)|/\s*\w+", per)
            pretty = label[:1].upper() + label[1:]
            if per_unit and not re.search(r"flat", per):
                item = {"label": f"{pretty} (${amount:g} {per_unit.group(0).strip()})",
                        "amount": None, "refundable": refundable}
            else:
                item = {"label": pretty, "amount": amount, "refundable": refundable}
            hits.append(_Hit("other_move_in_fees", "fees", seg, m.start(), m.end(), "fees.item",
                             detail=item))
    return hits


# --------------------------------------------------------------------------- #
#  The rule reader                                                             #
# --------------------------------------------------------------------------- #
_GENERIC_LEXES = (_ELEVATOR, _CATS, _LIGHT, _DISHWASHER)


def read_rules(text: str, unit=None) -> RuleReading:
    """Read one description with the deterministic rule lexicon ($0).

    ``unit`` is the listing's G16 unit (for the other-unit gate). Returns a
    ``RuleReading``: per target a ``Fact`` or an ``Abstained``; silent targets absent."""
    text = text or ""
    nt = NormText(text)
    segs = segments(text, nt)
    reading = RuleReading(text=text, segments=segs)
    if not segs:
        return reading
    skip = non_residential(text)
    if skip:
        reading.skipped = f'non-residential: "{skip}"'
        return reading
    other = other_unit(text, unit)
    reading.other_unit = other
    reading.unit_floor = uf = unit_floor(unit)
    live = [s for s in segs if not _BOILERPLATE_RE.search(s.norm)]

    by_target: dict = {}
    answered_no = set()

    def add(hs):
        for h in hs:
            if seg.index in answered_no and h.kind == "fact" and _positive_reading(h.target, h.value):
                # v3 polarity guard: "Dishwasher? No." — the answer sits in the next segment
                h = _Hit(h.target, None, seg, h.a, h.b, h.rule, kind="abstain",
                         reason=f"negated: '{seg.text.strip()} {segs[seg.index + 1].text.strip()}'")
            by_target.setdefault(h.target, []).append(h)

    for seg in live:
        if (seg.norm.rstrip().endswith("?") and seg.index + 1 < len(segs)
                and _ANSWER_NO_RE.match(segs[seg.index + 1].norm)):
            answered_no.add(seg.index)
        for lex in _GENERIC_LEXES:
            add(_scan(seg, lex))
        add(_laundry_hits(seg))
        add(_floor_hits(seg))
        add(_grade_hits(seg))
        add(_broker_hits(seg))
        add(_app_fee_hits(seg))
        add(_deposit_hits(seg))
        add(_rent_stab_hits(seg))
        add(_bedroom_window_hits(seg))
        add(_scan(seg, _GFBS))
        add(_subway_hits(seg, nt))
        add(_utilities_hits(seg))
        add(_fee_hits(seg))

    results = reading.results
    for target in ("walkup_or_elevator", "cat_friendly", "good_light", "dishwasher",
                   "has_bedroom_window", "is_rent_stabilized", "security_deposit"):
        r = _resolve(nt, target, by_target.get(target, []))
        if r is not None:
            results[target] = r
    r = _resolve_app_fee(nt, by_target.get("application_fee", []))
    if r is not None:
        results["application_fee"] = r

    lr = _resolve_laundry(nt, by_target.get("laundry", []), other)
    if lr is not None:
        results["laundry"] = lr

    grade = by_target.get("below_grade", [])
    fr = _resolve(nt, "floor", by_target.get("floor", []))
    if grade:
        reading.display.append(_as_fact(nt, "below_grade", True, grade))
        if fr is not None:
            fr = _abstain(nt, "floor", grade, "the description places the unit at/below grade")
    if fr is not None:
        results["floor"] = fr

    rsb = [h for h in by_target.get("rent_stabilized_building", [])]
    if rsb:
        reading.display.append(_as_fact(nt, "rent_stabilized_building", True, rsb))

    fee = _resolve(nt, "tenant_broker_fee", by_target.get("tenant_broker_fee", []))
    if fee is not None:
        results["tenant_broker_fee"] = fee
        if isinstance(fee, Fact) and fee.value == 0.0:
            results["is_no_fee"] = Fact(target="is_no_fee", value=True, quote=fee.quote,
                                        span=fee.span, cue=fee.cue, rule=fee.rule,
                                        label=fee.label, spans=fee.spans)

    subway = [h for h in by_target.get("subway_walk_min", []) if h.kind == "fact"]
    if subway:
        # A nearer station named without minutes voids the stated minutes — unless the phrase
        # sits in the segment of an object-less walk, which describes that same station ("Just
        # 2 blocks from the A train, about a 4-minute walk").
        bare = {h.seg.index for h in subway if not (h.detail or {}).get("object")}
        near = [(seg, ph) for seg in live if seg.index not in bare for ph in _near_station(seg, nt)]
        if near:
            seg, phrase = near[0]
            results["subway_walk_min"] = Abstained(
                target="subway_walk_min", quote=seg.text, span=(seg.start, seg.end),
                reason=f"a nearer station is named without minutes: '{phrase}'")
        else:
            best = min(h.value for h in subway)
            results["subway_walk_min"] = _as_fact(nt, "subway_walk_min", best,
                                                  [h for h in subway if h.value == best])

    ur, fee_fact = _resolve_utilities(nt, by_target.get("utilities_included", []))
    if ur is not None:
        results["utilities_included"] = ur
    if fee_fact is not None:
        reading.display.append(fee_fact)

    fees = [h for h in by_target.get("other_move_in_fees", []) if h.kind == "fact"]
    if fees:
        items, keys = [], set()
        for h in sorted(fees, key=lambda x: (x.seg.index, x.a)):
            key = (h.detail["label"].lower(), h.detail["amount"])
            if key not in keys:
                keys.add(key)
                items.append(dict(h.detail))
        results["other_move_in_fees"] = _as_fact(nt, "other_move_in_fees", items, fees)

    # Ground floor on a busy street: the rear-facing negatives come from the lexicon; a
    # positive needs BOTH a stated ground/first floor and a busy-street frontage.
    gf = list(by_target.get("ground_floor_busy_street", []))
    floor_fact = results.get("floor")
    if isinstance(floor_fact, Fact) and floor_fact.value == 1 and (uf is None or uf[1] == 1):
        for seg in live:
            for m in _BUSY_RE.finditer(seg.norm):
                lo, hi = _region(seg, m.start(), m.end())
                if re.search(rf"\b{_NEGATOR}\b", seg.norm[max(lo, m.start() - 20):m.start()]):
                    continue
                gf.append(_Hit("ground_floor_busy_street", True, seg, m.start(), m.end(),
                               "street.busy_ground"))
    r = _resolve(nt, "ground_floor_busy_street", gf)
    if r is not None:
        results["ground_floor_busy_street"] = r

    if other:
        for target in list(results):
            if target in UNIT_SCOPED and isinstance(results[target], Fact):
                f = results[target]
                results[target] = Abstained(target=target, reason=f"text describes unit {other}",
                                            quote=f.quote, span=f.span)
        reading.display = [f for f in reading.display if f.target not in UNIT_SCOPED]
    return reading


def stated_values(text: str, unit=None, include_inferred: bool = False) -> dict:
    """``{target: value}`` for every rule FACT in a text — the negation-aware reader the
    intake parsers use (§3.10). Inferred readings are left out unless asked for."""
    reading = read_rules(text, unit)
    out = {t: f.value for t, f in reading.facts().items()
           if include_inferred or not f.inferred}
    if reading.unit_floor and "floor" in out and out["floor"] != reading.unit_floor[1]:
        del out["floor"]                    # D25: the text and the unit disagree
    return out


def rules_digest(texts) -> str:
    """A digest of the rule outputs over ``texts`` (``[(text, unit), ...]`` or strings) — the
    reading and the rules-only decisions the reconciler makes from it (as stored without an
    LLM) — pinned next to RULES_VERSION so a change in output without a bump fails a test."""
    rows = []
    for item in texts:
        text, unit = (item, None) if isinstance(item, str) else item
        reading = read_rules(text, unit)
        decisions = reconcile(reading, None, "unavailable")
        rows.append({"reading": reading.to_dict(),
                     "decisions": {t: d.to_dict() for t, d in sorted(decisions.items())}})
    blob = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
#  The LLM half — pure pieces (§3.4)                                           #
# --------------------------------------------------------------------------- #
# The LLM reads the scored targets plus utilities; other move-in fees stay rules-only.
# ``is_no_fee`` is not asked for: a broker fee of "0" implies it.
LLM_TARGETS = ("walkup_or_elevator", "floor", "laundry", "tenant_broker_fee",
               "application_fee", "security_deposit", "cat_friendly", "good_light",
               "dishwasher", "is_rent_stabilized", "has_bedroom_window",
               "ground_floor_busy_street", "subway_walk_min", "utilities_included")
LLM_SCOPES = ("this_unit", "building", "other_units_or_optional", "nearby")
LLM_VOCAB = {
    "walkup_or_elevator": ["elevator", "walkup"],
    "floor": "a whole number, the apartment's own floor",
    "laundry": ["in_unit", "in_building", "none"],
    "tenant_broker_fee": "'0' for no broker fee, else the stated dollar amount",
    "application_fee": "the stated dollar amount",
    "security_deposit": "a stated quantity: '1 month', '1.5 months' or '$2500'",
    "cat_friendly": ["true", "false"], "good_light": ["true", "false"],
    "dishwasher": ["true", "false"], "is_rent_stabilized": ["true", "false"],
    "has_bedroom_window": ["true", "false"], "ground_floor_busy_street": ["true", "false"],
    "subway_walk_min": "whole minutes on foot to a subway line or station",
    "utilities_included": "comma-separated utilities the rent includes, or 'all utilities'",
}

EXTRACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["facts"],
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["target", "value", "scope", "quote"],
                "properties": {
                    "target": {"type": "string", "enum": list(LLM_TARGETS)},
                    "value": {"type": "string"},
                    "scope": {"type": "string", "enum": list(LLM_SCOPES)},
                    "quote": {"type": "string"},
                },
            },
        }
    },
}

SYSTEM_PROMPT = (
    "You read ONE New York area apartment listing description and report only the facts it "
    "STATES about the targets below. Every fact needs `quote`: the exact sentence or bullet, "
    "copied verbatim from the text, that proves it. Report nothing you would have to guess. "
    "A target the text does not mention is left out - never report 'no' or 'false' for "
    "something that is merely not mentioned. Explicit negatives count ('No elevator', 'No "
    "pets').\n"
    "Targets and the value strings allowed:\n"
    "- walkup_or_elevator: 'elevator' or 'walkup'. 'No elevator', 'walk-up' and 'N flights' "
    "mean walkup; 'walk-in' (a closet) and 'walk-down' do not. A boilerplate '(if applicable)' "
    "is not a fact.\n"
    "- floor: the apartment's own floor as a whole number ('6th floor walk up' -> '6', "
    "'ground floor' -> '1'). Not the floor of a lounge, laundry, kitchen or other room; "
    "nothing for 'N flights', basement, garden or lower level.\n"
    "- laundry: 'in_unit' (a washer/dryer inside the apartment), 'in_building' (laundry room, "
    "on-site laundry, laundry in the basement) or 'none' (no laundry in the building, "
    "including laundry or a laundromat next door, nearby or blocks away). An in-unit washer "
    "that is only an optional upgrade is not in_unit. Washer/dryer hookups are not laundry.\n"
    "- tenant_broker_fee: '0' when the text says the renter pays no broker fee ('No broker "
    "fee', 'No fee', or a FARE Act statement that the fee is paid by the party who hired the "
    "broker); otherwise the stated dollar amount. Never infer '0' from a fee list that simply "
    "omits a broker fee. 'co-op', 'Co-brokers welcome' and 'Owner pays heat' are not about "
    "the broker fee.\n"
    "- application_fee: the stated dollar amount, e.g. '20' (per applicant; never summed).\n"
    "- security_deposit: the stated quantity - '1 month', '1.5 months' or a dollar amount "
    "like '$2500'. Never compute it from the rent.\n"
    "- cat_friendly: 'true' or 'false'. Cats allowed -> true; 'pet friendly', 'pets allowed', "
    "'small pets allowed' -> true; pets allowed subject to approval -> true; 'No pets' -> "
    "false. Dog-only statements ('No dogs', 'Large dogs welcome'), 'No Pet Fees', pet "
    "deposits or fees, and 'will be considered' are not facts.\n"
    "- good_light: 'true' for 'bright', 'sunny', 'great natural light', 'sun-drenched', "
    "'south-facing'; 'false' only for stated little or no light. 'light fixtures', 'Light "
    "Rail' and 'Sunnyside' are not about light.\n"
    "- dishwasher: 'true' or 'false' ('dishwasher tablets' is not a dishwasher).\n"
    "- is_rent_stabilized: 'true' or 'false', from a statement about this apartment or its "
    "lease ('Rent stabilized lease', 'not rent stabilized'). A statement only about the "
    "building has scope 'building'.\n"
    "- has_bedroom_window: 'true' or 'false' (a windowed bedroom; a sunny or bright bedroom "
    "counts; a windowless or interior bedroom is false).\n"
    "- ground_floor_busy_street: 'false' for a rear-facing, courtyard-facing or not "
    "street-facing apartment; 'true' only when the apartment is on the ground floor AND faces "
    "a busy street.\n"
    "- subway_walk_min: whole minutes, only when the text gives a number of minutes on foot "
    "to a subway line or station ('7-minute walk to the E & F' -> '7'). Not 'steps from', not "
    "minutes to parks, neighbourhoods or airports, not by bus, car, PATH, light rail or "
    "Metro-North.\n"
    "- utilities_included: the utilities the rent includes, comma-separated ('heat, hot "
    "water'), or 'all utilities'.\n"
    "scope: 'this_unit' (the apartment or its lease), 'building' (the building it is in), "
    "'nearby' (something outside the building, such as a laundromat down the block), or "
    "'other_units_or_optional' (other apartments, select homes, upgrades, 'if applicable' "
    "options)."
)


def prompt_digest() -> str:
    """Hash of the prompt, schema and vocabulary — pinned next to PROMPT_VERSION."""
    blob = json.dumps({"prompt": SYSTEM_PROMPT, "schema": EXTRACT_SCHEMA, "vocab": LLM_VOCAB,
                       "targets": LLM_TARGETS, "scopes": LLM_SCOPES},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class CoercionError(ValueError):
    """A value that does not coerce to its target's type is rejected (gate 6)."""


_TRUE = frozenset({"true", "yes", "y"})
_FALSE = frozenset({"false", "no", "n"})
_CAT_SYNONYMS = {"walk_up": "walkup", "walk-up": "walkup", "walk up": "walkup",
                 "inunit": "in_unit", "in-unit": "in_unit", "in unit": "in_unit",
                 "in-building": "in_building", "in building": "in_building",
                 "no": "none", "no laundry": "none"}


def coerce(target: str, raw) -> Any:
    """Typed coercion per target (§3.4 gate 6). Raises ``CoercionError``.

    bool -> True/False (the string 'false' is False, never truthy); floor and minutes ->
    a positive int in range; money -> finite, non-negative, rounded to cents; categories ->
    the enum; deposit -> {'months': x} or {'dollars': y}; utilities -> an item list."""
    kind = TARGET_KIND.get(target)
    if kind is None:
        raise CoercionError(f"unknown target {target!r}")
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, int) and raw in (0, 1):
            return bool(raw)
        if isinstance(raw, str):
            s = raw.strip().lower()
            if s in _TRUE:
                return True
            if s in _FALSE:
                return False
        raise CoercionError(f"{raw!r} is not a yes/no value")
    if kind == "category":
        if not isinstance(raw, str):
            raise CoercionError(f"{raw!r} is not a category")
        s = raw.strip().lower()
        s = _CAT_SYNONYMS.get(s, s).replace(" ", "_")
        if s not in CATEGORY_VALUES[target]:
            raise CoercionError(f"{raw!r} is not one of {CATEGORY_VALUES[target]}")
        return s
    if kind == "int":
        if isinstance(raw, bool):
            raise CoercionError("a boolean is not a number")
        if isinstance(raw, float):
            if not math.isfinite(raw) or raw != int(raw):
                raise CoercionError(f"{raw!r} is not a whole number")
            raw = int(raw)
        if isinstance(raw, str):
            s = raw.strip().lower()
            n = _ord(s) if not s.isdigit() else int(s)
            if n is None and s in _NUM_WORDS and s not in ("a", "an"):
                n = _NUM_WORDS[s]
            if n is None:
                raise CoercionError(f"{raw!r} is not a whole number")
            raw = n
        if not isinstance(raw, int):
            raise CoercionError(f"{raw!r} is not a whole number")
        lo, hi = INT_RANGE[target]
        if not lo <= raw <= hi:
            raise CoercionError(f"{raw} is outside {lo}..{hi}")
        return raw
    if kind == "money":
        return _coerce_money(raw)
    if kind == "deposit":
        if isinstance(raw, dict):
            if set(raw) == {"months"}:
                v = _coerce_float(raw["months"])
                if 0 < v <= 12:
                    return {"months": v}
            elif set(raw) == {"dollars"}:
                v = _coerce_money(raw["dollars"])
                if v > 0:
                    return {"dollars": v}
            raise CoercionError(f"{raw!r} is not a stated deposit")
        if not isinstance(raw, str):
            raise CoercionError(f"{raw!r} is not a stated deposit")
        s = normalize(raw).strip()
        m = re.fullmatch(rf"(?:{_QMONTHS})(?:'?s)?(?: security(?: deposit)?)?", s)
        if m:
            v = _deposit_value(m)
            if v and "months" in v:
                return v
        m = re.fullmatch(_MONEY + r"(?: dollars)?", s) or \
            re.fullmatch(r"(?P<usd>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<cents>\d{1,2}))? dollars", s)
        if m:
            v = _money(m)
            if v > 0:
                return {"dollars": v}
        raise CoercionError(f"{raw!r} is not a stated deposit (months or dollars)")
    if kind == "utilities":
        if not isinstance(raw, str) or not raw.strip():
            raise CoercionError("empty utilities")
        items = _items(normalize(raw))
        if not items:
            raise CoercionError(f"{raw!r} names no utility")
        return items
    raise CoercionError(f"{target} is not read by the LLM")


def _coerce_float(raw) -> float:
    if isinstance(raw, bool):
        raise CoercionError("a boolean is not a number")
    try:
        v = float(str(raw).strip().replace(",", "").lstrip("$"))
    except ValueError:
        raise CoercionError(f"{raw!r} is not a number") from None
    if not math.isfinite(v):
        raise CoercionError(f"{raw!r} is not finite")
    return v


def _coerce_money(raw) -> float:
    if isinstance(raw, str):
        s = raw.strip().lower()
        if s in ("none", "no fee", "no", "zero", "free"):
            return 0.0
        if not re.fullmatch(r"\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?: dollars)?", s):
            raise CoercionError(f"{raw!r} is not a dollar amount")
        s = s.replace("dollars", "").strip()
        raw = s
    v = _coerce_float(raw)
    if v < 0 or v > MONEY_MAX:
        raise CoercionError(f"{v} is outside 0..{MONEY_MAX}")
    return round(v, 2)


@dataclass(frozen=True)
class LLMFact:
    """One LLM fact after the deterministic gates. ``status`` is 'accepted', 'dissent'
    (passed vocabulary, grounding, boilerplate and coercion; failed only polarity or
    scope — it still vetoes a rule reading, §3.5) or 'rejected' (with ``reason``)."""

    target: str
    raw_value: Any
    value: Any
    scope: str
    quote: str
    status: str
    reason: Optional[str] = None
    span: Optional[tuple] = None       # the snapped segment span (original offsets)
    segment: str = ""                  # the snapped segment text
    inferred: bool = False
    label: Optional[str] = None

    def to_dict(self) -> dict:
        return {"target": self.target, "raw_value": self.raw_value, "value": self.value,
                "scope": self.scope, "quote": self.quote, "status": self.status,
                "reason": self.reason, "span": list(self.span) if self.span else None,
                "segment": self.segment, "inferred": self.inferred, "label": self.label}


_QUOTE_MARKS = " \"'" + "".join(map(chr, (0x201C, 0x201D, 0x2018, 0x2019)))
_ELLIPSIS_EDGE = re.compile(r"^(?:\.\.\.|%s)\s*|\s*(?:\.\.\.|%s)$" % (chr(0x2026), chr(0x2026)))


def _strip_quote(q: str) -> str:
    """A model quote without wrapping quote marks or a leading/trailing ellipsis."""
    q = _ELLIPSIS_EDGE.sub("", (q or "").strip())
    return q.strip(_QUOTE_MARKS)


def snap_quote(text: str, quote: str, nt: Optional[NormText] = None, segs=None) -> list:
    """Every place a quote occurs verbatim (normalised, on word boundaries), each snapped
    to the smallest run of segments that covers it: ``[(segments, (start, end), (na, nb))]``
    with ``(start, end)`` the original span of those segments and ``(na, nb)`` the quote's
    own position in the normalised text. No length minimum: a one-word bullet ("Elevator")
    grounds. [] when the quote is not in the text."""
    nt = nt or NormText(text)
    segs = segs if segs is not None else segments(text, nt)
    nq = normalize(_strip_quote(quote)).strip(" .!?*-\n")
    if not nq or not segs:
        return []
    out = []
    body = re.escape(nq).replace(r"\ ", r"[ \n]").replace("\\\n", r"[ \n]")
    rx = re.compile(r"(?<!\w)" + body + r"(?!\w)")
    for m in rx.finditer(nt.s):
        cover = [s for s in segs if s.nstart < m.end() and m.start() < s.nend]
        if not cover:
            continue
        out.append((tuple(cover), (cover[0].start, cover[-1].end), (m.start(), m.end())))
    return out


_LLM_BUILDING_OK = frozenset({"walkup_or_elevator", "laundry", "cat_friendly",
                              "subway_walk_min", "utilities_included"})


def _scope_ok(target: str, value, scope: str, quote_norm: str) -> Optional[str]:
    """None when the scope fits the target (gate 4), else the dissent reason."""
    if scope == "other_units_or_optional":
        return "scope: other units or optional"
    if scope == "nearby":
        # Laundry "none" is a nearby place by definition (D7); a station is always nearby, so
        # minutes on foot to it are not another unit's or an optional fact (v4, VERIFY V6).
        if (target == "laundry" and value == "none") or target == "subway_walk_min":
            return None
        return "scope: nearby"
    if scope == "building":
        if target not in _LLM_BUILDING_OK:
            return "scope: building (needs this_unit)"
        if target == "laundry" and value == "in_unit":
            return "scope: building (in-unit laundry needs this_unit)"
    if target == "laundry" and value == "in_building" and \
            re.search(rf"\b{_PROX}", quote_norm):
        return "laundry quote names a nearby place"
    return None


# What a quote must mention to support each target, and the false friends that do not
# count as a mention ("Co-brokers welcome" never grounds a broker fee, "Light Rail" never
# grounds light). A quote whose every mention is a false friend grounds nothing.
_MENTION = {
    "walkup_or_elevator": r"\belevators?\b|\bwalk-?\s?ups?\b|\bflights?\b",
    "floor": r"\bfloor\b|\bfl\b|\bflr\b|\bstory\b|\bstories\b",
    "laundry": r"\blaundr\w*|\bwashers?\b|\bdryers?\b|\bw/d\b",
    "tenant_broker_fee": r"\bbroker\w*|\bfees?\b|\bfare\b|\bop\b|\bcommission\b",
    "application_fee": r"\bapplication\b|\bapp\b|\bcredit\b|\bscreening\b|\bbackground\b",
    "security_deposit": r"\bsecurity\b|\bdeposit\b",
    "cat_friendly": r"\bpets?\b|\bcats?\b|\banimals?\b",
    "good_light": r"\bbright\w*|\bsun\w*|\blight\w*|\bsouth\w*|\bdark\b|\bdim\b",
    "dishwasher": r"\bdish ?washers?\b",
    "is_rent_stabilized": r"stabili[sz]\w*|\bmarket[- ]rate\b|\bfree[- ]market\b",
    "has_bedroom_window": r"\bbedrooms?\b",
    "ground_floor_busy_street": r"\bstreet\w*|\bavenue\b|\bfacing\b|\bfaces\b|\brear\b|"
                                r"\bcourtyard\b|\bbusy\b",
    "subway_walk_min": r"\bmin(?:ute)?s?\b",
    "utilities_included": r"\butilit\w*|\bheat\w*|\bwater\b|\bgas\b|\belectric\w*|\binternet\b|"
                          r"\bwi-?fi\b|\bcable\b|\bh/?hw\b",
}
_QUOTE_FALSE_FRIENDS = {
    "walkup_or_elevator": (re.compile(r"\bwalk-(?:in|down)\b"),),
    "floor": (re.compile(r"\b(?:every|each|all|per|lobby|other) floors?\b"),
              re.compile(r"\bfloor(?:s|ing|[- ]to[- ]ceiling| plans?)\b"),),
    "laundry": _LAUNDRY_FALSE_FRIENDS,
    "tenant_broker_fee": (re.compile(r"\bco-?brok\w*"), re.compile(r"\bco-?op\b"),
                          re.compile(r"\b(?:owner|landlord) pays (?:for )?(?:the )?(?:heat|hot water|"
                                     r"water|gas|electric\w*|utilities)\b"),
                          re.compile(r"\b(?:pet|application|app|move-?in|amenity|parking|storage|"
                                     r"processing|admin|key|late|credit check)\s+fees?\b"),
                          re.compile(r"\bno brokers\b(?! fee)")),
    "security_deposit": (_DEP_FALSE_RE,),        # v4: a move-in / pet / key / holding deposit
    "cat_friendly": _PET_FALSE_FRIENDS,
    "good_light": _LIGHT_FALSE_FRIENDS + (re.compile(r"\bsunnyside\b"),
                                          re.compile(r"\blighting\b"),
                                          re.compile(r"\bsun(?:set|rise)s?\b")),
    "dishwasher": (re.compile(r"\bdish ?washers? (?:cleaning )?(?:tablets?|pods?|pacs?|detergent|"
                              r"cleaner|salt)\b"),),
}


def _quote_support(target: str, value, quote_norm: str) -> Optional[str]:
    """None when the quoted words can support ``target`` at all, else why not: the quote
    never mentions it, every mention is a known false friend, or (subway) the minutes are
    to a destination or by a vehicle rather than on foot to a station."""
    t = "tenant_broker_fee" if target == "is_no_fee" else target
    rx = _MENTION.get(t)
    if rx is None:
        return None
    work = _mask(quote_norm, _QUOTE_FALSE_FRIENDS.get(t, ()))
    if not re.search(rx, work):
        if re.search(rx, quote_norm):
            return "the quote is a false friend for this target"
        return "the quote does not mention this target"
    if t == "subway_walk_min" and (_VEHICLE_RE.search(quote_norm) or _DEST_RE.search(quote_norm)):
        return "the minutes are not on foot to a subway line or station"
    return None


def _other_deposit(target: str, value, quote_norm: str) -> Optional[str]:
    """Gate 2 for a deposit (v4): an amount the quote writes only as ANOTHER kind of deposit's
    ("$250 refundable move-in deposit", "Key deposit: $100") never grounds the security deposit
    — a grounding failure (rejected), so it cannot veto the rules' reading of the real one."""
    if target != "security_deposit" or not isinstance(value, dict) or "dollars" not in value:
        return None
    if _value_in_text("application_fee", value["dollars"], quote_norm) and \
            not _value_in_text(target, value, quote_norm):       # the deposit check masks them
        return "the amount belongs to another kind of deposit"
    return None


def _floor_unsupported(segs_cov: tuple, value) -> Optional[str]:
    """An LLM floor whose ordinal phrase the rule reader saw and REFUSED (a room or amenity
    floor: "Gym on the 2nd floor", "second-floor lounge") is not the unit's floor."""
    for seg in segs_cov:
        phrases = [m for m in _FLOOR_RE.finditer(seg.norm) if _ord(m.group(1)) == value]
        if not phrases:
            continue
        if not any(h.value == value for h in _floor_hits(seg)):
            return "the floor in the quote belongs to a room or amenity"
    return None


def _segment_reading(target: str, segs: tuple, nt: NormText):
    """The rule half's reading of ``target`` on just these segments (the polarity check)."""
    text = nt.orig[segs[0].start:segs[-1].end]
    r = read_rules(text).results
    if target == "is_no_fee":
        target = "tenant_broker_fee"
    return r.get(target)


def _value_in_text(target: str, value, norm: str) -> bool:
    """A number the LLM reports must be written in its own quote/segment."""
    kind = TARGET_KIND[target]
    if kind == "int":
        words = [str(value)] + [w for w, n in _NUM_WORDS.items() if n == value and len(w) > 2] + \
                [w for w, n in _ORD_WORDS.items() if n == value]
        return any(re.search(rf"(?<![\d.]){re.escape(w)}(?:st|nd|rd|th)?\b", norm) for w in words)
    if kind == "money":
        if value == 0:
            return True
        whole = int(value)
        forms = {str(whole), f"{whole:,}"}
        return any(re.search(rf"(?<![\d,]){re.escape(f)}(?![\d,])", norm) for f in forms)
    if kind == "deposit":
        norm = _mask(norm, (_DEP_FALSE_RE,))    # v4: the amount of another kind of deposit
        if "dollars" in value:
            return _value_in_text("application_fee", value["dollars"], norm)
        return bool(re.search(r"\bmonths?\b", norm))
    return True


def gate_llm(text: str, raw, unit=None) -> list:
    """Run the deterministic gates (§3.4) over one parsed LLM output (``{"facts": [...]}``).

    Returns one ``LLMFact`` per reported fact (and an implied ``is_no_fee`` for a broker
    fee of 0): accepted, dissent (failed only polarity or scope) or rejected."""
    nt = NormText(text or "")
    segs = segments(text or "", nt)
    facts = (raw or {}).get("facts") if isinstance(raw, dict) else None
    if not isinstance(facts, list):
        return []
    skipped = non_residential(text or "")
    other = other_unit(text or "", unit)
    out = []
    for f in facts:
        if not isinstance(f, dict):
            continue
        target = f.get("target")
        raw_value = f.get("value")
        scope = f.get("scope") if f.get("scope") in LLM_SCOPES else ""
        quote = f.get("quote") if isinstance(f.get("quote"), str) else ""

        def mk(status, reason=None, value=None, span=None, segment="", inferred=False,
               label=None, tgt=None):
            return LLMFact(target=tgt or str(target), raw_value=raw_value, value=value,
                           scope=scope, quote=quote, status=status, reason=reason, span=span,
                           segment=segment, inferred=inferred, label=label)

        # gate 1: vocabulary; gate 6: typed coercion
        if target not in LLM_TARGETS:
            out.append(mk("rejected", "target not in the vocabulary"))
            continue
        if not scope:
            out.append(mk("rejected", "scope not in the vocabulary"))
            continue
        try:
            value = coerce(target, raw_value)
        except CoercionError as e:
            out.append(mk("rejected", f"value: {e}"))
            continue
        if skipped:
            out.append(mk("rejected", "non-residential listing", value=value))
            continue
        # gate 2: the quote is verbatim, snapped to its segment(s)
        places = snap_quote(text or "", quote, nt, segs)
        if not places:
            out.append(mk("rejected", "quote not found verbatim in the text", value=value))
            continue
        # gate 5: boilerplate — a fair-housing sentence, or an "(if applicable)" that binds
        # to the quoted words themselves
        clean = [p for p in places if not _boilerplate_at(nt, p)]
        if not clean:
            span = places[0][1]
            out.append(mk("rejected", "boilerplate ('if applicable' / fair-housing text)",
                          value=value, span=span, segment=nt.orig[span[0]:span[1]]))
            continue
        places = clean
        if other and (target in UNIT_SCOPED or (target == "laundry" and value == "in_unit")):
            out.append(mk("rejected", f"text describes unit {other}", value=value,
                          span=places[0][1], segment=nt.orig[places[0][1][0]:places[0][1][1]]))
            continue
        # gate 2, continued: the quoted words must be able to support the target at all
        why = _quote_support(target, value, normalize(_strip_quote(quote)))
        if why is None and target == "floor":
            why = _floor_unsupported(places[0][0], value)
        if why is None:
            why = _other_deposit(target, value, normalize(_strip_quote(quote)))
        if why:
            span = places[0][1]
            out.append(mk("rejected", why, value=value, span=span,
                          segment=nt.orig[span[0]:span[1]]))
            continue
        # gates 3 + 4: polarity against the rule lexicon on that segment; scope
        chosen, dissent = None, None
        for segs_cov, span, _occ in places:
            seg_text = nt.orig[span[0]:span[1]]
            seg_norm = " ".join(s.norm for s in segs_cov)
            rr = _segment_reading(target, segs_cov, nt)
            why = None
            if isinstance(rr, Fact) and not _same_value(target, rr.value, value):
                why = f"polarity: the quote reads '{_fmt(rr.value)}'"
            elif _negated_quote(quote, seg_norm, value):
                why = "polarity: the quote is negated in the text"
            else:
                near = None if isinstance(rr, Fact) else \
                    next(filter(None, (_negated_near(target, value, s.norm) for s in segs_cov)), None)
                why = near or _scope_ok(target, value, scope, normalize(quote))
            if why is None:
                chosen = (span, seg_text, seg_norm, rr)
                break
            if dissent is None:
                dissent = (why, span, seg_text)
        if chosen is None:
            why, span, seg_text = dissent
            out.append(mk("dissent", why, value=value, span=span, segment=seg_text))
            continue
        span, seg_text, seg_norm, rr = chosen
        if not _value_in_text(target, value, seg_norm):
            out.append(mk("rejected", "the value is not written in the quoted text",
                          value=value, span=span, segment=seg_text))
            continue
        inferred, label = _llm_inference(target, value, seg_norm, rr)
        out.append(mk("accepted", value=value, span=span, segment=seg_text,
                      inferred=inferred, label=label))
        if target == "tenant_broker_fee" and value == 0.0:
            out.append(mk("accepted", value=True, span=span, segment=seg_text,
                          label=label, tgt="is_no_fee"))
    return out


def _boilerplate_at(nt: NormText, place) -> bool:
    """Gate 5 for one quote occurrence: inside a fair-housing sentence, or hedged by an
    "(if applicable)" / "where applicable" that binds to the quoted words."""
    segs_cov, _span, (qa, qb) = place
    if any(_BOILERPLATE_RE.search(s.norm) for s in segs_cov):
        return True
    base = segs_cov[0].nstart
    norm = nt.s[base:segs_cov[-1].nend]
    why = _hedge_reason(norm, max(0, qa - base), max(0, qb - base))
    return bool(why and _APPLICABLE_RE.search(why))


def _same_value(target, a, b) -> bool:
    if TARGET_KIND.get(target) == "utilities":
        return True                     # utilities compare by item sets in the reconciler
    return _norm_value(a) == _norm_value(b)


def _norm_value(v):
    if isinstance(v, dict):
        return tuple(sorted((k, float(x)) for k, x in v.items()))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, list):
        return tuple(sorted(json.dumps(x, sort_keys=True) for x in v))
    return v


def _negated_quote(quote: str, seg_norm: str, value) -> bool:
    """A positive value whose quoted words sit right after a negator ("no <quote>")."""
    if value is False or value in ("none", "walkup") or \
            (isinstance(value, float) and value == 0.0):
        return False                    # a negative reading is MEANT to sit after "no"
    nq = normalize(_strip_quote(quote)).strip(" .!?*-")
    if not nq:
        return False
    return bool(re.search(rf"\b{_NEGATOR}[- ](?:an? |any )?{re.escape(nq)}(?!\w)", seg_norm))


# Gate 3 with no rule fact to compare (v3, V4-2): a negator in the same clause as the target's
# own words, a few tokens away, contradicts a POSITIVE reading — "Washers and dryers are not
# allowed in the apartment" never grounds in-unit laundry, "Doesn't get a lot of light" never
# grounds good light. A rule fact on the segment already settled its polarity; this guards the
# LLM-only readings the rule lexicon does not parse.
NEG_NEAR_TOKENS = 5


def _positive_reading(target: str, value) -> bool:
    """A value that says the thing IS there (the reading a nearby negator contradicts)."""
    if target in ("walkup_or_elevator", "laundry"):
        return value in ("elevator", "in_unit", "in_building")
    return TARGET_KIND.get(target) == "bool" and target != "is_no_fee" and value is True


def _negated_near(target: str, value, seg_norm: str) -> Optional[str]:
    """The dissent reason when a negator sits within ``NEG_NEAR_TOKENS`` tokens of a mention of
    ``target``, in the same clause, and ``value`` is a positive reading; else None."""
    rx = _MENTION.get(target)
    if rx is None or not _positive_reading(target, value):
        return None
    work = _mask(seg_norm, _QUOTE_FALSE_FRIENDS.get(target, ()))
    toks = _tokens(work)
    for m in re.finditer(rx, work):
        first = next((k for k, (_s, e) in enumerate(toks) if e > m.start()), 0)
        last = next((k for k in range(len(toks) - 1, -1, -1) if toks[k][0] < m.end()), first)
        lo = toks[max(0, first - NEG_NEAR_TOKENS)][0]
        hi = toks[min(len(toks) - 1, last + NEG_NEAR_TOKENS)][1]
        for n in _NEG_WORD_RE.finditer(work, lo, hi):
            a, b = (n.end(), m.start()) if n.end() <= m.start() else (m.end(), n.start())
            if a <= b and _CLAUSE_BREAK_RE.search(work[a:b]):
                continue                    # another clause ("stabilized rent, no broker fee")
            return f"polarity: '{work[n.start():n.end()]}' near '{m.group(0)}'"
    return None


def _llm_inference(target, value, seg_norm, rr):
    """Carry D6/D23/D24 labels onto an LLM fact: from the rule reading of its segment when
    there is one, else from the words themselves (pets -> cats, light -> window)."""
    if isinstance(rr, Fact) and _same_value(target, rr.value, value) and (rr.inferred or rr.label):
        return rr.inferred, rr.label
    if target == "cat_friendly" and value is True and not re.search(r"\bcats?\b", seg_norm):
        lab = "inferred from the listing's pet wording"
        if _APPROVAL_RE.search(seg_norm):
            lab = LABEL_APPROVAL
        return True, lab
    if target == "has_bedroom_window" and value is True and not re.search(r"\bwindow", seg_norm):
        return True, "inferred from the bedroom's light"
    return False, None


# --------------------------------------------------------------------------- #
#  The reconciler (§3.5, D1)                                                   #
# --------------------------------------------------------------------------- #
LLM_STATUSES = ("read", "pending", "unavailable", "failed", "off")
_STATUS_BADGE = {"pending": "LLM pending", "unavailable": "LLM unavailable",
                 "off": "LLM unavailable", "failed": "LLM failed"}
# v4 (VERIFY V6): targets the LLM may only CONFIRM. The bedroom window feeds a deal-breaker and
# the LLM inferred it from the apartment's light ("a bright one-bedroom") in 6 of 6 LLM-only
# readings of the archive rehearsal — a false "Clear — not triggered". Such a fact is adopted only
# as rule+llm (same value); an LLM-only one is rejected with this reason (kept in `rejected`).
RULE_CONFIRMED_TARGETS = frozenset({"has_bedroom_window"})
RULE_NEEDED_REASON = "a deal-breaker inference needs the rule reading"


@dataclass(frozen=True)
class Decision:
    """The reconciled outcome for one target: 'accept' (with ``value``/``method``),
    'conflict' (adopt neither, ``conflict`` says why; ``rule_value`` and ``llm`` hold the
    two readings) or 'none' (``abstained`` / ``rejections`` say what was seen).
    ``quote``/``span``/``cue`` come from the rule fact when there is one, else from the
    LLM's snapped segment."""

    target: str
    outcome: str
    value: Any = None
    method: Optional[str] = None       # rule | llm | rule+llm
    quote: str = ""
    span: Optional[tuple] = None
    cue: Optional[tuple] = None
    rule: Optional[str] = None
    inferred: bool = False
    label: Optional[str] = None
    detail: Optional[dict] = None
    badge: Optional[str] = None
    conflict: Optional[str] = None
    abstained: Optional[str] = None
    llm: Optional[LLMFact] = None
    rejections: tuple = ()
    rule_value: Any = None

    def to_dict(self) -> dict:
        return {"target": self.target, "outcome": self.outcome, "value": self.value,
                "method": self.method, "quote": self.quote,
                "span": list(self.span) if self.span else None,
                "cue": list(self.cue) if self.cue else None, "rule": self.rule,
                "inferred": self.inferred, "label": self.label, "detail": self.detail,
                "badge": self.badge, "conflict": self.conflict, "abstained": self.abstained,
                "llm": self.llm.to_dict() if self.llm else None,
                "rejections": [r.to_dict() for r in self.rejections],
                "rule_value": self.rule_value}


def _agree(target, rule_value, llm_value) -> bool:
    """Same reading? Utilities compare the INCLUDED item sets (a rule fact's value is its
    display string, so pass ``_comparable(fact)``)."""
    if TARGET_KIND.get(target) == "utilities":
        inc = rule_value if isinstance(rule_value, list) else []
        return sorted(inc) == sorted(llm_value or [])
    return _norm_value(rule_value) == _norm_value(llm_value)


def _comparable(fact: Fact):
    if TARGET_KIND.get(fact.target) == "utilities":
        return list((fact.detail or {}).get("included") or [])
    return fact.value


def reconcile(rules: RuleReading, llm_facts=None, llm_status: str = "pending") -> dict:
    """Combine the rule reading with the gated LLM facts, per target (§3.5).

    ``llm_status`` is 'read' when ``llm_facts`` is the gated output of a successful read;
    'pending' / 'unavailable' / 'off' / 'failed' otherwise (the LLM facts are then ignored).
    Returns ``{target: Decision}`` for every target with a rule result or an LLM fact."""
    if llm_status not in LLM_STATUSES:
        raise ValueError(f"unknown llm_status {llm_status!r}")
    read = llm_status == "read"
    by_t: dict = {}
    for lf in (llm_facts or []) if read else []:
        by_t.setdefault(lf.target, []).append(lf)
    out = {}
    for target in TARGETS:
        rule = rules.results.get(target)
        lfs = by_t.get(target, [])
        accepted = [x for x in lfs if x.status == "accepted"]
        dissent = [x for x in lfs if x.status == "dissent"]
        rejected = tuple(x for x in lfs if x.status == "rejected")
        llm_read_target = target in LLM_TARGETS or target == "is_no_fee"
        if isinstance(rule, Fact):
            base = dict(target=target, value=rule.value, quote=rule.quote, span=rule.span,
                        cue=rule.cue, rule=rule.rule, inferred=rule.inferred,
                        label=rule.label, detail=rule.detail, rejections=rejected)
            if not llm_read_target:
                out[target] = Decision(outcome="accept", method="rule", **base)
                continue
            if not read:
                out[target] = Decision(outcome="accept", method="rule",
                                       badge=_STATUS_BADGE[llm_status], **base)
                continue
            other = [x for x in accepted if not _agree(target, _comparable(rule), x.value)]
            if other or dissent:
                w = (other or dissent)[0]
                why = f" ({w.reason})" if w.status == "dissent" and w.reason else ""
                out[target] = Decision(
                    target=target, outcome="conflict", quote=rule.quote, span=rule.span,
                    cue=rule.cue, rule=rule.rule, llm=w, rejections=rejected,
                    rule_value=rule.value, detail=rule.detail,
                    conflict=f"rule read {_fmt(rule.value)}, LLM read {_fmt_llm(w)}{why}")
                continue
            if accepted:
                out[target] = Decision(outcome="accept", method="rule+llm", llm=accepted[0],
                                       **base)
                continue
            out[target] = Decision(outcome="accept", method="rule",
                                   badge=None if rejected else "LLM found nothing", **base)
            continue
        if isinstance(rule, Abstained):
            if read and accepted:
                w = accepted[0]
                out[target] = Decision(
                    target=target, outcome="conflict", quote=rule.quote, span=rule.span,
                    llm=w, abstained=rule.reason, rejections=rejected,
                    conflict=f"rule abstained ({rule.reason}), LLM read {_fmt_llm(w)}")
            else:
                out[target] = Decision(target=target, outcome="none", quote=rule.quote,
                                       span=rule.span, abstained=rule.reason,
                                       rejections=rejected + tuple(dissent))
            continue
        # silent rules
        if read and accepted and target in RULE_CONFIRMED_TARGETS:
            rejected += tuple(replace(x, status="rejected", reason=RULE_NEEDED_REASON)
                              for x in accepted)
            accepted = []
        if read and accepted:
            values = []
            for x in accepted:
                if not any(_agree(target, v.value, x.value) for v in values):
                    values.append(x)
            # The LLM contradicting itself (another accepted value, or a dissent with a
            # different value) is a conflict too — never settled for either side.
            values += [x for x in dissent
                       if not any(_agree(target, v.value, x.value) for v in values)]
            if len(values) > 1:
                out[target] = Decision(
                    target=target, outcome="conflict", llm=values[0], rejections=rejected,
                    conflict="LLM read both " + " and ".join(_fmt_llm(v) for v in values))
                continue
            w = accepted[0]
            detail = None
            value = w.value
            if TARGET_KIND.get(target) == "utilities":
                detail = {"included": list(w.value), "excluded": [], "monthly_fee": None}
                value = utilities_text(w.value, [])
            out[target] = Decision(target=target, outcome="accept", value=value, method="llm",
                                   quote=w.segment, span=w.span, inferred=w.inferred,
                                   label=w.label, detail=detail, llm=w, rejections=rejected)
            continue
        if rejected or dissent:
            out[target] = Decision(target=target, outcome="none",
                                   rejections=rejected + tuple(dissent))
    # D25: a floor reading (rule, LLM or both) that disagrees with the floor the listing's
    # <digits><letter> unit implies ("Apt 3A is a 2nd-floor walk-up") adopts neither.
    uf = getattr(rules, "unit_floor", None)
    d = out.get("floor")
    if uf and d is not None and d.outcome == "accept" and _norm_value(d.value) != uf[1]:
        out["floor"] = Decision(
            target="floor", outcome="conflict", quote=d.quote, span=d.span, cue=d.cue,
            rule=d.rule, llm=d.llm, rejections=d.rejections,
            rule_value=d.value if d.method in ("rule", "rule+llm") else None,
            conflict=unit_floor_conflict(d.value, uf))
    return out


def _fmt_llm(x: LLMFact) -> str:
    if x.value is None:
        return str(x.raw_value)
    if TARGET_KIND.get(x.target) == "utilities":
        return ", ".join(x.value)
    return _fmt(x.value)


# --------------------------------------------------------------------------- #
#  Conflicts as people read them (§3.6) — shared by the writer, scorer and UI  #
# --------------------------------------------------------------------------- #
# Plain names of the targets, for conflict flags, decision-log summaries and the facts panel.
TARGET_LABELS = {
    "walkup_or_elevator": "elevator / walk-up", "floor": "floor", "laundry": "laundry",
    "tenant_broker_fee": "broker fee", "is_no_fee": "no-fee status",
    "application_fee": "application fee", "security_deposit": "security deposit",
    "is_rent_stabilized": "rent stabilization", "utilities_included": "utilities",
    "cat_friendly": "cats", "good_light": "natural light", "dishwasher": "dishwasher",
    "has_bedroom_window": "bedroom window",
    "ground_floor_busy_street": "ground floor on a busy street",
    "subway_walk_min": "subway walk", "other_move_in_fees": "other move-in fees",
}
# Display / move-in-cost-only targets: a conflict on them is shown in the facts panel but raises
# no flag (D9). Every other target is scored or feeds a deal-breaker or an NYC fee flag.
UNFLAGGED_TARGETS = frozenset({"utilities_included", "other_move_in_fees"})
CONFLICT_FLAG_PREFIX = "text_conflict_"
# Conflict kinds (attributes.note_evidence.conflicts[].kind): the rule and the LLM disagree, or
# the description's floor disagrees with the unit's (D25) ("reading"); the text contradicts a value derived from amenities / transit ("derived"), a
# structured page field ("structured"), a value parsed at intake with no provenance
# ("intake_no_provenance", the D15 report) or a value someone changed after G18 wrote it
# ("changed_since").
CONFLICT_KINDS = ("reading", "derived", "structured", "intake_no_provenance", "changed_since")


# Category values as a person reads them (the facts panel, its picker, conflict messages):
# "walk-up", not the stored "walkup"; "no laundry in the building", not "none".
VALUE_WORDS = {
    "walkup_or_elevator": {"walkup": "walk-up", "elevator": "elevator"},
    "laundry": {"in_unit": "in unit", "in_building": "in building",
                "none": "no laundry in the building"},
}


def show_value(v, target=None) -> str:
    """A stored or read value as a person reads it; a category value of ``target`` in plain
    words ("walk-up", "no laundry in the building")."""
    if isinstance(v, str) and v in VALUE_WORDS.get(target, {}):
        return VALUE_WORDS[target][v]
    if v is None or v == "" or v == "unknown":
        return "unknown"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, dict):
        return _fmt(v)
    if isinstance(v, list):
        return "; ".join(str(x.get("label") if isinstance(x, dict) else x) for x in v) or "none"
    if isinstance(v, float):
        return _g(v)
    return str(v).replace("_", " ")


def conflict_message(c: dict) -> str:
    """One open conflict as a sentence ("Disputed laundry: the listing text says none; we kept
    in building (from amenities)."), the copy of its ``text_conflict_<target>`` flag."""
    label = TARGET_LABELS.get(c.get("target"), str(c.get("target")))
    if c.get("kind") == "reading":
        return (f"The description is ambiguous about {label} ({c.get('reason') or 'the readings disagree'}); "
                "neither reading was used.")
    kept_from = c.get("kept_from") or "no recorded source"
    t = c.get("target")
    show = show_money if TARGET_KIND.get(t) in ("money", "deposit") else (lambda v: show_value(v, t))
    return (f"Disputed {label}: the listing text says {show(c.get('text'))}; "
            f"we kept {show(c.get('kept'))} ({kept_from}).")


def show_money(v) -> str:
    """A dollar amount as a person reads it ("$20", "$2,925", "$12.50"); else ``show_value``."""
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return "$" + (format(round(v), ",") if abs(v - round(v)) < 0.005 else format(v, ",.2f"))
    return show_value(v)


def open_conflicts(attrs) -> list:
    """The open G18 conflicts that raise a flag, one per target (the first recorded wins), from
    ``attributes['note_evidence']['conflicts']``. Pure; [] for anything malformed."""
    ne_ = attrs.get("note_evidence") if isinstance(attrs, dict) else None
    raw = ne_.get("conflicts") if isinstance(ne_, dict) else None
    out, seen = [], set()
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict):
            continue
        t = c.get("target")
        if t in TARGETS and t not in UNFLAGGED_TARGETS and t not in seen:
            seen.add(t)
            out.append(c)
    return out
