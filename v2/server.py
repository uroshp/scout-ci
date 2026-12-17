"""Agent Scout — Flask viewer (the de-Streamlit'd app, for Cloud Run / agent-scout.ai).

Parallel build per v2/docs/cloud-run-migration-spec.md. This replaces ONLY the ~400-line
Streamlit shell (app_v2.py); it reuses scout.page / scout.display / scout.selfserve /
scout.config / scout.store untouched. Nothing here imports streamlit.

Why this is so thin: page.render_page() already emits a complete standalone HTML document
(fonts + CSS + masthead + content). The Streamlit app only added: query-param routing, a GA
iframe hack, the control bar, the countdown, and the self-serve form. Here those become real
routes, GA straight in <head>, and ~15 lines of client-side fetch-and-poll — no iframe, so the
sticky/height/$-LaTeX/iOS-viewport bug classes can't recur.

Run locally:
    cd v2 && ./.venv/bin/python -m flask --app server run --debug --port 8080
Deploy: see v2/docs/cloud-run-setup.md
"""
import hashlib
import hmac
import html as _html
import json as _json
import os
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime

from flask import Flask, Response, abort, jsonify, redirect, request, send_from_directory, url_for

from scout import analytics, askui, config, display, page, selfserve, store

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(HERE, "assets")

app = Flask(__name__)

# ----------------------------------------------------------------------- card ordering
# Ported verbatim from app_v2.py (pure functions — no Streamlit). The Batman vs Superman
# showcase card is pinned to the 4th dropdown slot; everything else sorts most-recently-updated.
_PINNED_SLUG = "batman__vs__superman__general"
_PINNED_POSITION = 3
# 2026-11-20: the home page is always this brief, so a link sent to one person lands on the same
# first screen every day. Every list (the bar, the menu, All briefs) still orders by recency.
_HOME_SLUG = "anthropic__vs__openai__enterprise-coding-developers"
_EMOJI = {"batman": "🦇", "superman": "🦸"}


def _pretty(slug: str) -> str:
    return slug.replace("__vs__", " vs ").replace("__", " · ").replace("-", " ")


def _ts(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except (ValueError, TypeError):
        return None


def _last_update_ts(slug: str) -> datetime:
    return display.last_update_ts(slug)      # canonical impl (alerts + claims updated_on + baseline)


def _ordered_cards() -> list:
    return display.ordered_cards(pinned_slug=_PINNED_SLUG, pinned_position=_PINNED_POSITION)


def _card_label(slug: str) -> str:
    m = store.load_meta(slug) or {}
    comp = (m.get("competitor") or "").strip()
    mine = (m.get("my_company") or "").strip()
    if not comp:
        return _pretty(slug)

    def _name(n: str) -> str:
        e = _EMOJI.get(n.lower())
        return f"{e} {n}" if e else n

    return f"{_name(comp)} for {_name(mine)}" if mine else _name(comp)


def _selfserve_meta(job_id: str, res: dict):
    """competitor / my_company / focus for the brief title — from the result record if it
    carries them, else the original request. None if neither has a competitor. (Ported.)"""
    meta = {k: res.get(k) for k in ("competitor", "my_company", "focus") if res.get(k)}
    if not meta.get("competitor"):
        try:
            import json
            req = json.loads(selfserve._read(f"{selfserve.REQUESTS_DIR}/{job_id}.json") or "{}")
            meta = {"competitor": req.get("competitor"), "my_company": req.get("my_company"),
                    "focus": req.get("focus")}
        except Exception:
            meta = {}
    return meta if meta.get("competitor") else None


# ----------------------------------------------------------------------- head / chrome
_FONT_LINKS = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,ital,'
    'wght@9..144,0,400;9..144,0,500;9..144,0,600;9..144,1,400;9..144,1,500'
    '&family=Inter:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap">')

# Control-bar CSS, ported from app_v2._CTRL_CSS (self-contained, raw palette colors).
_CTRL_CSS = (
    ".scout-ctl,.scout-ctl *{box-sizing:border-box;"
    "font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif;}"
    ".scout-ctl a{text-decoration:none;}"
    ".scout-print{display:inline-flex;align-items:center;gap:7px;box-sizing:border-box;min-height:36px;padding:0 14px;"
    "font-weight:600;font-size:14px;color:#1c1d16;background:#fbfaf6;"
    "border:1px solid #dfdbcf;border-radius:8px;white-space:nowrap;transition:border-color .15s,color .15s;}"
    ".scout-print:hover{border-color:rgba(52,86,107,.24);background:#fff;}"
    # self-serve form (own palette; the old _FORM_CSS only existed to drag Streamlit widgets onto our font)
    ".ss-wrap{font-family:'Inter',system-ui,sans-serif;color:#1c1d16;max-width:640px;}"
    ".ss-title{font-family:'Fraunces',Georgia,serif;font-weight:600;font-size:28px;margin:.4rem 0 .3rem;}"
    ".ss-cap{font-size:14px;color:#5f5e54;line-height:1.5;margin:0 0 1.1rem;}"
    "#ss-form label{display:block;font-size:14px;font-weight:600;color:#33312a;margin:0 0 .9rem;}"
    "#ss-form input{display:block;width:100%;margin-top:5px;padding:10px 12px;font-size:14px;font-family:inherit;"
    "color:#1c1d16;background:#fbfaf6;border:1px solid #dfdbcf;border-radius:8px;font-weight:400;}"
    "#ss-form input:focus{outline:none;border-color:#34566b;}"
    "#ss-go{min-height:42px;padding:0 1.3rem;font-family:inherit;font-weight:600;font-size:14px;color:#fff;"
    "background:#34566b;border:none;border-radius:8px;cursor:pointer;transition:background .15s;}"
    "#ss-go:hover{background:#2a4658;} #ss-go:disabled{opacity:.6;cursor:default;}"
    ".ss-msg{margin-top:.8rem;font-size:14px;color:#8a6322;min-height:1em;}"
    ".ss-note{font-size:14px;color:#33312a;line-height:1.55;margin-bottom:1rem;}"
    ".ss-bar{height:8px;background:#e7e3d8;border-radius:5px;overflow:hidden;margin:.6rem 0;}"
    ".ss-bar-fill{height:100%;width:0;background:#2f6149;transition:width .9s linear;}"
    ".ss-elapsed{font-family:'IBM Plex Mono',monospace;font-size:12px;color:#908e82;}"
    # The creating state (2026-07-19): elapsed promoted to just under the title, and the rotating
    # build quip in italics under the bar.
    ".ss-elapsed-big{font-family:'Fraunces',Georgia,serif;font-weight:600;font-size:21px;"
    "color:#33312a;margin:0 0 .8rem;}"
    ".ss-quip{font-size:13.5px;font-style:italic;color:#5f5e54;margin-top:.5rem;min-height:1.3em;}"
)


