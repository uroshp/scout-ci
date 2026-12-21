"""Replay backends for the on-device model comparison (2026-09-28).

`drive_replay(record, backend)` sends a captured call record (scout/calllog.py, the SAME record type
the live hook builds) to a candidate model and returns a uniform result dict. Backends:

  apple_ondevice  Apple's on-device SystemLanguageModel via macOS 27's `fm serve` chat-completions
                  server (loopback). stream:false, temperature:0, response_format json_schema per
                  role. Fit is pre-flighted with `fm count-tokens` (exact); a call that does not fit
                  is persisted as `context_exceeded` and never sent. No reasoning level exists on
                  this model (verified 2026-09-28); guardrails are not settable over HTTP (default).
  ollama*         the Ollama arms (OLLAMA_MODELS, one per vendor model) via `ollama serve`
                  on loopback, reasoning on, seed, `format` = the role schema; pre-flight estimate
                  with a reasoning reserve; a call still reasoning at the bound is continued once
                  with its trace closed; the server log is scanned for silent prompt truncation.
  anthropic       reference self-consistency re-run through generate._drive (the same call path as
                  live). Costs money: refuses unless allow_spend=True.

Every result: {status: ok|skipped|error, reason, text, thinking, cost_usd (0.0 for local), duration_ms,
tokens {input, output, thinking}, backend_model, backend_version {...}, observed_token_count,
schema_enforced, reasoning}. Unknown backend names raise.
"""
import json
import os
import re
import subprocess
import sys
import time

import httpx

from scout import config, rolespecs

# Ollama arms (2026-09-30): one backend NAME per model, each its own results folder, scorecard
# column and streak. A new model gets a new name and the old one moves to RETIRED_OLLAMA, so a
# stored row's backend always names the model that wrote it ("ollama" was Magistral's name from
# 2026-09-28 until it retired on 2026-12-21). Names carry no dot (modelcompare.load_results skips
# dotted folders). Per-arm env overrides: SCOUT_OLLAMA_TAG_<KEY>, SCOUT_OLLAMA_NUM_CTX_<KEY> where
# KEY = the name upper-cased minus "OLLAMA_".
def _arm(key: str, tag: str, vendor: str, num_ctx: int = 49152, chars_per_token: float = 3.0,
         think: bool = True, think_reserve: int = 2048, temperature: float = 0.0,
         top_p: float | None = None, top_k: int | None = None, think_level: str | None = None,
         system_prefix: str | None = None, call_timeout_s: float = 900.0,
         think_switch: bool = True) -> dict:
    # think_reserve: output tokens a model may spend reasoning before its answer, on top of the
    # role's output reserve; together they bound generation (num_predict) and feed the fit check.
    # A call still reasoning at that bound is continued once with the trace closed (see _ollama).
    # temperature / top_p / top_k: the arm's sampling, each arm on its vendor's recommended
    # reasoning-mode values (2026-11-02). Per-arm env:
    # SCOUT_OLLAMA_THINK_<KEY> (1/0), SCOUT_OLLAMA_TEMPERATURE_<KEY>, SCOUT_OLLAMA_TOP_P_<KEY>,
    # SCOUT_OLLAMA_TOP_K_<KEY>, SCOUT_OLLAMA_THINK_RESERVE_<KEY> (smoke tests; the lane sets none).
    def _f(name, default, cast):
        raw = os.environ.get(f"SCOUT_OLLAMA_{name}_{key}")
        if raw is None or raw == "":
            return default
        return cast(raw)
    think = _f("THINK", think, lambda v: v.strip().lower() in ("1", "true", "yes", "on"))
    return {"tag": os.environ.get(f"SCOUT_OLLAMA_TAG_{key}", tag), "vendor": vendor,
            "num_ctx": int(os.environ.get(f"SCOUT_OLLAMA_NUM_CTX_{key}", num_ctx)),
            "chars_per_token": chars_per_token, "think": think,
            "think_reserve": _f("THINK_RESERVE", think_reserve, int),
            "temperature": _f("TEMPERATURE", temperature, float),
            "top_p": _f("TOP_P", top_p, float), "top_k": _f("TOP_K", top_k, int),
            # a reasoning LEVEL for models that take one (gpt-oss: low / medium / high); sent as the
            # `think` value in place of the boolean; part of the settings key
            "think_level": _f("THINK_LEVEL", think_level, str),
            # text prepended to Scout's system prompt for a model whose reasoning is triggered by its
            # own system prompt (the Mistral models); part of the settings key as a hash
            "system_prefix": system_prefix,
            # False for a model the server has no reasoning switch for: it rejects `think: true`
            # ("does not support thinking") and the model reasons from its system prompt alone
            # (system_prefix), with the server still returning the trace apart from the answer.
            # The request then carries no `think` field at all. Not in the settings key: it says how
            # the request is spelled, and `thinking` + `system_prefix` already say the arm reasons.
            "think_switch": think_switch,
            # how long the client waits for ONE answer (seconds). Not a model setting and not in the
            # settings key: a longer wait changes which calls get an answer, never the answer. Sized
            # to the arm's measured speed (Magistral needed 1,800 on this box, 2026-12-19). Env:
            # SCOUT_OLLAMA_CALL_TIMEOUT_<KEY>.
            "call_timeout_s": _f("CALL_TIMEOUT", call_timeout_s, float)}


