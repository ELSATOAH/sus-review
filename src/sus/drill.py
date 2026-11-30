"""`sus drill`: the AI plants one subtle bug in a real function from your repo; you find it.

Unlike a normal review, the answer is known: the bug's location comes from diffing the original
function against the planted version (not from the AI's claim), so the score is objective.
Your files are never touched: the drill runs in its own throwaway repo under ~/.sus/drills.
"""
from __future__ import annotations

import difflib
import os
import random
import shutil
import textwrap
import time

from . import ai, complexity, gitops
from . import review as rv
from .util import config, home, write_json

KEEP = 20  # old drill folders kept
PLANT_SYSTEM = (
    "You help a developer practise reviewing AI-written code. You plant exactly one subtle, "
    "realistic bug of the kind AI coding assistants make, and otherwise leave the code alone. "
    "Answer with JSON only."
)
PLANT_PROMPT = """Plant exactly ONE subtle bug in the function below, like the ones AI coding assistants make:
off-by-one, wrong comparison, inverted condition, missing edge case (empty, None, zero, negative),
swallowed error, wrong default, wrong variable, mutating an argument, wrong return value.

Rules:
- Change as few lines as possible (one or two). Keep everything else byte-for-byte identical.
- The code must still look plausible and still run. No comments or names that hint at the bug.

Return exactly one JSON object and nothing else:
{"code": "<the whole modified function>", "category": "<one of: {categories}>",
 "title": "<the bug, under 12 words>", "why": "<what goes wrong, with a concrete input>",
 "verify": "<how to spot or confirm it in under a minute>", "lesson": "<the pattern to look for next time>"}

FILE: {path}
```
{code}
```"""


class DrillError(RuntimeError):
    pass


def candidates(repo: str, rng: random.Random, only: str | None = None, max_files: int = 60) -> list:
    """(path, function source, function info) for functions worth a drill: some branching, not huge."""
    listing = gitops.git(repo, "ls-files", "--cached", "--others", "--exclude-standard", "-z")  # + uncommitted
    files = [only] if only else [p for p in dict.fromkeys(listing.split("\0")) if p]
    files = [p for p in files if complexity.supported(p)]
    rng.shuffle(files)
    out = []
    for rel in files[:max_files]:
        path = os.path.join(repo, rel)
        try:
            if os.path.getsize(path) > 300_000:
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                code = f.read()
        except OSError:
            continue
        lines = code.splitlines()
        for fn in complexity.functions(rel, code):
            if fn["ccn"] >= 3 and 6 <= fn["nloc"] <= 60:
                src = textwrap.dedent("\n".join(lines[fn["start"] - 1:fn["end"]])) + "\n"
                out.append((rel, src, fn))
    return out


def changed_lines(original: str, planted: str) -> list[int]:
    """1-based lines of `planted` that differ from `original` (a deletion anchors at the next line)."""
    a, b = original.splitlines(), planted.splitlines()
    out = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        out.extend(range(j1 + 1, j2 + 1) if j2 > j1 else [min(j1 + 1, max(len(b), 1))])
    return sorted(set(out))


def _strip_fence(code: str) -> str:
    code = code.strip("\n")
    if code.startswith("```"):
        code = code.split("\n", 1)[1] if "\n" in code else ""
        code = code.rsplit("```", 1)[0]
    return code.rstrip() + "\n"


def plant(rel: str, src: str, cfg: dict, cwd: str) -> dict:
    prompt = (PLANT_PROMPT.replace("{categories}", ", ".join(ai.CATEGORIES))
              .replace("{path}", rel).replace("{code}", src))
    data = ai._json_object(ai.ask(prompt, cfg, cwd=cwd, system=PLANT_SYSTEM))
    code = data.get("code")
    if not isinstance(code, str) or not code.strip():
        raise DrillError("the AI did not return the modified function")
    code = _strip_fence(code)
    where = changed_lines(src, code)
    if not where:
        raise DrillError("the AI returned the function unchanged")
    if len(where) > 6 or abs(len(code.splitlines()) - len(src.splitlines())) > 4:
        raise DrillError("the AI rewrote too much of the function")
    cat = str(data.get("category", "")).lower()
    return {
        "code": code,
        "finding": {
            "id": "f1", "file": rel, "line": where[0], "end_line": where[-1], "severity": "high",
            "category": cat if cat in ai.CATEGORIES else "correctness",
            "title": str(data.get("title") or "planted bug")[:200], "why": str(data.get("why") or ""),
            "verify": str(data.get("verify") or ""), "lesson": str(data.get("lesson") or ""),
        },
    }


def _prune() -> None:
    root = home() / "drills"
    if not root.exists():
        return
    old = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)[:-KEEP]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)


def create(repo: str, only: str | None = None, seed: int | None = None, attempts: int = 3) -> tuple[str, dict]:
    """Plant a bug and set up a review of it. Returns (drill repo, review)."""
    rng = random.Random(seed)
    pool = candidates(repo, rng, only)
    if not pool:
        raise DrillError("no suitable functions found (need tracked source files with some branching)")
    cfg, last_error, chosen = config(), None, None
    for rel, src, fn in rng.sample(pool, min(attempts, len(pool))):
        try:
            started = time.time()
            chosen = (rel, fn, plant(rel, src, cfg, cwd=repo))
            break
        except (DrillError, ai.AIError) as e:
            last_error = e
    if not chosen:
        raise DrillError(f"could not plant a bug: {last_error}")
    rel, fn, planted = chosen
    _prune()
    drill_id = time.strftime("%Y%m%d-%H%M%S") + f"-{rng.randrange(16**4):04x}"
    drill_repo = str(home() / "drills" / drill_id)
    target = os.path.join(drill_repo, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(planted["code"])
    gitops.init(drill_repo)
    head = gitops.snapshot(drill_repo)
    review = rv.load_or_build(drill_repo, gitops.EMPTY_TREE, head)
    review["repo_name"] = f"drill: {fn['name']} ({os.path.basename(repo)})"
    review["drill"] = {"source_repo": repo, "file": rel, "function": fn["name"]}
    rv.save(review)
    write_json(rv.ai_path(review["key"]), {
        "status": "done", "summary": f"A bug was planted in {fn['name']} from {rel}.",
        "findings": [planted["finding"]], "big_o": [], "seconds": round(time.time() - started, 1),
        "finished": rv.now(),
    })
    return drill_repo, review
