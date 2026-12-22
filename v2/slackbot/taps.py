"""The tap game in Slack (scout/tapgame.py holds the design). This half has no store access: it
reads the sitting the nightly step dealt (TAP_DIR/deal-<period>.json), sends Uroš one card at a
time in a DM, and appends each tap to TAP_DIR/answers.jsonl. The nightly step turns taps into labels.

Blind by construction: a card's message carries the edit and the facts; the arbiter's call is read
from the deal file only after the tap is on disk. Only the workspace's primary owner is dealt to
and only his taps count. A card goes out between 9 AM and 8 PM Pacific; the next one follows a tap
at once. Nothing is sent twice and nothing nags: an unanswered card waits where it is.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from slackbot import render

log = logging.getLogger("scout.slack.taps")
PT = ZoneInfo("America/Los_Angeles")
SEND_HOURS = (9, 20)
EVERY_S = 300
CALLS = {"tap_confirm": "confirm", "tap_reject": "reject", "tap_pass": "pass"}
QUESTION = "Would you put this on the card? It has to be true to the facts and worth a rep's time."
_LOCK = threading.Lock()
_OWNER = {"id": None}


def tap_dir() -> str:
    return os.path.expanduser(os.environ.get("SCOUT_TAP_DIR", "~/scout-slack/taps"))


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tap-")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def deals() -> list[dict]:
    d = tap_dir()
    try:
        names = sorted(n for n in os.listdir(d) if n.startswith("deal-") and n.endswith(".json"))
    except OSError:
        return []
    return [x for x in (_read(os.path.join(d, n), None) for n in names) if isinstance(x, dict)]


def answers() -> dict:
    """card id -> the first answer recorded for it."""
    out: dict = {}
    try:
        with open(os.path.join(tap_dir(), "answers.jsonl")) as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("id"):
                    out.setdefault(row["id"], row)
    except OSError:
        pass
    return out


def find(card_id: str) -> tuple[dict | None, dict | None]:
    for d in deals():
        for c in d.get("cards") or []:
            if c.get("id") == card_id:
                return d, c
    return None, None


def next_card() -> tuple[dict | None, dict | None]:
    """The first unanswered card of the oldest sitting that still has one."""
    done = answers()
    for d in deals():
        for c in d.get("cards") or []:
            if c.get("id") not in done:
                return d, c
    return None, None


def record(period: str, card_id: str, call: str, user: str) -> bool:
    """Append one tap. False when the card already has an answer (a second tap changes nothing)."""
    with _LOCK:
        if card_id in answers():
            return False
        os.makedirs(tap_dir(), exist_ok=True)
        row = {"period": period, "id": card_id, "call": call, "user": user,
               "at": datetime.now(PT).isoformat(timespec="seconds")}
        with open(os.path.join(tap_dir(), "answers.jsonl"), "a") as f:
            f.write(json.dumps(row) + "\n"); f.flush(); os.fsync(f.fileno())
        return True


# --- what a card looks like ---------------------------------------------------------------------
def _quote(text: str, limit: int = 1200) -> str:
    t = (text or "").strip()
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0] + " …"
    return "\n".join("> " + ln if ln.strip() else ">" for ln in render._mrkdwn(t).split("\n"))


def _section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:2950]}}


def _body(card: dict) -> list[dict]:
    s = card["show"]
    head = f"Ruling check {card['n']} of {card['of']}" + (f" · a first attempt from {s['attempt']}" if s.get("attempt") else "")
    blocks = [{"type": "context", "elements": [{"type": "mrkdwn", "text": head}]}, _section(f"*{render._mrkdwn(s['where'])}*")]
    if s.get("operation") == "retire" or not s.get("edit"):
        blocks.append(_section("*The edit removes this from the card*\n" + _quote(s.get("before") or "")))
    elif s.get("adds") or s.get("drops"):
        parts = []
        if s.get("adds"):
            parts.append("*The edit adds*\n" + _quote(" ".join(s["adds"])))
        if s.get("drops"):
            parts.append("*and drops*\n" + _quote(" ".join(s["drops"]), 700))
        blocks.append(_section("\n".join(parts)))
    else:
        blocks.append(_section("*The edit says*\n" + _quote(s["edit"])))
    facts = s.get("facts") or []
    for i, f in enumerate(facts):
        blocks.append(_section(("*The facts behind it*\n" if i == 0 else "") + "• " + render._mrkdwn(f)))
    more = len(s.get("more_facts") or [])
    if more:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                       f"The judge had {more} more fact{'s' if more != 1 else ''}. Full text shows {'them' if more != 1 else 'it'}."}]})
    return blocks


def _button(action: str, label: str, card_id: str, style: str | None = None) -> dict:
    b = {"type": "button", "action_id": action, "value": card_id, "text": {"type": "plain_text", "text": label}}
    if style:
        b["style"] = style
    return b


def card_blocks(card: dict) -> tuple[str, list]:
    blocks = _body(card) + [_section(QUESTION), {"type": "actions", "elements": [
        _button("tap_confirm", "Confirm", card["id"], "primary"), _button("tap_reject", "Reject", card["id"], "danger"),
        _button("tap_pass", "Can't tell", card["id"]), _button("tap_full", "Full text", card["id"])]}]
    return f"Ruling check {card['n']} of {card['of']}: {card['show']['where']}", blocks


def reveal_blocks(card: dict, call: str) -> tuple[str, list]:
    r = card["reveal"]
    sure = f" · {round(float(r['confidence']) * 100)}% sure" if isinstance(r.get("confidence"), (int, float)) else ""
    if call == "pass":
        you = "You passed. Nothing is recorded for this one."
    elif call == r.get("verdict"):
        you = f"You said *{call}*. You and the arbiter agree."
    else:
        you = f"You said *{call}*. You and the arbiter disagree, and your call is the label."
    blocks = _body(card) + [{"type": "divider"}, _section(f"*Arbiter: {r.get('verdict')}*{sure}\n{render._mrkdwn(r.get('why') or '')}")]
    sides = " · ".join(x for x in (f"Right: {r['right']}" if r.get("right") else "", f"Wrong: {r['wrong']}" if r.get("wrong") else "") if x)
    if sides:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": render._mrkdwn(sides)}]})
    blocks.append(_section(you))
    landed = r.get("landed")
    if landed and landed.get("text"):
        when = f" (updated {landed['updated_on']})" if landed.get("updated_on") else ""
        blocks.append(_section(f"*On the card today*{when}\n" + _quote(landed["text"], 500)))
    else:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "This item is not on the card today."}]})
    blocks.append({"type": "actions", "elements": [_button("tap_full", "Full text", card["id"])]})
    return f"Arbiter: {r.get('verdict')}. {you.replace('*', '')}", blocks


def full_text(card: dict) -> list[str]:
    """Everything the card left out, as thread messages short enough for Slack: the whole edit, what
    was on the card before it, and the rest of the facts the judge had."""
    s = card["show"]
    parts = []
    if s.get("edit"):
        parts.append("*The edit in full*\n" + _quote(s["edit"], 2600))
    if s.get("before"):
        parts.append("*On the card before it*\n" + _quote(s["before"], 2600))
    more = s.get("more_facts") or []
    parts += [("*The other facts the judge had*\n" if i == 0 else "") + "• " + render._mrkdwn(f)[:2800] for i, f in enumerate(more)]
    out, cur = [], ""
    for p in parts or ["There is no more text for this one."]:
        if cur and len(cur) + len(p) > 3500:
            out.append(cur); cur = ""
        cur = (cur + "\n\n" + p) if cur else p
    return out + [cur]


def summary_text(deal: dict) -> str:
    done = answers()
    calls = [(c, done.get(c["id"], {}).get("call")) for c in deal.get("cards") or []]
    agreed = sum(1 for c, k in calls if k and k == c["reveal"].get("verdict"))
    passed = sum(1 for _, k in calls if k == "pass")
    apart = len(calls) - agreed - passed
    return (f"That is all {len(calls)} for this check-in. You agreed with the arbiter on {agreed}, disagreed on {apart} "
            f"and passed on {passed}. Your calls are saved as labels tonight. The next five come at the next check-in.")


# --- posting ------------------------------------------------------------------------------------
def owner(client) -> str | None:
    """The one person the game is for: SCOUT_SLACK_OWNER, else the workspace's primary owner."""
    if _OWNER["id"]:
        return _OWNER["id"]
    uid = os.environ.get("SCOUT_SLACK_OWNER", "").strip() or None
    if not uid:
        cursor = None
        for _ in range(20):
            page = client.users_list(limit=200, cursor=cursor)
            uid = next((m["id"] for m in page.get("members") or [] if m.get("is_primary_owner") and not m.get("deleted")), None)
            cursor = (page.get("response_metadata") or {}).get("next_cursor")
            if uid or not cursor:
                break
    _OWNER["id"] = uid
    return uid


