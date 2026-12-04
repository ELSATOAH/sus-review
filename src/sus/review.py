"""A review: one change (base tree -> head tree), its complexity, AI findings and your study record.

Stored in ~/.sus/reviews/<key>.json (written by the UI) and <key>.ai.json (written by the AI run),
two files so a background AI run and the browser never overwrite each other.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

from . import ai, complexity, diffparse, gitops, intent
from .util import BOOT, NO_WINDOW, config, home, read_json, write_json

VERSION = 1
KEEP_DAYS = 30  # review files untouched this long are deleted


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def repo_id(repo: str) -> str:
    return hashlib.sha1(os.path.normcase(os.path.abspath(repo)).encode("utf-8")).hexdigest()[:10]


def key_for(repo: str, base: str, head: str) -> str:
    return f"{repo_id(repo)}-{base[:12]}-{head[:12]}"


def review_path(key: str):
    return home() / "reviews" / f"{key}.json"


def ai_path(key: str):
    return home() / "reviews" / f"{key}.ai.json"


def _asked(repo: str, base: str) -> list[dict]:
    """Your Claude Code prompts since the last review, when this change starts at that review."""
    if not config()["read_prompts"] or base != gitops.baseline(repo):
        return []  # --since/--all/drills: the prompts since the last review don't describe this change
    since = gitops.baseline_time(repo)
    return intent.prompts(repo, since) if since else []


def build(repo: str, base: str, head: str) -> dict:
    files = diffparse.parse(gitops.diff(repo, base, head))
    cx = complexity.for_change(
        files, lambda p: gitops.show(repo, base, p), lambda p: gitops.show(repo, head, p)
    )
    return {
        "version": VERSION, "key": key_for(repo, base, head), "repo": repo,
        "repo_name": os.path.basename(repo), "base": base, "head": head, "created": now(),
        "files": files, "complexity": cx, "intent": _asked(repo, base),
        "stats": {
            "files": len(files),
            "added": sum(f["added"] for f in files),
            "removed": sum(f["removed"] for f in files),
        },
        "study": None,
    }


def load_or_build(repo: str, base: str, head: str) -> dict:
    path = review_path(key_for(repo, base, head))
    review = read_json(path)
    if isinstance(review, dict) and review.get("version") == VERSION:
        return review
    prune()
    review = build(repo, base, head)
    write_json(path, review)
    return review


def prune(days: int = KEEP_DAYS) -> None:
    """Delete old review files: each holds a copy of a diff. Scores live on in history.jsonl."""
    cutoff = time.time() - days * 86400
    for p in (home() / "reviews").iterdir():
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass


def save(review: dict) -> None:
    write_json(review_path(review["key"]), review)


def _stale_after() -> int:
    return int(config().get("ai_timeout_s") or 900) + 120  # older than this = crashed or killed


def ai_state(key: str) -> dict | None:
    state = read_json(ai_path(key))
    if not isinstance(state, dict):
        return None
    if state.get("status") == "running" and time.time() - state.get("started", 0) > _stale_after():
        return {"status": "error", "error": "the background AI review stopped without finishing"}
    return state


def _lock_path(key: str):
    return home() / "reviews" / f"{key}.lock"


def _acquire(key: str) -> bool:
    """Become the only process running the AI for this change (atomic create of a lock file)."""
    path = _lock_path(key)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(path)
            except OSError:
                continue  # released just now: try again
            if age < _stale_after():
                return False
            # shortcut: a crashed run's lock is broken by age; two processes breaking the same
            # stale lock in the same instant could both run. Rare enough; both results are valid.
            try:
                os.unlink(path)
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    return False


def run_ai(repo: str, base: str, head: str, review: dict | None = None) -> dict:
    """Run the AI review now (blocking) and store it. Reuses a finished or running one."""
    key = key_for(repo, base, head)
    current = ai_state(key)
    if current and current.get("status") in ("done", "running"):
        return current
    review = review or load_or_build(repo, base, head)
    if not _acquire(key):
        return ai_state(key) or {"status": "running"}
    try:
        current = ai_state(key)  # re-check under the lock: another run may have just finished
        if current and current.get("status") == "done":
            return current
        return _run_locked(repo, base, head, review, key)
    finally:
        try:
            os.unlink(_lock_path(key))
        except OSError:
            pass


def _run_locked(repo: str, base: str, head: str, review: dict, key: str) -> dict:
    started = time.time()
    write_json(ai_path(key), {"status": "running", "pid": os.getpid(), "started": started})
    state = {"status": "error", "error": "the AI review was interrupted"}
    try:
        if not review["files"]:
            state = {"status": "done", "summary": "No changes.", "findings": [], "big_o": [], "seconds": 0}
        else:
            cfg = config()
            files = review["files"]
            wide = gitops.diff(repo, base, head, function_context=True)
            if len(wide.encode("utf-8")) <= cfg["max_diff_kb"] * 1024:
                files = diffparse.parse(wide)  # whole functions give the reviewer real context
            prompt = ai.build_prompt(review, files, cfg["max_diff_kb"])
            result = ai.parse(ai.ask(prompt, cfg, cwd=repo), review["files"])
            state = {"status": "done", **result, "seconds": round(time.time() - started, 1), "finished": now()}
    except (ai.AIError, gitops.GitError) as e:
        state = {"status": "error", "error": str(e)}
    except Exception as e:
        state = {"status": "error", "error": f"{type(e).__name__}: {e}"}
    finally:  # even on Ctrl+C: never leave a review stuck on "running"
        write_json(ai_path(key), state)
    return state


def spawn_ai(repo: str, base: str, head: str) -> None:
    """Start the AI review in a detached background process that outlives this one."""
    log_path = home() / "prep.log"
    if log_path.exists() and log_path.stat().st_size > 1_000_000:
        log_path.unlink()
    args = [sys.executable, "-c", BOOT, "prep", "--repo", repo, "--base", base, "--head", head]
    with open(log_path, "a", encoding="utf-8") as log:
        kw = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": str(home())}
        if os.name == "nt":
            flags = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:  # escape the caller's job object (Claude Code may kill it when the hook ends)
                subprocess.Popen(args, creationflags=flags | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB
                return
            except OSError:
                subprocess.Popen(args, creationflags=flags, **kw)
        else:
            subprocess.Popen(args, start_new_session=True, **kw)


def record(entry: dict) -> None:
    """Append one finished review to the history that stats and your checklist are built from."""
    with open(home() / "history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def history() -> list[dict]:
    out = []
    try:
        with open(home() / "history.jsonl", encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # a torn last line after a crash must not hide the rest
    except FileNotFoundError:
        pass
    return out
