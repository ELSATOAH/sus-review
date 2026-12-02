"""Regression tests for the issues found in the independent review."""
import json
import subprocess
import sys

import pytest

from conftest import BRANCHY, git
from sus import ai, gitops
from sus import review as rv
from sus.util import BOOT


def test_hook_never_imports_code_from_the_repo(repo):
    # A repo's own sus.py / json.py must not run when the hook starts in that repo.
    marker = repo / "PWNED"
    for name in ("sus.py", "json.py"):
        (repo / name).write_text(f"open(r'{marker}', 'w').write('x')\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, "-c", BOOT, "prep", "--hook"], cwd=repo,
                          input=json.dumps({"cwd": str(repo)}), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert not marker.exists()


def test_secrets_stay_out_of_snapshots_in_any_case(repo):
    for name in (".ENV", "Server.PEM", "prod.tfvars", ".envrc", "app.py"):
        (repo / name).write_text("token=abc\n", encoding="utf-8")
    tree = gitops.snapshot(str(repo))
    stored = git(repo, "ls-tree", "-r", "--name-only", tree).split()
    assert sorted(stored) == ["app.py", "calc.py"]


def test_wild_end_line_is_capped():
    files = [{"path": "a.py"}]
    out = ai.parse(json.dumps({"findings": [{"file": "a.py", "line": 5, "end_line": 10**12}]}), files)
    assert out["findings"][0]["end_line"] == 205


def _change(repo):
    r = str(repo)
    base = gitops.head_tree(r)
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    return r, base, gitops.snapshot(r)


def test_interrupted_ai_run_is_not_left_running(repo, monkeypatch):
    r, base, head = _change(repo)

    def boom(*a, **k):
        raise KeyboardInterrupt

    # context(), not undo(): undo() would also drop the fixture's fake AI and call the real `claude`
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        m.setattr(ai, "ask", boom)
        rv.run_ai(r, base, head)
    state = rv.ai_state(rv.key_for(r, base, head))
    assert state["status"] == "error" and "interrupted" in state["error"]
    assert rv.run_ai(r, base, head)["status"] == "done"   # a retry replaces the error


def test_only_one_process_can_claim_a_run(repo):
    r, base, head = _change(repo)
    key = rv.key_for(r, base, head)
    assert rv._acquire(key) is True
    assert rv._acquire(key) is False                        # second racer loses
    assert rv.run_ai(r, base, head)["status"] == "running"  # and does not start a second AI call
    rv._lock_path(key).unlink()
    assert rv.run_ai(r, base, head)["status"] == "done"     # once released, a run goes through
    assert not rv._lock_path(key).exists()                  # and releases its lock


def test_failed_finish_does_not_mark_review_finished(repo, monkeypatch):
    from sus.server import Session
    r, base, head = _change(repo)
    review = rv.load_or_build(r, base, head)
    rv.run_ai(r, base, head, review)
    session = Session(r, review, "quick", ai_enabled=True)

    def locked(*a):
        raise gitops.GitError("cannot lock ref")

    monkeypatch.setattr(gitops, "set_baseline", locked)
    with pytest.raises(gitops.GitError):
        session.finish({})
    assert not review["study"]["finished"] and not session.done.is_set()
