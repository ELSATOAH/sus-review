"""Stand-in for `claude -p`: reads the prompt on stdin, flags the first added line it sees."""
import json
import os
import re
import sys

prompt = sys.stdin.read()
mode = os.environ.get("FAKE_AI_MODE", "")
if mode == "fail":
    print("boom", file=sys.stderr)
    sys.exit(3)
if mode == "slow":  # for manual UI checks while the AI is "running"
    import time
    time.sleep(15)
if mode == "garbage":
    print("Looks fine to me!")
    sys.exit(0)

if "Plant exactly ONE subtle bug" in prompt:  # drill: invert the first `if`, or rewrite everything
    code = re.search(r"```\n(.*)```", prompt, re.S).group(1)
    code = "def other():\n    return 1\n" if mode == "rewrite" else code.replace("if ", "if not ", 1)
    print(json.dumps({"code": code, "category": "correctness", "title": "inverted condition",
                      "why": "the branch runs for the wrong inputs", "verify": "read the if",
                      "lesson": "check every condition's direction"}))
    sys.exit(0)

file = re.search(r"^FILE: (.+)$", prompt, re.M)
plus = re.search(r"^\s*(\d+) \+ ", prompt, re.M)
findings = []
if file and plus:
    findings.append({
        "file": file.group(1).strip(), "line": int(plus.group(1)), "severity": "high",
        "category": "edge-case", "title": "fake finding", "why": "because", "verify": "run it",
        "lesson": "look at the edges",
    })
print("Here you go:\n```json\n" + json.dumps({"summary": "fake review", "findings": findings, "big_o": []}) + "\n```")