# Mistral's published system prompt for the Ministral 3 reasoning models, verbatim from
# SYSTEM_PROMPT.txt in mistralai/Ministral-3-14B-Reasoning-2512 (read 2026-12-21). The model card says
# to use it together with one's own system prompt; it is what makes the model open a [THINK] block.
# Scout's prompts replace the system prompt, and without this text Magistral, the Mistral model
# before this one, never reasoned (found 2026-11-02: every stored answer had an empty trace).
# Public vendor text, not Scout methodology.
MINISTRAL_SYSTEM = (
    '# HOW YOU SHOULD THINK AND ANSWER\n\nFirst draft your thinking process (inner monologue) until you '
    'arrive at a response. Format your response using Markdown, and use LaTeX for any mathematical '
    'equations. Write both your thoughts and the response in the same language as the input.\n\nYour '
    'thinking process must follow the template below:[THINK]Your thoughts or/and draft, like working '
    'through an exercise on scratch paper. Be as casual and as long as you want until you are confident '
    'to generate the response to the user.[/THINK]Here, provide a self-contained response.')

# Arms retired from the nightly rotation keep their history: the scorecard reads their rows under the
# settings they last ran with (2026-11-02: Nemotron 3 Nano 4B retired, Bolt E4B is NVIDIA's edge arm).
RETIRED_OLLAMA = {
    "ollama_nemotron": {"tag": "nemotron-3-nano:4b-q8_0", "num_ctx": 49152, "thinking": False, "vendor": "NVIDIA"},
    # Retired 2026-12-21, when a newer model of the same vendor took each lane (Uroš: "using old models
    # is not simulating real world"). Each entry is the arm's last settings key, as its stored rows
    # carry it: Magistral Small 1.2 24B with Mistral's reasoning prompt (the hash) at 0.7 / 0.95, and
    # Nemotron 3 Nano 30B at 0.6 / 0.95.
    "ollama": {"tag": "magistral:24b", "num_ctx": 49152, "thinking": True, "vendor": "Mistral AI",
               "sampling": {"temperature": 0.7, "top_p": 0.95, "top_k": None, "think_reserve": 2048},
               "system_prefix": "b463543743eb"},
    "ollama_nano30b": {"tag": "hf.co/unsloth/Nemotron-3-Nano-30B-A3B-GGUF:IQ4_XS", "num_ctx": 49152,
                       "thinking": True, "vendor": "NVIDIA",
                       "sampling": {"temperature": 0.6, "top_p": 0.95, "top_k": None, "think_reserve": 8192}},
}

OLLAMA_MODELS = {
    # Defaults are the LANE's settings (2026-11-02): the period filter compares stored results with
    # these from any process (the nightly read-out, the 1st/15th check-in Action, the canary), so a
    # value that only lives in ~/scout-replay/env would set every real result aside as history.
    # Mistral lane: Ministral 3 14B Reasoning (Dec 2025) since 2026-12-21. It is the newest Mistral
    # model this 24 GB box can hold: everything Mistral released in 2026 is 95B parameters or more.
    # Mistral's own Q4_K_M GGUF, 8.2 GB. Its card: the published system prompt alongside one's own
    # (MINISTRAL_SYSTEM), temperature 1 "for most environments", and its code samples use top_p 0.95.
    # Budget 8192 like the other arms. It took the lane from Magistral Small 1.2 24B (RETIRED_OLLAMA
    # "ollama"), which wrote about 6 tokens a second here and answered six calls a night.
    # Measured 2026-12-21 on this box: the server has no reasoning switch for this GGUF (`think:
    # true` is refused) and the model reasons from the published prompt alone, the trace returned
    # apart from the answer; without that prompt it answers at once with no trace (think_switch).
    # It writes about 12 tokens a second, so one answer gets the wait Magistral had.
    "ollama_ministral": _arm("MINISTRAL", "hf.co/mistralai/Ministral-3-14B-Reasoning-2512-GGUF:Q4_K_M",
                             "Mistral AI", think=True, think_reserve=8192, temperature=1.0, top_p=0.95,
                             system_prefix=MINISTRAL_SYSTEM, think_switch=False, call_timeout_s=1800.0),
    # NVIDIA Nemotron 3 Nano 4B ran as the NVIDIA arm 2026-09-30 to 2026-11-02 (reasoning off; the
    # 30B MoE builds, 23-25 GB at Q4, cannot sit fully on a 24 GB box) and is RETIRED in favour of
    # Bolt E4B below (Uroš, 11/2); its 1,117 results stay as history (RETIRED_OLLAMA).
    # Gemma 4 26B is a 26B/4B-active MoE; the QAT build is 16 GB, Magistral's footprint.
    "ollama_gemma4": _arm("GEMMA4", "gemma4:26b-a4b-it-qat", "Google", num_ctx=32768,     # 48k KV spilled off the GPU (9/30)
                          think=True, think_reserve=8192, temperature=1.0, top_p=0.95, top_k=64),
    # OpenAI gpt-oss 20B (21B total, 3.6B active, MXFP4, 13.8 GB; added 2026-11-02, Uroš: "the
    # absolute top that fits"). Reasoning is native and levelled; "medium" is OpenAI's default and
    # what the Ollama template assumes. Temperature 1 is the model's own parameter file; no top_p.
    # Its cache is small (sliding-window attention on half the layers), so 49152 fits in 24 GB.
    "ollama_gptoss": _arm("GPTOSS", "gpt-oss:20b", "OpenAI", think=True, think_reserve=8192,
                          temperature=1.0, think_level="medium"),
    # NVIDIA Nemotron 3.5 Bolt E4B (8B total, 4B effective, Gemma-4-E4B architecture, released
    # 2026-10-23; q8_0 9.8 GB; 64k window): NVIDIA's current edge model and the Nano 4B's successor
    # (its card: MultiChallenge 53 vs 35). Added 2026-11-02 with the Ollama 0.40.13 upgrade (0.34.4
    # refused the pull). Reasoning on; the card and the model's own parameter file say temperature
    # 1.0, top_p 0.95, top_k 64. Smoke 11/2: 10 of 10 answered and parsed, 27 s to 196 s a call.
    "ollama_bolt": _arm("BOLT", "nemotron-3.5-bolt:e4b-q8_0", "NVIDIA", think=True, think_reserve=8192,
                        temperature=1.0, top_p=0.95, top_k=64),
    # NVIDIA 30B lane: Nemotron 3.5 Lightning 30B-A3B (released 2026-08-11) since 2026-12-21, the
    # successor to the Nemotron 3 Nano 30B that ran here (RETIRED_OLLAMA "ollama_nano30b") and the
    # peer to Gemma 4 26B-A4B. Ollama's own GGUF build is 25 GB; this is bartowski's IQ4_XS GGUF,
    # 18.9 GB, which fits once macOS lets the GPU take 21 GB (`iogpu.wired_limit_mb=21504`, set at
    # every restart by a root boot job since 2026-12-20). NVIDIA's card: reasoning on by default,
    # temperature 1.0, top_p 0.95; budget 8192 like the other arms.
    "ollama_lightning": _arm("LIGHTNING", "hf.co/bartowski/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF:IQ4_XS",
                             "NVIDIA", think=True, think_reserve=8192, temperature=1.0, top_p=0.95),
}
BACKENDS = ("apple_ondevice", *OLLAMA_MODELS, "anthropic")
LOCAL_BACKENDS = ("apple_ondevice", *OLLAMA_MODELS)

