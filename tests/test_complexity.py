from conftest import BRANCHY
from sus import complexity, gitops
from sus.diffparse import parse


def _change(repo, path, text):
    r = str(repo)
    base = gitops.head_tree(r)
    (repo / path).write_text(text, encoding="utf-8")
    head = gitops.snapshot(r)
    files = parse(gitops.diff(r, base, head))
    return complexity.for_change(files, lambda p: gitops.show(r, base, p), lambda p: gitops.show(r, head, p))


def test_flags_a_function_that_got_branchy(repo):
    [fn] = _change(repo, "calc.py", BRANCHY)
    assert fn["name"] == "add" and fn["old_ccn"] == 1 and not fn["is_new"]
    assert fn["ccn"] >= 10
    texts = " | ".join(f["text"] for f in fn["flags"])
    assert "CCN grew 1 ->" in texts
    assert fn["level"] in ("watch", "high")


def test_new_function_and_untouched_ones(repo):
    text = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
    fns = _change(repo, "calc.py", text)
    assert [f["name"] for f in fns] == ["sub"]  # add() was not touched
    assert fns[0]["is_new"] and fns[0]["level"] == "ok"


def test_unsupported_files_are_skipped(repo):
    assert _change(repo, "config.yaml", "a: 1\n") == []


def test_flags_thresholds():
    e = {"ccn": 15, "nloc": 10, "params": 5, "depth": 1, "old_ccn": None}
    levels = {f["text"]: f["level"] for f in complexity.flags(e)}
    assert levels == {"CCN 15: 15 paths to test": "high", "5 parameters": "watch"}
