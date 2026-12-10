"""The product check (Uroš, 2026-12-09: "from now on it needs to be assured that the product is
working well").

Why: on 12/9 every failure he saw was invisible to the run. The search had returned stale pages for
two months while each run reported success. A first screen led with a play dated months back. A
rewrite moved a play's evidence date from December 8 to September 22. A card showed tomorrow's date.
The run's own signals ask "did each step finish"; this asks "is the finished card right", by reading
what a visitor reads.

Everything here is a pure function over the card's files and its rendered HTML: no model, no network,
$0. Three callers use the same rules:
  the morning run     monitor._page_step, one step per written card; a problem is one plain line in
                      the morning report's run health
  the deployed site   scripts/probe_hosts.py, after every deploy and in the daily canary
  the unit suite      every committed card must pass

Each rule is written from a failure that got through:
  the first screen    the briefing has a lead with a headline, the list under it is not empty, no two
                      items repeat, no raw formatting marks show, no date reads later than today
  the ranking         the first screen names only claims that are on the card
  the dates           no claim a rep reads lost its evidence date to an older one in this run, and no
                      claim carries a date later than the day of the run
  the search          facts landed across all cards over six mornings (search_alive)

Stdlib only, so the site probe can import it without the app stack.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

SELLING = ("battlecard", "executive_summary", "objection_handling")

# THE SEARCH IS ALIVE. Measured on the cards' own history (2026-12-09): facts landed on all cards
# over six consecutive mornings. Sep 1 to Oct 6, when the search worked: 16 to 50 in 25 of 26
# windows (one window of 6). Oct 14 to Dec 8, when it returned stale pages: 0 to 14 in 48 of 48.
SIX_MORNINGS_FLOOR = 15
SIX_MORNINGS_DAYS = 7                 # six run mornings (Mon to Sat) span seven calendar days
# A headline is one sentence. On 12/10 the longest real one on the site ran 163 characters and the
# Google Cloud card showed a 690-character paragraph as a heading.
HEADLINE_MAX = 340


def _title(claim: dict) -> str:
    t = str((claim or {}).get("claim") or "").strip()
    if t.startswith("**") and "**" in t[2:]:
        return t[2:t.index("**", 2)].rstrip(".:")
    return (t.split("\n")[0] if t else str((claim or {}).get("subject_key") or "?"))[:90]


def _day(s) -> str:
    return str(s or "")[:10]


# --- the rendered first screen ----------------------------------------------------------------------
class _FirstScreen(HTMLParser):
    """The text and headlines of the briefing's lead box (div.angle) and of the list under it (the
    first div.playbox after #brief2), by div depth."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.box, self.box_depth = None, 0
        self.done: set = set()
        self.text = {"angle": [], "playbox": []}
        self.heads = {"angle": [], "playbox": []}
        self.list_header = False
        self._head, self._buf = None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "div":
            self.depth += 1
            if a.get("id") == "brief2":
                self.list_header = True
            if self.box is None:
                if "angle" in cls and "angle" not in self.done:
                    self.box, self.box_depth = "angle", self.depth
                elif "playbox" in cls and self.list_header and "playbox" not in self.done:
                    self.box, self.box_depth = "playbox", self.depth
        if self.box and self._head is None and (tag == "h4" or (tag == "p" and "ah" in cls)):
            self._head, self._buf = tag, []

    def handle_endtag(self, tag):
        if self._head and tag == self._head:
            self.heads[self.box].append(" ".join("".join(self._buf).split()))
            self._head = None
        if tag == "div":
            if self.box and self.depth == self.box_depth:
                self.done.add(self.box)
                self.box, self._head = None, None
            self.depth -= 1

    def handle_data(self, data):
        if self.box:
            self.text[self.box].append(data)
            if self._head:
                self._buf.append(data)


def first_screen(html: str) -> dict:
    """{lead, items, text, dates, list_header, has_lead_box} of a rendered card page. `lead` is the
    lead box's headline, `items` the headlines listed under it, `dates` every 'as of' and 'leads
    since' label the first screen shows."""
    p = _FirstScreen()
    try:
        p.feed(html or "")
    except Exception:
        pass
    text = " ".join(" ".join(p.text["angle"] + p.text["playbox"]).split())
    since = re.search(r"leads since ([A-Z][a-z]{2} \d{1,2})", html or "")
    dates = [("as of", d) for d in re.findall(r"as of ([A-Z][a-z]{2} \d{1,2})", text)]
    if since:
        dates.append(("leads since", since.group(1)))
    lead = next((h for h in p.heads["angle"] if h), "")
    return {"has_lead_box": "angle" in p.done, "lead": lead, "items": [h for h in p.heads["playbox"] if h],
            "text": text, "dates": dates, "list_header": p.list_header}


def _label_day(label: str, today: date) -> date | None:
    """'Dec 9' as a date near `today` (the page prints no year). None when it cannot be read."""
    try:
        d = datetime.strptime(f"{label} {today.year}", "%b %d %Y").date()
    except ValueError:
        return None
    if (d - today).days > 200:                    # 'Dec 30' read in early January is last year's
        d = d.replace(year=d.year - 1)
    return d


