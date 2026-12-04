import json
import os
import re
from datetime import datetime, timezone

from conftest import BRANCHY
from sus import ai, gitops, intent
from sus import review as rv


def _stamp(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def _transcript(tmp_path, folder, entries):
    slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(folder))
    d = tmp_path / "claude-config" / "projects" / slug
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "session.jsonl", "a", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in entries)


def _user(cwd, t, content, **extra):
    return {"type": "user", "cwd": str(cwd), "timestamp": _stamp(t), "message": {"role": "user", "content": content}, **extra}


def test_prompts_since_last_review_in_this_repo_only(tmp_path, repo):
    gitops.set_baseline(str(repo), gitops.head_tree(str(repo)))
    since = gitops.baseline_time(str(repo))
    sub, sibling = repo / "src", tmp_path / "proj-old"  # proj-old's folder name starts like proj's
    _transcript(tmp_path, repo, [
        _user(repo, since - 60, "an old ask, before the last review"),
        _user(repo, since + 1, "make add() handle None"),
        _user(repo, since + 2, [{"type": "tool_result", "content": "file contents"}]),
        _user(repo, since + 3, "Base directory for this skill", isMeta=True),
        _user(repo, since + 4, "subagent prompt", isSidechain=True),
        _user(repo, since + 5, "<command-name>/clear</command-name>"),
        _user(repo, since + 6, [{"type": "text", "text": "x" * 3000}]),
        {"type": "assistant", "cwd": str(repo), "timestamp": _stamp(since + 7), "message": {"content": "ok"}},
    ])
    _transcript(tmp_path, sub, [_user(sub, since + 8, "and in src/ too")])
    _transcript(tmp_path, sibling, [_user(sibling, since + 9, "another project")])
    texts = [p["text"] for p in intent.prompts(str(repo), since)]
    assert texts[0] == "make add() handle None" and texts[2] == "and in src/ too"
    assert len(texts) == 3 and len(texts[1]) < 2100 and texts[1].endswith("[...]")


def test_review_and_prompt_carry_the_ask(tmp_path, repo, monkeypatch):
    r = str(repo)
    gitops.set_baseline(r, gitops.head_tree(r))
    _transcript(tmp_path, repo, [_user(repo, gitops.baseline_time(r) + 1, "make add() handle None")])
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    head = gitops.snapshot(r)
    review = rv.build(r, gitops.baseline(r), head)
    assert [p["text"] for p in review["intent"]] == ["make add() handle None"]
    prompt = ai.build_prompt(review, review["files"], 300)
    assert "WHAT THE DEVELOPER ASKED" in prompt and "--- request 1:\nmake add() handle None" in prompt

    assert rv.build(r, gitops.EMPTY_TREE, head)["intent"] == []  # --all: not "since the last review"
    assert "WHAT THE DEVELOPER ASKED" not in ai.build_prompt({**review, "intent": []}, review["files"], 300)
    (tmp_path / "sushome").mkdir(exist_ok=True)
    (tmp_path / "sushome" / "config.json").write_text('{"read_prompts": false}', encoding="utf-8")
    assert rv.build(r, gitops.baseline(r), head)["intent"] == []


def test_unreadable_transcripts_never_break_a_review(tmp_path, repo):
    _transcript(tmp_path, repo, [])
    folder = next((tmp_path / "claude-config" / "projects").iterdir())
    (folder / "session.jsonl").write_text('not json\n{"type": "user", "message": null}\n[1]\n', encoding="utf-8")
    assert intent.prompts(str(repo), 0) == []
