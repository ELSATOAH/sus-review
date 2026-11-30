"""The Claude Code Stop hook: after Claude finishes a turn, prepare the AI review in the background."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from .util import BOOT, write_json

MARK = "sus-prep"  # tags our entry so uninstall removes only ours


def settings_path() -> Path:
    path = Path(os.environ.get("SUS_CLAUDE_SETTINGS") or Path.home() / ".claude" / "settings.json")
    return path.resolve() if path.is_symlink() else path  # write through a dotfiles symlink, not over it


def command() -> str:
    # Forward slashes work in both Git Bash and cmd, which Claude Code may use to run hooks.
    # BOOT, not `-m sus`: the hook runs inside the user's repo (see util.BOOT).
    return f'"{sys.executable.replace(os.sep, "/")}" -c "{BOOT}" prep --hook'


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise RuntimeError(f"{path} is not valid JSON ({e}); leaving it alone") from None
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} is not a JSON object; leaving it alone")
    return data


def _ours(entry) -> bool:
    return isinstance(entry, dict) and entry.get("_sus_source") == MARK


def installed() -> bool:
    stop = _load(settings_path()).get("hooks", {}).get("Stop", [])
    return any(_ours(e) for e in stop)


def install() -> Path:
    path = settings_path()
    data = _load(path)
    stop = data.setdefault("hooks", {}).setdefault("Stop", [])
    stop[:] = [e for e in stop if not _ours(e)]  # replace an older install (e.g. a moved Python)
    stop.append({"_sus_source": MARK, "hooks": [{"type": "command", "command": command(), "timeout": 20}]})
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".sus-backup"))
    write_json(path, data, indent=2)
    return path


def uninstall() -> bool:
    path = settings_path()
    data = _load(path)
    hooks = data.get("hooks", {})
    stop = hooks.get("Stop", [])
    kept = [e for e in stop if not _ours(e)]
    if len(kept) == len(stop):
        return False
    if kept:
        hooks["Stop"] = kept
    else:
        hooks.pop("Stop", None)
    if not hooks:
        data.pop("hooks", None)
    shutil.copyfile(path, path.with_name(path.name + ".sus-backup"))
    write_json(path, data, indent=2)
    return True
