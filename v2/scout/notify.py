"""Email digest of material changes — a deterministic side-effect in CODE (not an
agent tool, per the control line). Uses a transactional email API (Resend).

SAFE BY DEFAULT: send_digest is a no-op (returns the rendered payload without sending)
unless RESEND_API_KEY + SCOUT_ALERT_TO are configured AND dry_run is False. So dev/test
runs and unconfigured environments can never email anyone.
"""
import json
import os
import sys
import difflib
from datetime import datetime, timedelta, timezone
import html as _htmlmod
import smtplib
from email.message import EmailMessage

import httpx

from scout import config


def _cap() -> int:
    from scout import schema
    return schema.RENDER_MAX_WORDS

RESEND_ENDPOINT = "https://api.resend.com/emails"

# --- HTML email styling (2026-07-31: the plain-text WHAT-CHANGED diff was unreadable). Inline
# styles only — email clients (Gmail/Apple Mail) ignore <style> blocks. Additions = bold green on a
# light-green highlight so a change is impossible to miss; removals = strikethrough red on light red.
_C_ADD = "color:#1a7f37;background:#d7f5dd;font-weight:700;border-radius:3px;padding:0 2px"
_C_DEL = "color:#b0301c;text-decoration:line-through"
_C_MUTED = "color:#6a6a6a"
_C_LINK = "color:#34566b"
_FONT = "font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55;color:#1c1d16"


def _esc(s) -> str:
    return _htmlmod.escape(str(s or ""))


def _ins(words) -> str:
    return f'<span style="{_C_ADD}">{_esc(" ".join(words))}</span>'


def _del(words) -> str:                     # removals: strikethrough IN PARENTHESES (owner's ask)
    return f'(<span style="{_C_DEL}">{_esc(" ".join(words))}</span>)'


def _diff_html(old, new) -> str:
    """Tracked-changes view of a REVISE: the paragraph read normally, with only the CHANGED words
    called out — additions bold green, removals struck red in (parentheses), unchanged text plain.
    Word-level, HTML-escaped. (Adds are NOT diffed — an add is all-new, so it renders plainly; only
    revises have an old→new to mark.)"""
    o, n = str(old or "").split(), str(new or "").split()
    if not o:
        return _ins(n)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=o, b=n, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(_esc(" ".join(n[j1:j2])))         # unchanged: plain, so changes stand out
        elif tag == "insert":
            out.append(_ins(n[j1:j2]))
        elif tag == "delete":
            out.append(_del(o[i1:i2]))
        else:  # replace: removed (struck, in parens) then added (green), inline
            out.append(_del(o[i1:i2]) + " " + _ins(n[j1:j2]))
    return " ".join(out)


def _hblock(text) -> str:
    """A full claim body in a light card, line breaks preserved, HTML-escaped — the WAS/NEW context."""
    inner = _esc(text).replace("\n", "<br>")
    return (f'<div style="background:#fbfaf6;border:1px solid #eceadf;border-radius:6px;'
            f'padding:10px 12px;margin:4px 0;white-space:normal">{inner}</div>')


def _hcard(inner: str, accent: str = "#dfdbcf") -> str:
    """One proposal/alert card: a left accent stripe + border so sections are visually separate."""
    return (f'<div style="border:1px solid #e4e1d5;border-left:4px solid {accent};border-radius:8px;'
            f'padding:12px 14px;margin:0 0 14px">{inner}</div>')


def _hhead(op: str, section: str, zone: str, kind: str, subject_key: str, accent="#34566b") -> str:
    z = f" / {_esc(zone)}" if zone else ""
    k = f' <span style="{_C_MUTED};font-weight:400">[{_esc(kind)}]</span>' if kind else ""
    return (f'<div style="font-weight:700;color:{accent};font-size:15px">'
            f'{_esc(op)} in {_esc(section)}{z}{k}</div>'
            f'<div style="{_C_MUTED};font-size:13px;margin:1px 0 8px">{_esc(subject_key)}</div>')


def _hdoc(lead_html: str, body_html: str, footer_html: str) -> str:
    """Wrap the email content in a simple, client-safe container."""
    return (f'<div style="{_FONT};max-width:680px;margin:0 auto;padding:8px">'
            f'{lead_html}{body_html}{footer_html}</div>')


def _dispatch(subject: str, body: str, dry_run: bool = True, html: str = None) -> dict:
    """Send one owner alert to ALERT_EMAIL_TO, preferring the owner's own Gmail (SMTP + app
    password — no third-party service) and falling back to Resend. `body` is the plain-text version
    (always sent, the accessible fallback); `html`, when given, is sent as the rich alternative that
    clients render preferentially. SAFE BY DEFAULT: a no-op (returns a preview) when dry_run is set
    or nothing is configured; never raises on a config/send path."""
    to = config.ALERT_EMAIL_TO
    # REHEARSAL (2026-10-03): every email a rehearsal sends is the real email, marked. The prefix
    # lands here, the one choke point, so the preflight refusal, the render-gate alert and the run
    # emails all carry it, previews included.
    if config.REHEARSAL and not str(subject).startswith("[rehearsal]"):
        subject = f"[rehearsal] {subject}"
    if dry_run or not to:
        return {"sent": False, "reason": "dry_run or no recipient (no email sent)",
                "subject": subject, "to": to, "preview": body, "html": html}

    if _quiet_now() and not config.REHEARSAL:
        try:                       # the mini was off at 9 AM yesterday: yesterday's mail does not wait again
            flush_held(older_than_h=12)
        except Exception:
            pass
        if _hold(subject, body, html):
            return {"sent": True, "held": True, "via": "held until quiet hours end", "subject": subject}
    else:
        try:                       # mail written overnight goes out first, in the order it was written
            flush_held()
        except Exception:
            pass
    return _send_now(subject, body, html)


HELD_PATH = "outbox/held.jsonl"


def _quiet_now(now=None) -> bool:
    """True inside the owner's quiet hours (Pacific). Unreadable setting or "off" = never quiet."""
    if now is None:
        from scout import selfserve
        if selfserve._under_test_runner():      # the suite passes at any hour; a test sets the clock itself
            return False
    try:
        start, end = (int(x) for x in str(config.QUIET_HOURS).split("-"))
        from zoneinfo import ZoneInfo
        h = (now or datetime.now(ZoneInfo("America/Los_Angeles"))).hour
    except Exception:
        return False
    return (start <= h < end) if start <= end else (h >= start or h < end)


def _hold(subject: str, body: str, html: str = None) -> bool:
    """Save one email for delivery after quiet hours. False = could not save, so the caller sends it
    now: an email is late on purpose or on time by accident, never lost."""
    try:
        from scout import selfserve
        line = json.dumps({"subject": subject, "body": body, "html": html,
                           "held_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")})
        selfserve.append_data(HELD_PATH, line, "email: held until quiet hours end")
        return True
    except Exception as e:
        print(f"[email] could not hold, sending now ({type(e).__name__}: {e})", file=sys.stderr)
        return False


def flush_held(older_than_h: float = None) -> dict:
    """Deliver every held email, oldest first. The file is emptied BEFORE sending (two jobs that wake
    together must not both deliver it) and an email that fails to send is put back. With
    `older_than_h`, deliver only mail held longer than that, at any hour (the 9 AM delivery was missed)."""
    if older_than_h is None and _quiet_now():
        return {"delivered": 0, "quiet": True}
    from scout import selfserve
    taken = []
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=older_than_h)).strftime("%Y%m%dT%H%M%S") if older_than_h else None

    def _old(ln):
        try:
            return json.loads(ln).get("held_at", "") < cutoff
        except Exception:
            return True

    def take(cur):
        lines = [ln for ln in (cur or "").splitlines() if ln.strip()]
        taken[:] = [ln for ln in lines if cutoff is None or _old(ln)]
        keep = [ln for ln in lines if ln not in taken]
        return ("".join(k + "\n" for k in keep)) if taken else None
    selfserve.update_data(HELD_PATH, take, "email: delivering held mail")
    delivered = 0
    for ln in taken:
        try:
            m = json.loads(ln)
            ok = _send_now(m["subject"], m["body"], m.get("html")).get("sent")
        except Exception:
            ok = False
        if ok:
            delivered += 1
        else:
            selfserve.append_data(HELD_PATH, ln, "email: put back, delivery failed")
    return {"delivered": delivered, "put_back": len(taken) - delivered}