# Apple's on-device model left the nightly comparison on 2026-12-21 (Uroš: every local model
# reasons; one that does not makes no sense here). It has no reasoning setting: `fm respond`,
# `fm serve` and `fm chat` on macOS 27.2.1 list none, and none of its 121 December answers carries
# a trace. Its 8,192-token window also refused 1,343 of its 1,490 December calls. Its results stay
# in the store as history and the backend below still runs by hand. The lane (~/scout-replay/run.sh),
# the nightly read-out and the canary read this flag. Look again when macOS ships a model with a
# reasoning setting.
APPLE_ARM_LIVE = False

# The tool loop runs an arm under the arm's own settings since 2026-12-21: its sampling, its
# reasoning level and its system prompt, exactly as a direct call does. Before that the loop sent
# temperature 0 and a plain on/off for reasoning to every arm, while each stored row carried the
# arm's settings as if they had applied. A tool-loop row is in the current period only with this
# mark; the rows written before it are history.
LOOP_SETTINGS = "arm"


def is_ollama(backend: str) -> bool:
    return backend in OLLAMA_MODELS


def ollama_cfg(backend: str) -> dict:
    return OLLAMA_MODELS[backend]


def call_timeout(backend: str) -> float:
    """Seconds the client waits for one answer from this arm (the arm's own, 900 unless it says so)."""
    return float(ollama_cfg(backend).get("call_timeout_s") or 900.0)


def think_field(backend: str, value=None) -> dict:
    """The `think` part of a chat request for this arm: its reasoning level or on/off, or `value`
    when given (a continuation turns reasoning down). Empty for an arm the server has no switch for."""
    cfg = ollama_cfg(backend)
    if not cfg.get("think_switch", True):
        return {}
    if value is None:
        value = cfg["think_level"] if (cfg["think"] and cfg["think_level"]) else cfg["think"]
    return {"think": value}


# Every chat request says `truncate: false`. Without it the server cuts a prompt that is larger than
# the window down to half the window and answers anyway, with a warning in its own log only. Found
# 2026-12-21: the exact token count is itself a chat call, so on an oversized prompt it came back as
# the CUT size, the fit check passed, and the call ran on half its prompt and was stored as an
# answer (4 rows, all Ask Scout answers of 32k to 54k tokens: Gemma 12/18 and 12/21, gpt-oss and
# Bolt 12/21). With the field the server refuses with the real size, and the call is recorded as
# larger than the window.
NO_TRUNCATE = {"truncate": False}
_OVERFLOW_RE = re.compile(r"\((\d+) tokens\) exceeds the available context size")


def context_overflow(status_code: int, text: str) -> int | None:
    """The prompt's real size when the server refused it as larger than the window, else None
    (0 when it refused without naming a size)."""
    if status_code == 200 or "exceeds the available context size" not in (text or ""):
        return None
    m = _OVERFLOW_RE.search(text)
    return int(m.group(1)) if m else 0


def answered_on_cut_prompt(result: dict) -> bool:
    """True for a stored answer the server produced from a cut prompt (see NO_TRUNCATE): the counted
    prompt is exactly the server's cut size, half the window plus the few tokens it keeps, while the
    character estimate says the prompt was larger."""
    if result.get("status") != "ok":
        return False
    ctx = (result.get("backend_version") or {}).get("num_ctx")
    obs, est = result.get("observed_token_count"), result.get("est_tokens_in")
    if not (ctx and obs and est):
        return False
    return ctx // 2 <= obs <= ctx // 2 + 16 and est > obs * 1.15