def post_next(client, now: datetime | None = None, force: bool = False) -> bool:
    """Send the next unanswered card unless it is already in front of him. True when one was sent."""
    if os.path.exists(os.path.join(tap_dir(), "off")):
        return False
    with _LOCK:
        deal, card = next_card()
        if not card:
            return False
        posted_path = os.path.join(tap_dir(), "posted.json")
        posted = _read(posted_path, {})
        if card["id"] in posted:
            return False
        now = now or datetime.now(PT)
        if not force and not (SEND_HOURS[0] <= now.hour < SEND_HOURS[1]):
            return False
        uid = owner(client)
        if not uid:
            log.warning("tap game: no owner found in this workspace; nothing sent")
            return False
        channel = client.conversations_open(users=[uid])["channel"]["id"]
        text, blocks = card_blocks(card)
        sent = client.chat_postMessage(channel=channel, text=text, blocks=blocks)
        posted[card["id"]] = {"channel": channel, "ts": sent["ts"], "at": now.isoformat(timespec="seconds")}
        _write(posted_path, posted)
    log.info("tap game: sent card %s of %s (%s)", card["n"], card["of"], deal["period"])
    return True


def on_tap(client, body: dict) -> None:
    """One button press on a card: record it, show the arbiter's call in place, send the next."""
    action = body["actions"][0]
    call, card_id = CALLS.get(action["action_id"]), action["value"]
    user, channel, ts = body["user"]["id"], body["channel"]["id"], body["message"]["ts"]
    if not call or user != owner(client):
        return
    deal, card = find(card_id)
    if not card:
        return
    record(deal["period"], card_id, call, user)
    said = answers()[card_id]["call"]                               # the first tap stands
    text, blocks = reveal_blocks(card, said)
    client.chat_update(channel=channel, ts=ts, text=text, blocks=blocks)
    if not post_next(client, force=True):
        nxt, _ = next_card()
        if nxt is None:
            client.chat_postMessage(channel=channel, text=summary_text(deal))