def _send_now(subject: str, body: str, html: str = None) -> dict:
    """The actual send: the owner's Gmail first, Resend as the fallback. Never raises."""
    to = config.ALERT_EMAIL_TO
    guser, gpass = config.GMAIL_USER, (config.GMAIL_APP_PASSWORD or "").replace(" ", "")
    if guser and gpass:
        try:
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = guser, to, subject
            msg.set_content(body)
            if html:
                msg.add_alternative(html, subtype="html")   # multipart/alternative: text + rich HTML
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as s:
                s.login(guser, gpass)
                s.send_message(msg)
            return {"sent": True, "via": "gmail", "subject": subject}
        except Exception as e:
            return {"sent": False, "via": "gmail", "reason": f"send error: {type(e).__name__}: {e}",
                    "subject": subject}

    key = config.RESEND_API_KEY
    if key:
        try:
            payload = {"from": config.ALERT_EMAIL_FROM, "to": [to], "subject": subject, "text": body}
            if html:
                payload["html"] = html
            resp = httpx.post(
                RESEND_ENDPOINT,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload, timeout=20,
            )
            return {"sent": resp.status_code < 300, "via": "resend",
                    "status": resp.status_code, "subject": subject}
        except Exception as e:
            return {"sent": False, "via": "resend", "reason": f"send error: {type(e).__name__}",
                    "subject": subject}

    return {"sent": False, "reason": "no email backend configured (Gmail or Resend)",
            "subject": subject, "preview": body, "html": html}


def _card_label(meta: dict) -> str:
    """Name the brief the way the rep thinks of it: 'Mistral vs OpenAI', not just 'OpenAI'. The same
    competitor (e.g. OpenAI) appears on several cards, so the label must say WHICH card."""
    me, comp = meta.get("my_company"), meta.get("competitor")
    return f"{me} vs {comp}" if me else (comp or "this card")


def render_digest(meta: dict, alerts: list[dict], deferred_note: str | None = None,
                  cost_note: str | None = None) -> tuple[str, str]:
    """Subject + plain-text body. One material change per block, each with its so-what. Labeled by
    CARD ('Mistral vs OpenAI'), since a competitor's news can land on more than one brief.
    `deferred_note` is the consequentiality gate's audit line (a routine run deferred N routed
    updates) — a deferral is never silent. `cost_note` is the run's $/claim line (monitor builds
    it), so spend-per-output is visible where the output lands, not just in the ledger."""
    comp = meta.get("competitor") or "the competitor"
    card = _card_label(meta)
    n = len(alerts)
    subject = f"Scout: {n} material change{'s' if n != 1 else ''} on {card}"
    lines = [f"{n} material change{'s' if n != 1 else ''} detected on the {card} brief "
             f"(competitor: {comp}).", ""]
    for a in alerts:
        sev = f"[{a['severity'].upper()}] " if a.get("severity") else ""
        lines.append(f"• {sev}{a.get('headline', a.get('subject_key', 'change'))}")
        old, new = a.get("old_value"), a.get("new_value")
        if old or new:
            lines.append(f"    {old} → {new}")
        if a.get("so_what"):
            lines.append(f"    So what: {a['so_what']}")
        if a.get("source_url"):
            lines.append(f"    Source: {a['source_url']}")
        lines.append("")
    if deferred_note:
        lines += [deferred_note, ""]
    if cost_note:
        lines += [cost_note, ""]
    lines.append("— Scout (every claim verified against its source)")
    return subject, "\n".join(lines)


def send_selfserve_ready(to: str, job_id: str, label: str | None = None) -> dict:
    """Email a self-serve user that their report is ready, with the deep link back to it. Sent
    from the ACTION (not the app) because the user may have closed the tab. SAFE BY DEFAULT: a
    no-op unless RESEND_API_KEY and a recipient are both present, so unconfigured runs send nothing.
    Never raises — a notification failure must not fail the job."""
    key = config.RESEND_API_KEY
    if not key or not to:
        return {"sent": False, "reason": "unconfigured or no recipient (no email sent)"}
    link = f"{config.SELFSERVE_APP_URL.rstrip('/')}/?job={job_id}"
    what = f": {label}" if label else ""
    subject = f"Your Scout battlecard is ready{what}"
    body = (
        f"Your competitive battlecard{what} is ready.\n\n"
        f"View it here: {link}\n\n"
        "Every claim was verified against its source; anything that couldn't be verified was cut "
        "and logged in the Cut Log.\n\n"
        "— Scout"
    )
    try:
        resp = httpx.post(
            RESEND_ENDPOINT,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"from": config.ALERT_EMAIL_FROM, "to": [to], "subject": subject, "text": body},
            timeout=20,
        )
        return {"sent": resp.status_code < 300, "status": resp.status_code}
    except Exception as e:
        return {"sent": False, "reason": f"send error: {type(e).__name__}"}


def render_digest_html(meta: dict, alerts: list[dict], deferred_note: str | None = None,
                       cost_note: str | None = None) -> str:
    """Rich HTML twin of render_digest: one card per material change, its old→new value shown as a
    struck-red → bold-green delta so the move is instantly scannable, headline bold, so-what muted."""
    comp = meta.get("competitor") or "the competitor"
    card = _card_label(meta)
    n = len(alerts)
    lead = (f'<p><strong>{n} material change{"s" if n != 1 else ""}</strong> on {_esc(card)} '
            f'(competitor: {_esc(comp)}).</p>')
    blocks = []
    for a in alerts:
        sev = a.get("severity")
        badge = (f'<span style="font-size:11px;font-weight:700;color:#34566b;background:#eef1f4;'
                 f'border-radius:3px;padding:1px 5px;margin-right:6px">{_esc(sev.upper())}</span>'
                 if sev else "")
        parts = [f'<div style="font-weight:700">{badge}'
                 f'{_esc(a.get("headline", a.get("subject_key", "change")))}</div>']
        old, new = a.get("old_value"), a.get("new_value")
        if old or new:
            delta = ((f'<span style="{_C_DEL}">{_esc(old)}</span> → ' if old else "")
                     + (f'<span style="{_C_ADD}">{_esc(new)}</span>' if new else ""))
            parts.append(f'<div style="margin-top:4px">{delta}</div>')
        if a.get("so_what"):
            parts.append(f'<div style="{_C_MUTED};font-size:13px;margin-top:4px">So what: '
                         f'{_esc(a["so_what"])}</div>')
        if a.get("source_url"):
            parts.append(f'<div style="font-size:13px;margin-top:4px"><a style="{_C_LINK}" '
                         f'href="{_esc(a["source_url"])}">source</a></div>')
        blocks.append(_hcard("".join(parts)))
    foot = []
    if deferred_note:
        foot.append(f'<div style="{_C_MUTED};font-size:13px">{_esc(deferred_note)}</div>')
    if cost_note:
        foot.append(f'<div style="{_C_MUTED};font-size:13px">{_esc(cost_note)}</div>')
    foot.append(f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">'
                '— Scout (every claim verified against its source)</div>')
    return _hdoc(lead, "".join(blocks), "".join(foot))


def send_digest(meta: dict, alerts: list[dict], dry_run: bool = True,
                deferred_note: str | None = None, cost_note: str | None = None) -> dict:
    """Send ONE digest of the run's material deltas (rich HTML + plain-text fallback). No-op (dry)
    unless fully configured. Returns a result dict; never raises on a missing-config path."""
    if not alerts:
        return {"sent": False, "reason": "no material changes"}
    subject, body = render_digest(meta, alerts, deferred_note=deferred_note, cost_note=cost_note)
    html = render_digest_html(meta, alerts, deferred_note=deferred_note, cost_note=cost_note)
    return _dispatch(subject, body, dry_run=dry_run, html=html)


def _block(text) -> str:
    """Full claim prose, indented, with its line breaks preserved — NEVER truncated. The human
    needs the WHOLE thing to assess a proposed edit."""
    return "\n".join(("  " + ln).rstrip() for ln in str(text or "").strip().splitlines())


def _flat(text) -> str:
    return " ".join(str(text or "").split())


def _change_summary(old, new) -> str:
    """A scannable word-level delta of old→new: additions as [+ ...], removals as [- ...], a swap as
    [- ... → + ...], with long unchanged runs collapsed to 'first … last'. Lets the reader catch what
    actually changed without re-reading the whole NEW block. Plain-text safe."""
    o, n = str(old or "").split(), str(new or "").split()
    if not o:
        return "(new addition) " + " ".join(n)
    parts = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=o, b=n, autojunk=False).get_opcodes():
        if tag == "equal":
            run = n[j1:j2]
            parts.append(" ".join(run) if len(run) <= 6 else f"{run[0]} … {run[-1]}")
        elif tag == "insert":
            parts.append("[+ " + " ".join(n[j1:j2]) + "]")
        elif tag == "delete":
            parts.append("[- " + " ".join(o[i1:i2]) + "]")
        else:  # replace
            parts.append("[- " + " ".join(o[i1:i2]) + " → + " + " ".join(n[j1:j2]) + "]")
    return " ".join(parts)