# The OpenRouter study (scout/orstudy.py) is the only caller. The two pinned hosted arms that also
# lived here were retired 2026-11-13: the study covers the same models on the same calls.
OPENROUTER_URL = os.environ.get("SCOUT_OPENROUTER_URL", "https://openrouter.ai/api/v1")

APPLE_CONTEXT = 8192
# The bridge counts prompt tokens exactly, but the session transcript the model keeps (system +
# user + its own output, plus schema framing) ran past the window on a prompt the count said fit
# (2026-09-30, an ask_verify call: the bridge then shut down and took the arm with it). Keep a
# margin below the window on top of the role's output reserve.
APPLE_SAFETY_MARGIN = int(os.environ.get("SCOUT_APPLE_SAFETY_MARGIN", "1024"))
FM_URL = os.environ.get("SCOUT_FM_URL", "http://127.0.0.1:18765")
OLLAMA_URL = os.environ.get("SCOUT_OLLAMA_URL", "http://127.0.0.1:11435")
try:
    # Under the unit-test runner the local model servers are unreachable by default (2026-11-13: a full
    # suite run while the night lane had Ollama up sat on the live server for minutes; with the server
    # down the same tests fail fast, which is what they were written against). A test that wants a
    # server patches these or fakes httpx.
    from .selfserve import _under_test_runner as _utr
    if _utr():
        FM_URL = os.environ.get("SCOUT_FM_URL", "http://127.0.0.1:9")
        OLLAMA_URL = os.environ.get("SCOUT_OLLAMA_URL", "http://127.0.0.1:9")
except Exception:
    pass
DEFAULT_OLLAMA = "ollama_ministral"                    # the arm a call without a backend name means
OLLAMA_TAG = OLLAMA_MODELS[DEFAULT_OLLAMA]["tag"]      # legacy aliases; arms read ollama_cfg
OLLAMA_NUM_CTX = OLLAMA_MODELS[DEFAULT_OLLAMA]["num_ctx"]
OLLAMA_THINK_RESERVE = 2048
OLLAMA_SEED = 7
OLLAMA_CHARS_PER_TOKEN = 3.0
FIT_MARGIN = 256            # tokens kept free below num_ctx (chat framing, estimate noise)
MIN_THINK_BUDGET = 512      # a reasoning arm skips a call that leaves less room than this to reason
ESTIMATE_SLACK = 1.15       # the chars/3 estimate ran 0.78 to 1.12 of the server's count (11/2 smoke)
_count_cache: dict = {}
_EXACT_FIELDS = ("system", "user", "result.text")


class UnknownBackend(ValueError):
    pass


# --- prompt assembly --------------------------------------------------------------------------------
def exact_prompt(record: dict) -> tuple[str, str]:
    """(system, user) for an exact replay: byte-identical to what the live model saw."""
    sysd = record.get("system") or {}
    system = sysd.get("text") if sysd.get("kind") == "string" else (sysd.get("append") or "")
    return system or "", record.get("user") or ""


def frozen_prompt(record: dict) -> tuple[str, str]:
    """Judgment-only control for a tools-on record: the Scout instruction (system.append) + the
    captured user prompt + the recorded tool calls/results inlined in order, tools off."""
    system, user = exact_prompt(record)
    rows = record.get("transcript") or []
    parts = []
    for r in rows:
        if r.get("kind") == "tool_use":
            parts.append(f"[tool_use {r.get('name')}] {json.dumps(r.get('input'), ensure_ascii=False)}")
        elif r.get("kind") == "tool_result":
            parts.append(f"[tool_result {r.get('tool_use_id')}]\n{r.get('content') or ''}")
    frame = ("\n\nYou have NO tools in this replay. The tool calls and results below were observed "
             "during the original run; treat them as your only evidence and answer in the same "
             "output format.")
    return system + frame, user + "\n\nOBSERVED TOOL ACTIVITY:\n" + "\n\n".join(parts)


def _truncated_exact(record: dict) -> bool:
    return any(t.split("[")[0] in _EXACT_FIELDS or t in _EXACT_FIELDS for t in record.get("truncated") or [])


# --- token fit ---------------------------------------------------------------------------------------
def fm_count_tokens(system: str, user: str) -> int | None:
    """Exact on-device token count via `fm count-tokens` (equals prompt_tokens). None on failure."""
    try:
        out = subprocess.run(["fm", "count-tokens", "-q", "-i", system, "--text", user],
                             capture_output=True, text=True, timeout=60)
        m = re.search(r"(\d+)\s*$", out.stdout.strip())
        return int(m.group(1)) if m else None
    except Exception as e:
        print(f"[replay] fm count-tokens failed ({type(e).__name__}: {e})", file=sys.stderr)
        return None


def fits(record: dict, backend: str, system: str, user: str) -> tuple[bool, str | None, int | None]:
    """(fits, reason, observed_token_count)."""
    reserve = rolespecs.output_reserve(record.get("role"))
    if backend == "apple_ondevice":
        n = fm_count_tokens(system, user)
        if n is None:
            return False, "token_count_failed", None
        limit = APPLE_CONTEXT - APPLE_SAFETY_MARGIN
        return (n + reserve <= limit), ("context_exceeded" if n + reserve > limit else None), n
    if is_ollama(backend):
        budget, n, _how = ollama_budget(backend, record.get("role"), system, user)
        return budget is not None, (None if budget is not None else "context_exceeded"), n
    return True, None, None


