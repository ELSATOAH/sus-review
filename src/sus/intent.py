"""What you asked your AI for: your prompts from Claude Code's session files (best-effort).

Only prompts typed in a session whose folder is inside the repo, after your last review.
Claude Code keeps sessions in ~/.claude/projects/<folder path with non-alphanumerics as dashes>/*.jsonl.
"""
from __future__ import annotations

import glob
import json
import os
import re
from datetime import datetime

MAX_PROMPTS, MAX_CHARS = 10, 2000
SKIP = ("<command-", "<local-command-", "[Request interrupted")  # slash commands, their output, Esc


def _projects_dir() -> str:
    root = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(root, "projects")


def _inside(path: str, repo: str) -> bool:
    a, b = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(repo))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:  # different drives
        return False


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return ""  # a tool result is not something you typed
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def _time(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def prompts(repo: str, since: float) -> list[dict]:
    """Your prompts to Claude Code in this repo after `since` (unix seconds), oldest first."""
    found = []
    try:
        slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(repo))
        # slug* also matches subfolders (and siblings like repo-old: the cwd check drops those)
        for folder in glob.glob(os.path.join(glob.escape(_projects_dir()), glob.escape(slug) + "*")):
            for path in glob.glob(os.path.join(glob.escape(folder), "*.jsonl")):
                if os.path.getmtime(path) >= since:
                    found += _read(path, repo, since)
    except Exception:  # someone else's file format: never let it break a review
        return []
    found.sort(key=lambda p: p["time"])
    return found[-MAX_PROMPTS:]


def _read(path: str, repo: str, since: float) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"user"' not in line:  # cheap skip before parsing: most lines are tool traffic
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict) or e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
                continue
            text = _text((e.get("message") or {}).get("content")).strip()
            when = _time(e.get("timestamp"))
            if not text or text.startswith(SKIP) or when is None or when < since:
                continue
            cwd = e.get("cwd")
            if isinstance(cwd, str) and cwd and _inside(cwd, repo):  # "" would mean *our* cwd
                out.append({"time": when, "text": text[:MAX_CHARS] + (" [...]" if len(text) > MAX_CHARS else "")})
    return out
