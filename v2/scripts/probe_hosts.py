"""Rendered-surface probe for both public hosts (2026-07-20, born from the Streamlit
hot-reload crash: the viewer served HTTP 200 for ~38h while every visitor saw a crash
page — HTTP checks can't see what a browser sees, so this loads each host in headless
Chromium and requires REAL card content to render).

Two callers, same check:
  - .github/workflows/postdeploy.yml — after every push that redeploys (PROBE_EMAIL=1
    → emails the owner on failure via scout.notify).
  - ~/scout-tools/scout-canary (hosts check) — daily 08:00 PT on the mini; the canary
    folds this script's output into its own failure email, so no PROBE_EMAIL here.

Exit 0 = both hosts render. Exit 1 = failure(s), one per line on stdout.

Deps: playwright + chromium (NOT in requirements.txt on purpose — Streamlit Cloud must
not install a browser; the mini's venv and the Action install it themselves).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright

# The app is broken if a visitor sees any of these (crash page, sleep page) — or nothing.
CRASH_MARKERS = [
    "This app has encountered an error",
    "Error running app",
    "This app has gone to sleep",
    "get this app back up",
]
# The app works only if a visitor sees what that host is supposed to show. agent-scout.ai renders
# the product masthead; the old address is a retirement stub since 2026-09-04 — its own marker
# counts, and so does the product masthead (the stub meta-refreshes to agent-scout.ai, so a probe
# that lingers past the redirect legitimately sees the new home's content).
HOST_MARKERS = {
    "agent-scout.ai": ("Deal-moving, always-fresh",),
    "old address": ("Scout has moved", "Deal-moving, always-fresh"),
}

HOSTS = {
    "agent-scout.ai": "https://agent-scout.ai/",
}
# The old address is not written in this repo: it comes from SCOUT_LEGACY_URL (a repo variable for
# the Action, the canary's own env on the mini). Unset = the forwarding page is not probed.
_LEGACY_URL = os.environ.get("SCOUT_LEGACY_URL", "").strip()
if _LEGACY_URL:
    HOSTS["old address"] = _LEGACY_URL
WAIT_TOTAL_S = 90          # Streamlit cold start + websocket render can be slow
POLL_S = 5

# The probe must be INVISIBLE to analytics (2026-07-20: its first runs registered as a GA
# "user spike" — gtag executes fine in headless Chromium). Two layers: abort every request
# to an analytics domain, and carry a self-identifying UA ("headless" + "scoutprobe" both
# match analytics._BOT_UA, and the access log shows exactly who we are).
ANALYTICS_HOSTS = ("googletagmanager.com", "google-analytics.com",
                   "analytics.google.com", "doubleclick.net")
PROBE_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) HeadlessChrome/149.0 Safari/537.36 ScoutProbe/1.0")


def _visible_text(page):
    """All rendered text across the page AND its frames — Streamlit Cloud serves the app
    inside a /~/+/ iframe, so the top document's body is empty even when healthy."""
    parts = []
    for frame in page.frames:
        try:
            parts.append(frame.inner_text("body"))
        except Exception:
            pass
    return " ".join(" ".join(parts).split())


