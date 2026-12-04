"""`sus`: review what changed since your last review. See `sus --help`."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, gitops, hook, score
from . import review as rv
from .util import config

COMMANDS = {"review", "check", "drill", "init", "done", "stats", "hook", "prep"}
SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}


def _fail(msg: str, code: int = 2):
    print(f"sus: {msg}", file=sys.stderr)
    raise SystemExit(code)


def _repo(path: str) -> str:
    repo = gitops.repo_root(path)
    if not repo:
        _fail(f"{os.path.abspath(path)} is not in a git repository.\n"
              "     Run `sus init` there to start tracking it (creates a repo; nothing is committed).")
    return repo


def _base(repo: str, args) -> str | None:
    if args.all:
        return gitops.EMPTY_TREE
    if args.since:
        try:
            return gitops.tree_of(repo, args.since)
        except gitops.GitError:
            _fail(f"unknown revision {args.since!r}")
    return gitops.baseline(repo) or gitops.head_tree(repo)


def _change(args):
    """(repo, base, head), or None after printing why there is nothing to review."""
    repo = _repo(args.path)
    base = _base(repo, args)
    head = gitops.snapshot(repo)
    out = sys.stderr if getattr(args, "json", False) else sys.stdout  # --json: stdout is only JSON
    if base is None:
        gitops.set_baseline(repo, head)
        print("sus: first run here and the repo has no commits. Recorded the current state as reviewed;\n"
              "     from now on `sus` shows what changes. To review the whole project now: sus --all", file=out)
        return None
    if base == head:
        print("sus: nothing changed since your last review.", file=out)
        return None
    return repo, base, head


def _wait_for_ai(repo, base, head, review) -> dict:
    state = rv.run_ai(repo, base, head, review)
    while state.get("status") == "running":  # another process (the hook) is already on it
        time.sleep(2)
        state = rv.ai_state(review["key"]) or {"status": "error", "error": "AI state vanished"}
    return state


# ---- commands ------------------------------------------------------------------------------
def cmd_review(args) -> int:
    from .server import Session, serve

    change = _change(args)
    if not change:
        return 0
    repo, base, head = change
    review = rv.load_or_build(repo, base, head)
    if not review["files"]:
        gitops.set_baseline(repo, head)
        print("sus: only lockfiles, minified or secret files changed; nothing to review.")
        return 0
    mode = "quick" if args.quick else "study" if args.study else config()["mode"]
    session = Session(repo, review, mode, ai_enabled=not args.no_ai)
    session.start_ai()
    s = review["stats"]
    print(f"sus: {review['repo_name']}: {s['files']} file(s), +{s['added']} -{s['removed']}, "
          f"{review['study']['mode']} mode")

    def announce(url):  # flush: when piped, the URL must show up before the server blocks
        print(f"     {url}\n     Finish the review in the page, or Ctrl+C to stop (progress is saved).", flush=True)

    serve(session, port=args.port, open_browser=not args.no_browser, announce=announce)
    if session.done.is_set():
        st = review["study"]
        sc = st.get("score")
        if sc and sc.get("total"):
            print(f"sus: you found {sc['found']} of {sc['total']} real problems"
                  f" in {_fmt_time(st.get('seconds'))}. Baseline moved; next `sus` shows only newer changes.")
        else:
            print("sus: reviewed. Baseline moved; next `sus` shows only newer changes.")
    return 0


def cmd_drill(args) -> int:
    from . import ai, drill
    from .server import Session, serve

    hint = "\n     To practise without an AI or a repo: sus drill --builtin"
    if args.builtin:
        drill_repo, review = drill.builtin()
    else:
        repo = gitops.repo_root(args.path)
        if not repo:
            _fail(f"{os.path.abspath(args.path)} is not in a git repository." + hint)
        only = None
        if args.file:
            only = os.path.relpath(os.path.abspath(args.file), repo).replace(os.sep, "/")
            if only.startswith("../"):
                _fail(f"{args.file} is not inside {repo}")
        print("sus: planting one subtle bug in a function from your code (takes ~15s)...", flush=True)
        try:
            drill_repo, review = drill.create(repo, only=only)
        except (drill.DrillError, ai.AIError) as e:
            _fail(str(e) + hint)
    session = Session(drill_repo, review, "study", ai_enabled=True)
    d = review["drill"]
    print(f"sus: {'built-in ' if args.builtin else ''}drill on {d['function']} ({d['file']}). "
          "Find the bug, mark it, lock in.")

    def announce(url):
        note = "No AI, nothing sent anywhere." if args.builtin else "Your own files are untouched; this is a copy."
        print(f"     {url}\n     {note}", flush=True)

    serve(session, port=args.port, open_browser=not args.no_browser, announce=announce)
    sc = review["study"].get("score")
    if session.done.is_set() and sc:
        print("sus: you found it." if sc["found"] else "sus: missed it. The lesson went into your checklist.")
    return 0


def cmd_check(args) -> int:
    change = _change(args)
    if not change:
        if args.json:
            print(json.dumps({"changed": False}))
        return 0
    repo, base, head = change
    review = rv.load_or_build(repo, base, head)
    ai = {"status": "off"} if args.no_ai else _wait_for_ai(repo, base, head, review)
    if args.json:
        print(json.dumps({
            "changed": True, "repo": repo, "base": base, "head": head, "stats": review["stats"],
            "intent": review.get("intent") or [], "complexity": review["complexity"], "ai": ai,
        }, indent=2))
    else:
        _print_check(review, ai)
    if ai.get("status") == "error":
        return 2
    limit = SEVERITY_RANK.get(args.fail_on)
    worst = max((SEVERITY_RANK[f["severity"]] for f in ai.get("findings", [])), default=0)
    return 1 if limit and worst >= limit else 0


def cmd_init(args) -> int:
    path = os.path.abspath(args.path)
    repo = gitops.repo_root(path)
    created = False
    if not repo:
        gitops.init(path)
        repo, created = gitops.repo_root(path), True
    if gitops.baseline(repo) and not args.force:
        print(f"sus: already tracking {repo}. Run `sus` to review changes (or `sus init --force` to reset).")
        return 0
    count, size, per_dir = gitops.untracked_size(repo)
    if count > gitops.SNAPSHOT_LIMITS[0] or size > gitops.SNAPSHOT_LIMITS[1]:
        biggest = sorted(per_dir.items(), key=lambda kv: -kv[1])[:5]
        listing = "\n".join(f"       {d:<30} {b / 1e6:,.0f} MB" for d, b in biggest)
        _fail(f"{count:,} untracked files ({size / 1e6:,.0f} MB) would be snapshotted. Biggest folders:\n"
              f"{listing}\n     Add the ones that aren't source code to .gitignore, then run `sus init` again.")
    gitops.set_baseline(repo, gitops.snapshot(repo))
    if created:
        print(f"sus: created a git repository in {repo} (nothing committed; dependencies and build folders ignored).")
    print("sus: recorded the current state as reviewed. Let your AI change things, then run `sus`.")
    if not hook.installed():
        print("     Tip: `sus hook install` makes Claude Code prepare each review in the background.")
    return 0


def cmd_done(args) -> int:
    change = _change(args)
    if change:
        gitops.set_baseline(change[0], change[2])
        print("sus: marked the current state as reviewed (no review recorded).")
    return 0


def cmd_stats(args) -> int:
    hist = rv.history()
    st, cl = score.stats(hist), score.checklist(hist)
    if args.json:
        print(json.dumps({"stats": st, "checklist": cl}, indent=2))
        return 0
    if not st["studies"]:
        print("sus: no study reviews yet. Run `sus` after your AI changes something,\n"
              "     or practise right now: sus drill --builtin")
    else:
        print(f"sus: {st['studies']} study review(s), {st['quick']} quick")
        print(f"     catch rate     {_pct(st['recall_last'])} last 10" + _vs(st["recall_prev"], _pct))
        print(f"     precision      {_pct(st['precision_last'])} of your marks were real problems")
        print(f"     time           {_fmt_time(st['seconds_last'])} median" + _vs(st["seconds_prev"], _fmt_time))
        if st["per100_last"] is not None:
            print(f"     speed          {_fmt_time(st['per100_last'])} per 100 changed lines"
                  + _vs(st["per100_prev"], _fmt_time))
        if st["drills"]:
            print(f"     drills         {st['drills']} done, found {_pct(st['drill_recall_last'])} of planted bugs (last 10)")
        print(f"     beat the AI    {st['beat_ai']} real problem(s) you found that the AI missed")
        print(f"     AI was wrong   {st['ai_false']} finding(s) you rejected as false alarms")
        if st["risky_ships"]:
            print(f"     risky ships    {st['risky_ships']} time(s) you said ship with a real high-severity problem")
    print("\nYour checklist" + (" (from what you miss most):" if cl["personal"] else " (starter):"))
    for i, item in enumerate(cl["items"], 1):
        head = f"{item['category']} ({item['misses']} missed): " if cl["personal"] else ""
        print(f"  {i}. {head}{item['check']}")
        for lesson in item.get("lessons", []):
            print(f"       you missed: {lesson}")
    return 0


def cmd_hook(args) -> int:
    try:
        if args.action == "install":
            path = hook.install()
            print(f"sus: Stop hook installed in {path} (backup: {path.name}.sus-backup).\n"
                  "     In repos where you've used sus, each Claude turn that changes code starts\n"
                  "     an AI review in the background (one `claude -p` call per change).")
        elif args.action == "uninstall":
            print("sus: hook removed." if hook.uninstall() else "sus: hook was not installed.")
        else:
            print(f"sus: hook {'installed' if hook.installed() else 'not installed'} ({hook.settings_path()})")
    except RuntimeError as e:
        _fail(str(e))
    return 0


def cmd_prep(args) -> int:
    if os.environ.get("SUS_INSIDE"):
        return 0  # we are inside our own reviewer; never recurse
    if not args.hook:
        state = rv.run_ai(args.repo, args.base, args.head)
        print(f"{rv.now()} {args.repo} {args.head[:12]}: {state.get('status')} {state.get('error', '')}".rstrip())
        return 0
    try:  # Claude Code Stop hook: be fast, be silent, never fail the turn
        data = {}
        if not sys.stdin.isatty():
            try:
                data = json.loads(sys.stdin.read() or "{}")
            except ValueError:
                data = {}
        repo = gitops.repo_root(data.get("cwd") or os.getcwd())
        base = repo and gitops.baseline(repo)  # only repos you've used sus in
        if not base:
            return 0
        head = gitops.snapshot(repo)
        if head != base and rv.ai_state(rv.key_for(repo, base, head)) is None:
            rv.spawn_ai(repo, base, head)
    except Exception:
        pass
    return 0


# ---- output helpers --------------------------------------------------------------------------
def _pct(x) -> str:
    return "  -  " if x is None else f"{x * 100:3.0f}%"


def _fmt_time(seconds) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    return f"{seconds // 60}m{seconds % 60:02d}s"


def _vs(prev, fmt) -> str:
    return "" if prev is None else f"  (before: {fmt(prev)})"


def _print_check(review: dict, ai: dict) -> None:
    s = review["stats"]
    print(f"sus check: {review['repo_name']}: {s['files']} file(s), +{s['added']} -{s['removed']}")
    for f in review["files"]:
        print(f"  {f['status']:<9} {f['path']}  +{f['added']} -{f['removed']}")
    asked = review.get("intent") or []
    if asked:
        latest = " ".join(asked[-1]["text"].split())
        print(f"\nYou asked for ({len(asked)} prompt(s) since your last review), latest: "
              + (latest[:117] + "..." if len(latest) > 120 else latest))
    hot = [c for c in review["complexity"] if c["level"] != "ok"]
    print(f"\nComplexity: {len(review['complexity'])} changed function(s), {len(hot)} flagged")
    for c in hot:
        print(f"  {c['level'].upper():<5} {c['file']}:{c['start']} {c['name']}: "
              + "; ".join(fl["text"] for fl in c["flags"]))
    status = ai.get("status")
    if status == "off":
        return
    if status == "error":
        print(f"\nAI review failed: {ai.get('error')}")
        return
    findings = ai.get("findings", [])
    print(f"\nAI review ({ai.get('seconds', '?')}s): {ai.get('summary', '')}")
    if not findings:
        print("  no findings")
    for f in sorted(findings, key=lambda f: -SEVERITY_RANK[f["severity"]]):
        print(f"  {f['severity'].upper():<6} {f['file']}:{f['line']} [{f['category']}] {f['title']}")
        for label in ("why", "verify"):
            if f.get(label):
                print(f"         {label}: {f[label]}")
    for b in ai.get("big_o", []):
        print(f"  big-O  {b['file']} {b['function']}: {b['big_o']}  {b['note']}")


# ---- entry ---------------------------------------------------------------------------------
def _change_args(p) -> None:
    p.add_argument("path", nargs="?", default=".", help="any folder inside the repo (default: here)")
    p.add_argument("--since", metavar="REV", help="review against a commit or branch instead of your last review")
    p.add_argument("--all", action="store_true", help="review the whole project as if it were new")
    p.add_argument("--no-ai", action="store_true", help="diff and complexity only; no AI call")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sus",
        description="Is this AI code sus? Review what changed since your last review: diff, complexity, "
                    "AI findings, and a study mode that scores you against the AI.",
        epilog="Run `sus` with no command to open a review. Data lives in ~/.sus (override with SUS_HOME).",
    )
    p.add_argument("--version", action="version", version=f"sus {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    r = sub.add_parser("review", help="(default) open the review page in your browser")
    _change_args(r)
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--study", action="store_true", help="you review first, then the AI's findings are revealed")
    mode.add_argument("--quick", action="store_true", help="show the AI's findings right away")
    r.add_argument("--port", type=int, default=0, help="port for the local page (default: random)")
    r.add_argument("--no-browser", action="store_true", help="print the URL instead of opening a browser")
    r.set_defaults(func=cmd_review)

    c = sub.add_parser("check", help="review in the terminal (for CI, scripts and AI agents)")
    _change_args(c)
    c.add_argument("--json", action="store_true", help="machine-readable output")
    c.add_argument("--fail-on", choices=["high", "medium", "low", "never"], default="high",
                   help="exit 1 if a finding is at least this severe (default: high)")
    c.set_defaults(func=cmd_check)

    dr = sub.add_parser("drill", help="practice: the AI plants one bug in a function from your code; find it")
    dr.add_argument("path", nargs="?", default=".", help="any folder inside the repo (default: here)")
    which = dr.add_mutually_exclusive_group()
    which.add_argument("--file", help="pick the function from this file")
    which.add_argument("--builtin", action="store_true",
                       help="a hand-written exercise instead of your code: no AI, no repo, nothing sent anywhere")
    dr.add_argument("--port", type=int, default=0)
    dr.add_argument("--no-browser", action="store_true")
    dr.set_defaults(func=cmd_drill)

    i = sub.add_parser("init", help="start tracking a folder: changes from now on get reviewed")
    i.add_argument("path", nargs="?", default=".")
    i.add_argument("--force", action="store_true", help="reset the baseline to the current state")
    i.set_defaults(func=cmd_init)

    d = sub.add_parser("done", help="mark the current state as reviewed without reviewing")
    _change_args(d)
    d.set_defaults(func=cmd_done)

    s = sub.add_parser("stats", help="your catch rate, speed and personal checklist")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_stats)

    h = sub.add_parser("hook", help="install the Claude Code hook that prepares reviews in the background")
    h.add_argument("action", choices=["install", "uninstall", "status"])
    h.set_defaults(func=cmd_hook)

    pr = sub.add_parser("prep")  # internal: background AI run and the hook entry point
    pr.add_argument("--hook", action="store_true")
    pr.add_argument("--repo")
    pr.add_argument("--base")
    pr.add_argument("--head")
    pr.set_defaults(func=cmd_prep)
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # AI text can hold characters the console can't print
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help", "--version")):
        argv.insert(0, "review")
    args = parser().parse_args(argv)
    if args.cmd == "prep" and not args.hook and not (args.repo and args.base and args.head):
        _fail("prep needs --hook or --repo/--base/--head")
    try:
        return args.func(args)
    except gitops.GitError as e:
        _fail(f"git error: {e}")
    except KeyboardInterrupt:
        return 130
