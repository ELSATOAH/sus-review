"""Complexity of the functions a change touches, via lizard (about 20 languages).

Numbers are structural, not big-O: CCN (cyclomatic complexity) counts independent paths
through a function, which is also the minimum number of tests to cover every branch.
"""
from __future__ import annotations

import lizard

from .diffparse import changed_new_lines

# metric: (watch, high). CCN 15 is lizard's own warning line.
LIMITS = {"ccn": (10, 15), "nloc": (40, 80), "params": (5, 7), "depth": (4, 6)}
JUMP = 5  # CCN growth inside one change that deserves a look on its own
RANK = {"ok": 0, "watch": 1, "high": 2}
_analyzer = None


def supported(path: str | None) -> bool:
    return bool(path) and lizard.get_reader_for(path) is not None


def functions(path: str | None, code: str | None) -> list[dict]:
    global _analyzer
    if not code or not supported(path):
        return []
    if _analyzer is None:
        _analyzer = lizard.FileAnalyzer(lizard.get_extensions(["nd"]))  # nd = nesting depth
    try:
        info = _analyzer.analyze_source_code(path, code)
    except Exception:  # lizard can trip on unusual syntax; complexity is best-effort
        return []
    return [
        {
            "name": fn.name, "long_name": fn.long_name, "start": fn.start_line, "end": fn.end_line,
            "ccn": fn.cyclomatic_complexity, "nloc": fn.nloc, "params": fn.parameter_count,
            "depth": getattr(fn, "max_nesting_depth", 0) or 0,
        }
        for fn in info.function_list
    ]


def flags(e: dict) -> list[dict]:
    out = []

    def check(metric, value, text):
        watch, high = LIMITS[metric]
        if value >= high:
            out.append({"level": "high", "text": text})
        elif value >= watch:
            out.append({"level": "watch", "text": text})

    check("ccn", e["ccn"], f"CCN {e['ccn']}: {e['ccn']} paths to test")
    check("nloc", e["nloc"], f"{e['nloc']} lines of code")
    check("params", e["params"], f"{e['params']} parameters")
    check("depth", e["depth"], f"nested {e['depth']} levels deep")
    if e.get("old_ccn") is not None and e["ccn"] - e["old_ccn"] >= JUMP:
        out.append({"level": "watch", "text": f"CCN grew {e['old_ccn']} -> {e['ccn']} in this change"})
    return out


def for_change(files: list[dict], read_old, read_new) -> list[dict]:
    """Touched functions in the new code, with before/after CCN and flags, worst first."""
    out = []
    for f in files:
        if f["binary"] or f["status"] == "deleted" or not supported(f["path"]):
            continue
        touched = changed_new_lines(f)
        if not touched:
            continue
        new_fns = functions(f["path"], read_new(f["path"]))
        if not new_fns:
            continue
        old_fns = functions(f["old_path"], read_old(f["old_path"])) if f["old_path"] else []
        by_long = {fn["long_name"]: fn for fn in old_fns}
        by_name: dict = {}
        for fn in old_fns:
            by_name.setdefault(fn["name"], fn)
        for fn in new_fns:
            if not any(fn["start"] <= n <= fn["end"] for n in touched):
                continue
            old = by_long.get(fn["long_name"]) or by_name.get(fn["name"])
            e = {**fn, "file": f["path"], "old_ccn": old["ccn"] if old else None, "is_new": old is None}
            e["flags"] = flags(e)
            e["level"] = max((fl["level"] for fl in e["flags"]), key=RANK.get, default="ok")
            out.append(e)
    out.sort(key=lambda e: (-RANK[e["level"]], -e["ccn"], e["file"], e["start"]))
    return out
