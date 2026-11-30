import json

import pytest

from sus import ai

FILES = [{"path": "src/app.py", "old_path": "src/app.py", "status": "modified", "binary": False,
          "added": 1, "removed": 0,
          "hunks": [{"section": "", "lines": [{"t": "+", "o": None, "n": 7, "s": "x = 1"}]}]}]


def test_parse_normalizes_messy_output():
    reply = "Sure!\n```json\n" + json.dumps({
        "summary": "adds x",
        "findings": [
            {"file": "./src/app.py", "line": "7", "severity": "CRITICAL", "category": "logic", "title": "t"},
            {"file": "b/src/app.py", "line": 3, "end_line": 1, "severity": "low", "category": "security"},
            {"file": "app.py", "line": 9},
            "not a dict",
        ],
        "big_o": [{"function": "f", "big_o": "O(n^2)"}],
    }) + "\n```\nHope that helps"
    out = ai.parse(reply, FILES)
    f1, f2, f3 = out["findings"]
    assert f1["file"] == "src/app.py" and f1["line"] == 7
    assert f1["severity"] == "medium" and f1["category"] == "maintainability"  # unknown values clamped
    assert f2["file"] == "src/app.py" and f2["end_line"] == 3  # end before start is fixed
    assert f3["file"] == "src/app.py"  # unique suffix match
    assert [f["id"] for f in out["findings"]] == ["f1", "f2", "f3"]
    assert out["big_o"][0]["big_o"] == "O(n^2)" and out["big_o"][0]["file"] == ""


def test_parse_rejects_non_json():
    with pytest.raises(ai.AIError):
        ai.parse("I think it is fine", FILES)


def test_prompt_has_line_numbers_and_respects_budget():
    review = {"files": FILES, "complexity": []}
    prompt = ai.build_prompt(review, FILES, max_kb=300)
    assert "FILE: src/app.py" in prompt and "     7 + x = 1" in prompt
    assert '"findings"' in prompt and "edge-case" in prompt
    big = [dict(FILES[0], hunks=[{"section": "", "lines": [{"t": "+", "o": None, "n": 1, "s": "y" * 5000}]}])]
    assert "NOT SHOWN (diff too large): src/app.py" in ai.build_prompt(review, big, max_kb=1)


def test_command_prefers_custom_and_reports_missing_claude(monkeypatch):
    assert ai.command({"ai_cmd": "my-ai --x"}) == ("my-ai --x", True)
    monkeypatch.setattr(ai.shutil, "which", lambda name: None)
    with pytest.raises(ai.AIError, match="not found"):
        ai.command({"ai_cmd": ""})
    monkeypatch.setattr(ai.shutil, "which", lambda name: "/bin/claude")
    cmd, shell = ai.command({"ai_cmd": "", "model": "opus"})
    assert not shell and cmd[:2] == ["/bin/claude", "-p"] and cmd[-2:] == ["--model", "opus"]
    assert "--tools" in cmd and cmd[cmd.index("--tools") + 1] == ""
