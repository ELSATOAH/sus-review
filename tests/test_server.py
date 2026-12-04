import json
import threading
import time
import urllib.error
import urllib.request

from conftest import BRANCHY
from sus import gitops
from sus import review as rv
from sus.server import Session, serve

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route localhost via a proxy


def _start(repo, mode="study"):
    r = str(repo)
    base = gitops.head_tree(r)
    (repo / "calc.py").write_text(BRANCHY, encoding="utf-8")
    head = gitops.snapshot(r)
    review = rv.load_or_build(r, base, head)
    assert rv.run_ai(r, base, head, review)["status"] == "done"  # fake AI, synchronous
    session = Session(r, review, mode, ai_enabled=True)
    urls = []
    t = threading.Thread(target=serve, args=(session,),
                         kwargs={"open_browser": False, "announce": urls.append}, daemon=True)
    t.start()
    for _ in range(100):
        if urls:
            break
        time.sleep(0.05)
    base_url, token = urls[0].split("/#")
    return session, t, base_url, token, head


def call(base_url, path, token=None, body=None, host=None):
    req = urllib.request.Request(base_url + path, method="GET" if body is None else "POST",
                                 data=None if body is None else json.dumps(body).encode())
    if token:
        req.add_header("X-Sus-Token", token)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if host:
        req.add_header("Host", host)
    try:
        with OPENER.open(req, timeout=10) as res:
            raw = res.read()
            return res.status, (json.loads(raw) if path.startswith("/api") else raw)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_study_flow_hides_reveals_scores_and_moves_baseline(repo):
    session, t, url, token, head = _start(repo)
    code, page = call(url, "/")
    assert code == 200 and b"<title>sus review</title>" in page
    assert call(url, "/api/state")[0] == 403                          # no token
    assert call(url, "/api/state", token, host="evil.test:80")[0] == 403  # DNS rebinding
    _, st = call(url, "/api/state", token)
    assert st["ai"] == {"status": "done", "hidden": True} and not st["revealed"]
    assert st["review"]["complexity"][0]["name"] == "add"

    assert call(url, "/api/submit", token, {"marks": []})[0] == 400   # verdict required
    line = rv.ai_state(session.review["key"])["findings"][0]["line"]
    code, st = call(url, "/api/submit", token, {
        "marks": [{"id": "m1", "file": "calc.py", "line": line, "category": "edge-case", "note": "hmm"}],
        "verdict": "fix", "seconds": 42})
    assert code == 200 and st["revealed"] and st["ai"]["findings"]
    assert call(url, "/api/draft", token, {"marks": []})[0] == 400    # locked after submit

    fid = st["ai"]["findings"][0]["id"]
    _, st = call(url, "/api/judge", token, {"judgments": {fid: "real", "bogus": "real"}})
    assert st["study"]["judgments"] == {fid: "real"}
    assert st["study"]["score"]["found"] == 1 and st["study"]["score"]["seconds"] == 42

    _, st = call(url, "/api/finish", token, {})
    assert st["study"]["finished"]
    t.join(timeout=10)
    assert not t.is_alive()
    assert gitops.baseline(str(repo)) == head
    last = rv.history()[-1]
    assert last["mode"] == "study" and last["score"]["found"] == 1 and last["missed"] == []


def test_whole_file_only_for_files_in_the_change(repo):
    session, t, url, token, _ = _start(repo)
    code, body = call(url, "/api/file?path=calc.py", token)
    assert code == 200 and body["lines"] == BRANCHY.splitlines()
    assert call(url, "/api/file?path=calc.py")[0] == 403                    # no token
    assert call(url, "/api/file?path=../secret.txt", token)[0] == 400       # not in this change
    assert call(url, "/api/file?path=.git%2Fconfig", token)[0] == 400
    session.done.set()
    t.join(timeout=10)


def test_bad_input_is_rejected(repo):
    session, t, url, token, _ = _start(repo)
    assert call(url, "/api/draft", token, {"marks": [{"file": "../secret", "line": 1}]})[0] == 400
    assert call(url, "/api/draft", token, {"marks": [{"file": "calc.py", "line": "x"}]})[0] == 400
    assert call(url, "/api/draft", token, {"marks": [{"file": "calc.py", "line": 1, "category": "vibes"}]})[0] == 400
    assert call(url, "/api/nope", token, {})[0] == 404
    assert call(url, "/api/judge", token, {"judgments": {}})[0] == 400  # judging before your own review
    assert call(url, "/api/finish", token, {})[0] == 400                # study needs a submit first
    assert call(url, "/api/draft", token, {"marks": [], "verdict": "ship", "seconds": 5})[0] == 200
    session.done.set()
    t.join(timeout=10)


def test_quick_mode_shows_findings_right_away(repo):
    session, t, url, token, _ = _start(repo, mode="quick")
    _, st = call(url, "/api/state?light=1", token)
    assert st["revealed"] and st["ai"]["findings"]
    _, st = call(url, "/api/finish", token, {})
    assert st["study"]["finished"]
    t.join(timeout=10)
    assert rv.history()[-1]["mode"] == "quick"