def ollama_count_tokens(backend: str, system: str, user: str) -> int | None:
    """Exact prompt token count from the server: a one-token chat call, reasoning off, no schema
    (this Ollama build has no tokenize endpoint, and num_predict 0 means unlimited). The prompt
    stays in the server's cache, so the real call that follows re-uses the evaluation. None when
    the server does not answer."""
    cfg = ollama_cfg(backend)
    key = (backend, cfg["tag"], hash(system), hash(user))
    if key in _count_cache:
        return _count_cache[key]
    body = {"model": cfg["tag"], "stream": False, "think": False, "keep_alive": "20m", **NO_TRUNCATE,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"num_ctx": cfg["num_ctx"], "num_predict": 1, "temperature": 0}}
    n = None
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/chat", json=body, timeout=600)
        if r.status_code == 200:
            n = r.json().get("prompt_eval_count")
        else:
            over = context_overflow(r.status_code, r.text)
            if over is not None:           # larger than the window: the refusal names the real size
                n = over or cfg["num_ctx"] + 1
    except Exception as e:
        print(f"[replay] token count failed ({type(e).__name__}: {e})", file=sys.stderr)
    _count_cache[key] = n
    return n


def ollama_budget(backend: str, role: str | None, system: str, user: str) -> tuple[int | None, int, str]:
    """(reasoning budget for this call, or None when it cannot run; prompt tokens; how counted).
    The budget adapts to the room the prompt leaves instead of excluding the call (2026-11-02,
    Uroš: no exclusions, September cost two months): a prompt that leaves the role's answer reserve
    plus MIN_THINK_BUDGET runs, with a smaller budget when it must, and the continuation rescues an
    overrun. The common case needs no count (the estimate, with slack, leaves the full reserve);
    a borderline prompt is counted exactly on the server."""
    cfg = ollama_cfg(backend)
    reserve = rolespecs.output_reserve(role)
    est = int(len(system + user) / cfg["chars_per_token"])
    if est * ESTIMATE_SLACK + reserve + FIT_MARGIN + cfg["think_reserve"] <= cfg["num_ctx"]:
        return cfg["think_reserve"], est, "estimate"
    n = ollama_count_tokens(backend, system, user)
    how = "counted"
    if n is None:
        n, how = int(est * ESTIMATE_SLACK), "estimate+slack"
    room = cfg["num_ctx"] - n - reserve - FIT_MARGIN
    if room < (MIN_THINK_BUDGET if cfg["think"] else 0):
        return None, n, how
    return min(cfg["think_reserve"], max(room, 0)), n, how


# --- backends ----------------------------------------------------------------------------------------
def _result(**kw) -> dict:
    base = {"status": "ok", "reason": None, "text": None, "thinking": None, "cost_usd": 0.0,
            "duration_ms": None, "tokens": None, "backend_model": None, "backend_version": None,
            "observed_token_count": None, "schema_enforced": False, "reasoning": None}
    base.update(kw)
    return base


_apple_asset_cache: dict = {}


def apple_asset() -> str:
    """The on-device model `fm` serves as "system", from `fm models` (2026-11-02: after macOS 27.2 the
    line reads "system (AFM 3 Core Advanced)", the 20B sparse model, where the arm had assumed the
    3B "instruct_3b" since 9/28). Recorded in the arm's version so a model change is a new period.
    Falls back to the historical label when fm cannot answer (licence not accepted, older macOS)."""
    if "asset" not in _apple_asset_cache:
        asset = "instruct_3b"
        try:
            out = subprocess.run(["fm", "models"], capture_output=True, text=True, timeout=20).stdout
            m = re.search(r"system\s*\(([^)]+)\)", re.sub(r"\x1b\[[0-9;]*m", "", out))
            if m:
                asset = m.group(1).strip()
        except Exception:
            pass
        _apple_asset_cache["asset"] = asset
    return _apple_asset_cache["asset"]