def _ga_head(page_type: str = None) -> str:
    """The GA tag, straight into <head> — no iframe, no window.parent. Same self-gating as the
    Streamlit component: fire only on the allow-listed prod hostnames (config.ANALYTICS_HOSTNAMES,
    shared via analytics._hosts_js so the two injectors can't drift — 2026-07-08 incident), honor
    the scout_me opt-out cookie, and let ?me=1 set it. Empty when no measurement id is configured.

    page_type (2026-07-29) is sent as GA4 content_group so home-vs-card is unambiguous in GA
    regardless of which card the homepage renders on top that day. The homepage (`/`) serves the
    most-recently-updated card inline, so its pageTitle drifts daily and cannot distinguish a
    default landing from a deliberate card view — content_group can. Queryable as the `contentGroup`
    dimension. Values: home | card | print | create."""
    mid = config.GA_MEASUREMENT_ID
    if not mid or not config.ANALYTICS_ENABLED:
        return ""
    host_guard = (f"if({analytics._hosts_js()}.indexOf(location.hostname)===-1)return;"
                  if config.ANALYTICS_HOSTNAMES else "")
    cfg = ("{content_group:'" + page_type + "'}") if page_type else ""
    config_call = ("gtag('config','" + mid + "'" + ((", " + cfg) if cfg else "") + ");")
    js = (
        "(function(){"
        + host_guard +
        "try{if(location.search.indexOf('me=1')>-1){document.cookie='scout_me=1; max-age=63072000; path=/; SameSite=Lax';}}catch(e){}"
        "try{if((document.cookie||'').indexOf('scout_me=1')>-1)return;}catch(e){}"
        "var s=document.createElement('script');s.async=true;"
        "s.src='https://www.googletagmanager.com/gtag/js?id=" + mid + "';"
        "document.head.appendChild(s);"
        "window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
        "window.gtag=gtag;gtag('js',new Date());" + config_call +
        "})();"
    )
    return "<script>" + js + "</script>"


def _countdown_js() -> str:
    """Live 'Next update' countdown + client-timezone localization of .scout-ld/-lt/-lts. Same
    logic as app_v2._countdown_component but run directly on `document` (no iframe/window.parent
    indirection, and no viewport-meta patching — we control <head> and set the meta there)."""
    return (
        "<script>"
        "(function(){function pad(n){return (n<10?'0':'')+n;}"
        "setInterval(function(){var el=document.getElementById('scout-countdown');if(!el)return;"
        "if(el.__end===undefined){var r=parseInt(el.getAttribute('data-remaining')||'0',10);if(r<=0)return;el.__end=Date.now()+r*1000;}"
        "var s=Math.round((el.__end-Date.now())/1000);"
        "if(s<=0){el.textContent='refresh due now';return;}"
        "var h=Math.floor(s/3600),m=Math.floor((s%3600)/60),sec=s%60;"
        "el.textContent='in '+h+'h '+pad(m)+'m '+pad(sec)+'s';},1000);})();"
        "(function(){"
        "function fd(d){return d.toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'});}"
        "function fds(d){return d.toLocaleDateString(undefined,{month:'short',day:'numeric'});}"
        "function ft(d){return d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'});}"
        "setInterval(function(){var els=document.querySelectorAll('.scout-ld[data-utc],.scout-lt[data-utc],.scout-lts[data-utc]');"
        "for(var i=0;i<els.length;i++){var el=els[i];if(el.__loc)continue;"
        "var d=new Date(el.getAttribute('data-utc'));if(isNaN(d.getTime()))continue;el.__loc=true;"
        "var c=el.className;"
        "if(c.indexOf('scout-lts')>-1){el.textContent=fds(d)+' \\u00b7 '+ft(d);}"
        "else if(c.indexOf('scout-ld')>-1){el.textContent=fd(d);}"
        "else{el.textContent=ft(d);}}},1000);})();"
        "</script>")


def _chrome_with_actions(cards: list, right_html: str) -> str:
    """Chrome variant for the result page: the app bar, then the page's own actions in a
    right-aligned row so the report starts tight underneath."""
    return (page.masthead_html(cards, None, mode="create")
            + f'<div id="scout-page"><div class="wrap" style="padding:0"><div class="sc-actions">{right_html}</div></div></div>')


def _doc(body_inner: str, *, title: str, page_type: str = None, ask: tuple | None | bool = None) -> str:
    """Wrap inner HTML in a full document: viewport + GA + fonts + the card CSS + control CSS.
    page_type flows to the GA content_group (home | card | print | create) so analytics can tell a
    default homepage landing from a deliberately-selected card (2026-07-29)."""
    rc = config.RC_MODE
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, interactive-widget=resizes-content">'
        f'<title>{("[RC] " if rc else "") + _html.escape(title)}</title>'
        '<link rel="icon" href="/favicon.ico">'
        + _ga_head(page_type)
        + _FONT_LINKS
        + page.style_block()
        + f'<style>{_CTRL_CSS}</style>'
        + (f'<style>{askui.PANEL_CSS}</style>' if config.ASK_ENABLED else "")
        + (f'<style>{_RC_CSS}</style>' if rc else "")
        + '</head><body style="background:#f4f2ec;margin:0;padding:6px 0 24px">'
        + (_RC_RIBBON if rc else "")
        + body_inner
        + _ask_panel(ask)
        + '</body></html>')


def _ask_panel(ask: tuple | None | bool) -> str:
    """The Ask Scout thread on every page (one thread across cards; the card is only a hint).
    `ask=False` leaves it off (the RC gate page: nothing to ask before you are in)."""
    if not config.ASK_ENABLED or ask is False:
        return ""
    slug, meta, persona = ask if ask else (None, None, None)
    try:
        return askui.button_and_panel_html(slug, meta, persona)
    except Exception:
        return ""