def render_propagation_proposals(slug: str, meta: dict, decisions: list[dict],
                                 exhausted: list[dict] = None,
                                 unjudged: list[dict] = None,
                                 held: list[dict] = None,
                                 cost_note: str | None = None) -> tuple[str, str]:
    """Subject + body for the REVIEW-mode approval email: each judge-confirmed proposal with where
    (card + section), what (op), how it looks (the FULL old→new prose, never truncated), and the
    judge's reasoning, spaced for reading. The card is untouched; these await the human's approval.

    `exhausted` are rewrite-loop failures on ACT-GRADE facts (judge rejected, rewrite rejected
    again): the card was NOT changed and nothing else will surface them — this email is the loud
    signal (2026-07-01: two Sonnet-5 pricing ops died silently in the decision log).

    `unjudged` are drafts the judge NEVER ruled on (judge_unavailable — both the primary and the
    fallback model failed to return verdicts, the 2026-07-01 Opus outage): drafted, unverified,
    unapplied. The human is the judge of last resort — approve with allow_unjudged only after
    reading the prose.

    `held` are judge-confirmed updates the PRE-EMAIL render gate could not auto-repair (e.g. over
    the render cap): durably stored in pending_publish, owed to the card, never dropped —
    this email is their loud flag (2026-07-18: a held op previously rode the email looking fine and
    was held silently at approve time)."""
    exhausted, unjudged, held = exhausted or [], unjudged or [], held or []
    me, comp = meta.get("my_company"), meta.get("competitor")
    card = f"{me} vs {comp}" if me else (comp or slug)
    n = len(decisions)
    rule = "─" * 48
    subject = (f"Scout: {n} proposed card update{'s' if n != 1 else ''} awaiting approval"
               + (f" (+{len(exhausted)} authoring-failed)" if exhausted else "")
               + (f" (+{len(unjudged)} unverified)" if unjudged else "")
               + (f" (+{len(held)} needs curing)" if held else "") + f" — {card}")
    if decisions:
        out = [f"Propagation proposed {n} rep-facing change{'s' if n != 1 else ''} for {card}.",
               "The card is UNCHANGED — these need your approval before they go live.", "", rule]
    else:
        bits = ([f"{len(exhausted)} op(s) on a material fact FAILED authoring"] if exhausted else []) \
             + ([f"{len(unjudged)} drafted update(s) could NOT be verified (judge unavailable)"]
                if unjudged else []) \
             + ([f"{len(held)} judge-confirmed update(s) are HELD needing curing"] if held else [])
        out = [f"Propagation confirmed no changes for {card}, but " + " and ".join(bits)
               + " — details below.", "", rule]
    for d in decisions:
        op = str(d.get("operation", "")).upper()
        zone = f" / {d.get('zone')}" if d.get("zone") else ""
        kind = f"  [{d.get('change_kind')}]" if d.get("change_kind") else ""
        out += ["", f"{op} in {d.get('section', '')}{zone}{kind}", f"({d.get('subject_key')})"]
        # Scannable delta first ([+ added] / [- removed]) so the changed bit jumps out, then the full
        # WAS/NEW for context — history kept, edit highlighted.
        if d.get("operation") != "retire" and (d.get("old_text") or d.get("new_text")):
            out += ["", "WHAT CHANGED:", _block(_change_summary(d.get("old_text"), d.get("new_text")))]
        if d.get("old_text"):
            out += ["", "WAS:", _block(d["old_text"])]
        if d.get("operation") != "retire":
            out += ["", "NEW:", _block(d.get("new_text"))]
        # The one-line note the LEFT updates panel will show — especially load-bearing for a RETIRE,
        # so a removal is explained, never a silent disappearance.
        if d.get("feed_note"):
            out += ["", f"Updates-feed note: {_flat(d['feed_note'])}"]
        if d.get("judge_reason"):
            out += ["", f"Judge: {_flat(d['judge_reason'])}"]
        # 2026-07-25 length-cure loop: an auto-condensed body is flagged so the owner knows the NEW
        # text above is a machine condense that a blind judge re-verified — read it with that lens.
        if d.get("length_cured") or d.get("condensed_at_gate"):
            out += ["", f"Note: auto-condensed to fit the {_cap()}-word render cap after judge "
                        "confirmation; re-verified by a blind judge — the NEW text above is the "
                        "condensed version."]
        if d.get("trigger_source_url"):
            out += ["", f"From: {d['trigger_source_url']}"]
        out += ["", rule]
    for d in exhausted:
        op = str(d.get("operation", "")).upper()
        zone = f" / {d.get('zone')}" if d.get("zone") else ""
        kind = f"  [{d.get('change_kind')}]" if d.get("change_kind") else ""
        att = d.get("attempts") or []
        out += ["", "✗ AUTHORING FAILED — NOT applied, needs your eyes",
                f"{op} in {d.get('section', '')}{zone}{kind}", f"({d.get('subject_key')})"]
        if d.get("trigger_source_url"):
            out += [f"Fact: {d['trigger_source_url']}"]
        out += ["", f"The judge rejected {len(att)} attempt(s) to write this change:"]
        for k, a in enumerate(att):
            label = f"attempt {k + 1}" + (" (rewrite)" if k else "")
            out += [f"  {label}: {_flat(a.get('reason') or '(no reason recorded)')}"]
        last_prose = next((a.get("claim") for a in reversed(att) if a.get("claim")), None)
        if last_prose:
            out += ["", "LAST ATTEMPT PROSE:", _block(last_prose)]
        out += ["", "The card was NOT changed. If this fact matters, edit the card manually "
                    "or re-run.", "", rule]
    for d in unjudged:
        op = str(d.get("operation", "")).upper()
        zone = f" / {d.get('zone')}" if d.get("zone") else ""
        kind = f"  [{d.get('change_kind')}]" if d.get("change_kind") else ""
        out += ["", "⚠ DRAFTED BUT UNVERIFIED — the judge was unavailable",
                f"{op} in {d.get('section', '')}{zone}{kind}", f"({d.get('subject_key')})"]
        if d.get("trigger_source_url"):
            out += [f"Fact: {d['trigger_source_url']}"]
        if d.get("old_text"):
            out += ["", "WAS:", _block(d["old_text"])]
        out += ["", "DRAFTED (no judge ruled on this — read it before trusting it):",
                _block(d.get("new_text"))]
        out += ["", "The card was NOT changed. To apply after checking the prose yourself, "
                    "approve it in a session with allow_unjudged.", "", rule]
    for d in held:
        op = str(d.get("operation", "")).upper()
        zone = f" / {d.get('zone')}" if d.get("zone") else ""
        kind = f"  [{d.get('change_kind')}]" if d.get("change_kind") else ""
        out += ["", "⚠ NEEDS CURING — judge-confirmed but HELD, never dropped",
                f"{op} in {d.get('section', '')}{zone}{kind}", f"({d.get('subject_key')})"]
        out += ["", f"Why: {_flat(d.get('hold_reason') or '(no reason recorded)')}"]
        if d.get("trigger_source_url"):
            out += [f"Fact: {d['trigger_source_url']}"]
        if d.get("old_text"):
            out += ["", "WAS:", _block(d["old_text"])]
        out += ["", "PROPOSED (full text — cure it before it can publish):",
                _block(d.get("new_text"))]
        out += ["", "It is stored in pending_publish and stays owed to the card. Approving the "
                    "clean items above does not touch it.", "", rule]
    if cost_note:
        out += ["", cost_note]
    # Exact next actions, one line each — the owner should be able to act from this email alone.
    actions = []
    if decisions:
        actions.append(f'To publish, tell Claude: "publish {card}" — or run: '
                       f"~/scout-tools/scout-proposals --approve {slug}")
    for d in held:
        actions.append(f'To fix the held item, tell Claude: '
                       f'"cure the {d.get("section", "held")} update on {card}"')
    if actions:
        out += [""] + actions + ["— Scout (proposed by the authorship judge; awaiting your approval)"]
    else:
        out += ["", "— Scout (nothing to approve; the failures above need a human decision)"]
    return subject, "\n".join(out)


def _decision_card_html(d: dict) -> str:
    """One propagation decision as a scannable card: the what-changed diff is the hero (additions
    bold-green, removals struck red), then the feed note and the judge's reason in full."""
    op = d.get("operation")
    parts = [_hhead(str(op or "").upper(), d.get("section", ""), d.get("zone"),
                    d.get("change_kind"), d.get("subject_key"))]
    if op == "revise" and d.get("old_text"):
        # tracked-changes: the edited paragraph with ONLY the changed words marked
        parts.append('<div style="font-weight:600;margin:8px 0 3px">Edited paragraph '
                     '(green = added, (struck) = removed)</div>'
                     + f'<div style="background:#fbfaf6;border:1px solid #eceadf;border-radius:6px;'
                     f'padding:12px 14px">{_diff_html(d.get("old_text"), d.get("new_text"))}</div>')
    elif op == "retire":
        parts.append('<div style="font-weight:600;margin:8px 0 3px;color:#b0301c">Removed from '
                     'the card</div>')
    else:  # add (or a revise with no prior text) — all-new content, shown plainly, not diffed
        parts.append('<div style="font-weight:600;margin:8px 0 3px">New (all content is added)</div>'
                     + _hblock(d.get("new_text")))
    if d.get("length_cured") or d.get("condensed_at_gate"):
        parts.append('<div style="color:#8a6322;font-size:14px;margin-top:8px">Auto-condensed to '
                     f'the {_cap()}-word cap after confirmation, re-verified by a blind judge.</div>')
    # Feed note and Judge: each its OWN readable block, same body font, labeled — not tiny grey.
    if d.get("feed_note"):
        parts.append('<div style="margin-top:12px"><div style="font-weight:600">Feed note</div>'
                     f'<div style="margin-top:2px">{_esc(_flat(d["feed_note"]))}</div></div>')
    if d.get("judge_reason"):
        parts.append('<div style="margin-top:12px"><div style="font-weight:600">Judge</div>'
                     f'<div style="margin-top:2px">{_esc(_flat(d["judge_reason"]))}</div></div>')
    if d.get("trigger_source_url"):
        parts.append(f'<div style="margin-top:12px"><a style="{_C_LINK}" '
                     f'href="{_esc(d["trigger_source_url"])}">source</a></div>')
    return _hcard("".join(parts))


