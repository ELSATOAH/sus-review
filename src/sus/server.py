"""Local web UI: binds 127.0.0.1 only, random port, a per-run token on every API call."""
from __future__ import annotations

import json
import secrets
import socketserver
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs

from . import ai as ai_mod
from . import gitops, score
from . import review as rv

MAX_BODY = 2_000_000
MAX_MARKS = 500
MAX_FILE_LINES = 20_000
JUDGMENTS = {"real", "false", "unsure"}
OWN = {"real", "withdrawn"}


class _Server(ThreadingHTTPServer):
    def server_bind(self):  # skips HTTPServer's socket.getfqdn() reverse-DNS lookup, which can stall for seconds on macOS
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def _new_study(mode: str) -> dict:
    return {"mode": mode, "started": rv.now(), "seconds": 0, "marks": [], "verdict": None,
            "submitted": None, "judgments": {}, "own": {}, "score": None, "finished": None}


class Session:
    """One review being worked on in the browser. All mutations go through here, under a lock."""

    def __init__(self, repo: str, review: dict, mode: str, ai_enabled: bool):
        self.repo, self.review, self.ai_enabled = repo, review, ai_enabled
        self.drill = bool(review.get("drill"))  # the planted bug is the known answer
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.spawned_at = None
        if not ai_enabled:
            mode = "quick"  # nothing to compare against
        st = review.get("study")
        if not st or st.get("finished"):
            review["study"] = _new_study(mode)
        elif mode == "quick" and not st.get("submitted"):
            st["mode"] = "quick"  # explicit --quick on a resumed review wins
        rv.save(review)
        self.paths = {f["path"] for f in review["files"]}

    # ---- AI -----------------------------------------------------------------------------
    def start_ai(self, retry: bool = False) -> None:
        if not self.ai_enabled:
            return
        state = rv.ai_state(self.review["key"])
        if state and state.get("status") in ("done", "running"):
            return
        if state and not retry and state.get("status") == "error":
            return
        rv.spawn_ai(self.repo, self.review["base"], self.review["head"])  # run_ai replaces the error
        self.spawned_at = time.time()

    def ai(self) -> dict:
        if not self.ai_enabled:
            return {"status": "off"}
        state = rv.ai_state(self.review["key"])
        if state is None:
            if self.spawned_at and time.time() - self.spawned_at > 90:
                return {"status": "error", "error": "The background AI review never started. See ~/.sus/prep.log"}
            return {"status": "pending"}
        return state

    def _findings(self) -> list[dict]:
        state = self.ai()
        return state.get("findings", []) if state.get("status") == "done" else []

    # ---- state ----------------------------------------------------------------------------
    def state(self, light: bool = False) -> dict:
        r, st, ai = self.review, self.review["study"], self.ai()
        revealed = st["mode"] == "quick" or bool(st.get("submitted"))
        if not revealed and ai.get("status") == "done":
            ai = {"status": "done", "hidden": True}  # no peeking before your own verdict
        out = {"study": st, "ai": ai, "revealed": revealed, "done": self.done.is_set()}
        if not light:
            out["review"] = {k: r.get(k) for k in ("key", "repo", "repo_name", "base", "head", "created",
                                                   "files", "complexity", "stats", "intent")}
            out["checklist"] = score.checklist(rv.history())
            out["ai_enabled"] = self.ai_enabled
            out["categories"] = ai_mod.CATEGORIES
            out["drill"] = r.get("drill")
        return out

    def file_lines(self, path: str) -> list[str]:
        """The whole new version of a changed file, for "Show whole file"."""
        if path not in self.paths:
            raise ValueError("not a file in this change")
        text = gitops.show(self.repo, self.review["head"], path)
        if text is None:
            raise ValueError("this file has no new version")
        lines = [ln.removesuffix("\r") for ln in text.split("\n")]  # split like git counts lines
        if lines and lines[-1] == "":
            lines.pop()
        if len(lines) > MAX_FILE_LINES:
            raise ValueError(f"too long to show whole ({len(lines):,} lines)")
        return lines

    # ---- actions --------------------------------------------------------------------------
    def _clean_marks(self, raw) -> list[dict]:
        if not isinstance(raw, list) or len(raw) > MAX_MARKS:
            raise ValueError("marks must be a list (max 500)")
        out = []
        for m in raw:
            if not isinstance(m, dict) or m.get("file") not in self.paths:
                raise ValueError("each mark needs a file from this change")
            try:
                line, end = int(m["line"]), int(m.get("end_line") or m["line"])
            except (KeyError, TypeError, ValueError):
                raise ValueError("mark line must be a number") from None
            cat = m.get("category") or ""
            if cat and cat not in ai_mod.CATEGORIES:
                raise ValueError(f"unknown category {cat!r}")
            out.append({"id": str(m.get("id") or f"m{len(out) + 1}")[:40], "file": m["file"],
                        "line": line, "end_line": max(line, end), "category": cat,
                        "note": str(m.get("note") or "")[:1000]})
        return out

    def _seconds(self, body) -> float:
        try:
            return max(0.0, min(float(body.get("seconds") or 0), 86400.0))
        except (TypeError, ValueError):
            return 0.0

    def draft(self, body: dict) -> dict:
        with self.lock:
            st = self.review["study"]
            if st.get("finished") or st.get("submitted"):
                raise ValueError("this review is already submitted")
            st["marks"] = self._clean_marks(body.get("marks", st["marks"]))
            if body.get("verdict") in ("ship", "fix", "reject", None):
                st["verdict"] = body.get("verdict")
            st["seconds"] = self._seconds(body)
            rv.save(self.review)
        return {"ok": True}

    def submit(self, body: dict) -> dict:
        with self.lock:
            st = self.review["study"]
            if st.get("submitted"):
                raise ValueError("already submitted")
            if body.get("verdict") not in ("ship", "fix", "reject"):
                raise ValueError("pick a verdict first: ship, fix or reject")
            st["marks"] = self._clean_marks(body.get("marks", st["marks"]))
            st["verdict"] = body["verdict"]
            st["seconds"] = self._seconds(body)
            st["submitted"] = rv.now()
            if self.drill:  # no judging needed: the planted bug is real by construction
                st["judgments"] = {f["id"]: "real" for f in self._findings()}
                st["score"] = score.score(st, self._findings())
            rv.save(self.review)
        return self.state(light=True)

    def judge(self, body: dict) -> dict:
        with self.lock:
            st = self.review["study"]
            if st["mode"] == "study" and not st.get("submitted"):
                raise ValueError("submit your own review first")
            ids = set() if self.drill else {f["id"] for f in self._findings()}
            for fid, v in (body.get("judgments") or {}).items():
                if fid in ids and v in JUDGMENTS:
                    st["judgments"][fid] = v
            marks = {m["id"] for m in st["marks"]}
            for mid, v in (body.get("own") or {}).items():
                if mid in marks and v in OWN:
                    st["own"][mid] = v
            if st["mode"] == "study" and self.ai().get("status") == "done":
                st["score"] = score.score(st, self._findings())
            rv.save(self.review)
        return self.state(light=True)

    def to_quick(self, body: dict) -> dict:
        with self.lock:
            st = self.review["study"]
            if st.get("submitted") or st.get("finished"):
                raise ValueError("already submitted")
            st["mode"] = "quick"
            rv.save(self.review)
        return self.state(light=True)

    def retry_ai(self, body: dict) -> dict:
        self.start_ai(retry=True)
        return self.state(light=True)

    def finish(self, body: dict) -> dict:
        with self.lock:
            st = self.review["study"]
            if st.get("finished"):
                return self.state(light=True)
            ai = self.ai()
            if st["mode"] == "study" and not st.get("submitted"):
                raise ValueError("submit your review first, or switch to quick mode")
            if ai.get("status") in ("pending", "running"):
                raise ValueError("the AI review is still running")
            findings = self._findings()
            if st["mode"] == "study" and ai.get("status") == "done":
                st["score"] = score.score(st, findings)
            gitops.set_baseline(self.repo, self.review["head"])  # first: if it fails, nothing is "finished"
            st["finished"] = rv.now()
            rv.save(self.review)
            if ai.get("status") == "done":
                rv.record(score.history_entry(self.review, findings, st["finished"]))
        self.done.set()
        return self.state(light=True)


