"""`sus drill`: the AI plants one subtle bug in a real function from your repo; you find it.
`sus drill --builtin` does the same with a hand-written exercise, offline.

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
from collections import Counter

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


def original_text(original: str, planted: str) -> str:
    """The original lines around the planted change, for the reveal ("" if lines were only added)."""
    a = original.splitlines()
    ops = [op for op in difflib.SequenceMatcher(None, a, planted.splitlines(), autojunk=False).get_opcodes()
           if op[0] != "equal"]
    return "\n".join(a[ops[0][1]:ops[-1][2]]) if ops else ""


def _finding(rel: str, src: str, planted: str, data: dict) -> dict:
    where = changed_lines(src, planted)
    cat = str(data.get("category", "")).lower()
    return {
        "id": "f1", "file": rel, "line": where[0], "end_line": where[-1], "severity": "high",
        "category": cat if cat in ai.CATEGORIES else "correctness",
        "title": str(data.get("title") or "planted bug")[:200], "why": str(data.get("why") or ""),
        "verify": str(data.get("verify") or ""), "lesson": str(data.get("lesson") or ""),
        "original": original_text(src, planted),
    }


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
    # a spread-out change would make most of the function count as "found it" (marks match within 3 lines)
    if len(where) > 6 or where[-1] - where[0] > 5 or abs(len(code.splitlines()) - len(src.splitlines())) > 4:
        raise DrillError("the AI rewrote too much of the function")
    return {"code": code, "finding": _finding(rel, src, code, data)}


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
    return _setup(rel, planted["code"], planted["finding"], fn["name"], os.path.basename(repo),
                  {"source_repo": repo}, time.time() - started)


def builtin(seed: int | None = None) -> tuple[str, dict]:
    """A hand-written exercise (no AI, no repo), preferring the ones you have done least."""
    from .exercises import EXERCISES

    done = Counter(h.get("exercise") for h in rv.history())
    fewest = min(done[e["id"]] for e in EXERCISES)
    ex = random.Random(seed).choice([e for e in EXERCISES if done[e["id"]] == fewest])
    planted = ex["code"].replace(*ex["bug"], 1)
    return _setup(ex["file"], planted, _finding(ex["file"], ex["code"], planted, ex), ex["function"],
                  "built-in", {"source_repo": None, "exercise": ex["id"]})


def _setup(rel: str, code: str, finding: dict, function: str, source: str, info: dict,
           seconds: float = 0.0) -> tuple[str, dict]:
    """Write the planted file into its own throwaway repo and set up a review whose answer is known."""
    _prune()
    drill_repo = str(home() / "drills" / (time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()))
    target = os.path.join(drill_repo, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(code)
    gitops.init(drill_repo)
    head = gitops.snapshot(drill_repo)
    review = rv.load_or_build(drill_repo, gitops.EMPTY_TREE, head)
    review["repo_name"] = f"drill: {function} ({source})"
    review["drill"] = {**info, "file": rel, "function": function}
    rv.save(review)
    write_json(rv.ai_path(review["key"]), {
        "status": "done", "summary": f"A bug was planted in {function} from {rel}.",
        "findings": [finding], "big_o": [], "seconds": round(seconds, 1), "finished": rv.now(),
    })
    return drill_repo, review