def render_propagation_proposals_html(slug: str, meta: dict, decisions: list[dict],
                                      exhausted: list[dict] = None, unjudged: list[dict] = None,
                                      held: list[dict] = None, cost_note: str | None = None) -> str:
    """The RICH HTML twin of render_propagation_proposals, built for scanning: each proposal is a
    card, the WHAT-CHANGED diff is the hero (additions bold-green highlighted, removals struck red),
    and failure/held sections are colour-accented callouts. Plain text stays the fallback."""
    decisions, exhausted = decisions or [], exhausted or []
    unjudged, held = unjudged or [], held or []
    card = _card_label(meta)
    n = len(decisions)
    if decisions:
        lead = (f'<p><strong>{n} proposed rep-facing change{"s" if n != 1 else ""}</strong> for '
                f'{_esc(card)}. The card is <strong>unchanged</strong> — approve before they go live.</p>')
    else:
        lead = (f'<p>No changes confirmed for {_esc(card)}, but items below need your eyes.</p>')
    blocks = [_decision_card_html(d) for d in decisions]
    for d in exhausted:
        att = d.get("attempts") or []
        rows = "".join(f'<li>{_esc(_flat(a.get("reason") or "(no reason)"))}</li>' for a in att)
        last = next((a.get("claim") for a in reversed(att) if a.get("claim")), None)
        inner = (f'<div style="font-weight:700;color:#b0301c">✗ AUTHORING FAILED — needs your eyes</div>'
                 + _hhead(str(d.get("operation", "")).upper(), d.get("section", ""), d.get("zone"),
                          d.get("change_kind"), d.get("subject_key"), accent="#b0301c")
                 + f'<div style="font-size:13px">The judge rejected {len(att)} attempt(s):</div>'
                 + f'<ul style="font-size:13px;{_C_MUTED};margin:4px 0">{rows}</ul>'
                 + (f'<div style="font-weight:600;margin:6px 0 2px">Last attempt</div>' + _hblock(last)
                    if last else "")
                 + '<div style="font-size:13px;margin-top:6px">Card NOT changed. Edit manually or re-run.</div>')
        blocks.append(_hcard(inner, accent="#b0301c"))
    for d in unjudged:
        inner = (f'<div style="font-weight:700;color:#8a6322">⚠ DRAFTED BUT UNVERIFIED — judge unavailable</div>'
                 + _hhead(str(d.get("operation", "")).upper(), d.get("section", ""), d.get("zone"),
                          d.get("change_kind"), d.get("subject_key"), accent="#8a6322")
                 + '<div style="font-weight:600;margin:6px 0 2px">Drafted (no judge ruled)</div>'
                 + _hblock(d.get("new_text"))
                 + '<div style="font-size:13px;margin-top:6px">Card NOT changed. Approve with '
                   'allow_unjudged only after reading it yourself.</div>')
        blocks.append(_hcard(inner, accent="#8a6322"))
    for d in held:
        inner = (f'<div style="font-weight:700;color:#8a6322">⚠ NEEDS CURING — confirmed but held</div>'
                 + _hhead(str(d.get("operation", "")).upper(), d.get("section", ""), d.get("zone"),
                          d.get("change_kind"), d.get("subject_key"), accent="#8a6322")
                 + f'<div style="font-size:13px">Why: {_esc(_flat(d.get("hold_reason") or "(no reason)"))}</div>'
                 + '<div style="font-weight:600;margin:6px 0 2px">Proposed (cure before publish)</div>'
                 + _hblock(d.get("new_text")))
        blocks.append(_hcard(inner, accent="#8a6322"))
    foot = []
    if cost_note:
        foot.append(f'<div style="{_C_MUTED};font-size:13px">{_esc(cost_note)}</div>')
    if decisions:
        foot.append(f'<div style="margin-top:8px">To publish, tell Claude '
                    f'<em>"publish {_esc(card)}"</em> or run '
                    f'<code>~/scout-tools/scout-proposals --approve {_esc(slug)}</code></div>')
    foot.append(f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">— Scout</div>')
    return _hdoc(lead, "".join(blocks), "".join(foot))


def send_propagation_proposals(slug: str, meta: dict, decisions: list[dict], dry_run: bool = True,
                               exhausted: list[dict] = None, unjudged: list[dict] = None,
                               held: list[dict] = None, cost_note: str | None = None) -> dict:
    """Email the run's judge-confirmed propagation proposals (REVIEW mode), plus any rewrite-loop
    EXHAUSTED failures, any UNJUDGED drafts (judge unavailable), and any render-gate HELD updates —
    all must reach the owner even when nothing was confirmed: a dropped material edit is never
    silent. Sends a rich HTML body (scannable diff) with the plain-text version as fallback. No-op
    (dry) unless fully configured; never raises on a missing-config path."""
    if not decisions and not exhausted and not unjudged and not held:
        return {"sent": False, "reason": "no proposals"}
    subject, body = render_propagation_proposals(slug, meta, decisions, exhausted=exhausted,
                                                 unjudged=unjudged, held=held, cost_note=cost_note)
    html = render_propagation_proposals_html(slug, meta, decisions, exhausted=exhausted,
                                             unjudged=unjudged, held=held, cost_note=cost_note)
    return _dispatch(subject, body, dry_run=dry_run, html=html)


def render_urgent_material(slug: str, meta: dict, urgent: list[dict]) -> tuple[str, str]:
    """Subject + body for the URGENT separate alert (2026-07-31): DEAL-MOVING points that could NOT
    be authored onto the card — either the judge ruled the point material but with no grounded
    correct expression (`cure:"none"`), or the cure loop exhausted its tries. This is a superset of
    the proposals email's AUTHORING-FAILED section and carries the `cure:"none"` never-drafted case
    that section never had. The whole point of the alert is the judge's FINAL reason — it names the
    material point and (for a root reject) the correct approach the author could not reach — so the
    owner can author it by hand."""
    card = _card_label(meta)
    n = len(urgent)
    rule = "─" * 48
    subject = f"Scout: URGENT — {n} material point{'s' if n != 1 else ''} undrafted — {card}"
    out = [f"{n} deal-moving point{'s' if n != 1 else ''} could NOT be authored onto the {card} "
           "brief. The card was NOT changed. Each is material (would move a deal) but the honest "
           "version was not reachable automatically — author it by hand or re-run.", "", rule]
    for d in urgent:
        op = str(d.get("operation", "")).upper()
        zone = f" / {d.get('zone')}" if d.get("zone") else ""
        kind = f"  [{d.get('change_kind')}]" if d.get("change_kind") else ""
        why = "no grounded correct expression (cure:none)" if d.get("cure") == "none" \
            else f"cure exhausted after {d.get('rewrite_attempts', 0)} rewrite(s)"
        out += ["", "⚠ URGENT — material point undrafted",
                f"{op} in {d.get('section', '')}{zone}{kind}", f"({d.get('subject_key')})",
                f"Why undrafted: {why}"]
        if d.get("trigger_source_url"):
            out += [f"Fact: {d['trigger_source_url']}"]
        if d.get("judge_reason"):                          # the honest framing — the point of the alert
            out += ["", "JUDGE'S DIAGNOSIS (the material point + the correct approach):",
                    _block(d["judge_reason"])]
        att = d.get("attempts") or []
        last_prose = next((a.get("claim") for a in reversed(att) if a.get("claim")), None)
        if last_prose:
            out += ["", "LAST ATTEMPT PROSE (rejected):", _block(last_prose)]
        out += ["", "Author this point on the card by hand (use the judge's diagnosis), or re-run.",
                "", rule]
    out += ["", "— Scout (a deal-moving point went undrafted; this needs your hand)"]
    return subject, "\n".join(out)


def render_urgent_material_html(slug: str, meta: dict, urgent: list[dict]) -> str:
    """Rich HTML twin of render_urgent_material — a red-accented alert per undrafted material point,
    the judge's honest diagnosis as the hero (that is what the owner authors from)."""
    card = _card_label(meta)
    n = len(urgent)
    lead = (f'<p style="color:#b0301c"><strong>{n} deal-moving point{"s" if n != 1 else ""}</strong> '
            f'could not be authored onto {_esc(card)}. The card is <strong>unchanged</strong>. '
            f'Each is material but the honest version was not reachable automatically.</p>')
    blocks = []
    for d in urgent:
        why = ("no grounded correct expression (cure:none)" if d.get("cure") == "none"
               else f"cure exhausted after {d.get('rewrite_attempts', 0)} rewrite(s)")
        att = d.get("attempts") or []
        last = next((a.get("claim") for a in reversed(att) if a.get("claim")), None)
        inner = (_hhead(str(d.get("operation", "")).upper(), d.get("section", ""), d.get("zone"),
                        d.get("change_kind"), d.get("subject_key"), accent="#b0301c")
                 + f'<div style="{_C_MUTED};font-size:13px">Why undrafted: {_esc(why)}</div>'
                 + (f'<div style="font-weight:600;margin:8px 0 2px">Judge\'s diagnosis '
                    f'(the material point + the correct approach)</div>' + _hblock(d["judge_reason"])
                    if d.get("judge_reason") else "")
                 + (f'<div style="font-weight:600;margin:8px 0 2px">Last attempt (rejected)</div>'
                    + _hblock(last) if last else "")
                 + (f'<div style="font-size:13px;margin-top:6px"><a style="{_C_LINK}" '
                    f'href="{_esc(d["trigger_source_url"])}">source</a></div>'
                    if d.get("trigger_source_url") else "")
                 + '<div style="font-size:13px;margin-top:6px">Author this on the card by hand '
                   '(use the diagnosis), or re-run.</div>')
        blocks.append(_hcard(inner, accent="#b0301c"))
    foot = f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">— Scout (a deal-moving point went undrafted; this needs your hand)</div>'
    return _hdoc(lead, "".join(blocks), foot)


def send_urgent_material(slug: str, meta: dict, urgent: list[dict], dry_run: bool = True) -> dict:
    """Send the URGENT undrafted-material alert as a SEPARATE email (rich HTML + plain-text
    fallback), distinct from the proposals email. No-op (dry) unless configured; never raises on a
    missing-config path (inherits _dispatch's contract)."""
    if not urgent:
        return {"sent": False, "reason": "no urgent material"}
    subject, body = render_urgent_material(slug, meta, urgent)
    html = render_urgent_material_html(slug, meta, urgent)
    return _dispatch(subject, body, dry_run=dry_run, html=html)


def render_lead_election_fyi(slug: str, meta: dict, el: dict) -> tuple[str, str]:
    """Subject + body for the LEAD-ELECTION FYI (2026-08-08): the card's 'Today's angle' was
    AUTO-CHANGED this run because a fresher verdict cleared the deal-impact bar. Unlike a proposal,
    this is already live — the email is the monitoring surface (the owner chose auto-apply + monitor),
    and it names how to revert (reorder or pin the lead)."""
    card = _card_label(meta)
    rule = "─" * 48
    subject = f"Scout: Today's angle changed (auto-applied) — {card}"
    out = [f"The LEAD of the {card} brief — its 'Today's angle', the line a rep opens a deal with — "
           f"was AUTO-CHANGED this run: a fresher verdict cleared the deal-impact bar.",
           "It is ALREADY LIVE (auto-applied with hysteresis). This is your monitoring FYI — revert "
           "any time by reordering the card's executive summary, or pin the lead to freeze it.",
           "", rule, "",
           f"NEW ANGLE: {_flat(el.get('feed_note') or '')}",
           f"Margin over the incumbent: {el.get('lead_margin')}"
           + ("  (within cooldown — a decisive challenger)" if el.get("lead_within_cooldown") else "")]
    if el.get("judge_reason"):
        out += ["", "WHY (the election's reasoning):", _block(el["judge_reason"])]
    out += ["", f"Now leading: {el.get('lead_winner_key')}",
            f"Displaced (now secondary): {el.get('lead_incumbent_key')}",
            "", rule, "", "— Scout (angle auto-changed; a monitoring surface, not an approval ask)"]
    return subject, "\n".join(out)


def render_lead_election_fyi_html(slug: str, meta: dict, el: dict) -> str:
    """Rich HTML twin of render_lead_election_fyi — one accent card, the new angle + why + reversal."""
    card = _card_label(meta)
    cd = ("  (within cooldown — a decisive challenger)" if el.get("lead_within_cooldown") else "")
    lead = (f'<p><strong>Today\'s angle changed</strong> on {_esc(card)} — auto-applied this run '
            f'because a fresher verdict cleared the deal-impact bar. It is <strong>already live</strong>; '
            f'this is a monitoring FYI, reversible any time (reorder the executive summary, or pin the lead).</p>')
    inner = (f'<div style="font-weight:700;{_C_LINK};font-size:15px">New angle</div>'
             f'<div style="margin:2px 0 8px">{_esc(_flat(el.get("feed_note") or ""))}</div>'
             f'<div style="{_C_MUTED};font-size:13px">Margin over the incumbent: '
             f'{_esc(str(el.get("lead_margin")))}{_esc(cd)}</div>'
             + (f'<div style="font-weight:600;margin:8px 0 2px">Why</div>' + _hblock(el["judge_reason"])
                if el.get("judge_reason") else "")
             + f'<div style="{_C_MUTED};font-size:13px;margin-top:8px">Now leading: '
               f'{_esc(str(el.get("lead_winner_key")))} &nbsp;·&nbsp; displaced: '
               f'{_esc(str(el.get("lead_incumbent_key")))}</div>')
    foot = (f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">— Scout (angle auto-changed; a '
            f'monitoring surface, not an approval ask). Reorder the executive summary or pin the lead to change it.</div>')
    return _hdoc(lead, _hcard(inner), foot)


def send_lead_election_fyi(slug: str, meta: dict, el: dict, dry_run: bool = True) -> dict:
    """Send the lead-election FYI as a SEPARATE email (rich HTML + text fallback). No-op (dry) unless
    configured; never raises on a missing-config path (inherits _dispatch's contract). `el` is the
    lead_election decision record (must be a promotion)."""
    if not el or not el.get("lead_promoted"):
        return {"sent": False, "reason": "no promotion"}
    subject, body = render_lead_election_fyi(slug, meta, el)
    html = render_lead_election_fyi_html(slug, meta, el)
    return _dispatch(subject, body, dry_run=dry_run, html=html)


def render_strategic_shift(meta: dict, lead: dict) -> tuple[str, str]:
    """Subject + body for the STRATEGIC-SHIFT email (strategy layer): the single most strategic lead
    the brief should open with now, with the stress-test and the current lead it would replace. A
    proposal — the card is untouched until the human approves it in-session."""
    card = _card_label(meta)
    rule = "─" * 48
    subject = f"Scout: STRATEGIC SHIFT proposed — {card}"
    st = lead.get("stress_test") or {}
    out = [f"A material change may have shifted the LEAD argument for {card}.",
           "The card is UNCHANGED — this is the proposed new Today's-angle lead, for your approval.",
           "", rule, "",
           "PROPOSED LEAD (rep-facing, this is what goes on the card):",
           f"  {_flat(lead.get('headline'))}",
           f"  {_flat(lead.get('proof'))}",
           f"  Say:  {_flat(lead.get('soundbite'))}",
           f"  Move: {_flat(lead.get('move'))}",
           "", rule, "",
           "WHY (for you, not shown to the rep):",
           f"  Most strategic: {_flat(lead.get('why_most_strategic'))}",
           f"  Freshness: {_flat(lead.get('freshness_note'))}",
           f"  Stress test: counter — {_flat(st.get('strongest_counter'))}",
           f"               survives={st.get('survives')} — {_flat(st.get('how'))}",
           f"  Replaces: {_flat(lead.get('supersedes'))}",
           "", rule, "",
           f'To apply, tell Claude: "apply the strategic lead on {card}".',
           "— Scout (strategic pass, Opus; awaiting your approval)"]
    return subject, "\n".join(out)


def send_strategic_shift(meta: dict, lead: dict, dry_run: bool = True) -> dict:
    """Email the run's proposed strategic lead. No-op (dry) unless configured; never raises."""
    if not lead:
        return {"sent": False, "reason": "no lead"}
    subject, body = render_strategic_shift(meta, lead)
    return _dispatch(subject, body, dry_run=dry_run)


# --- LIVE mode (2026-09-29): one cumulative FYI per run, one "needs you" email only when there is
# something to act on. Uroš: "I don't want several FYI emails. One cumulative FYI email is enough;
# separate emails for issues I need to look into." Per-card emails stay the review-mode shape.

def _alert_block_html(a: dict) -> str:
    sev = a.get("severity")
    badge = (f'<span style="font-size:11px;font-weight:700;color:#34566b;background:#eef1f4;'
             f'border-radius:3px;padding:1px 5px;margin-right:6px">{_esc(sev.upper())}</span>' if sev else "")
    parts = [f'<div style="font-weight:700">{badge}{_esc(a.get("headline", a.get("subject_key", "change")))}</div>']
    old, new = a.get("old_value"), a.get("new_value")
    if old or new:
        parts.append('<div style="margin-top:4px">' + (f'<span style="{_C_DEL}">{_esc(old)}</span> → ' if old else "")
                     + (f'<span style="{_C_ADD}">{_esc(new)}</span>' if new else "") + "</div>")
    if a.get("so_what"):
        parts.append(f'<div style="{_C_MUTED};font-size:13px;margin-top:4px">So what: {_esc(a["so_what"])}</div>')
    if a.get("source_url"):
        parts.append(f'<div style="font-size:13px;margin-top:4px"><a style="{_C_LINK}" href="{_esc(a["source_url"])}">source</a></div>')
    return _hcard("".join(parts))


def _health_lines(health: list[dict]) -> list[str]:
    """One plain line per thing from the step tables (2026-10-03; wording per the email policy of
    2026-10-10: say what did not finish, never ERROR or FAILED): a check that did not finish, a step
    that did not finish, and the run's notes (an abandoned window, a ceiling deferral, a propagation
    crash). Cards whose every step ran or was skipped by design collapse into one count."""
    clean, lines = 0, []
    for h in health or []:
        label = _card_label(h.get("meta") or {}) if h.get("meta") else h.get("slug", "?")
        if h.get("skipped"):
            lines.append(f"{label}: skipped ({h['skipped']})")
            continue
        if h.get("error"):
            lines.append(f"{label}: not checked this morning, the check did not finish ({_flat(h['error'])[:160]}); it runs again next morning")
            continue
        steps = h.get("steps") or []
        failed = [r for r in steps if r.get("status") == "failed"]
        notes = [str(n) for n in (h.get("notes") or []) if n]
        if failed:
            lines.append(f"{label}: " + "; ".join(f"{r['step']} did not finish ({_flat(r.get('detail') or '')[:120]})" for r in failed))
        for n in notes:
            lines.append(f"{label}: {_flat(n)[:300]}")
        if not failed and not notes:
            clean += 1
    head = [f"{clean} card{'s' if clean != 1 else ''} checked, every step ran or was skipped by design"] if clean else []
    return head + lines


def _health_clean(health: list[dict]) -> bool:
    """True when nothing in the run's health needs a word: no check or step that did not finish, no note."""
    for h in health or []:
        if h.get("error") or any(n for n in (h.get("notes") or [])):
            return False
        if any(r.get("status") == "failed" for r in (h.get("steps") or [])):
            return False
    return True


def _sensors_lines(sensors: dict | None) -> tuple[list[str], str]:
    """(text lines, html) for the Sensors block (Release 2): per card, what code read and what the
    screen made of it; every Level A miss with its reason; the streak toward cutover."""
    if not sensors or not sensors.get("rows"):
        return [], ""
    mode = sensors.get("mode")
    lines, items = [], []
    for r in sensors["rows"]:
        label = _card_label(r.get("meta") or {}) if r.get("meta") else r.get("slug", "?")
        if r.get("error"):
            lines.append(f"{label}: compare failed ({_flat(r['error'])[:120]})")
            items.append(f'<li><strong>{_esc(label)}</strong>: compare failed ({_esc(_flat(r["error"])[:120])})</li>')
            continue
        be = r.get("by_entity") or {}
        read = "; ".join(f"{k}: {v.get('pages_checked') or 0} pages ({v.get('pages_changed') or 0} changed), "
                         f"{v.get('feed_items') or 0} feed, {v.get('news_hits') or 0} news" for k, v in be.items() if isinstance(v, dict))
        head = (f"{label}: {r.get('findings', 0)} finding(s) [{read}]; screen {r.get('screen_subst', 0)} substantial "
                f"(${float(r.get('screen_cost') or 0):.3f})" + (f"; triage {r.get('triage_subst', 0)} substantial" if r.get("triage_subst") is not None else "")
                + (f"; {r.get('misses_a', 0)} MISS(ES)" if r.get("misses_a") else "; 0 misses")
                + ("; SENSORS UNAVAILABLE (model triage ran)" if r.get("unavailable") else ""))
        lines.append(head)
        sub = []
        for m in r.get("misses") or []:
            t = f"miss ({m.get('miss_reason')}): {m.get('subject_key')} via {m.get('host') or m.get('source_url')}"
            lines.append("  " + t); sub.append(f"<li>{_esc(t)}</li>")
        for m in (r.get("level_b_misses") or [])[:5]:
            t = f"level B unmatched: {_flat(m.get('signal') or '')[:120]}"
            lines.append("  " + t); sub.append(f"<li style=\"{_C_MUTED}\">{_esc(t)}</li>")
        for m in (r.get("screen_only") or [])[:5]:
            t = f"screen only ({'substantial' if m.get('substantial') else 'minor'}): {_flat(m.get('signal') or '')[:120]}"
            lines.append("  " + t); sub.append(f"<li style=\"{_C_MUTED}\">{_esc(t)}</li>")
        items.append(f'<li><strong>{_esc(label)}</strong>: {_esc(head[len(label) + 2:])}' + (f"<ul>{''.join(sub)}</ul>" if sub else "") + "</li>")
    st = sensors.get("streak") or {}
    if st:
        last = (st.get("runs") or [{}])[-1]
        runs = [r for r in (st.get("runs") or []) if not r.get("baseline")]
        checked = sum(int(r.get("triage_subst") or 0) for r in runs[-int(st.get("gate_runs") or 7):])
        esc_s = sum(int(r.get("screen_escalating_cards") or 0) for r in runs[-int(st.get("gate_runs") or 7):])
        esc_t = sum(int(r.get("triage_escalating_cards") or 0) for r in runs[-int(st.get("gate_runs") or 7):])
        tail = (f"Checkpoint: {st.get('clean_streak', 0)} clean run(s) of {st.get('gate_runs', 7)}, {checked} substantial candidate(s) checked, "
                f"escalations screen {esc_s} vs triage {esc_t}"
                + (" (READY for your call)" if st.get("ready") else "")
                + ("; today was the baseline day" if last and last.get("baseline") else "")
                + (f"; today not clean: {', '.join(last.get('reasons') or [])}" if last and not last.get("clean") and not last.get("baseline") else ""))
        lines.append(tail)
        # the screen's precision from the shadow sample (2026-10-07): judged screen-only candidates
        runs = st.get("runs") or []
        sj = sum(int(r.get("sample_judged") or 0) for r in runs)
        sm = sum(int(r.get("sample_material") or 0) for r in runs)
        sc = sum(float(r.get("sample_cost") or 0) for r in runs)
        if sj:
            lines.append(f"Screen precision: {sm} of {sj} sampled screen-only candidate(s) judged material so far "
                         f"({sm / sj:.0%}; ${sc:.2f} spent on the sample)")
    else:
        tail = ""
    if sensors.get("pass_error"):
        lines.append(f"Sensor pass error: {_flat(sensors['pass_error'])[:160]}")
    title = "Sensors (shadow): what code read this morning, next to the unchanged triage" if mode == "shadow" else "Sensors"
    html = (f'<h2 style="font-size:17px;margin:22px 0 8px">{_esc(title)}</h2>'
            f'<ul style="font-size:13px;padding-left:18px">{"".join(items)}</ul>'
            + (f'<div style="font-size:13px;font-weight:700;margin-top:6px">{_esc(tail)}</div>' if tail else "")
            + (f'<div style="font-size:13px;color:#b0301c">Sensor pass error: {_esc(_flat(sensors["pass_error"])[:160])}</div>' if sensors.get("pass_error") else ""))
    return [title] + lines, html


def _lifecycle_line(lc: dict | None) -> str:
    """The lifecycle audit's one line (2026-10-04): the verdict, the counts, the failed rules by name."""
    if not lc:
        return ""
    v = str(lc.get("verdict") or "?")
    return f"Lifecycle audit: {v}, " + str(lc.get("summary") or "")


def _lifecycle_lines(lc: dict | None) -> list[str]:
    """The verdict line, then one line per rule that did not hold, per card (2026-10-10: a red rule
    is said here, in the FYI, instead of a second email)."""
    head = _lifecycle_line(lc)
    if not head:
        return []
    out = [head]
    for c in (lc or {}).get("cards") or []:
        for i in c.get("invariants") or []:
            if i.get("status") == "fail":
                out.append(f"{c.get('slug')}: rule {i.get('id')} did not hold, {i.get('rule')} ({str(i.get('evidence') or '')[:160]})")
    return out


_CARD_LISTS = ("alerts", "applied", "held", "unjudged", "exhausted", "provenance_issues")


def merge_cards(cards: list[dict]) -> list[dict]:
    """One entry per card. A run's emails also carry what earlier dispatched runs stashed (a re-check,
    a catch-up), and each of those arrived as its own entry: on 12/10 the subject counted 19 cards
    where 8 exist and one card had three sections. Entries of the same card are folded into one, in
    order of first appearance; every item that came from an earlier run keeps that run's stamp in
    `earlier` so the email can say which run did what."""
    out, by = [], {}
    for c in cards or []:
        key = c.get("slug") or _card_label(c.get("meta") or {})
        when = c.get("dispatched")
        if key not in by:
            by[key] = {k: v for k, v in c.items() if k not in _CARD_LISTS and k != "dispatched"}
            for k in _CARD_LISTS:
                by[key][k] = []
            by[key]["deferred_n"] = 0
            out.append(by[key])
        m = by[key]
        for k in _CARD_LISTS:
            for item in c.get(k) or []:
                m[k].append(dict(item, earlier=when) if (when and isinstance(item, dict)) else item)
        m["deferred_n"] += int(c.get("deferred_n") or 0)
        if c.get("election"):
            m["election"] = c["election"]
        if c.get("meta"):
            m["meta"] = c["meta"]
    return out


def _run_when(stamp) -> str:
    """'Dec 9, 5:21 PM PT' for a run's UTC stamp ('' when it cannot be read)."""
    try:
        from zoneinfo import ZoneInfo
        d = datetime.fromisoformat(str(stamp)[:19]).replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/Los_Angeles"))
        return d.strftime("%b %-d, %-I:%M %p PT")
    except Exception:
        return ""


def _now_then(items: list) -> tuple[list, list]:
    """(items of this run, items an earlier run stashed)."""
    items = items or []
    return ([i for i in items if not (isinstance(i, dict) and i.get("earlier"))],
            [i for i in items if isinstance(i, dict) and i.get("earlier")])


def render_run_fyi(cards: list[dict], cost_total: float | None = None, health: list[dict] | None = None,
                   sensors: dict | None = None, lifecycle: dict | None = None,
                   earlier_cost: float | None = None) -> tuple[str, str, str]:
    """(subject, text, html) for the run's single FYI. `cards`: [{meta, alerts, applied (decisions
    that landed), deferred_n, election}] for cards where anything happened. `health` (2026-10-03):
    every checked card's step table, rendered as the run-health footer. `sensors` (Release 2): the
    shadow comparison block and the cutover streak."""
    cards = merge_cards(cards)
    # THIS run's work is counted apart from what earlier dispatched runs left (2026-12-10: one line
    # said "68 material changes, 93 card updates (19 cards)" for a morning run that landed 12 and 5 on 7)
    n_alerts = sum(len(_now_then(c.get("alerts"))[0]) for c in cards)
    n_applied = sum(len(_now_then(c.get("applied"))[0]) for c in cards)
    e_alerts = sum(len(_now_then(c.get("alerts"))[1]) for c in cards)
    e_applied = sum(len(_now_then(c.get("applied"))[1]) for c in cards)
    n_cards = len([c for c in cards if _now_then(c.get("alerts"))[0] or _now_then(c.get("applied"))[0]
                   or c.get("election") or c.get("deferred_n")]) or (0 if (e_alerts or e_applied) else len(cards))
    e_bits = ([f"{e_alerts} change{'s' if e_alerts != 1 else ''}"] if e_alerts else []) + \
             ([f"{e_applied} update{'s' if e_applied != 1 else ''}"] if e_applied else [])
    earlier_note = (" and ".join(e_bits) + " from earlier runs") if e_bits else ""
    bits = []
    if n_alerts:
        bits.append(f"{n_alerts} material change{'s' if n_alerts != 1 else ''}")
    if n_applied:
        bits.append(f"{n_applied} card update{'s' if n_applied != 1 else ''} applied")
    n_checked = len([h for h in (health or []) if not h.get("skipped")]) or n_cards
    # a morning with nothing material is not "quiet" when the email exists because something did not
    # finish or the audit did not hold: the subject carries that reason, in the footer's own words
    # (2026-10-11), so the inbox says why the email is there
    if not bits:
        why = []
        if not _health_clean(health or []):
            hl0 = _health_lines([h for h in (health or []) if not _health_clean([h])])   # only what did not finish
            why.append(_flat(hl0[0])[:90] if hl0 else "run health")
        v0 = str((lifecycle or {}).get("verdict") or "")
        if v0 in ("RED", "AMBER"):
            why.append(f"lifecycle audit {v0}")
        # the fact first, then why the email exists (2026-12-09: a parked-lead note had become the subject)
        head = "nothing new on any card" + ("; " + "; ".join(why) if why else "")
    else:
        head = ", ".join(bits)
    subject = ("Scout this morning: " + head + (f" ({n_cards} card{'s' if n_cards != 1 else ''})" if n_cards else "")
               + (f"; plus {earlier_note}" if earlier_note else ""))
    lead = (f'<p><strong>{", ".join(bits) if bits else "Nothing material"}</strong> across {n_cards or n_checked} '
            f'card{"s" if (n_cards or n_checked) != 1 else ""} this morning. Updates are already on the cards; nothing here needs approval.</p>'
            + (f'<p style="{_C_MUTED};font-size:13px">Also listed, under each card: {_esc(earlier_note)} (runs dispatched since the last report).</p>'
               if earlier_note else ""))
    text_lines = [subject, ""]
    blocks = []
    for c in cards:
        meta = c.get("meta") or {}
        label = _card_label(meta)
        blocks.append(f'<h2 style="font-size:17px;margin:22px 0 8px">{_esc(label)}</h2>')
        text_lines.append(f"== {label} ==")
        now_a, then_a = _now_then(c.get("alerts"))
        now_d, then_d = _now_then(c.get("applied"))
        runs = []                                          # earlier runs, oldest first, each once
        for i in then_a + then_d:
            if i.get("earlier") not in runs:
                runs.append(i.get("earlier"))
        groups = [(None, now_a, now_d)] + [(r, [a for a in then_a if a.get("earlier") == r],
                                            [d for d in then_d if d.get("earlier") == r]) for r in sorted(runs, key=str)]
        for run, alerts_, applied_ in groups:
            if run and (alerts_ or applied_):
                when = _run_when(run) or "an earlier run"
                blocks.append(f'<div style="{_C_MUTED};font-size:12px;letter-spacing:.04em;text-transform:uppercase;margin:14px 0 4px">'
                              f'From the run of {_esc(when)}</div>')
                text_lines.append(f"(from the run of {when})")
            for a in alerts_:
                blocks.append(_alert_block_html(a))
                text_lines.append(f"- CHANGE {a.get('headline') or a.get('subject_key')}: {a.get('old_value') or ''} -> {a.get('new_value') or ''}")
            for d in applied_:
                blocks.append(_decision_card_html(d))
                text_lines.append(f"- APPLIED {str(d.get('operation') or '').upper()} {d.get('subject_key')}: {_flat(d.get('feed_note') or d.get('new_text') or '')[:200]}")
        if c.get("election"):
            el = c["election"]
            blocks.append(_hcard(f'<div style="font-weight:700">Today\'s angle changed</div><div style="margin-top:4px">'
                                 f'{_esc(_flat(el.get("feed_note") or el.get("lead_reason") or el.get("winner_subject_key") or ""))}</div>'))
            text_lines.append(f"- ANGLE {_flat(el.get('feed_note') or el.get('winner_subject_key') or '')[:200]}")
        if c.get("deferred_n"):
            blocks.append(f'<div style="{_C_MUTED};font-size:13px">{c["deferred_n"]} routed update(s) deferred by the '
                          'consequentiality gate (in the decision log).</div>')
            text_lines.append(f"- {c['deferred_n']} routine update(s) deferred by the consequentiality gate")
        text_lines.append("")
    foot = []
    s_lines, s_html = _sensors_lines(sensors)
    if s_lines:
        blocks.append(s_html)
        text_lines += [""] + s_lines + [""]
    if cost_total is not None:
        more = f" (the earlier runs listed above cost ${earlier_cost:.2f})" if earlier_cost else ""
        foot.append(f'<div style="{_C_MUTED};font-size:13px">This run cost: ${cost_total:.2f}{more}</div>')
        text_lines.append(f"This run cost: ${cost_total:.2f}{more}")
    hl = _health_lines(health or [])
    if hl:
        bad = not _health_clean(health or [])
        foot.append(f'<div style="font-size:13px;margin-top:8px;{"color:#8a4a1c;font-weight:600" if bad else _C_MUTED}">Run health: '
                    + "<br>".join(_esc(l) for l in hl) + '</div>')
        text_lines.append("Run health: " + " | ".join(hl))
    lls = _lifecycle_lines(lifecycle)
    if lls:
        red = str((lifecycle or {}).get("verdict")) == "RED"
        amber = str((lifecycle or {}).get("verdict")) == "AMBER"
        colour = "color:#8a4a1c;font-weight:600" if red else ("color:#8a6d00;font-weight:600" if amber else _C_MUTED)
        foot.append(f'<div style="font-size:13px;margin-top:6px;{colour}">' + "<br>".join(_esc(l) for l in lls) + '</div>')
        text_lines += lls
    foot.append(f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">— Scout (every claim verified against its '
                'source; every applied update passed the authorship judge and the provenance gate)</div>')
    return subject, "\n".join(text_lines), _hdoc(lead, "".join(blocks), "".join(foot))


def send_run_fyi(cards: list[dict], cost_total: float | None = None, dry_run: bool = True,
                 health: list[dict] | None = None, sensors: dict | None = None, lifecycle: dict | None = None,
                 earlier_cost: float | None = None) -> dict:
    # the FYI goes out every run day while sensors run in SHADOW (his decision 10/3: he watches the
    # streak), whenever the lifecycle audit is red or amber, and whenever the run's health has something
    # to say (2026-10-10: a failure is one line here, never a second email); a quiet morning sends nothing.
    # An EMPTY audit means no card was due (a Sunday): nothing happened, so nothing is sent (2026-10-11,
    # Uroš: "i dont want to get useless alerts"; the Sunday "quiet run" email was one).
    if not cards and not (sensors and sensors.get("rows") and sensors.get("mode") == "shadow") \
            and str((lifecycle or {}).get("verdict") or "GREEN") in ("GREEN", "EMPTY") and _health_clean(health or []):
        return {"sent": False, "reason": "nothing to report"}
    subject, text, html = render_run_fyi(cards, cost_total, health=health, sensors=sensors, lifecycle=lifecycle,
                                         earlier_cost=earlier_cost)
    return _dispatch(subject, text, dry_run=dry_run, html=html)


ISSUE_KINDS = ("held", "unjudged", "exhausted", "provenance_issues")   # what waits on him; nothing else is an item


def _undrafted_card_html(d: dict) -> str:
    """A deal-moving point that could not be written, as the owner authors it by hand: why it stopped,
    the judge's final diagnosis (the material point and the correct approach), the last attempt."""
    why = (d.get("held_reason") or ("the judge found no grounded correct expression in the facts" if d.get("cure") == "none"
                                    else f"the judge rejected {d.get('rewrite_attempts', 0) + 1} version(s); the rewrite loop stopped"))
    att = d.get("attempts") or []
    last = next((a.get("claim") for a in reversed(att) if a.get("claim")), None)
    inner = (_hhead(str(d.get("operation", "")).upper(), d.get("section", ""), d.get("zone"), d.get("change_kind"), d.get("subject_key"), accent="#8a4a1c")
             + f'<div style="{_C_MUTED};font-size:13px">Why it stopped: {_esc(_flat(why))}</div>'
             + (f'<div style="font-weight:600;margin:8px 0 2px">The judge\'s diagnosis (the point to keep, and the approach)</div>' + _hblock(d["judge_reason"])
                if d.get("judge_reason") else "")
             + (f'<div style="font-weight:600;margin:8px 0 2px">Last version (not accepted)</div>' + _hblock(last) if last else "")
             + (f'<div style="font-size:13px;margin-top:6px"><a style="{_C_LINK}" href="{_esc(d["trigger_source_url"])}">source</a></div>'
                if d.get("trigger_source_url") else "")
             + '<div style="font-size:13px;margin-top:6px">The card is unchanged on this point. Author it from the diagnosis and apply it through the judge, or leave it.</div>')
    return _hcard(inner, accent="#d9b48a")


def render_run_issues(cards: list[dict]) -> tuple[str, str, str]:
    """(subject, text, html) for the run's "needs you" email. `cards`: [{meta, held, unjudged,
    exhausted, provenance_issues}] for cards with at least one item. EMAIL POLICY (Uroš 2026-10-10):
    an item is something that waits on him (a held or unjudged update, a deal-moving point that could
    not be written, a provenance block). A step or check that did not finish is a line in the FYI's
    run health, never an item here; the words URGENT and ERROR appear nowhere."""
    cards = merge_cards(cards)                            # one section per card, whichever run found the item
    n = sum(len(c.get(k) or []) for c in cards for k in ISSUE_KINDS)
    subject = f"Scout needs you: {n} item{'s' if n != 1 else ''} on {len(cards)} card{'s' if len(cards) != 1 else ''}"
    lead = ('<p><strong>These wait on you.</strong> Each says why and what to do. Everything else this morning '
            'is in the FYI, including anything that did not finish.</p>')
    blocks, text_lines = [], [subject, ""]
    for c in cards:
        meta = c.get("meta") or {}
        label = _card_label(meta)
        blocks.append(f'<h2 style="font-size:17px;margin:22px 0 8px">{_esc(label)}</h2>')
        text_lines.append(f"== {label} ==")
        for d in c.get("held") or []:
            blocks.append(_hcard(f'<div style="font-weight:700;color:#8a6322">Held: confirmed, not applied</div>'
                                 f'<div style="{_C_MUTED};font-size:13px;margin:4px 0 8px">{_esc(_flat(d.get("held_reason") or d.get("format_reason") or "render gate"))}'
                                 '. Cure it, then approve with scout-proposals.</div>' + _decision_card_html(d), accent="#e2c98a"))
            text_lines.append(f"- HELD {d.get('subject_key')}: {_flat(d.get('held_reason') or 'render gate')}")
        for d in c.get("unjudged") or []:
            blocks.append(_hcard('<div style="font-weight:700;color:#8a6322">Not judged: the judge was unavailable</div>'
                                 f'<div style="{_C_MUTED};font-size:13px;margin:4px 0 8px">Not applied. Approve with allow_unjudged if it holds up.</div>'
                                 + _decision_card_html(d), accent="#e2c98a"))
            text_lines.append(f"- NOT JUDGED {d.get('subject_key')}")
        for d in c.get("exhausted") or []:
            # a rewrite of an existing point that did not land leaves the OLD text on the card: say so
            # (2026-12-10: a winning play the new fact contradicted stayed live behind this item)
            live = (str(d.get("operation") or "").lower() == "revise")
            still = "The card still shows this point's earlier text. " if live else ""
            blocks.append(_hcard('<div style="font-weight:700;color:#8a4a1c">Could not be written</div>'
                                 + (f'<div style="font-size:13px;margin:4px 0 6px">{_esc(still.strip())}</div>' if live else "")
                                 + _undrafted_card_html(d), accent="#d9b48a"))
            text_lines.append(f"- COULD NOT BE WRITTEN {d.get('subject_key')}: {still}{_flat(d.get('judge_reason') or '')[:400]}")
        for i in c.get("provenance_issues") or []:
            blocks.append(_hcard('<div style="font-weight:700;color:#8a4a1c">Provenance gate: nothing from this card\'s propagation was written</div>'
                                 f'<div style="margin-top:4px">{_esc(str(i))}</div>', accent="#d9b48a"))
            text_lines.append(f"- PROVENANCE {i}")
        text_lines.append("")
    foot = [f'<div style="{_C_MUTED};font-size:12px;margin-top:10px">— Scout</div>']
    return subject, "\n".join(text_lines), _hdoc(lead, "".join(blocks), "".join(foot))


def send_run_issues(cards: list[dict], dry_run: bool = True) -> dict:
    cards = [c for c in cards if any(c.get(k) for k in ISSUE_KINDS)]
    if not cards:
        return {"sent": False, "reason": "no issues"}
    subject, text, html = render_run_issues(cards)
    return _dispatch(subject, text, dry_run=dry_run, html=html)


def send_could_not_run(lane: str, reason: str, detail: str = "", dry_run: bool = True) -> dict:
    """An unattended lane (monitor, replay, poller, canary) that cannot do its job says so by
    email instead of exiting green (2026-09-30: the first live production run wrote under rc/
    and the replay scored a backlog with no fresh capture; both exited 0 and nobody was told).
    `lane` names the job, `reason` is one line for the subject, `detail` the evidence."""
    # Two locks, not one (2026-09-30: a unit test drove the replay runner with --write against a
    # fake store and this sent 20 real emails in a minute): a real send needs dry_run=False AND
    # SCOUT_LANE_ALERTS=1, which only the lanes' own runners set (run.sh, monitor.yml, canary).
    if not dry_run and os.environ.get("SCOUT_LANE_ALERTS") != "1":
        dry_run = True
    subject = f"Scout could not run: {lane}: {reason}"
    text = (f"{subject}\n\nWhat happened: {reason}\n{detail}\n\n"
            "Nothing was written by this lane. Fix the cause, then re-run or wait for the next scheduled run.")
    html = _hdoc(_hblock(f"{lane} did not do its job: {reason}"),
                 _hcard(_hblock(detail or "no further detail"), accent="#b5473b"),
                 _hblock("Nothing was written by this lane. Fix the cause, then re-run or wait for the next scheduled run."))
    return _dispatch(subject, text, dry_run=dry_run, html=html)
