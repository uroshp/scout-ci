"""The models Scout runs, one line each, and the Claude Code binary they need.

This file is data. scripts/model_watch.py rewrites it when Anthropic lists a newer model in a family
Scout uses (Uroš, 2026-12-26: exact names, checked every night, moved without a gate, tests only, the
next morning run confirms the move). By hand: change a line here, then follow the lockstep steps in
CLAUDE.md. config.py reads its defaults from here; nothing else names a current model.
"""
OPUS = "claude-opus-5-6"
SONNET = "claude-sonnet-5-6"
HAIKU = "claude-haiku-5-5"
# The oldest Claude Code binary that runs all three (config.MODEL_MIN_CLI).
MIN_CLI = "2.1.354"
# Every move, oldest first: (when, UTC; family; from; to; SDK pinned with it; "hand" or "auto").
HISTORY = [
    ("2026-12-21T07:50:00", "haiku", "claude-haiku-4-5-20251001", "claude-haiku-5-5", "0.2.200", "hand"),
    ("2026-12-24T21:41:00", "opus", "claude-opus-5-5", "claude-opus-5-6", "0.2.205", "hand"),
    ("2026-12-24T21:41:00", "sonnet", "claude-sonnet-5-5", "claude-sonnet-5-6", "0.2.205", "hand"),
]