def serve(session: Session, port: int = 0, open_browser: bool = True, announce=print) -> None:
    token = secrets.token_urlsafe(18)
    page = resources.files("sus").joinpath("ui/index.html").read_bytes()
    actions = {
        "/api/draft": session.draft, "/api/submit": session.submit, "/api/judge": session.judge,
        "/api/quick": session.to_quick, "/api/retry-ai": session.retry_ai, "/api/finish": session.finish,
    }
    allowed_hosts: set = set()

    class Handler(BaseHTTPRequestHandler):
        server_version = "sus"

        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if ctype.startswith("text/html"):
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                 "connect-src 'self'; img-src data:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self) -> bool:  # blocks DNS-rebinding pages from reaching the API
            return self.headers.get("Host", "") in allowed_hosts

        def _authed(self) -> bool:
            return self._host_ok() and secrets.compare_digest(self.headers.get("X-Sus-Token", ""), token)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            if path == "/":
                return self._send(200, page, "text/html; charset=utf-8")
            if path == "/api/state":
                if not self._authed():
                    return self._send(403, {"error": "forbidden"})
                try:
                    return self._send(200, session.state(light="light=1" in query))
                except Exception as e:  # a JSON error beats a dropped connection
                    return self._send(500, {"error": f"{type(e).__name__}: {e}"})
            if path == "/api/file":
                if not self._authed():
                    return self._send(403, {"error": "forbidden"})
                try:
                    wanted = parse_qs(query).get("path", [""])[0]
                    return self._send(200, {"lines": session.file_lines(wanted)})
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self.close_connection = True
                return self._send(413, {"error": "body too large"})
            raw = self.rfile.read(length)  # always drain: Windows resets a socket with unread data
            if not self._authed():
                return self._send(403, {"error": "forbidden"})
            action = actions.get(self.path)
            if not action:
                return self._send(404, {"error": "not found"})
            try:
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "invalid JSON"})
            try:
                return self._send(200, action(body))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # report, don't crash the server
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    httpd = _Server(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    real_port = httpd.server_address[1]
    allowed_hosts.update({f"127.0.0.1:{real_port}", f"localhost:{real_port}"})
    url = f"http://127.0.0.1:{real_port}/#{token}"

    def stop_after_finish():
        session.done.wait()
        time.sleep(1.5)  # let the page fetch its final state
        httpd.shutdown()

    threading.Thread(target=stop_after_finish, daemon=True).start()
    announce(url)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
