"""Hand-written drills for `sus drill --builtin`: no AI, no repo, nothing leaves your machine.

Each one is correct code plus `bug`, one (old, new) replacement that plants a mistake of the kind
AI assistants make. The bug's lines come from diffing the two, like the AI drills.
"""

EXERCISES = [
    {
        "id": "py-page", "file": "pagination.py", "function": "page", "category": "correctness",
        "code": '''def page(items, number, size=20):
    """Return page `number` of `items`. Pages are numbered from 1."""
    if size < 1:
        raise ValueError("size must be at least 1")
    if number < 1:
        return []
    start = (number - 1) * size
    return items[start:start + size]
''',
        "bug": ("start = (number - 1) * size", "start = number * size"),
        "title": "Page 1 starts at item 20, so the first page is never shown",
        "why": "page(items, 1) returns items[20:40]. With pages numbered from 1, page 1 must start at index 0.",
        "verify": "Work out `start` for number=1 by hand. It must be 0.",
        "lesson": "Wherever a page number, an index and an offset meet, check whether each one counts from 0 or 1.",
    },
    {
        "id": "py-settings", "file": "settings.py", "function": "load_settings", "category": "edge-case",
        "code": '''def load_settings(raw):
    """Build settings from a parsed config file. Missing keys get defaults."""
    retries = raw.get("retries", 3)
    timeout = raw.get("timeout_s", 30.0)
    if retries < 0:
        raise ValueError("retries can't be negative")
    if timeout <= 0:
        raise ValueError("timeout_s must be positive")
    return {"retries": int(retries), "timeout_s": float(timeout),
            "verbose": bool(raw.get("verbose", False))}
''',
        "bug": ('retries = raw.get("retries", 3)', 'retries = raw.get("retries") or 3'),
        "title": "retries: 0 in the config silently becomes 3",
        "why": "`0 or 3` is 3. Someone who turns retries off gets three retries, and three times the wait "
               "on every failing call.",
        "verify": "Evaluate `0 or 3` in a Python shell.",
        "lesson": "`x or default` replaces every falsy value (0, '', False, []), not just a missing one. "
                  "Use .get(key, default) or check for None.",
    },
    {
        "id": "py-upload-path", "file": "uploads.py", "function": "upload_path", "category": "security",
        "code": '''import os

UPLOAD_ROOT = "/srv/app/uploads"


def upload_path(user_id, filename):
    """Where to store a user's upload. Must never point outside that user's folder."""
    folder = os.path.realpath(os.path.join(UPLOAD_ROOT, str(user_id)))
    path = os.path.realpath(os.path.join(folder, filename))
    if os.path.commonpath([folder, path]) != folder:
        raise PermissionError("path escapes the upload folder")
    return path
''',
        "bug": ("if os.path.commonpath([folder, path]) != folder:", "if not path.startswith(folder):"),
        "title": "The prefix check lets user 1 write into user 12's folder",
        "why": "For user 1 and filename '../12/avatar.png' the path is /srv/app/uploads/12/avatar.png. "
               "That string starts with /srv/app/uploads/1, so the check passes.",
        "verify": "Try user_id=1, filename='../12/avatar.png'. Does it raise?",
        "lesson": "A path prefix check needs a separator boundary. Compare whole path parts (commonpath), not strings.",
    },
    {
        "id": "py-retry", "file": "net.py", "function": "fetch_with_retry", "category": "error-handling",
        "code": '''import time


def fetch_with_retry(fetch, url, attempts=3, delay=0.5):
    """Call fetch(url), retrying timeouts with exponential backoff."""
    last_error = None
    for attempt in range(attempts):
        try:
            return fetch(url)
        except TimeoutError as e:
            last_error = e
            if attempt < attempts - 1:
                time.sleep(delay * 2 ** attempt)
    raise last_error
''',
        "bug": ("    raise last_error\n", "    return None\n"),
        "title": "After the last timeout it returns None instead of failing",
        "why": "When all attempts time out the caller gets None, as if the fetch worked and found nothing. "
               "It crashes later, far from the cause, or quietly saves nothing.",
        "verify": "Pass a fetch that always raises TimeoutError. What comes back?",
        "lesson": "Every way out of a retry loop must return a real result or raise. Read what happens after the loop.",
    },
    {
        "id": "py-booking", "file": "booking.py", "function": "can_book", "category": "edge-case",
        "code": '''def can_book(bookings, start, end):
    """True if [start, end) is free. End times are exclusive: a 10-11 booking does not block 11-12."""
    if end <= start:
        raise ValueError("end must be after start")
    for b_start, b_end in bookings:
        if start < b_end and b_start < end:
            return False
    return True
''',
        "bug": ("if start < b_end and b_start < end:", "if start <= b_end and b_start <= end:"),
        "title": "A booking that starts when another ends is refused",
        "why": "With a 10-11 booking, can_book(bookings, 11, 12) is False because 11 <= 11. "
               "The docstring says ends are exclusive.",
        "verify": "Check the touching case: bookings=[(10, 11)], start=11, end=12.",
        "lesson": "At every comparison on a range boundary, ask: inclusive or exclusive? Then try the exact touching case.",
    },
    {
        "id": "py-batches", "file": "importer.py", "function": "insert_in_batches", "category": "correctness",
        "code": '''def insert_in_batches(db, rows, batch_size=500):
    """Insert all rows, batch_size at a time. Returns how many were inserted."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    inserted = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        db.insert_many(batch)
        inserted += len(batch)
    return inserted
''',
        "bug": ("range(0, len(rows), batch_size)", "range(0, len(rows) - 1, batch_size)"),
        "title": "Rows are lost: one row inserts nothing, 501 rows insert 500",
        "why": "range(0, len(rows) - 1, 500) stops before index 500 when there are 501 rows, and is empty for "
               "a single row. The return value only counts what was inserted, so nothing looks wrong.",
        "verify": "Run it in your head with 1 row: range(0, 0, 500) is empty.",
        "lesson": "A stray -1 or +1 in a loop bound: try the smallest input (1 item) and one past a full batch.",
    },
    {
        "id": "js-cart", "file": "cart.js", "function": "cartTotal", "category": "api-misuse",
        "code": '''function cartTotal(items, coupon) {
  if (!Array.isArray(items)) throw new TypeError("items must be an array");
  const subtotal = items.reduce((sum, item) => sum + item.price * item.qty, 0);
  const discount = coupon && subtotal >= coupon.minimum ? subtotal * coupon.percent / 100 : 0;
  return Math.round((subtotal - discount) * 100) / 100;
}
''',
        "bug": ("item.price * item.qty, 0);", "item.price * item.qty);"),
        "title": "reduce() has no start value: the total is NaN, and an empty cart throws",
        "why": "Without the 0, the first item object becomes `sum`. One item: subtotal is that object, so the "
               "total is NaN. Two or more: '[object Object]' string concatenation. Empty cart: TypeError.",
        "verify": "cartTotal([{price: 5, qty: 2}]) should be 10. Work out what reduce returns for one element.",
        "lesson": "Give reduce() a start value whenever the elements are not already the type of the result.",
    },
    {
        "id": "js-leaderboard", "file": "leaderboard.js", "function": "leaderboard", "category": "api-misuse",
        "code": '''function leaderboard(players, n = 10) {
  // players: [{name, score}], best first
  const ranked = players
    .filter(p => Number.isFinite(p.score))
    .sort((a, b) => b.score - a.score);
  return ranked.slice(0, n).map((p, i) => ({ rank: i + 1, name: p.name, score: p.score }));
}
''',
        "bug": (".sort((a, b) => b.score - a.score);", ".sort((a, b) => b.score > a.score);"),
        "title": "The sort comparator returns a boolean, so nothing gets sorted",
        "why": "sort() needs a negative, zero or positive number. `b.score > a.score` is true or false (1 or 0), "
               "never negative, so the engine can't tell 'before' from 'equal'. Scores [1, 5] stay as [1, 5].",
        "verify": "Run [1, 5].sort((a, b) => b > a) in a browser console.",
        "lesson": "A sort comparator returns a signed number (b - a), never a boolean.",
    },
    {
        "id": "js-save-all", "file": "sync.js", "function": "saveAll", "category": "concurrency",
        "code": '''async function saveAll(records, db) {
  // Save every record in order, then report how many were saved. Stops at the first failure.
  let saved = 0;
  for (const record of records) {
    await db.save(record);
    saved++;
  }
  return saved;
}
''',
        "bug": ("for (const record of records) {\n    await db.save(record);\n    saved++;\n  }",
                "records.forEach(async (record) => {\n    await db.save(record);\n    saved++;\n  });"),
        "title": "forEach doesn't wait for async callbacks: it returns 0 before anything is saved",
        "why": "forEach ignores the promises its callback returns. saveAll returns 0 right away, the saves run "
               "in parallel in the background, and a failed save becomes an unhandled rejection that stops nothing.",
        "verify": "With a db.save that takes a second, what does saveAll return, and when?",
        "lesson": "Never hand an async function to forEach. Use for...of with await, or await Promise.all(...).",
    },
    {
        "id": "go-fetch", "file": "fetch.go", "function": "fetchJSON", "category": "error-handling",
        "code": '''package api

import (
    "encoding/json"
    "fmt"
    "net/http"
)

func fetchJSON(client *http.Client, url string, out any) error {
    resp, err := client.Get(url)
    if err != nil {
        return fmt.Errorf("GET %s: %w", url, err)
    }
    defer resp.Body.Close()
    if resp.StatusCode != http.StatusOK {
        return fmt.Errorf("GET %s: %s", url, resp.Status)
    }
    return json.NewDecoder(resp.Body).Decode(out)
}
''',
        "bug": ("if resp.StatusCode != http.StatusOK {", "if resp.StatusCode >= 500 {"),
        "title": "Only 5xx counts as an error: a 404 is decoded as if it were data",
        "why": "A 404 or 401 whose body is JSON, like {\"error\": \"not found\"}, decodes into `out` without an "
               "error. Its fields stay zero and the caller thinks the fetch worked.",
        "verify": "Follow a 404 with the body {\"error\": \"not found\"} down to Decode. What does the caller get?",
        "lesson": "Check what counts as success. A status check that rejects only some failures lets the rest through as data.",
    },
]