# --- RC environment (2026-09-28) -----------------------------------------------------------
# The same code deployed twice: agent-scout.ai from `main`, the RC service from `rc`. On RC every
# page carries a ribbon and sits behind a cookie gate, so a half-built screen can be reviewed on a
# real URL (desktop + iPad) without ever touching production. All of it is inert unless SCOUT_RC /
# SCOUT_RC_PASSWORD are set, which they are not on the production service.
_RC_RIBBON = ('<div class="rc-ribbon" role="note">RC · release candidate · not production</div>')
_RC_CSS = (
    ".rc-ribbon{position:sticky;top:0;z-index:50;background:#7a2e0e;color:#fff;"
    "font:600 12px/1.6 system-ui,sans-serif;letter-spacing:.04em;text-transform:uppercase;"
    "text-align:center;padding:4px 12px;margin:-6px 0 6px}"
    ".rc-login{max-width:420px;margin:12vh auto;padding:28px 28px 24px;background:#fff;"
    "border:1px solid #e3ded2;border-radius:10px;font:15px/1.5 system-ui,sans-serif;color:#2b2a26}"
    ".rc-login h1{font-size:18px;margin:0 0 6px}.rc-login p{margin:0 0 16px;color:#6b675e}"
    ".rc-login input{width:100%;box-sizing:border-box;padding:10px 12px;font-size:15px;"
    "border:1px solid #cfc8b8;border-radius:6px}"
    ".rc-login button{margin-top:12px;width:100%;padding:10px;font-size:15px;border:0;"
    "border-radius:6px;background:#2b2a26;color:#fff;cursor:pointer}"
    ".rc-login .err{color:#9b2c1a;margin:8px 0 0}"
)
_RC_OPEN_PATHS = ("/healthcheck", "/robots.txt", "/favicon.ico", "/rc-login")


def _rc_token(password: str) -> str:
    return hashlib.sha256(("scout-rc|" + password).encode("utf-8")).hexdigest()[:32]


def _rc_authorized() -> bool:
    tok = request.cookies.get("scout_rc", "")
    return bool(tok) and hmac.compare_digest(tok, _rc_token(config.RC_PASSWORD))


def _rc_login_page(error: str = "", nxt: str = "/") -> str:
    body = ('<div id="scout-page"><form class="rc-login" method="post" action="/rc-login">'
            '<h1>Agent Scout · release candidate</h1>'
            '<p>This is the review build. Enter the RC password to continue.</p>'
            f'<input type="hidden" name="next" value="{_html.escape(nxt)}">'
            '<input type="password" name="password" autocomplete="current-password" autofocus '
            'placeholder="RC password" aria-label="RC password">'
            + (f'<div class="err">{_html.escape(error)}</div>' if error else "")
            + '<button type="submit">Open RC</button></form></div>')
    return _doc(body, title="Agent Scout RC", page_type=None, ask=False)


_DENY_PARSED = {}                                          # the list as given -> parsed networks, by IP version


def _deny_networks(entries) -> dict:
    """The refuse list parsed once per distinct list, split by IP version. A bad entry is skipped."""
    import ipaddress
    key = tuple(entries)
    nets = _DENY_PARSED.get(key)
    if nets is None:
        nets = {4: [], 6: []}
        for entry in key:
            try:
                net = ipaddress.ip_network(str(entry).strip(), strict=False)
            except (ValueError, TypeError):
                continue
            nets[net.version].append(net)
        _DENY_PARSED.clear()                               # one list is live at a time
        _DENY_PARSED[key] = nets
    return nets


def _denied(ip: str) -> bool:
    """True when the connecting address is on the refuse list (config.DENY_ADDRESSES)."""
    import ipaddress
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    return any(addr in net for net in _deny_networks(config.DENY_ADDRESSES)[addr.version])


@app.before_request
def _deny_listed():
    """Refuse a listed address before any page is built. The health check stays open."""
    if config.DENY_ADDRESSES and request.path != "/healthcheck" and _denied(_client_ip()):
        return Response("", status=403, mimetype="text/plain")
    return None


_PAGE_LIMITER = None                                       # built on first use (ratelimit loads below)
_PAGE_PATHS = ("/", "/slack", "/briefs", "/create")
_PAGE_PREFIXES = ("/c/", "/print/")


def _page_limiter():
    global _PAGE_LIMITER
    if _PAGE_LIMITER is None:
        _PAGE_LIMITER = ratelimit.Limiter(per_minute=config.PAGE_IP_PER_MIN)
    return _PAGE_LIMITER


@app.before_request
def _page_burst():
    """An address past the per-minute page ceiling gets an empty 429 until it slows down. Only
    page loads count (not assets, the API or the health check), and only behind the front end:
    with no forwarded address this is a local run."""
    if (config.PAGE_IP_PER_MIN <= 0 or request.method != "GET"
            or not request.headers.get("X-Forwarded-For")
            or not (request.path in _PAGE_PATHS or request.path.startswith(_PAGE_PREFIXES))):
        return None
    ok, _why = _page_limiter().hit(_client_ip())
    if ok:
        return None
    resp = Response("", status=429, mimetype="text/plain")
    resp.headers["Retry-After"] = "60"
    return resp


@app.before_request
def _rc_gate():
    if not config.RC_PASSWORD:
        return None
    if request.path in _RC_OPEN_PATHS or request.path.startswith("/assets/"):
        return None
    if _rc_authorized():
        return None
    nxt = request.full_path if request.query_string else request.path
    return Response(_rc_login_page(nxt=nxt), status=401, mimetype="text/html")


@app.post("/rc-login")
def rc_login():
    if not config.RC_PASSWORD:
        abort(404)
    pw = request.form.get("password", "")
    nxt = request.form.get("next") or "/"
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/"
    if not hmac.compare_digest(pw, config.RC_PASSWORD):
        return Response(_rc_login_page("That password did not match.", nxt), status=403, mimetype="text/html")
    resp = redirect(nxt, code=303)
    resp.set_cookie("scout_rc", _rc_token(pw), max_age=2592000, httponly=True, samesite="Lax",
                    secure=request.is_secure)
    return resp


def _chrome(is_create: bool, slug, cards: list) -> str:
    """The top of the page: app bar, lead row, the How it works panel and, on a brief, the
    briefs strip (page.masthead_html, 2026-10-02)."""
    return page.masthead_html(cards, slug, mode="create" if is_create else "cards")