def probe_host(browser, name, url):
    context = browser.new_context(user_agent=PROBE_UA)
    context.route("**/*", lambda route: route.abort()
                  if any(h in route.request.url for h in ANALYTICS_HOSTS) else route.continue_())
    page = context.new_page()
    try:
        page.goto(url, timeout=60_000)
    except Exception as e:
        page.close()
        return f"{name}: page load failed ({type(e).__name__}: {e})"
    try:
        for _ in range(WAIT_TOTAL_S // POLL_S):
            page.wait_for_timeout(POLL_S * 1000)
            text = _visible_text(page)
            for marker in CRASH_MARKERS:
                if marker in text:
                    return f"{name}: BROKEN — visitors see \"{marker}\""
            if any(m in text for m in HOST_MARKERS[name]):
                return None
        return (f"{name}: BROKEN — expected content not rendered after {WAIT_TOTAL_S}s "
                f"(missing any of {HOST_MARKERS[name]}; page text: \"{text[:120]}\")")
    finally:
        context.close()


def probe_engine(url):
    """The Ask engine (2026-09-29): /healthcheck answers "ok" and /ask/dry replays a stored answer as
    SSE ending in a done frame, at $0. Skipped when no engine URL is set (Ask not deployed)."""
    import httpx
    url = url.rstrip("/")
    try:
        r = httpx.get(url + "/healthcheck", timeout=30, headers={"User-Agent": PROBE_UA})
        if r.status_code != 200 or r.text.strip() != "ok":
            return f"engine {url}: /healthcheck -> {r.status_code} {r.text[:80]!r}"
        r = httpx.get(url + "/ask/dry", timeout=60, headers={"User-Agent": PROBE_UA})
        if r.status_code == 503:
            return None                                # no stored answer configured yet: not a failure
        if r.status_code != 200 or '"done": true' not in r.text:
            return f"engine {url}: /ask/dry -> {r.status_code}, no done frame ({r.text[:120]!r})"
    except Exception as e:
        return f"engine {url}: {type(e).__name__}: {e}"
    return None


def probe_cards(base: str) -> list[str]:
    """Every card a visitor can open from the home page shows a sound first screen (2026-12-09, the
    product check: a lead with a headline, a list under it, nothing repeated, no raw marks, no date
    later than today). The cards are server-rendered, so a plain fetch reads what a visitor reads.
    Returns one plain line per problem."""
    import httpx
    from scout import productcheck
    base = base.rstrip("/")
    headers = {"User-Agent": PROBE_UA}

    def get(path):
        last = None
        for _ in range(2):                             # one retry: cold starts, blips
            try:
                r = httpx.get(base + path, timeout=60, headers=headers, follow_redirects=True)
                if r.status_code == 200:
                    return r.text, None
                last = f"HTTP {r.status_code}"
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
        return None, last

    home, err = get("/")
    if home is None:
        return [f"cards: the home page did not load ({err})"]
    import re
    slugs = sorted(set(re.findall(r'href="/c/([A-Za-z0-9_.\-]+)"', home)))
    if not slugs:
        return ["cards: the home page links to no card"]
    out = []
    for slug in slugs:
        page_html, err = get("/c/" + slug)
        label = slug.split("__")[0] + " vs " + (slug.split("__vs__")[1].split("__")[0] if "__vs__" in slug else "?")
        if page_html is None:
            out.append(f"card {label}: the page did not load ({err})")
            continue
        out += [f"card {label}: {p}" for p in productcheck.first_screen_problems(page_html)]
    return out


def run_probe():
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, url in HOSTS.items():
            err = probe_host(browser, name, url)
            if err:                                    # one retry: cold starts, blips
                err = probe_host(browser, name, url)
            if err:
                failures.append(err)
        browser.close()
    if not failures:                                   # a host that does not render has said enough
        try:
            failures += probe_cards(HOSTS["agent-scout.ai"])
        except Exception as e:
            failures.append(f"cards: the first-screen check did not finish ({type(e).__name__}: {e})")
    engine = os.environ.get("SCOUT_ASK_ENGINE_URL", "").strip()
    if engine:
        err = probe_engine(engine) or None
        if err:
            err = probe_engine(engine)                 # one retry: min-instances 0 cold start
        if err:
            failures.append(err)
    return failures


def main():
    failures = run_probe()
    for f in failures:
        print(f)
    # A card's first-screen problem is reported once a day by the canary (it folds this script's
    # output into its own report), never by a second email after each deploy (email policy 2026-10-10).
    down = [f for f in failures if not f.startswith(("card ", "cards:"))]
    if down and os.environ.get("PROBE_EMAIL") == "1":
        from scout import notify
        notify._dispatch(
            f"Scout post-deploy probe: {len(down)} HOST(S) BROKEN",
            "A push just deployed and the rendered-surface probe failed:\n\n"
            + "\n".join(down)
            + "\n\nVisitors are seeing this RIGHT NOW. Streamlit fix: Manage app -> Reboot."
            "\n\n— probe_hosts via postdeploy.yml",
            dry_run=False,
        )
    if not failures:
        print("OK both hosts render card content + every card's first screen is sound"
              + (" + engine answers" if os.environ.get("SCOUT_ASK_ENGINE_URL") else ""))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
