"""Parse `git diff` output into files -> hunks -> lines.

Line entries: {"t": "+"|"-"|" ", "o": old line no, "n": new line no, "s": text}.
Removed lines carry "a": the new-file line where the removal happened, so they can be marked.
"""
from __future__ import annotations

import re

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")


def _unquote(raw: str) -> str:
    # git C-quotes odd paths: "caf\303\251.py" -> café.py
    try:
        return raw[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode("utf-8")
    except (UnicodeError, ValueError):
        return raw.strip('"')


def _path(raw: str) -> str | None:
    raw = raw.rstrip("\r").rstrip("\t")
    if raw == "/dev/null":
        return None
    if raw.startswith('"') and raw.endswith('"'):
        raw = _unquote(raw)
    return raw[2:] if raw[:2] in ("a/", "b/") else raw


def _header_path(rest: str) -> str | None:
    # "a/P b/P" for an unrenamed file; works even when P contains spaces.
    if len(rest) % 2 == 1 and rest.startswith("a/"):
        half = (len(rest) - 1) // 2
        left, right = rest[:half], rest[half + 1:]
        if right.startswith("b/") and left[2:] == right[2:]:
            return left[2:]
    return None


def _new_file(header_rest: str) -> dict:
    path = _header_path(header_rest)
    return {"path": path, "old_path": path, "status": "modified", "binary": False,
            "hunks": [], "added": 0, "removed": 0}


def parse(text: str) -> list[dict]:
    files: list[dict] = []
    f = h = None
    old_left = new_left = old_no = new_no = 0
    for line in text.split("\n"):
        if h is not None and (old_left > 0 or new_left > 0):
            tag, body = line[:1], line[1:]
            if body.endswith("\r"):  # CRLF file
                body = body[:-1]
            if tag == "+":
                h["lines"].append({"t": "+", "o": None, "n": new_no, "s": body})
                new_no += 1
                new_left -= 1
                f["added"] += 1
            elif tag == "-":
                h["lines"].append({"t": "-", "o": old_no, "n": None, "a": new_no, "s": body})
                old_no += 1
                old_left -= 1
                f["removed"] += 1
            elif tag == "\\":
                pass  # "\ No newline at end of file"
            else:  # context line (" x", or "" when a tool stripped the space)
                h["lines"].append({"t": " ", "o": old_no, "n": new_no, "s": body})
                old_no += 1
                new_no += 1
                old_left -= 1
                new_left -= 1
            continue
        if line.startswith("diff --git "):
            f = _new_file(line[len("diff --git "):])
            files.append(f)
            h = None
            continue
        if f is None:
            continue
        m = _HUNK.match(line)
        if m:
            old_no, new_no = int(m.group(1)), int(m.group(3))
            old_left = int(m.group(2)) if m.group(2) is not None else 1
            new_left = int(m.group(4)) if m.group(4) is not None else 1
            h = {"old_start": old_no, "new_start": new_no, "section": m.group(5).strip(), "lines": []}
            f["hunks"].append(h)
        elif line.startswith("--- "):
            f["old_path"] = _path(line[4:])
        elif line.startswith("+++ "):
            f["path"] = _path(line[4:])
        elif line.startswith("new file mode"):
            f["status"] = "added"
        elif line.startswith("deleted file mode"):
            f["status"] = "deleted"
        elif line.startswith("rename from "):
            f["old_path"], f["status"] = _path(line[len("rename from "):]), "renamed"
        elif line.startswith("rename to "):
            f["path"] = _path(line[len("rename to "):])
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            f["binary"] = True
    for f in files:
        if f["status"] == "deleted":
            f["path"] = f["path"] or f["old_path"]
        f["path"] = f["path"] or f["old_path"] or "(unknown)"
        if f["status"] == "added":
            f["old_path"] = None
        else:
            f["old_path"] = f["old_path"] or f["path"]
    return files


def changed_new_lines(f: dict) -> set[int]:
    """New-file line numbers the change touched (added lines + where lines were removed)."""
    out = set()
    for h in f["hunks"]:
        for ln in h["lines"]:
            if ln["t"] == "+":
                out.add(ln["n"])
            elif ln["t"] == "-":
                out.add(ln["a"])
    return out


def annotate(f: dict) -> str:
    """Hunks as text with new-file line numbers, so an AI can cite exact lines."""
    out = []
    for h in f["hunks"]:
        out.append(f"@@ {h['section']}".rstrip())
        for ln in h["lines"]:
            no = "" if ln["t"] == "-" else str(ln["n"])
            out.append(f"{no:>6} {ln['t']} {ln['s']}")
    return "\n".join(out)