# --- server-side GA4 visit (the unblockable catcher, ported from the Streamlit app) ----------
# Fires a once-per-session GA4 Measurement Protocol "server_visit" event from our server, so
# visitors who block the client gtag (ad blockers, Safari ITP) still register IN GA — the cohort
# that matters. No-ops until GA_MP_API_SECRET is set. The first-party JSONL log is deliberately
# NOT ported: Cloud Run access logs already give the raw server-side count. Reuses the proven
# analytics helpers; only the request/cookie plumbing is Flask-specific (was Streamlit's).
analytics._log_config_once()

_UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content")


@app.after_request
def _noindex(resp):
    """Keep the whole site OUT of search engines (2026-07-01, Uroš's call): a portfolio viewer with
    high-traffic AI keywords has no business ranking. X-Robots-Tag on EVERY response (HTML, print
    sheets, JSON, assets) is the mechanism Google/Bing honor for de-indexing already-indexed pages
    on their next crawl."""
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


def _ga_server_events_live() -> bool:
    """Second lock on the server-side GA feed (2026-10-01): events are sent only by the production
    Cloud Run service (K_SERVICE, set by Cloud Run) or under an explicit override. The route tests
    drive this app with a non-bot user agent and the local .env carries the GA secret, so every
    full test run was minting real `server_visit` events (two showed up as "7 PM visitors")."""
    return analytics._live_runtime()             # one definition, shared with the sender itself


_NEW_VISITOR_SEEN = {}                                     # address -> when it last counted as a new visitor
_NEW_VISITOR_LOCK = threading.Lock()


def _first_new_visitor(ip: str, now: float | None = None) -> bool:
    """True the first time an address arrives without a visitor cookie inside the window
    (config.NEW_VISITOR_WINDOW_S); False for every other cookie-less load from it until the
    window ends. In memory, per instance: a restart can let one more through."""
    window = config.NEW_VISITOR_WINDOW_S
    if window <= 0:
        return True
    now = time.time() if now is None else now
    with _NEW_VISITOR_LOCK:
        last = _NEW_VISITOR_SEEN.get(ip)
        if last is not None and now - last < window:
            return False
        _NEW_VISITOR_SEEN[ip] = now
        if len(_NEW_VISITOR_SEEN) > 5000:
            for k in [k for k, t in _NEW_VISITOR_SEEN.items() if now - t >= window]:
                del _NEW_VISITOR_SEEN[k]
        return True


@app.after_request
def _server_visit(resp):
    try:
        if not config.ANALYTICS_ENABLED:
            return resp                                    # RC / preview: no GA at all
        if not _ga_server_events_live():
            return resp                                    # only the production service mints GA events
        if (request.method != "GET" or request.path == "/healthcheck"
                or resp.status_code != 200
                or not (resp.content_type or "").startswith("text/html")):
            return resp                                    # only a real served page is a visit:
            # 404s were firing too — one phishing-kit scanner minted 8 phantom GA events off
            # its own misses (2026-07-21); 302s double-counted the http->https hop
        if request.cookies.get("scout_me") == "1" or request.args.get("me"):
            return resp                                    # your own marked devices, everywhere
        ua = request.headers.get("User-Agent", "")
        if analytics._is_bot(ua):
            return resp                                    # crawlers/uptime bots out of the count
        if analytics.suspicious_query(request.query_string.decode("utf-8", "replace")):
            return resp                                    # exploit-spray URLs never mint GA users
        cid = request.cookies.get("scout_cid")
        new_visitor = not cid
        if not cid:                                        # stable per-visitor id (2-year cookie)
            cid = uuid.uuid4().hex
            resp.set_cookie("scout_cid", cid, max_age=63072000, samesite="Lax")
        if not request.cookies.get("scout_sv"):            # fire once per session
            resp.set_cookie("scout_sv", "1", samesite="Lax")   # session cookie (no max-age)
            if (new_visitor and request.headers.get("X-Forwarded-For")
                    and not _first_new_visitor(_client_ip())):
                return resp                                # a cookie-less burst is one visitor, not hundreds
            card = request.path[3:] if request.path.startswith("/c/") else ""
            ip = analytics._client_ip(dict(request.headers))
            ref = request.headers.get("Referer", "")
            utm = {k: request.args.get(k) for k in _UTM_KEYS if request.args.get(k)}
            threading.Thread(target=analytics._ga4_server_event,
                             args=(cid, ip, ref, card, utm), kwargs={"ua": ua},
                             daemon=True).start()
    except Exception:
        pass
    return resp


# ----------------------------------------------------------------------------- routes
# NB: not "/healthz" — Google's Cloud Run frontend reserves/intercepts that path (it returns
# the GFE 404 before the request reaches the container), so we expose our own under a free name.
@app.get("/healthcheck")
def healthcheck():
    return "ok", 200


@app.get("/robots.txt")
def robots():
    # Deliberately PERMISSIVE, counterintuitively: to DROP already-indexed pages, crawlers must be
    # able to fetch them and see the X-Robots-Tag noindex header above. A "Disallow: /" here would
    # block the crawl, hide the noindex, and leave stale entries in the index indefinitely.
    # The RC service was never indexed, so there it is a plain Disallow.
    if config.RC_MODE:
        return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")
    return Response("User-agent: *\nAllow: /\n", mimetype="text/plain")


@app.get("/favicon.ico")
def favicon():
    for name in ("scout_icon_t.png", "scout_icon.png", "favicon.ico"):
        if os.path.exists(os.path.join(ASSETS_DIR, name)):
            return send_from_directory(ASSETS_DIR, name)
    return ("", 404)


@app.get("/assets/<path:fname>")
def assets(fname):
    return send_from_directory(ASSETS_DIR, fname)


@app.get("/")
def index():
    """The home page is one fixed brief (_HOME_SLUG, 2026-11-20), falling back to the latest
    brief if that card is gone; the collection lives at /briefs behind the app bar's Briefs
    item. page_type='home' marks a default landing in GA, as before."""
    cards = _ordered_cards()
    if not cards:
        return _doc(_chrome(False, None, cards)
                    + '<div class="wrap"><p>No briefs have been generated yet.</p></div>',
                    title="Agent Scout — Competitive briefs", page_type="home")
    return _card_page(_HOME_SLUG if _HOME_SLUG in cards else cards[0], cards, page_type="home")