def on_full(client, body: dict) -> None:
    if body["user"]["id"] != owner(client):
        return
    _, card = find(body["actions"][0]["value"])
    for text in full_text(card) if card else []:
        client.chat_postMessage(channel=body["channel"]["id"], thread_ts=body["message"]["ts"], text=text)


WORDS = ("taps", "tap", "ruling check", "rulings")


def on_word(client, user: str, channel: str, text: str) -> bool:
    """Uroš can ask for the waiting card by typing one of WORDS in the bot's DM (after 8 PM, or when
    the card scrolled away). True when the message was the game's, so it is not asked as a question."""
    if (text or "").strip().lower().rstrip(".!?") not in WORDS or user != owner(client):
        return False
    with _LOCK:
        _, card = next_card()
        posted_path = os.path.join(tap_dir(), "posted.json")
        posted = _read(posted_path, {})
        if card and card["id"] in posted:                               # send it again, at the bottom
            posted.pop(card["id"]); _write(posted_path, posted)
    if not post_next(client, force=True):
        client.chat_postMessage(channel=channel, text="Nothing is waiting. The next five come at the next check-in.")
    return True


def start(client) -> None:
    """The bot's own clock: look for a card to send every few minutes. Never raises into the bot."""
    def loop():
        while True:
            try:
                post_next(client)
            except Exception:  # noqa: BLE001
                log.exception("tap game: sending failed")
            time.sleep(EVERY_S)
    threading.Thread(target=loop, daemon=True, name="tap-game").start()