def apple_version() -> dict:
    try:
        build = subprocess.run(["sw_vers", "-buildVersion"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        build = None
    return {"macos_build": build, "asset": apple_asset(), "guardrails": "default", "use_case": "general",
            "context": APPLE_CONTEXT}


def _apple_cli(system: str, user: str, guardrails: str = "default", timeout: float = 300.0) -> dict:
    """`fm respond` fallback (greedy, no stream). The CLI can set the guardrail level, which the HTTP
    server cannot; it takes no plain JSON schema, so the strict parser does the constraining."""
    cmd = ["fm", "respond", "--no-stream", "-g", "-i", system, "--text", user]
    if guardrails != "default":
        cmd += ["--guardrails", guardrails]
    t0 = time.monotonic()
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return _result(status="error", reason="transport", text=f"{type(e).__name__}: {e}")
    ms = int((time.monotonic() - t0) * 1000)
    text = (out.stdout or "").strip()
    err = (out.stderr or "").strip()
    low = (text + " " + err).lower()
    if out.returncode != 0 or not text or "refused" in low or "guardrail" in low:
        reason = "guardrail" if "guardrail" in low else "refusal" if "refus" in low else "error"
        return _result(status="error", reason=reason, text=(err or text)[:500], duration_ms=ms)
    return _result(text=text, duration_ms=ms)


def _apple(record: dict, system: str, user: str, timeout: float = 180.0) -> dict:
    """HTTP first (schema-constrained); on refusal/guardrail, `fm respond` at default guardrails, then
    permissive. The path that answered is recorded in backend_version.via / guardrails (R3)."""
    r = _apple_http(record, system, user, timeout)
    if r.get("reason") not in ("refusal", "guardrail"):
        r["backend_version"] = {**(r.get("backend_version") or apple_version()), "via": "fm_serve"}
        return r
    first = r
    for level in ("default", "permissive-content-transformations"):
        c = _apple_cli(system, user, level)
        if c.get("status") == "ok":
            c.update(backend_model="SystemLanguageModel", schema_enforced=False, reasoning="unsupported",
                     backend_version={**apple_version(), "via": "fm_respond", "guardrails": level,
                                      "http_reason": first.get("reason")})
            c["observed_token_count"] = fm_count_tokens(system, user)
            return c
    first["backend_version"] = {**(first.get("backend_version") or apple_version()), "via": "fm_serve",
                                "cli_fallback": "refused_at_permissive_too"}
    return first


def _apple_http(record: dict, system: str, user: str, timeout: float = 180.0) -> dict:
    role = record.get("role")
    schema = rolespecs.role_schema(role)
    body = {"model": "system", "stream": False, "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": role or "verdict", "schema": schema}}
    t0 = time.monotonic()
    try:
        r = httpx.post(f"{FM_URL}/v1/chat/completions", json=body, timeout=timeout)
    except Exception as e:
        return _result(status="error", reason="transport", text=f"{type(e).__name__}: {e}",
                       backend_model="SystemLanguageModel", backend_version=apple_version(), reasoning="unsupported")
    ms = int((time.monotonic() - t0) * 1000)
    ver = apple_version()
    if r.status_code != 200:
        msg = ""
        try:
            msg = str((r.json().get("error") or {}).get("message") or "")
        except Exception:
            msg = r.text[:300]
        low = msg.lower()
        reason = ("context_exceeded" if "context" in low and ("exceed" in low or "size" in low)
                  else "guardrail" if "guardrail" in low
                  else "refusal" if "refus" in low
                  else "rate_limited" if "rate" in low and "limit" in low
                  else "error")
        return _result(status="skipped" if reason == "context_exceeded" else "error", reason=reason, text=msg,
                       duration_ms=ms, backend_model="SystemLanguageModel", backend_version=ver,
                       schema_enforced=bool(schema), reasoning="unsupported")
    data = r.json()
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    usage = data.get("usage") or {}
    if msg.get("refusal"):
        return _result(status="error", reason="refusal", text=str(msg.get("refusal")), duration_ms=ms,
                       backend_model="SystemLanguageModel", backend_version=ver, schema_enforced=bool(schema),
                       observed_token_count=usage.get("prompt_tokens"), reasoning="unsupported")
    return _result(text=msg.get("content") or "", duration_ms=ms,
                   tokens={"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens"),
                           "thinking": ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens"))},
                   backend_model="SystemLanguageModel", backend_version=ver, schema_enforced=bool(schema),
                   observed_token_count=usage.get("prompt_tokens"), reasoning="unsupported")


def settings_key(backend: str) -> dict:
    """The settings that define an Ollama arm's period: tag, context, reasoning, vendor and, for an
    arm that samples (temperature above 0 or top_p / top_k set), its sampling and reasoning budget.
    An arm at temperature 0 with no top_p / top_k carries no `sampling` block, so Magistral's key is
    byte-identical to every result it has already written (2026-11-02)."""
    cfg = ollama_cfg(backend)
    key = {"tag": cfg["tag"], "num_ctx": cfg["num_ctx"], "thinking": cfg["think"], "vendor": cfg["vendor"]}
    if cfg["temperature"] or cfg["top_p"] is not None or cfg["top_k"] is not None or cfg["think_level"]:
        key["sampling"] = {"temperature": cfg["temperature"], "top_p": cfg["top_p"], "top_k": cfg["top_k"],
                           "think_reserve": cfg["think_reserve"]}
        if cfg["think_level"]:
            key["sampling"]["think_level"] = cfg["think_level"]
    if cfg.get("system_prefix"):
        import hashlib
        key["system_prefix"] = hashlib.sha256(cfg["system_prefix"].encode()).hexdigest()[:12]
    return key


def is_current_period(result: dict) -> bool:
    """True unless the result is an Ollama arm's and was written under settings other than the
    arm's current ones (a different tag, context, reasoning flag or sampling). The scorecard keeps
    only current-period rows per arm, so a settings change never pools with what came before
    (2026-11-02: the doc said "never pooled" while the window held Magistral's 16k and 48k results,
    and the 9/30 reasoning-on smoke rows, side by side)."""
    backend = result.get("backend")
    if backend in RETIRED_OLLAMA:
        bv = result.get("backend_version") or {}
        if not bv.get("tag"):
            return True
        cur = RETIRED_OLLAMA[backend]
        return all(bv.get(k) == v for k, v in cur.items()) and ("sampling" in cur or "sampling" not in bv)
    if backend not in OLLAMA_MODELS:
        return True
    bv = result.get("backend_version") or {}
    if not bv.get("tag"):                  # no settings on record (fixtures): kept, never dropped unseen
        return True
    if (result.get("mode") or "exact") == "loop" and bv.get("loop_settings") != LOOP_SETTINGS:
        return False                       # a tool-loop row from before the loop ran the arm's own settings
    if answered_on_cut_prompt(result):
        return False                       # the model saw half its prompt; the lane runs the call again
    cur = settings_key(backend)
    return all(bv.get(k) == v for k, v in cur.items()) and ("sampling" in cur or "sampling" not in bv)


def ollama_server_version() -> str | None:
    """The running server's version (provenance only; an engine upgrade is recorded on every result
    but is NOT part of the settings key, or no upgrade could ever happen without resetting every
    arm; 2026-11-02, the 0.34.4 -> 0.40.13 upgrade for Bolt)."""
    try:
        return httpx.get(f"{OLLAMA_URL}/api/version", timeout=10).json().get("version")
    except Exception:
        return None


def ollama_version(backend: str = DEFAULT_OLLAMA) -> dict:
    cfg = ollama_cfg(backend)
    base = settings_key(backend)
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/show", json={"model": cfg["tag"]}, timeout=30).json()
        det = r.get("details") or {}
        return {**base, "digest": (r.get("modelinfo") or {}).get("general.uuid") or r.get("digest"),
                "quant": det.get("quantization_level"), "family": det.get("family"),
                "parameter_size": det.get("parameter_size"), "server": ollama_server_version()}
    except Exception:
        return base


def ollama_resident(backend: str = DEFAULT_OLLAMA) -> dict | None:
    """/api/ps row for the arm's tag (None if not loaded). The arm aborts unless size_vram == size."""
    tag = ollama_cfg(backend)["tag"]
    try:
        for m in (httpx.get(f"{OLLAMA_URL}/api/ps", timeout=15).json().get("models") or []):
            if m.get("name") == tag or m.get("model") == tag:
                return m
    except Exception:
        return None
    return None


def ollama_unload(backend: str = DEFAULT_OLLAMA) -> None:
    try:
        httpx.post(f"{OLLAMA_URL}/api/generate", json={"model": ollama_cfg(backend)["tag"], "keep_alive": 0}, timeout=60)
    except Exception:
        pass


BUDGET_TRACE_LEAD = "My reasoning so far:\n"
BUDGET_NUDGE = ("Your reasoning budget is spent; the trace above is everything you worked out. "
                "Answer now, in the required output format, without further reasoning.")


def _cut_trace(thinking: str) -> str:
    """NVIDIA's budget control ends the trace at the next newline after the budget; we have the trace
    up to the bound, so cut back to its last newline (never below half of it)."""
    cut = thinking.rfind("\n")
    return thinking[:cut] if cut >= len(thinking) // 2 else thinking


def _ollama(record: dict, system: str, user: str, timeout: float | None = None, backend: str = DEFAULT_OLLAMA,
            budget: tuple | None = None) -> dict:
    timeout = timeout or call_timeout(backend)
    role = record.get("role")
    schema = rolespecs.role_schema(role)
    cfg = ollama_cfg(backend)
    reserve = rolespecs.output_reserve(role)
    # num_predict bounds a runaway generation (2026-09-30: Gemma 4 spent 15+ min on one
    # ask_rewrite call): the role's output reserve plus this call's reasoning budget (the arm's
    # reserve, or less when the prompt leaves less room: ollama_budget).
    think_budget, prompt_n, counted = budget or ollama_budget(backend, role, system, user)
    if think_budget is None:
        return _result(status="skipped", reason="context_exceeded", observed_token_count=prompt_n,
                       backend_model=cfg["tag"], backend_version=ollama_version(backend),
                       reasoning="thinking" if cfg["think"] else "none")
    options = {"num_ctx": cfg["num_ctx"], "temperature": cfg["temperature"], "seed": OLLAMA_SEED,
               "num_predict": reserve + think_budget}
    if cfg["top_p"] is not None:
        options["top_p"] = cfg["top_p"]
    if cfg["top_k"] is not None:
        options["top_k"] = cfg["top_k"]
    own_system = system                    # Scout's prompt alone (the continuation of a no-switch arm)
    if cfg.get("system_prefix"):
        system = cfg["system_prefix"] + "\n\n" + system
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    body = {"model": cfg["tag"], "stream": False, **think_field(backend), "keep_alive": "20m",
            **NO_TRUNCATE, "messages": messages, "options": options}
    if schema:
        body["format"] = schema
    reasoning = "thinking" if cfg["think"] else "none"
    ver = ollama_version(backend)
    t0 = time.monotonic()
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/chat", json=body, timeout=timeout)
    except Exception as e:
        return _result(status="error", reason="transport", text=f"{type(e).__name__}: {e}",
                       backend_model=cfg["tag"], backend_version=ver, reasoning=reasoning)
    ms = int((time.monotonic() - t0) * 1000)
    if r.status_code != 200:
        over = context_overflow(r.status_code, r.text)
        if over is not None:               # the count said it fit and the server says it does not
            return _result(status="skipped", reason="context_exceeded", observed_token_count=over or prompt_n,
                           duration_ms=ms, backend_model=cfg["tag"], backend_version=ver, reasoning=reasoning)
        return _result(status="error", reason="error", text=r.text[:500], duration_ms=ms,
                       backend_model=cfg["tag"], backend_version=ver, reasoning=reasoning)
    data = r.json()
    msg = data.get("message") or {}
    content, thinking = msg.get("content") or "", msg.get("thinking")
    done_reason = data.get("done_reason")
    prompt_tokens, out_tokens = data.get("prompt_eval_count"), data.get("eval_count")
    budget_hit = continuation = None
    # Reasoning budget (2026-11-02): the generation bound ran out while the model was reasoning
    # (done_reason "length", no content) or after a long trace left no room for the answer (the
    # smoke's judge call: trace done, JSON cut mid-way). NVIDIA's budget control closes the trace
    # and lets the model answer; Ollama has no budget and treats no trailing assistant message as
    # a prefill, so the trace goes back as the assistant's thinking in its own turn (the renderer
    # puts it in the model's think block), reasoning off, and the model answers under the schema
    # with the role's full output reserve; a partial answer is discarded. One continuation, never a
    # second; its tokens and time are added.
    if cfg["think"] and done_reason == "length" and thinking:
        budget_hit = True
        trace = _cut_trace(thinking)
        # A levelled model (gpt-oss) keeps reasoning with think=False and answered nothing in the
        # 11/2 forced pass; it continues at its lowest level with room for a short trace instead.
        follow_think = "low" if cfg["think_level"] else False
        follow = {**body, **think_field(backend, follow_think),
                  "messages": messages + [{"role": "assistant", "content": "", "thinking": trace},
                                          {"role": "user", "content": BUDGET_NUDGE}],
                  "options": {**options, "num_predict": reserve + (1024 if cfg["think_level"] else 0)}}
        if not cfg.get("think_switch", True):
            # No switch to turn: this arm reasons because its system prompt says so. The continuation
            # goes out without that prompt, the trace as the assistant's own words (its template has
            # no separate place for one), and the model answers at once (measured 2026-12-21).
            follow["messages"] = [{"role": "system", "content": own_system},
                                  messages[1], {"role": "assistant", "content": BUDGET_TRACE_LEAD + trace},
                                  {"role": "user", "content": BUDGET_NUDGE}]
        t1 = time.monotonic()
        try:
            r2 = httpx.post(f"{OLLAMA_URL}/api/chat", json=follow, timeout=timeout)
            ms += int((time.monotonic() - t1) * 1000)
            if r2.status_code == 200:
                d2 = r2.json()
                m2 = d2.get("message") or {}
                content = m2.get("content") or ""
                continuation = "chat_think_off"
                done_reason = d2.get("done_reason")
                out_tokens = (out_tokens or 0) + (d2.get("eval_count") or 0)
            else:
                continuation = f"failed:{r2.status_code}"
        except Exception as e:
            ms += int((time.monotonic() - t1) * 1000)
            continuation = f"failed:{type(e).__name__}"
    elif cfg["think"]:
        budget_hit = False
    # a model that returns no `thinking` field (or thinks inline) still yields its content
    return _result(text=content, thinking=thinking, duration_ms=ms,
                   tokens={"input": prompt_tokens, "output": out_tokens, "thinking": None,
                           "thinking_chars": len(thinking) if thinking else 0},
                   backend_model=cfg["tag"], backend_version=ver, schema_enforced=bool(schema),
                   observed_token_count=prompt_tokens, reasoning=reasoning,
                   done_reason=done_reason, budget_hit=budget_hit, continuation=continuation,
                   think_budget=think_budget, prompt_count=counted)


def _anthropic(record: dict, system: str, user: str, allow_spend: bool) -> dict:
    if not allow_spend:
        return _result(status="skipped", reason="spend_blocked", backend_model=record.get("model"))
    import asyncio
    from claude_agent_sdk import ClaudeAgentOptions
    from scout.generate import _drive
    opts = record.get("options") or {}
    options = ClaudeAgentOptions(model=record.get("model"), system_prompt=system, mcp_servers={},
                                 allowed_tools=[], disallowed_tools=["WebSearch", "WebFetch"],
                                 permission_mode="bypassPermissions",
                                 max_turns=opts.get("max_turns") or config.JUDGE_MAX_TURNS,
                                 max_budget_usd=opts.get("max_budget_usd") or config.JUDGE_MAX_BUDGET_USD)
    t0 = time.monotonic()
    res = asyncio.run(_drive(user, options, record.get("role") or "replay"))
    return _result(text=res.get("text"), cost_usd=res.get("cost_usd") or 0.0,
                   duration_ms=int((time.monotonic() - t0) * 1000), backend_model=record.get("model"),
                   backend_version={"model": record.get("model")}, reasoning="live-default")


def drive_replay(record: dict, backend: str, *, mode: str = "exact", allow_spend: bool = False) -> dict:
    if backend not in BACKENDS:
        raise UnknownBackend(f"unknown backend {backend!r}; choose from {BACKENDS}")
    if _truncated_exact(record):
        return _result(status="skipped", reason="truncated")
    if mode == "frozen":
        system, user = frozen_prompt(record)
    else:
        system, user = exact_prompt(record)
    budget = None
    if is_ollama(backend):
        budget = ollama_budget(backend, record.get("role"), system, user)     # once; _ollama re-uses it
        ok, reason, n = budget[0] is not None, (None if budget[0] is not None else "context_exceeded"), budget[1]
    elif backend in LOCAL_BACKENDS:
        ok, reason, n = fits(record, backend, system, user)
    if backend in LOCAL_BACKENDS:
        if not ok:
            if backend == "apple_ondevice":
                return _result(status="skipped", reason=reason, observed_token_count=n,
                               backend_model="SystemLanguageModel", backend_version=apple_version(),
                               reasoning="unsupported")
            cfg = ollama_cfg(backend)
            return _result(status="skipped", reason=reason, observed_token_count=n,
                           backend_model=cfg["tag"], backend_version=ollama_version(backend),
                           reasoning="thinking" if cfg["think"] else "none")
    if backend == "apple_ondevice":
        return _apple(record, system, user)
    if is_ollama(backend):
        return _ollama(record, system, user, backend=backend, budget=budget)
    return _anthropic(record, system, user, allow_spend)
