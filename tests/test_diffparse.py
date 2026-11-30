from sus.diffparse import annotate, changed_new_lines, parse

SAMPLE = """diff --git a/a.py b/a.py
index 1111111..2222222 100644
--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@ def f():
 x = 1
-y = 2
+y = 3
 z = 4
diff --git a/new file.txt b/new file.txt
new file mode 100644
index 0000000..e69de29
--- /dev/null
+++ b/new file.txt
@@ -0,0 +1,2 @@
+hello
+-- not a header
\\ No newline at end of file
diff --git a/old.py b/old.py
deleted file mode 100644
index 3333333..0000000
--- a/old.py
+++ /dev/null
@@ -1 +0,0 @@
-gone
diff --git a/img.png b/img.png
index 4444444..5555555 100644
Binary files a/img.png and b/img.png differ
diff --git a/x.py b/y.py
similarity index 100%
rename from x.py
rename to y.py
"""


def test_parses_every_kind_of_file():
    files = parse(SAMPLE)
    assert [f["path"] for f in files] == ["a.py", "new file.txt", "old.py", "img.png", "y.py"]
    assert [f["status"] for f in files] == ["modified", "added", "deleted", "modified", "renamed"]
    assert files[1]["old_path"] is None
    assert files[4]["old_path"] == "x.py" and files[4]["hunks"] == []
    assert files[3]["binary"] is True


def test_lines_and_numbers():
    a = parse(SAMPLE)[0]
    lines = a["hunks"][0]["lines"]
    assert [ln["t"] for ln in lines] == [" ", "-", "+", " "]
    assert lines[1] == {"t": "-", "o": 2, "n": None, "a": 2, "s": "y = 2"}
    assert lines[2]["n"] == 2 and lines[3]["n"] == 3
    assert a["added"] == 1 and a["removed"] == 1
    assert a["hunks"][0]["section"] == "def f():"


def test_content_that_looks_like_headers_stays_content():
    new = parse(SAMPLE)[1]
    assert [ln["s"] for ln in new["hunks"][0]["lines"]] == ["hello", "-- not a header"]
    assert new["added"] == 2


def test_changed_lines_and_annotation():
    a = parse(SAMPLE)[0]
    assert changed_new_lines(a) == {2}
    text = annotate(a)
    assert "     2 + y = 3" in text
    assert "       - y = 2" in text


def test_crlf_and_quoted_paths():
    diff = ('diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n--- "a/caf\\303\\251.py"\n'
            '+++ "b/caf\\303\\251.py"\n@@ -1 +1 @@\n-a\r\n+b\r\n')
    f = parse(diff)[0]
    assert f["path"] == "café.py"
    assert [ln["s"] for ln in f["hunks"][0]["lines"]] == ["a", "b"]
