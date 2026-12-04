import os

import pytest

from conftest import BRANCHY, git
from sus import drill
from sus import review as rv


@pytest.fixture
def branchy_repo(repo):
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "branchy")
    return repo


def test_drill_plants_one_bug_with_objective_location(branchy_repo):
    drill_repo, review = drill.create(str(branchy_repo), seed=1)
    finding = rv.ai_state(review["key"])["findings"][0]
    with open(os.path.join(drill_repo, "calc.py"), encoding="utf-8") as f:
        planted = f.read().splitlines()
    assert finding["line"] == finding["end_line"]
    assert planted[finding["line"] - 1].lstrip().startswith("if not ")
    assert finding["original"].lstrip().startswith("if ") and "not" not in finding["original"]
    assert review["files"][0]["status"] == "added" and review["drill"]["function"] == "add"
    assert (branchy_repo / "calc.py").read_text(encoding="utf-8") == BRANCHY  # your files untouched


def test_drill_scores_on_submit_without_judging(branchy_repo):
    from sus.server import Session
    drill_repo, review = drill.create(str(branchy_repo), seed=1)
    bug = rv.ai_state(review["key"])["findings"][0]
    session = Session(drill_repo, review, "study", ai_enabled=True)
    mark = {"id": "m1", "file": bug["file"], "line": bug["line"], "category": "correctness"}
    session.submit({"marks": [mark], "verdict": "fix", "seconds": 30})
    session.judge({"judgments": {"f1": "false"}})  # can't argue with a planted bug
    sc = review["study"]["score"]
    assert sc["found"] == 1 and sc["total"] == 1 and review["study"]["judgments"] == {"f1": "real"}
    session.finish({})
    assert rv.history()[-1]["drill"] is True


def test_drill_rejects_a_rewrite(branchy_repo, monkeypatch):
    monkeypatch.setenv("FAKE_AI_MODE", "rewrite")
    with pytest.raises(drill.DrillError, match="rewrote too much|could not plant"):
        drill.create(str(branchy_repo), seed=1)


def test_drill_needs_suitable_functions(repo):
    with pytest.raises(drill.DrillError, match="no suitable functions"):
        drill.create(str(repo))  # calc.py's add() has no branching


def test_every_builtin_exercise_plants_one_small_bug():
    from sus.exercises import EXERCISES
    assert len({e["id"] for e in EXERCISES}) == len(EXERCISES)
    for ex in EXERCISES:
        old, new = ex["bug"]
        assert ex["code"].count(old) == 1, ex["id"]
        planted = ex["code"].replace(old, new)
        where = drill.changed_lines(ex["code"], planted)
        assert where and where[-1] - where[0] <= 3, ex["id"]  # with the 3-line tolerance, wider spans give free catches
        assert drill.original_text(ex["code"], planted), ex["id"]
        assert ex["category"] in drill.ai.CATEGORIES and ex["function"] in ex["code"], ex["id"]
        for key in ("title", "why", "verify", "lesson"):
            assert ex[key], (ex["id"], key)


def test_builtin_drill_needs_no_ai_and_rotates(monkeypatch):
    from sus.server import Session
    monkeypatch.setenv("SUS_AI_CMD", "this-command-does-not-exist")  # proves no AI is called
    drill_repo, review = drill.builtin(seed=3)
    bug = rv.ai_state(review["key"])["findings"][0]
    assert review["drill"]["exercise"] and bug["original"] and bug["line"] >= 1
    with open(os.path.join(drill_repo, review["drill"]["file"]), encoding="utf-8") as f:
        assert f.read() != bug["original"]
    session = Session(drill_repo, review, "study", ai_enabled=True)
    session.submit({"marks": [], "verdict": "ship", "seconds": 5})
    session.finish({})
    first = review["drill"]["exercise"]
    assert rv.history()[-1]["exercise"] == first and rv.history()[-1]["score"]["found"] == 0
    assert drill.builtin(seed=3)[1]["drill"]["exercise"] != first  # least-done goes next


def test_changed_lines():
    assert drill.changed_lines("a\nb\nc\n", "a\nB\nc\n") == [2]
    assert drill.changed_lines("a\nb\nc\n", "a\nc\n") == [2]          # deletion anchors at next line
    assert drill.changed_lines("a\nb\n", "a\nb\nextra\n") == [3]
    assert drill.changed_lines("a\n", "a\n") == []
