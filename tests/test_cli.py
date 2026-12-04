import io
import json
import os

import pytest

from conftest import BRANCHY, git
from sus import gitops
from sus import review as rv
from sus.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_init_check_done_cycle(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "plain"
    proj.mkdir()
    (proj / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    monkeypatch.chdir(proj)
    code, out, _ = run(capsys, "init")
    assert code == 0 and "created a git repository" in out
    assert ".venv/" in (proj / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert "nothing changed" in run(capsys, "check")[1]

    (proj / "calc.py").write_text(BRANCHY, encoding="utf-8")
    code, out, _ = run(capsys, "check", "--json")
    data = json.loads(out)
    assert code == 1  # a high-severity finding fails by default
    assert data["ai"]["status"] == "done" and data["ai"]["findings"][0]["file"] == "calc.py"
    assert data["complexity"][0]["name"] == "add"

    code, out, _ = run(capsys, "check", "--fail-on", "never")
    assert code == 0 and "fake finding" in out and "CCN" in out

    run(capsys, "done")
    assert "nothing changed" in run(capsys, "check")[1]
    code, out, err = run(capsys, "check", "--json")
    assert json.loads(out) == {"changed": False} and "nothing changed" in err  # stdout stays parseable


def test_ai_failure_gives_exit_2(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setenv("FAKE_AI_MODE", "fail")
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    code, out, _ = run(capsys, "check")
    assert code == 2 and "AI review failed" in out and "boom" in out


def test_garbage_ai_reply_is_an_error_not_a_crash(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setenv("FAKE_AI_MODE", "garbage")
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    code, out, _ = run(capsys, "check")
    assert code == 2 and "not valid JSON" in out


def test_no_ai_and_not_a_repo(tmp_path, repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    code, out, _ = run(capsys, "check", "--no-ai")
    assert code == 0 and "Complexity" in out and "AI review" not in out
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    with pytest.raises(SystemExit) as e:
        main(["check"])
    assert e.value.code == 2


def test_first_run_without_commits(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "nocommits"
    proj.mkdir()
    git(proj, "init", "-q")
    (proj / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(proj)
    assert "first run" in run(capsys, "check")[1]
    assert gitops.baseline(str(proj)) is not None


def test_since_and_all(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    code, out, _ = run(capsys, "check", "--all", "--no-ai")
    assert "added     calc.py" in out
    with pytest.raises(SystemExit):
        main(["check", "--since", "no-such-branch"])


def test_hook_prep_acts_only_in_repos_using_sus(repo, monkeypatch):
    spawned = []
    monkeypatch.setattr(rv, "spawn_ai", lambda *a: spawned.append(a))
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    payload = json.dumps({"cwd": str(repo), "hook_event_name": "Stop"})

    def prep():
        monkeypatch.setattr("sys.stdin", io.StringIO(payload))
        return main(["prep", "--hook"])

    assert prep() == 0 and spawned == []  # no baseline: never used sus here
    gitops.set_baseline(str(repo), gitops.head_tree(str(repo)))
    assert prep() == 0 and len(spawned) == 1
    monkeypatch.setenv("SUS_INSIDE", "1")
    assert prep() == 0 and len(spawned) == 1  # never from inside our own reviewer


def test_hook_install_is_idempotent_and_keeps_other_settings(tmp_path, capsys):
    settings = tmp_path / "claude-settings.json"
    other = {"hooks": [{"type": "command", "command": "other"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"Stop": [other]}}), encoding="utf-8")
    assert main(["hook", "install"]) == 0
    main(["hook", "install"])
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["model"] == "opus" and len(data["hooks"]["Stop"]) == 2
    command = data["hooks"]["Stop"][1]["hooks"][0]["command"]
    assert command.endswith(" prep --hook") and "-m sus" not in command
    assert main(["hook", "uninstall"]) == 0
    assert json.loads(settings.read_text(encoding="utf-8"))["hooks"]["Stop"] == [other]
    settings.write_text("{broken", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["hook", "install"])
    assert settings.read_text(encoding="utf-8") == "{broken"


def test_old_review_files_are_pruned(repo, sus_home):
    old = sus_home / "reviews" / "someone-old.json"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (0, 0))
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    review = rv.load_or_build(str(repo), gitops.head_tree(str(repo)), gitops.snapshot(str(repo)))
    assert not old.exists() and rv.review_path(review["key"]).exists()


def test_drill_outside_a_repo_points_to_builtin(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main(["drill"])
    assert "sus drill --builtin" in capsys.readouterr().err


def test_stats_and_default_command(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    out = run(capsys, "stats")[1]
    assert "no study reviews yet" in out and "starter" in out
    assert "nothing changed" in run(capsys)[1]  # bare `sus` = review
