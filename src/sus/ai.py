"""Ask an AI CLI to review the change; get structured findings back."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from .diffparse import annotate
from .util import run

CATEGORIES = [
    "correctness", "edge-case", "error-handling", "security", "performance",
    "concurrency", "api-misuse", "tests", "scope", "maintainability",
]
SEVERITIES = ["high", "medium", "low"]

SYSTEM = (
    "You review code changes written by AI coding assistants. Your findings are compared with "
    "those of a human who is training to catch problems in AI-written code, so be precise and "
    "honest. Report only real problems that this change introduces or exposes, each with a "
    "concrete failure scenario. A few correct findings beat many speculative ones. Never invent "
    "APIs or behaviour you cannot see; if a problem depends on code outside the diff, say so in "
    "'why' and use severity low. Answer with JSON only."
)

SCHEMA = """Return exactly one JSON object and nothing else, shaped like this:
{"summary": "...", "findings": [{"file": "...", "line": 1, "end_line": 1, "severity": "medium",
  "category": "edge-case", "title": "...", "why": "...", "verify": "...", "lesson": "..."}],
 "big_o": [{"file": "...", "function": "...", "big_o": "O(n^2)", "note": "..."}]}

Fields:
- summary: one or two sentences on what the change does.
- file: the path exactly as written after FILE:.
- line, end_line: new-file line numbers from the left column. For removed code use the nearest numbered line.
- severity: high = wrong results, data loss, security hole or crash on normal input; medium = breaks on
  realistic edge cases or makes the code hard to change safely; low = minor or uncertain.
- category: one of {categories}.
- title: the claim, under 12 words.
- why: what goes wrong, with a concrete input or situation.
- verify: how a human can confirm it in under a minute (an input to try, a command, a line to read).
- lesson: the general pattern to look for next time, one sentence.
- big_o: only changed functions whose time complexity is worse than linear or not obvious; say if it matters at realistic sizes.
Empty lists are fine when the change is clean."""

INTENT = """WHAT THE DEVELOPER ASKED THEIR AI CODING ASSISTANT FOR (their prompts since the last review, oldest first).
Check the change against these too, with category scope: a clear, concrete request the change does not do
(severity medium, or high if it was the main point), and changes nobody asked for that could break something.
Later requests can change earlier ones. Ignore questions, chat and vague wishes. Your findings must
still point at a file and line: for a missing piece, the line where it should have gone."""


class AIError(RuntimeError):
    pass


def build_prompt(review: dict, files: list[dict], max_kb: int) -> str:
    """files: the diff to show the AI (usually with whole-function context)."""
    budget = max_kb * 1024
    parts = [SCHEMA.replace("{categories}", ", ".join(CATEGORIES))]
    if review.get("intent"):
        parts += ["", INTENT] + [f"--- request {i}:\n{p['text']}" for i, p in enumerate(review["intent"], 1)]
    parts += ["", "CHANGED FILES:"]
    for f in review["files"]:
        moved = f" (from {f['old_path']})" if f["status"] == "renamed" else ""
        parts.append(f"- {f['path']}{moved}: {f['status']}, +{f['added']} -{f['removed']}")
    hot = [c for c in review["complexity"] if c["level"] != "ok"]
    if hot:
        parts += ["", "COMPLEXITY FLAGS (from a static analyzer):"]
        parts += [f"- {c['file']}:{c['start']} {c['name']}: " + "; ".join(fl["text"] for fl in c["flags"]) for c in hot[:20]]
    parts += ["", "DIFF (left column = new-file line number):"]
    cut = []
    for f in files:
        if f["binary"] or not f["hunks"]:
            continue
        block = f"\nFILE: {f['path']}\n{annotate(f)}\n"
        if len(block.encode("utf-8")) > budget:
            cut.append(f["path"])
            continue
        budget -= len(block.encode("utf-8"))
        parts.append(block)
    if cut:
        parts.append("\nNOT SHOWN (diff too large): " + ", ".join(cut))
    return "\n".join(parts)


def command(cfg: dict, system: str = SYSTEM):
    if cfg.get("ai_cmd"):
        return cfg["ai_cmd"], True
    exe = shutil.which("claude")
    if not exe:
        raise AIError("Claude Code CLI (`claude`) not found on PATH. Install it, or set ai_cmd in ~/.sus/config.json.")
    # No tools, no hooks, no plugins, no MCP: a clean, cheap, read-only reviewer.
    cmd = [exe, "-p", "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--no-session-persistence", "--output-format", "text", "--system-prompt", system]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    return cmd, False


def ask(prompt: str, cfg: dict, cwd: str, system: str = SYSTEM) -> str:
    cmd, shell = command(cfg, system)
    if shell:  # a custom command gets no separate system prompt
        prompt = system + "\n\n" + prompt
    env = {**os.environ, "SUS_INSIDE": "1"}  # stops our own hook from firing inside the reviewer
    timeout = int(cfg.get("ai_timeout_s") or 900)
    try:
        proc = run(cmd, cwd=cwd, input=prompt, env=env, timeout=timeout, shell=shell)
    except subprocess.TimeoutExpired:
        raise AIError(f"AI review timed out after {timeout}s") from None
    except OSError as e:
        raise AIError(f"could not start the AI command: {e}") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise AIError(f"AI command failed (exit {proc.returncode}): {detail}")
    if not proc.stdout.strip():
        raise AIError("AI command returned nothing")
    return proc.stdout


def _json_object(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for c in candidates:
        try:
            data = json.loads(c)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    raise AIError("AI reply was not valid JSON: " + text.strip()[:300])


def _int(value, default=0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _match_path(raw, paths: list[str]) -> str:
    p = str(raw or "").replace("\\", "/").strip()
    if p.startswith("./"):
        p = p[2:]
    if p in paths:
        return p
    if p[:2] in ("a/", "b/") and p[2:] in paths:
        return p[2:]
    tails = [q for q in paths if q.endswith("/" + p) or p.endswith("/" + q)]
    return tails[0] if len(tails) == 1 else p


def parse(text: str, files: list[dict]) -> dict:
    data = _json_object(text)
    paths = [f["path"] for f in files]
    findings = []
    for raw in data.get("findings") or []:
        if not isinstance(raw, dict):
            continue
        line = _int(raw.get("line"))
        sev = str(raw.get("severity", "")).lower()
        cat = str(raw.get("category", "")).lower()
        findings.append({
            "id": f"f{len(findings) + 1}",
            "file": _match_path(raw.get("file"), paths),
            "line": line,
            # capped: a wild end_line (or a prompt injection in the diff) must not freeze the page
            "end_line": min(max(line, _int(raw.get("end_line"), line)), line + 200),
            "severity": sev if sev in SEVERITIES else "medium",
            "category": cat if cat in CATEGORIES else "maintainability",
            "title": str(raw.get("title") or "(untitled)")[:200],
            "why": str(raw.get("why") or ""),
            "verify": str(raw.get("verify") or ""),
            "lesson": str(raw.get("lesson") or ""),
        })
    big_o = [
        {k: str(b.get(k) or "") for k in ("file", "function", "big_o", "note")}
        for b in data.get("big_o") or [] if isinstance(b, dict)
    ]
    return {"summary": str(data.get("summary") or ""), "findings": findings, "big_o": big_o}
