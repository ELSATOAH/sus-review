"""Shared helpers: data folder, config, atomic JSON files, subprocesses."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

# Windows: children of a background (console-less) process would each pop a console window.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEFAULT_CONFIG = {
    "ai_cmd": "",        # custom AI command (prompt on stdin, reply on stdout); empty = claude -p
    "model": "",         # passed to claude as --model; empty = Claude Code's default
    "mode": "study",     # default mode for `sus`: study | quick
    "max_diff_kb": 300,  # diff size sent to the AI; larger diffs are cut per file
    "ai_timeout_s": 900,
    "read_prompts": True,  # show your Claude Code prompts since the last review, and give them to the reviewer
}


def home() -> Path:
    path = Path(os.environ.get("SUS_HOME") or Path.home() / ".sus")
    (path / "reviews").mkdir(parents=True, exist_ok=True)
    return path


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    user = read_json(home() / "config.json", {})
    if isinstance(user, dict):
        cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
    for key in ("ai_cmd", "model", "mode"):
        env = os.environ.get("SUS_" + key.upper())
        if env:
            cfg[key] = env
    return cfg


# Starts sus with the current folder removed from sys.path. `python -m sus` would put the repo
# first, so a repo's own sus.py or json.py would run (on every Claude turn, via the hook).
BOOT = "import sys;sys.path[:]=[p for p in sys.path if p];from sus.cli import main;sys.exit(main(sys.argv[1:]))"


def read_json(path, default=None):
    for attempt in range(20):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return default
        except PermissionError:  # Windows: another process is replacing the file right now
            if attempt == 19:
                raise
            time.sleep(0.05)
    return default


def write_json(path, data, indent=1) -> None:
    """Write atomically so a reader in another process never sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent)
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # Windows: a reader has the file open for a moment
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def run(args, cwd=None, input=None, env=None, timeout=None, shell=False, binary=False) -> subprocess.CompletedProcess:
    # binary=True: raw bytes out, because text mode turns a lone "\r" into a line break.
    text_kw = {} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}
    return subprocess.run(
        args, cwd=cwd, input=input, env=env, timeout=timeout, shell=shell,
        capture_output=True, creationflags=NO_WINDOW, **text_kw,
    )