@app.get("/slack")
def slack_page():
    """Agent Scout in Slack (2026-10-02): only live actions; 404 until one is configured."""
    if not page.slack_live_paths() and not config.SLACK_PREVIEW:
        abort(404)
    cards = _ordered_cards()
    return _doc(_chrome(False, None, cards) + page.slack_html(),
                title="Agent Scout in Slack — Agent Scout", page_type="slack")


@app.get("/briefs")
def briefs():
    """Every brief as a card, most recently updated first."""
    cards = _ordered_cards()
    return _doc(_chrome(False, None, cards) + page.index_html(cards),
                title="All briefs — Agent Scout", page_type="briefs")


@app.get("/c/<slug>")
def card(slug):
    cards = _ordered_cards()
    if slug not in cards:
        abort(404)
    return _card_page(slug, cards)


def _card_page(slug: str, cards: list, page_type: str = "card") -> str:
    persona = page.persona_or_none(request.args.get("persona"))
    inner = (_chrome(False, slug, cards)
             + page.title_html(slug, persona)
             + page.content_html(slug, persona=persona)
             + _countdown_js())
    return _doc(inner, title=f"{_card_label(slug)} — Agent Scout", page_type=page_type,
                ask=(slug, store.load_meta(slug), persona))


@app.get("/c/<slug>/sources")
def card_sources(slug):
    """Every citation on the card by kind of source (2026-09-28, WS0)."""
    cards = _ordered_cards()
    if slug not in cards:
        abort(404)
    inner = _chrome(False, slug, cards) + page.title_html(slug) + page.sources_html(slug)
    return _doc(inner, title=f"Sources — {_card_label(slug)} — Agent Scout", page_type="card",
                ask=(slug, store.load_meta(slug), None))


# --- Ask Scout (WS2, 2026-09-28) -----------------------------------------------------------
_ANSWER_CACHE: dict = {}


def _load_answer(aid: str) -> dict | None:
    if not re.fullmatch(r"a_[0-9a-f]{12}", aid or ""):
        return None
    hit = _ANSWER_CACHE.get(aid)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        for month in sorted(selfserve.list_data(askui_dir(), include_dirs=True) or [], reverse=True):
            if "." in month:
                continue
            raw = selfserve.read_data(f"{askui_dir()}/{month}/{aid}.json")
            if raw:
                a = _json.loads(raw)
                _ANSWER_CACHE[aid] = (time.time(), a)
                return a
    except Exception:
        return None
    return None


def askui_dir() -> str:
    return "ask"


# --- soft limits on the paid endpoints (scout/ratelimit.py; the engine's ledger is the hard bound)
from scout import ratelimit  # noqa: E402
_ASK_IP = ratelimit.Limiter(per_minute=config.ASK_IP_PER_MIN)
_ASK_CID = ratelimit.Limiter(per_day=config.ASK_VISITOR_QUOTA)
_REQ_IP = ratelimit.Limiter(per_minute=config.REQUEST_IP_PER_MIN, per_day=config.REQUEST_IP_PER_DAY)


