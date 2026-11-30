from sus import score


def F(id, line, end=None, sev="medium", cat="edge-case", file="a.py"):
    return {"id": id, "file": file, "line": line, "end_line": end or line, "severity": sev,
            "category": cat, "title": id, "lesson": f"lesson {id}"}


def M(id, line, end=None, file="a.py"):
    return {"id": id, "file": file, "line": line, "end_line": end or line, "category": "", "note": ""}


def test_match_uses_line_tolerance_and_file():
    f2m, m2f = score.match([M("m1", 10)], [F("f1", 12, 13), F("f2", 20), F("f3", 10, file="b.py")])
    assert f2m == {"f1": ["m1"], "f2": [], "f3": []}
    assert m2f == {"m1": ["f1"]}


def test_score_counts_catches_misses_and_beating_the_ai():
    findings = [F("f1", 10, sev="high"), F("f2", 30, cat="security"), F("f3", 50)]
    study = {
        "marks": [M("m1", 11), M("m2", 80), M("m3", 90)],
        "judgments": {"f1": "real", "f2": "real", "f3": "false"},
        "own": {"m2": "real", "m3": "withdrawn"},
        "verdict": "ship", "seconds": 120,
    }
    sc = score.score(study, findings)
    assert sc["caught"] == ["f1"] and sc["missed"] == ["f2"] and sc["beat_ai"] == ["m2"]
    assert (sc["found"], sc["total"]) == (2, 3)
    assert sc["precision"] == 2 / 3 and sc["ai_false"] == ["f3"]
    assert sc["risky_ship"] is True and sc["missed_categories"] == {"security": 1}


def test_clean_change_has_no_ratios():
    sc = score.score({"marks": [], "judgments": {"f1": "false"}, "own": {}, "verdict": "ship"}, [F("f1", 1)])
    assert sc["total"] == 0 and sc["recall"] is None and sc["precision"] is None and not sc["risky_ship"]


def test_checklist_starts_generic_then_learns_from_misses():
    assert score.checklist([])["personal"] is False
    hist = [
        {"mode": "study", "missed": [{"category": "edge-case", "lesson": "null means missing"}], "score": {}},
        {"mode": "study", "missed": [{"category": "edge-case", "lesson": "empty list"},
                                     {"category": "security", "lesson": "escape html"}], "score": {}},
        {"mode": "quick", "missed": [{"category": "tests", "lesson": "ignored"}], "score": {}},
    ]
    cl = score.checklist(hist)
    assert cl["personal"] is True
    assert [i["category"] for i in cl["items"]] == ["edge-case", "security"]
    assert cl["items"][0]["misses"] == 2 and cl["items"][0]["lessons"] == ["empty list", "null means missing"]


def test_stats_compares_recent_with_earlier():
    def entry(recall, seconds):
        return {"mode": "study", "score": {"recall": recall, "precision": 1.0, "seconds": seconds}, "beat_ai": [], "ai_false": 1}
    hist = [entry(0.2, 600)] * 10 + [entry(0.8, 300)] * 10 + [{"mode": "quick", "score": {}, "ai_false": 2}]
    st = score.stats(hist)
    assert st["studies"] == 20 and st["quick"] == 1
    assert round(st["recall_last"], 2) == 0.8 and round(st["recall_prev"], 2) == 0.2
    assert st["seconds_last"] == 300 and st["seconds_prev"] == 600 and st["ai_false"] == 22
