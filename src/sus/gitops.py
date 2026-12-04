"""Git plumbing. Snapshots the working tree without touching the user's index, HEAD or history."""
from __future__ import annotations

import os
import shutil
import tempfile

from .util import run

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
REF = "refs/sus/reviewed"  # the last state you reviewed; a private ref, never a branch
# Machine-written files nobody reviews line by line.
EXCLUDE = [
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb",
    "poetry.lock", "Pipfile.lock", "uv.lock", "Cargo.lock", "go.sum", "composer.lock",
    "Gemfile.lock", "*.min.js", "*.min.css", "*.map",
]
# Never stored in a snapshot, never shown, never sent to the AI. Matched case-insensitively.
SECRETS = [
    ".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa*", "id_ecdsa*", "id_ed25519*", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "credentials", "credentials.json", "secrets.json", "secrets.toml", "secrets.yaml", "secrets.yml",
    "local.settings.json", "*.tfvars", "*.tfstate", "service-account*.json",
]
SECRET_PATHSPECS = [f":(glob,icase)**/{p}" for p in SECRETS]
# Written to .git/info/exclude only for repos that `sus init` creates (never touches existing ones).
INIT_EXCLUDES = [
    ".venv/", "venv/", "env/", "node_modules/", "__pycache__/", "*.pyc", ".pytest_cache/",
    ".mypy_cache/", ".ruff_cache/", "dist/", "build/", "target/", ".next/", "coverage/",
    ".idea/", ".DS_Store", "Thumbs.db",
]
SNAPSHOT_LIMITS = (20_000, 1_000_000_000)  # files, bytes: beyond this, ask for a .gitignore first
_IDENTITY = {
    "GIT_AUTHOR_NAME": "sus", "GIT_AUTHOR_EMAIL": "sus@localhost",
    "GIT_COMMITTER_NAME": "sus", "GIT_COMMITTER_EMAIL": "sus@localhost",
}


class GitError(RuntimeError):
    pass


def git(repo, *args, env=None) -> str:
    try:
        proc = run(["git", "-c", "core.quotePath=false", "-C", str(repo), *args], env=env, binary=True)
    except FileNotFoundError:
        raise GitError("git is not installed or not on PATH") from None
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(err or f"git {args[0]} failed")
    return proc.stdout.decode("utf-8", "replace")


def repo_root(path) -> str | None:
    try:
        return os.path.normpath(git(path, "rev-parse", "--show-toplevel").strip())
    except GitError:
        return None


def init(path) -> None:
    git(path, "init", "-q")
    exclude = os.path.join(path, ".git", "info", "exclude")
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as f:
        f.write("\n# added by sus init: dependencies and build output\n" + "\n".join(INIT_EXCLUDES) + "\n")


def untracked_size(repo) -> tuple[int, int, dict]:
    """Untracked, unignored files a snapshot would store: (count, bytes, bytes per top folder)."""
    out = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    count = total = 0
    per_dir: dict = {}
    for rel in filter(None, out.split("\0")):
        try:
            size = os.path.getsize(os.path.join(repo, rel))
        except OSError:
            continue
        count += 1
        total += size
        top = rel.split("/", 1)[0] if "/" in rel else "."
        per_dir[top] = per_dir.get(top, 0) + size
    return count, total, per_dir


def snapshot(repo) -> str:
    """Store the working tree (respecting .gitignore) as a git tree object and return its id."""
    index = git(repo, "rev-parse", "--git-path", "index").strip()
    if not os.path.isabs(index):
        index = os.path.join(repo, index)
    fd, tmp = tempfile.mkstemp(prefix="sus-index-")
    os.close(fd)
    try:
        if os.path.exists(index):
            shutil.copyfile(index, tmp)  # reuse git's stat cache: fast even on big repos
        else:
            os.unlink(tmp)  # git rejects an empty index file; let it create one
        env = {**os.environ, "GIT_INDEX_FILE": tmp}
        git(repo, "add", "-A", env=env)
        # keep secrets out of the snapshot itself: refs/sus/* could leave with a `git push --mirror`
        git(repo, "rm", "--cached", "-r", "-q", "--ignore-unmatch", "--", *SECRET_PATHSPECS, env=env)
        return git(repo, "write-tree", env=env).strip()
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def tree_of(repo, rev) -> str:
    return git(repo, "rev-parse", "--verify", "-q", f"{rev}^{{tree}}").strip()


def baseline(repo) -> str | None:
    try:
        return tree_of(repo, REF)
    except GitError:
        return None


def baseline_time(repo) -> int | None:
    """When the last review was finished (unix seconds), from the baseline commit's date."""
    try:
        return int(git(repo, "log", "-1", "--format=%ct", REF).strip())
    except (GitError, ValueError):
        return None


def head_tree(repo) -> str | None:
    try:
        return tree_of(repo, "HEAD")
    except GitError:
        return None


def set_baseline(repo, tree) -> None:
    # A commit (not a bare tree) so `git log --all` keeps working; internal object, never signed.
    env = {**os.environ, **_IDENTITY}
    commit = git(repo, "commit-tree", "--no-gpg-sign", tree, "-m", "sus: reviewed snapshot", env=env).strip()
    git(repo, "update-ref", REF, commit)


def diff(repo, old, new, context=3, function_context=False) -> str:
    excludes = [f":(exclude,glob)**/{p}" for p in EXCLUDE] + [f":(exclude,glob,icase)**/{p}" for p in SECRETS]
    extra = ["--function-context"] if function_context else []  # whole enclosing function
    return git(
        repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames",
        "--src-prefix=a/", "--dst-prefix=b/", f"-U{context}", *extra, old, new, "--", ".", *excludes,
    )


def show(repo, tree, path) -> str | None:
    if not path:
        return None
    try:
        return git(repo, "cat-file", "blob", f"{tree}:{path}")
    except GitError:
        return None
