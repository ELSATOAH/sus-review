# sus

**Is this AI code sus?** `sus` shows you what your AI just changed, how complex the changed code is,
and what an AI reviewer thinks is wrong with it. In **study mode** you review first, then the
AI's findings are revealed, and you score yourself: what you caught, what you missed, what you
caught that the AI didn't. Your misses become your personal checklist, so you get faster and
sharper at verifying AI output instead of handing that skill to another AI.

Works with any language and any AI coding tool (Claude Code, Copilot, Cursor, pasted ChatGPT code):
it reads the change from git, not from the tool.

```
sus init                # once per project: "everything as it is now counts as reviewed"
# ... let your AI change things ...
sus                     # opens the review page for everything since your last review
```

Try it in a minute, without an AI, a repo or any setup: `pipx install sus-review && sus drill --builtin`
gives you a short function with one planted bug to find.

![Study mode after the reveal: your marks, the AI's findings, what you caught and missed](docs/review.png)

## What you get

- **The change**: a clean diff of everything since your last review, including new
  untracked files. Lockfiles, minified bundles and secret files are left out. **Show whole file**
  when three lines of context aren't enough (the AI reviewer gets whole functions, so you can too).
- **What you asked for**: with Claude Code, sus shows the prompts you gave it since your last review
  above the diff, and the AI reviewer checks the change against them: the part of your ask it
  skipped, and the changes nobody asked for. These are the most common ways AI code goes wrong,
  and no diff alone can show them.
- **Complexity**: for every function the change touches: cyclomatic complexity (CCN = the number of
  paths through the function = the tests you need to cover every branch), length, parameters,
  nesting depth, and how much the change grew it. About 20 languages via
  [lizard](https://github.com/terryyin/lizard). The AI adds big-O notes for anything worse than linear.
- **AI review**: findings with severity, a concrete failure scenario, *how to check it yourself
  in under a minute*, and the general lesson. Runs `claude -p` with no tools, or any AI CLI you set.
- **Study mode**: you mark the lines you find sus and give a verdict (ship / needs fixes / reject)
  *before* you see the AI's findings. Then you judge each finding as real or a false alarm (the AI is
  not ground truth), and get scored on catch rate, precision, time and risky ships.
- **Drills**: `sus drill` has the AI plant one subtle bug in a real function from your own code
  (in a copy; your files are never touched). You find it. The bug's location comes from diffing
  the original against the planted version, so the score is objective, with no judging needed.
  The reveal shows the original lines next to the lesson. `sus drill --builtin` uses hand-written
  exercises instead (Python, JavaScript, Go): no AI, no repo, nothing sent anywhere.
- **Your checklist**: built from the categories you miss most, with the lessons from your own
  misses. `sus stats` shows whether you are getting better and faster (time per 100 changed lines,
  so big and small changes compare fairly).
- **Copy fix prompt**: one click turns the confirmed problems into a prompt for your AI to fix them.

## Install

Needs Python 3.9+ and git. For the default AI review, [Claude Code](https://claude.com/claude-code)
(`claude` on your PATH, logged in).

```
pipx install sus-review
# or: python -m pip install --user sus-review
```

## Use

| Command | What it does |
|---|---|
| `sus` | Open the review page for everything since your last review (study mode by default). |
| `sus --quick` | Show the AI's findings right away. No score. |
| `sus --no-ai` | Diff, complexity and checklist only. Free and offline. |
| `sus --since main` | Review against a branch or commit instead of your last review. |
| `sus --all` | Review the whole project as if it were new. |
| `sus drill` | Practice: find a bug the AI planted in one of your functions. `--file F` to pick the file. |
| `sus drill --builtin` | Practice on a hand-written exercise. Works anywhere, offline, no AI needed. |
| `sus init` | Start tracking a folder. Creates a git repo if needed (nothing is committed). |
| `sus check` | Same review in the terminal. Exit code 1 on a high-severity finding (`--fail-on`), 2 if the AI failed. `--json` for scripts, CI and AI agents. |
| `sus done` | Mark the current state as reviewed without reviewing it. |
| `sus stats` | Your catch rate, precision, speed, trends, and your personal checklist. |
| `sus hook install` | Let Claude Code prepare reviews in the background (see below). |

Finishing a review in the page moves your baseline, so the next `sus` shows only newer changes.
Closing the page without finishing is fine: your marks are saved and come back next time.

### The study loop

1. Read the change. Click a line number to mark something sus (shift-click for a range), pick a
   category and say why.
2. Pick a verdict and press **Lock in & reveal AI review**. The AI has usually finished while you
   were reading; it starts the moment you run `sus`.
3. Each AI finding says whether you caught it. Judge each one: real problem, false alarm or unsure.
   Your marks the AI didn't flag: keep them as real ("I beat the AI") or withdraw them.
4. **Finish & score.** Real problems you missed go into your checklist.

Keys after the reveal: `j`/`k` next/previous finding, `r` real, `f` false alarm, `u` unsure
(judging moves you to the next finding).

### Claude Code hook

`sus hook install` adds a Stop hook to `~/.claude/settings.json` (a backup is written next to it).
After each Claude turn, in repos where you have used `sus`, it snapshots the change and starts the AI
review in a background process, so `sus` opens with the findings ready. The hook returns in about a
second and never fails a turn. Each changed state costs one `claude -p` call. `sus hook uninstall`
removes only its own entry. The hook starts Python without your project folder on its import path,
so a `sus.py` or `json.py` in your repo can never run through it.

### In CI or from an AI agent

```
sus check --since origin/main --fail-on high --json
```

## Configuration

Optional `~/.sus/config.json` (environment variables `SUS_AI_CMD`, `SUS_MODEL`, `SUS_MODE` override it):

```json
{
  "mode": "study",
  "model": "",
  "ai_cmd": "",
  "max_diff_kb": 300,
  "ai_timeout_s": 900,
  "read_prompts": true
}
```

- `model`: passed to Claude Code as `--model` (empty = its default).
- `ai_cmd`: use any other AI. It gets the prompt on stdin and must print a reply containing the
  JSON object. For example, a local model: `"ai_cmd": "ollama run qwen2.5-coder"`.
- `read_prompts`: show your Claude Code prompts since the last review and give them to the reviewer
  (see below). `false` turns it off.
- `SUS_HOME` moves the data folder (default `~/.sus`).

## What is sent to the AI

Only the diff of the changed files, with whole-function context where git can find it, the list of
changed files, the complexity flags (for a drill: the one function it plants the bug in), and your
prompts from Claude Code sessions that ran inside the repo since your last review (up to the last
10, each cut at 2,000 characters; `"read_prompts": false` stops this). sus reads those from Claude
Code's own session files in `~/.claude/projects` and never changes them. With the default reviewer
they go back to the same Claude that already saw them; with a custom `ai_cmd` they go to that AI.
Never sent, and never stored in a snapshot: secret files such as `.env`, `.env.*`, `.envrc`, `*.pem`,
`*.key`, `*.p12`, `*.pfx`, `*.jks`, `id_rsa*`, `id_ed25519*`, `.netrc`, `.npmrc`, `.pypirc`,
`.git-credentials`, `credentials.json`, `secrets.*`, `local.settings.json`, `*.tfvars`, `*.tfstate`,
`service-account*.json` (matched case-insensitively). Also left out: lockfiles and minified files. The default reviewer runs `claude -p` with no tools, no MCP servers, no hooks and no
plugins, so it cannot read other files or run anything. Diffs larger than `max_diff_kb` are cut per
file, and the prompt says which files were left out.

## How it works

- **Snapshots without touching your work**: `sus` writes the working tree into a git tree object
  through a temporary index. Your index, HEAD, branches and stash are untouched. The last reviewed
  state is a private ref, `refs/sus/reviewed` (it shows up in `git log --all` as
  "sus: reviewed snapshot").
- **Local page**: served on `127.0.0.1` on a random port, with a per-run token and a Host check, so
  other websites can't read or change your review.
- **Data**: `~/.sus/reviews/` (one JSON file per change, plus the AI result next to it; files
  untouched for 30 days are deleted), `~/.sus/history.jsonl` (your scores, kept),
  `~/.sus/prep.log` (background runs), `~/.sus/drills/` (the last 20 drills).

## Uninstall

```
sus hook uninstall
pipx uninstall sus-review
git update-ref -d refs/sus/reviewed     # in each repo you used it in
```
Then delete `~/.sus`.

## Known limits

- Complexity is structural (lizard), not big-O. The AI covers big-O, and it can be wrong.
- The score depends on your judgments of the AI's findings. Judge honestly, or the numbers lie to you.
- A review prepared by the hook is reused only if nothing changed since. Otherwise the AI runs
  again while you read.
- One AI run per change at a time (a lock file). A run that crashed is retried once it is older
  than the AI timeout.
- Drills need a language lizard can parse and a function with some branching (CCN 3+, 6-60 lines).
- "What you asked for" only knows Claude Code, and only sessions started inside the repo (or a
  folder in it). It shows prompts typed since your last review, so a review with `--since` or
  `--all` has none.

## Development

```
python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"   # bin/ on macOS/Linux
.venv/Scripts/python -m pytest -q
```
The tests use `tests/fake_ai.py` in place of `claude`, so they are free and offline.

MIT licensed.
