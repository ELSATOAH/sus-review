import os
import subprocess
import sys
from pathlib import Path

import pytest

FAKE_AI = Path(__file__).parent / "fake_ai.py"
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture(autouse=True)
def sus_home(tmp_path, monkeypatch):
    home = tmp_path / "sushome"
    monkeypatch.setenv("SUS_HOME", str(home))
    monkeypatch.setenv("SUS_AI_CMD", f'"{sys.executable}" "{FAKE_AI}"')
    monkeypatch.setenv("SUS_CLAUDE_SETTINGS", str(tmp_path / "claude-settings.json"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))  # never read the real transcripts
    for var in ("SUS_INSIDE", "SUS_MODEL", "SUS_MODE", "FAKE_AI_MODE"):
        monkeypatch.delenv(var, raising=False)
    return home


def git(repo, *args) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                         env={**os.environ, **IDENTITY})
    return out.stdout.decode("utf-8", "replace")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "commit.gpgsign", "false")
    git(r, "config", "core.autocrlf", "false")
    (r / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


BRANCHY = """def add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    for x in range(3):
        if x and a and b:
            while a > 100:
                a -= 1
    if a < 0 or b < 0:
        return 0
    if a == b:
        return a * 2
    if a > b:
        return a + b + 1
    return a + b
"""