def _client_ip() -> str:
    """The LAST X-Forwarded-For entry: Cloud Run appends the connecting client's address after
    anything the client sent itself, so the last one is the only one it could not choose."""
    xff = [p.strip() for p in (request.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    return xff[-1] if xff else (request.remote_addr or "?")


def _requester() -> dict:
    """Who is asking for a report: the client address and the viewer cookie, plus the keys the
    one-report-per-visitor rule matches on (scout.selfserve.requester_keys)."""
    ip = _client_ip()
    cid = request.cookies.get("scout_cid") or None
    return {"ip": ip, "cid": cid, "keys": selfserve.requester_keys(ip, cid)}


def _ask_blocked() -> bool:
    """Whether this visitor is on the block list, which covers a question as well as a report.
    A store that can't be read lets the question through: the visitor quota and the engine's
    daily ceiling still bound the spend, and a storage blip must not close Ask for everyone."""
    try:
        return selfserve.is_blocked(_requester()["keys"])
    except Exception:
        return False


def _already_has_report_html() -> str | None:
    """The create page for a visitor who already has a report (or is blocked): a link to theirs
    and the contact link, no form. None for a new visitor, and None when the store can't be read
    (the Action re-checks at the point of spend, so an open form here can't overspend)."""
    try:
        prior = selfserve.prior_report(_requester()["keys"])
    except Exception:
        return None
    if not prior:
        return None
    contact = _html.escape(config.SELFSERVE_CONTACT)
    if prior.get("job_id"):
        link = url_for("result", job_id=prior["job_id"])
        return (f'<div class="wrap ss-wrap"><h2 class="ss-title">Create your own brief</h2>'
                f'<p class="ss-cap">One report per visitor, and you already have one: '
                f'<a href="{link}">open your report</a>. For another, '
                f'<a href="{contact}">get in touch</a>.</p></div>')
    return (f'<div class="wrap ss-wrap"><h2 class="ss-title">Create your own brief</h2>'
            f'<p class="ss-cap">Reports are by request at the moment. '
            f'For access, <a href="{contact}">get in touch</a>.</p></div>')


@app.get("/api/answers/<aid>")
def api_answer(aid):
    a = _load_answer(aid)
    if not a:
        return jsonify({"error": "not found"}), 404
    return jsonify({"id": a["id"], "question": a.get("question"), "verified": a.get("verified"), "failed": bool(a.get("failed")),
                    "error": a.get("error") if a.get("failed") else None,
                    "seconds": a.get("seconds"), "html": askui.answer_html(a, show_question=False, chat=True)})


@app.post("/api/ask")
def api_ask():
    """The panel's submit. Canned mode (RC): replay the stored answer with staged timing, $0.
    Engine mode: relay to the engine service (WS2 step 4b)."""
    if not config.ASK_ENABLED:
        return jsonify({"message": "Ask Scout is not enabled here."}), 404
    body = request.get_json(silent=True) or {}
    question = str(body.get("question") or "").strip()
    if not question or len(question) > 400:
        return jsonify({"message": "Ask a question of up to 400 characters."}), 400
    # the thread so far: [{question, answer_id}], newest last, at most six turns (engine mode uses
    # it to answer in context and to reuse the facts it already verified; canned mode ignores it)
    history = [h for h in (body.get("history") or [])[-6:]
               if isinstance(h, dict) and isinstance(h.get("question"), str) and re.fullmatch(r"a_[0-9a-f]{12}", str(h.get("answer_id") or ""))]
    ip = _client_ip()
    if not _ASK_IP.check(ip)[0]:
        return jsonify({"message": "Too many questions from your network right now. Try again in a minute."}), 429
    if _ask_blocked():
        # a refused attempt counts toward the burst guard, so a blocked client cannot make the
        # viewer read the store on every request
        _ASK_IP.hit(ip)
        return jsonify({"message": selfserve.ASK_BY_REQUEST_MSG}), 403
    if config.ASK_CANNED_ID:
        a = _load_answer(config.ASK_CANNED_ID)
        if not a:
            return jsonify({"message": "The review answer is not available."}), 503
        t = a.get("trajectory") or {}
        n_src = len(a.get("sources") or [])
        stages = [{"k": "facts", "ms": 1500}, {"k": "search", "ms": 2600, "extra": f"{n_src} sources"},
                  {"k": "ground", "ms": 1800}, {"k": "floor", "ms": 1200},
                  {"k": "verify", "ms": 2000, "extra": (f"{t.get('rewritten')} rewritten" if t.get("rewritten") else "")},
                  {"k": "done", "ms": 500}]
        return jsonify({"id": a["id"], "stages": stages, "mode": "canned"})
    if config.ASK_ENGINE_URL and config.ASK_VIEWER_SECRET:
        # engine mode: the panel streams from the engine directly, with a one-hour page token that
        # proves it came through a rendered page (the engine verifies it with the shared secret)
        from scout.asktoken import page_token, record_id_for
        cid = request.cookies.get("scout_cid") or uuid.uuid4().hex[:16]
        exempt = cid in config.ASK_QUOTA_BYPASS_CIDS
        if not exempt and not _ASK_CID.check(cid)[0]:
            return jsonify({"message": f"You've used today's {config.ASK_VISITOR_QUOTA} questions. Browse the answers so far, or come back tomorrow."}), 429
        _ASK_IP.hit(ip)                                  # count only a request both limits allowed
        if not exempt:
            _ASK_CID.hit(cid)
        rid = str(body.get("rid") or "")
        # the panel's request token fixes the answer id up front (recovery after a dropped stream
        # or a reload polls /api/answers/<id> until the record lands)
        resp = jsonify({"mode": "engine", "engine": config.ASK_ENGINE_URL.rstrip("/"),
                        "token": page_token(cid, config.ASK_VIEWER_SECRET),
                        "id": record_id_for(rid) if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", rid) else None})
        if not request.cookies.get("scout_cid"):
            resp.set_cookie("scout_cid", cid, max_age=63072000, samesite="Lax")
        return resp
    return jsonify({"message": "Ask Scout is being wired up. Come back soon."}), 503


@app.get("/answers/<aid>")
def answer_page(aid):
    """The permalink: the durable artifact, never the place to ask."""
    a = _load_answer(aid)
    if not a:
        abort(404)
    cards = _ordered_cards()
    slug = a.get("slug") if a.get("slug") in cards else None
    inner = (_chrome(False, slug, cards)
             + (page.title_html(slug) if slug else "")
             + '<div id="scout-page"><div class="wrap"><div class="ask-permalink">' + askui.answer_html(a, permalink=False)
             + (f'<p class="ask-back"><a href="/c/{_html.escape(slug)}">Back to the card</a></p>' if slug else "")
             + "</div></div></div>")
    return _doc(inner, title=f"Ask Scout — {(a.get('question') or '')[:60]} — Agent Scout", page_type="answers")


@app.get("/print/<slug>")
def print_sheet(slug):
    if slug not in display.list_battlecards():
        abort(404)
    sheet = page.call_sheet_html(slug, persona=page.persona_or_none(request.args.get("persona")))
    autoprint = ("<script>window.addEventListener('load',function(){"
                 "setTimeout(function(){try{window.print();}catch(e){}},500);});</script>")
    return sheet.replace("</body>", autoprint + "</body>", 1)


@app.get("/create")
def create():
    cards = _ordered_cards()
    chrome = _chrome(True, None, cards)
    try:
        gate = selfserve.gate()
    except Exception:
        body = ('<div class="wrap ss-wrap"><p>Create-your-own is temporarily unavailable — '
                'please check back shortly.</p></div>')
        return _doc(chrome + body, title="Create your own — Agent Scout", page_type="create")
    if not gate.get("open"):
        body = (f'<div class="wrap ss-wrap"><h2 class="ss-title">Create your own brief</h2>'
                f'<p class="ss-cap">Reports are by request at the moment. '
                f'For access, <a href="{_html.escape(config.SELFSERVE_CONTACT)}">get in touch</a>.</p></div>')
        return _doc(chrome + body, title="Create your own — Agent Scout", page_type="create")
    known = _already_has_report_html()
    if known:
        return _doc(chrome + known, title="Create your own — Agent Scout", page_type="create")
    return _doc(chrome + _form_html(gate), title="Create your own — Agent Scout", page_type="create")


def _form_html(gate: dict) -> str:
    email_field = ('<label>Email me when it&#39;s ready (optional)'
                   '<input type="email" id="ss-email" placeholder="you@company.com"></label>'
                   if config.SELFSERVE_EMAIL_ENABLED else "")
    return (
        '<div class="wrap ss-wrap">'
        '<h2 class="ss-title">Create your own brief</h2>'
        '<p class="ss-cap"><b>One report per visitor.</b> Two companies, '
        'optional focus. We research, verify every claim against its source, then show you the brief.</p>'
        '<div id="ss-form">'
        '<label>Competitor to research (required)<input id="ss-comp" maxlength="60" placeholder="e.g. OpenAI"></label>'
        '<label>Your company (optional)<input id="ss-mine" maxlength="60" placeholder="e.g. Anthropic"></label>'
        '<label>Focus area (optional)<input id="ss-focus" maxlength="80" placeholder="e.g. enterprise coding"></label>'
        f'{email_field}'
        '<button id="ss-go">Generate my report</button>'
        '<div id="ss-msg" class="ss-msg"></div>'
        '</div>'
        '<div id="ss-status" style="display:none"></div>'
        '</div>'
        f'<script>{_CREATING_LIB}</script><script>{_FORM_JS}</script>')


# The CREATING state (2026-07-19 UX pass): one shared JS library used by BOTH the post-submit
# swap and the revisit /result pending page, so the two renditions of "your card is being built"
# can never drift. The bar and the rotating build quips key off the REAL pipeline stage
# (progress.json written by the Action, surfaced via /api/status) with a time-based fallback,
# and the bar creeps asymptotically within a stage so it never parks at full.
_CREATING_LIB = ("""
(function(){
  var MSG=""" + _json.dumps(page.PROGRESS_MESSAGES) + """;
  var BUCKET=""" + _json.dumps(page.STAGE_BUCKETS) + """;
  var ANCHOR=""" + _json.dumps(page.STAGE_ANCHORS) + """;
  var ORDER=["preflight_ok","researching","verifying","grounding","rendering"];
  window.scoutStartCreating=function(jobId){
    var t=document.querySelector('.ss-title'); if(t) t.textContent='Creating your battlecard\\u2026';
    var cap=document.querySelector('.ss-cap'); if(cap) cap.style.display='none';
    var form=document.getElementById('ss-form'); if(form) form.style.display='none';
    var box=document.getElementById('ss-status'); if(!box) return; box.style.display='block';
    var started=Date.now(); var stage=null; var stageAt=Date.now();
    box.innerHTML='<div class="ss-elapsed-big" id="ss-elapsed">Elapsed 0m 0s</div>'
      +'<div class="ss-note"><b>Doing deep research for you: this can take 10\\u201320 minutes.</b> '
      +'Keep this tab open, or bookmark this URL and come back; your report will be here when it\\u2019s done.</div>'
      +'<div class="ss-bar"><div class="ss-bar-fill" id="ss-fill"></div></div>'
      +'<div class="ss-quip" id="ss-quip"></div>';
    function frac(){
      var el=(Date.now()-started)/1000;
      if(!stage) return Math.min(0.95,1-Math.exp(-el/720));
      var i=ORDER.indexOf(stage); var a=ANCHOR[stage]||0.05;
      var b=(i>=0&&i<ORDER.length-1)?ANCHOR[ORDER[i+1]]:0.95;
      var since=(Date.now()-stageAt)/1000;
      return Math.min(b-0.01, a+(b-a)*(1-Math.exp(-since/360)));
    }
    function bucket(){
      if(stage&&BUCKET[stage]) return BUCKET[stage];
      var el=(Date.now()-started)/1000;
      return el<300?'research':(el<540?'draft':(el<960?'verify':'final'));
    }
    function tick(){
      var el=(Date.now()-started)/1000;
      var f=document.getElementById('ss-fill'); if(f) f.style.width=(frac()*100).toFixed(1)+'%';
      var e=document.getElementById('ss-elapsed');
      if(e) e.textContent='Elapsed '+Math.floor(el/60)+'m '+Math.floor(el%60)+'s';
      var q=document.getElementById('ss-quip');
      if(q){ var pool=MSG[bucket()]||MSG.research;
             q.textContent=pool[Math.floor(Date.now()/45000)%pool.length]; }
    }
    tick(); setInterval(tick,1000);
    function poll(){
      fetch('/api/status/'+encodeURIComponent(jobId)).then(function(r){return r.json();})
        .then(function(j){
          if(j.status==='done'){ window.location.href=j.result_url||('/result/'+jobId); return; }
          if(j.status==='rejected'||j.status==='error'){
            box.innerHTML='<div class="ss-note">'+(j.message||'Something went wrong.')+'</div>'; return; }
          if(j.stage&&j.stage!==stage){ stage=j.stage; stageAt=Date.now(); }
          setTimeout(poll,(j.retry||20)*1000);
        }).catch(function(){ setTimeout(poll,30000); });
    }
    setTimeout(poll,8000);
  };
})();
""")

_FORM_JS = """
(function(){
  var go=document.getElementById('ss-go'); if(!go) return;
  var msg=document.getElementById('ss-msg');
  function show(t){ if(msg) msg.textContent=t; }
  go.addEventListener('click',function(){
    var comp=(document.getElementById('ss-comp')||{}).value||'';
    var mine=(document.getElementById('ss-mine')||{}).value||'';
    var focus=(document.getElementById('ss-focus')||{}).value||'';
    var emailEl=document.getElementById('ss-email'); var email=emailEl?emailEl.value:'';
    if(!comp.trim()){ show('Please enter a competitor to research.'); return; }
    go.disabled=true; show('Submitting\\u2026');
    fetch('/api/request',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({competitor:comp,my_company:mine,focus:focus,email:email})})
      .then(function(r){return r.json().then(function(j){return {ok:r.ok,j:j};});})
      .then(function(o){
        if(!o.ok||o.j.error){ go.disabled=false; show(o.j.error||'Something went wrong.'); return; }
        window.scoutStartCreating(o.j.job_id);
      }).catch(function(){ go.disabled=false; show('Network error \\u2014 please try again.'); });
  });
})();
"""


@app.post("/api/request")
def api_request():
    ok, why = _REQ_IP.hit(_client_ip())
    if not ok:
        return jsonify(error=("Too many requests from your network right now. Try again in a minute." if why == "minute"
                              else "That's the daily limit of requests from your network. Come back tomorrow.")), 429
    data = request.get_json(silent=True) or {}
    competitor = (data.get("competitor") or "").strip()
    my_company = (data.get("my_company") or "").strip()
    focus = (data.get("focus") or "").strip()
    email = (data.get("email") or "").strip()
    if not competitor:
        return jsonify(error="Please enter a competitor to research."), 400
    if email and not selfserve.valid_email(email):
        return jsonify(error="That email doesn't look right — fix it or clear it to continue."), 400
    who = _requester()
    try:
        if selfserve.prior_report(who["keys"]):
            return jsonify(error=selfserve.ONE_PER_VISITOR_MSG), 403
        if not selfserve.gate().get("open"):
            return jsonify(error=selfserve.BY_REQUEST_MSG), 403
        # submit() writes the request AND dispatches the Action internally (no-op without a token).
        req = selfserve.submit(competitor, my_company or None, focus or None,
                               notify_email=email or None, requester=who)
    except Exception:
        return jsonify(error="Couldn't reach the report backend just now — nothing was submitted. "
                             "Please try again in a minute."), 502
    return jsonify(job_id=req["job_id"])


@app.get("/api/status/<job_id>")
def api_status(job_id):
    if not selfserve.valid_job_id(job_id):
        return jsonify(status="error", message="That job link looks malformed."), 400
    try:
        res = selfserve.get_result(job_id)
    except Exception:
        return jsonify(status="pending", retry=45)
    if res is None:
        try:
            known = selfserve.get_request(job_id) is not None
        except Exception:
            known = True
        if not known:
            return jsonify(status="error", message="We can't find that report request — the link "
                                                    "may be incomplete or mistyped.")
        # `stage` = the runner's real pipeline stage (progress.json), when it exists — the bar and
        # the build quips key off it. One extra store read per poll (20s cadence); acceptable at
        # current traffic, revisit if a crowd of waiters ever rate-limits the shared PAT.
        return jsonify(status="pending", retry=20,
                       stage=(selfserve.read_progress(job_id) or {}).get("stage"))
    status = res.get("status")
    if status == "done":
        return jsonify(status="done", result_url=url_for("result", job_id=job_id))
    if status == "rejected":
        return jsonify(status="rejected", message=res.get("message", selfserve.BY_REQUEST_MSG))
    return jsonify(status="error",
                   message=res.get("message", "Something went wrong generating this report."))


@app.get("/result/<job_id>")
def result(job_id):
    cards = _ordered_cards()
    chrome = _chrome(True, None, cards)
    if not selfserve.valid_job_id(job_id):
        return _doc(chrome + '<div class="wrap ss-wrap"><p>That job link looks malformed.</p></div>',
                    title="Agent Scout")
    try:
        res = selfserve.get_result(job_id)
    except Exception:
        res = None
    if res is None:
        # Pending (or unknown) — render a poll page that redirects here once the result lands.
        return _doc(chrome + _pending_html(job_id), title="Generating… — Agent Scout", page_type="create")
    status = res.get("status")
    if status == "done":
        md = res.get("markdown", "")
        claims = res.get("claims") or []
        meta = _selfserve_meta(job_id, res)
        # Actions ride the control bar's RIGHT slot — same row as the tabs, right-aligned —
        # so the report starts tight underneath (no floating button block, no dead space).
        actions = (f'<span style="display:inline-flex;gap:10px;align-items:center">'
                   f'<a class="scout-print" href="/result/{job_id}/print" target="_blank" rel="noopener">'
                   f'&#128424; Print call sheet</a>'
                   f'<a class="scout-print" href="/result/{job_id}/brief.md">&#11015; Download (Markdown)</a></span>')
        chrome = _chrome_with_actions(cards, actions)
        if claims:
            # briefing=True: the 2-minute payoff after the wait — exec-summary leads + top plays
            # rendered as a start-here digest above the full brief (2026-07-19 UX pass).
            brief = page.static_brief_html(
                claims, md, meta=meta, briefing=True,
                briefing_label="Your 2-minute brief",
                briefing_tag="the fast read first · fresh off the research run")
        else:
            brief = f'<div class="wrap"><pre style="white-space:pre-wrap">{_html.escape(md)}</pre></div>'
        return _doc(chrome + brief, title="Your report — Agent Scout", page_type="create")
    if status == "rejected":
        msg = _html.escape(res.get("message", selfserve.BY_REQUEST_MSG))
        return _doc(chrome + f'<div class="wrap ss-wrap"><p>{msg}</p></div>', title="Agent Scout")
    # Error fall-through: `message` is ALWAYS the runner's human-facing copy — raw internals live
    # only in the owner-facing detail_internal field, which is never rendered (7/18 incident).
    msg = _html.escape(res.get("message", "We hit a snag generating this report and it's been "
                                          "flagged to the owner. Check back in a while."))
    return _doc(chrome + f'<div class="wrap ss-wrap"><p>{msg}</p></div>', title="Agent Scout")


def _pending_html(job_id: str) -> str:
    """Revisit view of a job still generating — the SAME creating state as the post-submit swap
    (shared _CREATING_LIB), so a bookmarked/return visitor sees an identical experience."""
    return (
        '<div class="wrap ss-wrap">'
        '<h2 class="ss-title">Creating your battlecard…</h2>'
        '<div id="ss-status"></div></div>'
        f'<script>{_CREATING_LIB}</script>'
        f'<script>window.scoutStartCreating({_json.dumps(job_id)});</script>')


@app.get("/result/<job_id>/brief.md")
def result_md(job_id):
    if not selfserve.valid_job_id(job_id):
        abort(404)
    try:
        res = selfserve.get_result(job_id)
    except Exception:
        res = None
    if not res or res.get("status") != "done":
        abort(404)
    fname = (res.get("slug") or "competitive-brief") + ".md"
    # Server-side download event (2026-07-21): GA's file_download never fires for .md (not on
    # its extension list) and blocked browsers fire nothing — but this fetch hits US, so tell
    # GA directly. Same gating as _server_visit (owner + bot UAs out); never break the download.
    try:
        ua = request.headers.get("User-Agent", "")
        if (request.cookies.get("scout_me") != "1" and not request.args.get("me")
                and not analytics._is_bot(ua)):
            cid = request.cookies.get("scout_cid") or uuid.uuid4().hex
            threading.Thread(target=analytics._ga4_server_event,
                             args=(cid, analytics._client_ip(dict(request.headers)),
                                   request.headers.get("Referer", ""), job_id),
                             kwargs={"event": "brief_download", "ua": ua}, daemon=True).start()
    except Exception:
        pass
    return Response(res.get("markdown", ""), mimetype="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@app.get("/result/<job_id>/print")
def result_print(job_id):
    if not selfserve.valid_job_id(job_id):
        abort(404)
    try:
        res = selfserve.get_result(job_id)
    except Exception:
        res = None
    if not res or res.get("status") != "done":
        abort(404)
    meta = _selfserve_meta(job_id, res)
    sheet = page.call_sheet_from_claims(res.get("claims") or [], meta)
    autoprint = ("<script>window.addEventListener('load',function(){"
                 "setTimeout(function(){try{window.print();}catch(e){}},500);});</script>")
    return sheet.replace("</body>", autoprint + "</body>", 1)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), debug=True)