def first_screen_problems(html: str, today: date | None = None) -> list[str]:
    """Plain sentences for what is wrong with a rendered card's first screen; [] when it is right."""
    out = []
    if "Traceback (most recent call last)" in (html or ""):
        out.append("the page shows a crash trace")
    fs = first_screen(html)
    if not fs["has_lead_box"] or not fs["lead"]:
        out.append("the daily briefing has no lead")
        return out
    if fs["list_header"] and not fs["items"]:
        out.append("the list under the lead is empty")
    heads = [fs["lead"]] + fs["items"]
    seen: set = set()
    for h in heads:
        k = h.lower()
        if k in seen:
            out.append(f"two first-screen items carry the same headline: '{h[:70]}'")
            break
        seen.add(k)
    long = [h for h in heads if len(h) > HEADLINE_MAX]
    if long:
        out.append(f"a first-screen item has no headline: a {len(long[0])}-character paragraph shows as one "
                   f"('{long[0][:60]}...')")
    if "**" in fs["text"]:
        out.append("raw formatting marks (**) show on the first screen")
    today = today or _pt_today()
    for kind, label in fs["dates"]:
        d = _label_day(label, today)
        if d and d > today:
            out.append(f"a first-screen date reads later than today: {kind} {label}")
            break
    return out


def _pt_today() -> date:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


# --- the card's files -------------------------------------------------------------------------------
def date_regressions(before: list, after: list) -> list[dict]:
    """The plays, summary verdicts and objections whose evidence date is OLDER after the run than it
    was before it. A fact follows its source, so facts are not listed."""
    was = {c.get("id"): c for c in (before or []) if c.get("id")}
    out = []
    for c in after or []:
        if c.get("section") not in SELLING or c.get("claim_type") == "fact" or str(c.get("status", "active")) != "active":
            continue
        b = was.get(c.get("id"))
        if b and _day(b.get("as_of")) and _day(c.get("as_of")) and _day(c.get("as_of")) < _day(b.get("as_of")):
            out.append({"title": _title(c), "was": _day(b.get("as_of")), "now": _day(c.get("as_of"))})
    return out


def future_dates(claims: list, day: str) -> list[dict]:
    """Active claims that carry an evidence or update date later than `day` (the day of the run, on
    the clock that stamps the card)."""
    out = []
    for c in claims or []:
        if str(c.get("status", "active")) != "active":
            continue
        for k in ("as_of", "updated_on"):
            if _day(c.get(k)) and _day(day) and _day(c.get(k)) > _day(day):
                out.append({"title": _title(c), "field": k, "date": _day(c.get(k))})
                break
    return out


def ranking_problems(meta: dict, claims: list, rank_on: bool = True) -> list[str]:
    """What is wrong with the stored first-screen ranking against the card it ranks."""
    if not rank_on:
        return []
    r = (meta or {}).get("play_rank") or {}
    movers = [k for k in (r.get("movers") or r.get("order") or []) if k][:3] if isinstance(r, dict) else []
    if not movers:
        return []                                  # a card with no ranking renders the stored order
    by = {str(c.get("subject_key")): c for c in (claims or [])}
    out = []
    for k in movers:
        c = by.get(str(k))
        if c is None or str(c.get("status", "active")) != "active":
            out.append(f"the first screen names a claim that is no longer on the card ('{str(k)[:60]}')")
    return out


def card_problems(before: list, after: list, meta: dict, day: str, rank_on: bool = True) -> list[str]:
    """Plain sentences for what is wrong in the card's files after a run; [] when they are right."""
    out = list(ranking_problems(meta, after, rank_on))
    reg = date_regressions(before, after)
    if reg:
        out.append(f"{len(reg)} claim(s) lost their evidence date to an older one in this run: "
                   + "; ".join(f"'{r['title'][:50]}' {r['was']} to {r['now']}" for r in reg[:3]))
    fut = future_dates(after, day)
    if fut:
        out.append(f"{len(fut)} claim(s) carry a date later than the day of the run: "
                   + "; ".join(f"'{f['title'][:50]}' {f['date']}" for f in fut[:3]))
    return out


# --- the search -------------------------------------------------------------------------------------
def landed(alert_days: list, day: str, days: int = SIX_MORNINGS_DAYS) -> int:
    """How many facts landed on the cards in the `days` calendar days ending on `day` (inclusive)."""
    try:
        end = date.fromisoformat(_day(day))
    except ValueError:
        return 0
    start = (end - timedelta(days=days - 1)).isoformat()
    return sum(1 for d in alert_days or [] if start <= _day(d) <= end.isoformat())


def search_alive(alert_days: list, day: str) -> tuple[bool, int]:
    """(alive, facts landed over the last six mornings). Not alive means the search has gone quiet
    across every card for a week: the 10/7 to 12/9 failure, which every run reported as a success."""
    n = landed(alert_days, day)
    return n >= SIX_MORNINGS_FLOOR, n
