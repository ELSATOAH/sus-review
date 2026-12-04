"""Score your review against the AI's, and turn what you miss into your own checklist.

You judge each AI finding (real / false alarm / unsure), because the AI is not ground truth.
Your catches = real findings you marked + real problems you found that the AI did not.
"""
from __future__ import annotations

from collections import Counter
from statistics import median

TOLERANCE = 3  # a mark within this many lines of a finding counts as catching it

CHECKS = {
    "correctness": "Trace one real input through the changed code by hand. Is the result what you expect?",
    "edge-case": "Empty, None/null, missing key, zero, negative, duplicate, huge, unicode: which can reach the changed lines?",
    "error-handling": "When a call here fails, what happens? Look for swallowed exceptions and errors turned into wrong values.",
    "security": "Does outside input reach a query, shell command, file path, HTML or eval without validation?",
    "performance": "Loop inside a loop over the same data? A list lookup inside a loop? One query per item?",
    "concurrency": "What if this runs twice at once, or two processes touch the same file, row or variable?",
    "api-misuse": "Does every library call and argument really exist in the version you use? Check one in the docs.",
    "tests": "Break one changed line on purpose. Does a test fail? If not, the tests don't cover it.",
    "scope": "Did the change touch anything you didn't ask for? Open every file in the list, not just the main one.",
    "maintainability": "Would you understand this in 3 months? Any helper with one caller, or config nobody sets?",
}
STARTER = [
    "Before reading: write down what the change should do and 3 edge cases.",
    "Size check: is the diff about as big as the task? Extra files are a finding.",
    CHECKS["edge-case"],
    CHECKS["error-handling"],
    CHECKS["tests"],
]


def _overlap(mark: dict, finding: dict) -> bool:
    return (
        mark["file"] == finding["file"]
        and mark["line"] - TOLERANCE <= finding["end_line"]
        and finding["line"] - TOLERANCE <= mark["end_line"]
    )


def match(marks: list[dict], findings: list[dict]):
    f2m = {f["id"]: [m["id"] for m in marks if _overlap(m, f)] for f in findings}
    m2f = {m["id"]: [f["id"] for f in findings if _overlap(m, f)] for m in marks}
    return f2m, m2f


def _ratio(a: int, b: int):
    return a / b if b else None


def score(study: dict, findings: list[dict]) -> dict:
    marks = study.get("marks") or []
    judged = study.get("judgments") or {}
    own = study.get("own") or {}
    f2m, m2f = match(marks, findings)
    real = [f for f in findings if judged.get(f["id"]) == "real"]
    caught = [f for f in real if f2m[f["id"]]]
    missed = [f for f in real if not f2m[f["id"]]]
    beat_ai = [m for m in marks if not m2f[m["id"]] and own.get(m["id"]) == "real"]
    good = [m for m in marks if m in beat_ai or any(judged.get(fid) == "real" for fid in m2f[m["id"]])]
    found, total = len(caught) + len(beat_ai), len(real) + len(beat_ai)
    return {
        "found": found,
        "total": total,
        "recall": _ratio(found, total),
        "marks": len(marks),
        "good_marks": len(good),
        "precision": _ratio(len(good), len(marks)),
        "caught": [f["id"] for f in caught],
        "missed": [f["id"] for f in missed],
        "beat_ai": [m["id"] for m in beat_ai],
        "ai_false": [f["id"] for f in findings if judged.get(f["id"]) == "false"],
        "seconds": study.get("seconds"),
        "verdict": study.get("verdict"),
        "risky_ship": study.get("verdict") == "ship" and any(f["severity"] == "high" for f in real),
        "missed_categories": dict(Counter(f["category"] for f in missed)),
    }


def history_entry(review: dict, findings: list[dict], finished: str) -> dict:
    st = review["study"]
    sc = st.get("score") or {}
    by_id = {f["id"]: f for f in findings}
    marks = {m["id"]: m for m in st.get("marks") or []}
    keep = ("category", "severity", "title", "lesson")
    return {
        "finished": finished,
        "repo": review["repo_name"],
        "key": review["key"],
        "mode": st["mode"],
        "drill": bool(review.get("drill")),
        "exercise": (review.get("drill") or {}).get("exercise"),  # built-in drills: least-done goes next
        "lines": review["stats"]["added"] + review["stats"]["removed"],  # to compare speed fairly
        "score": {k: v for k, v in sc.items() if k not in ("caught", "missed", "beat_ai", "ai_false")},
        "missed": [{k: by_id[i][k] for k in keep} for i in sc.get("missed", []) if i in by_id],
        "beat_ai": [{"category": marks[i].get("category"), "note": marks[i].get("note", "")}
                    for i in sc.get("beat_ai", []) if i in marks],
        "ai_false": sum(1 for v in (st.get("judgments") or {}).values() if v == "false"),
    }


def checklist(history: list[dict], recent: int = 30) -> dict:
    """Your most-missed categories, each with a concrete check and your own recent lessons."""
    studies = [h for h in history if h.get("mode") == "study"][-recent:]
    misses = [m for h in studies for m in h.get("missed", [])]
    if not misses:
        return {"personal": False, "items": [{"check": c} for c in STARTER]}
    counts = Counter(m["category"] for m in misses)
    items = []
    for cat, n in counts.most_common(5):
        lessons = [m["lesson"] for m in reversed(misses) if m["category"] == cat and m.get("lesson")]
        items.append({"category": cat, "misses": n, "check": CHECKS.get(cat, ""), "lessons": lessons[:2]})
    return {"personal": True, "items": items}


def _avg(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _median(values):
    values = [v for v in values if v is not None]
    return median(values) if values else None


def _per_100_lines(h: dict):
    seconds, lines = h["score"].get("seconds"), h.get("lines")
    return seconds * 100 / lines if seconds and lines else None


def stats(history: list[dict]) -> dict:
    studies = [h for h in history if h.get("mode") == "study"]
    drills = [h for h in studies if h.get("drill")]
    last, prev = studies[-10:], studies[-20:-10]
    return {
        "studies": len(studies),
        "drills": len(drills),
        "drill_recall_last": _avg(h["score"].get("recall") for h in drills[-10:]),
        "quick": sum(1 for h in history if h.get("mode") == "quick"),
        "recall_last": _avg(h["score"].get("recall") for h in last),
        "recall_prev": _avg(h["score"].get("recall") for h in prev),
        "precision_last": _avg(h["score"].get("precision") for h in last),
        "seconds_last": _median(h["score"].get("seconds") for h in last),
        "seconds_prev": _median(h["score"].get("seconds") for h in prev),
        "per100_last": _median(_per_100_lines(h) for h in last),
        "per100_prev": _median(_per_100_lines(h) for h in prev),
        "beat_ai": sum(len(h.get("beat_ai", [])) for h in studies),
        "ai_false": sum(h.get("ai_false", 0) for h in history),
        "risky_ships": sum(1 for h in studies if h["score"].get("risky_ship")),
    }
