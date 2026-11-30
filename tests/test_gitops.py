import os

from conftest import git
from sus import gitops
from sus.diffparse import parse


def test_snapshot_leaves_index_head_and_status_alone(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "new.py").write_text("x = 1\n", encoding="utf-8")
    index = repo / ".git" / "index"
    before = (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD"), index.read_bytes())
    tree = gitops.snapshot(str(repo))
    after = (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD"), index.read_bytes())
    assert before == after
    files = parse(gitops.diff(str(repo), gitops.head_tree(str(repo)), tree))
    assert {f["path"] for f in files} == {"calc.py", "new.py"}


def test_baseline_roundtrip_keeps_log_all_working(repo):
    r = str(repo)
    assert gitops.baseline(r) is None
    tree = gitops.snapshot(r)
    gitops.set_baseline(r, tree)
    assert gitops.baseline(r) == tree
    assert "sus: reviewed snapshot" in git(repo, "log", "--all", "--format=%s")
    assert git(repo, "branch", "--list").strip() in ("* master", "* main")  # no new branch


def test_lockfiles_and_secrets_never_in_diff(repo):
    r = str(repo)
    base = gitops.snapshot(r)
    for name in ("package-lock.json", ".env", "server.pem", "app.py"):
        (repo / name).write_text("secret=1\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / ".env.local").write_text("k=v\n", encoding="utf-8")
    files = parse(gitops.diff(r, base, gitops.snapshot(r)))
    assert [f["path"] for f in files] == ["app.py"]


def test_init_ignores_dependency_folders(tmp_path):
    proj = tmp_path / "fresh"
    (proj / ".venv" / "lib").mkdir(parents=True)
    (proj / ".venv" / "lib" / "big.py").write_text("x" * 1000, encoding="utf-8")
    (proj / "main.py").write_text("print(1)\n", encoding="utf-8")
    gitops.init(str(proj))
    count, size, per_dir = gitops.untracked_size(str(proj))
    assert count == 1 and "." in per_dir and ".venv" not in per_dir


def test_repo_root_and_missing_revision(tmp_path, repo):
    assert gitops.repo_root(str(tmp_path)) is None
    same = os.path.samefile(gitops.repo_root(str(repo)), str(repo))  # macOS: /var -> /private/var
    assert same
    assert gitops.show(str(repo), gitops.head_tree(str(repo)), "nope.py") is None
