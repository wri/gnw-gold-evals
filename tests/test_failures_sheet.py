"""tools/failures_sheet.py: the workbook of questions a BENCHMARK run did not get
right every time."""

import gzip
import json
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import failures_sheet as fs  # noqa: E402

RUN = "20261126T163354Z_prod"
PREV = "20261120T172336Z_prod"
OLDER = "20261119T115511Z_prod"
PLACE_OK = {"aoi_id_match": 1.0, "date_coverage": 0.0}
PLACE_BAD = {"aoi_id_match": 0.0, "date_coverage": 1.0}


def question(qid, uid, trials_right, *, verdict=None, run_id=RUN, errors=None):
    if verdict is None:
        verdict = "pass" if sum(trials_right) * 2 > len(trials_right) else "fail"
    return {
        "id": qid, "uid": uid, "run_id": run_id, "query": f"Question {qid}?",
        "verdict": verdict, "trials_right": trials_right,
        "attempt_errors": errors or [None] * len(trials_right),
        "primary_failure": None if verdict == "pass" else "retrieval",
        "expected": {"aoi_ids": "COD.2", "dataset_id": "4|8"},
        "type": "quantification", "use_cases": ["UC1"], "place": "Country",
        "benchmark_id": f"bm-{qid}",
        "attempts": [{"tools": ["pick_aoi", "pull_data"], "aoi_ids": ["COD.2"],
                      "dataset_id": "4", "charts": 1}] * len(trials_right),
        "trace_url": None,
    }


def page(run_id, started, questions, *, trials=3, environment="prod"):
    every = sum(all(q["trials_right"]) for q in questions)
    passed = sum(q["verdict"] == "pass" for q in questions)
    n = len(questions)
    return {
        "run": {"run_id": run_id, "started": started, "environment": environment,
                "ff": None, "num_trials": trials},
        "summary": {"scored": n, "passed": passed, "majority": passed / n,
                    "every_time": every / n, "any_time": 1.0},
        "types": [{"key": "quantification", "label": "Quantification"}],
        "use_cases": [{"key": "UC1", "label": "Alert monitoring and response"}],
        "questions": questions,
    }


def trials_for(checks_per_trial, no_answer=()):
    return [{"checks": c, "latency_s": 10.0 + i, **({"no_answer": True} if i in no_answer else {})}
            for i, c in enumerate(checks_per_trial)]


@pytest.fixture
def repo(tmp_path):
    """A checkout with one run (4 questions), its page, an earlier canonical run
    and the saved agent states. a: right every time (not in the sheet); b: wrong
    on most and newly wrong; c: right on most, was right every time; d: wrong on
    all, voided since, one attempt with no reply and one with empty reply text."""
    root = tmp_path / "repo"
    res = root / "results" / "benchmark"
    for d in ("runs", "pages", f"artifacts/{RUN}"):
        (res / d).mkdir(parents=True)
    (root / "cases").mkdir()
    (root / "benchmarks").mkdir()
    (root / "cases" / "zeno_catalog.json").write_text(json.dumps({"datasets": [
        {"dataset_id": "4", "dataset_name": "Tree cover loss"},
        {"dataset_id": "8", "dataset_name": "Tree cover loss by driver"}]}))
    (root / "benchmarks" / "2026.json").write_text(json.dumps({"errata": [
        {"uid": "uid-d", "date": "2026-11-27", "reason": "The case was too strict."}]}))
    (root / "results" / "index.json").write_text(json.dumps({"benchmarks": {"2026": {
        "canonical_runs": [OLDER, PREV, RUN]}}}))

    qs = [
        question("ch-a", "uid-a", [True, True, True]),
        question("ch-b", "uid-b", [False, True, False]),
        question("ch-c", "uid-c", [True, False, True]),
        question("ch-d", "uid-d", [False, False, False],
                 errors=[None, None, {"kind": "no_answer"}]),
    ]
    (res / "pages" / f"{RUN}.json").write_text(json.dumps(page(RUN, "2026-11-26T16:33:54Z", qs)))
    prev = [
        question("ch-a", "uid-a", [True, True, True], run_id=PREV),
        question("ch-b", "uid-b", [True, True, False], run_id=PREV),
        question("ch-c", "uid-c", [True, True, True], run_id=PREV),
        question("ch-d", "uid-d", [False, False, True], run_id=PREV),
    ]
    (res / "pages" / f"{PREV}.json").write_text(json.dumps(page(PREV, "2026-11-20T17:23:36Z", prev)))
    run = {
        "run_id": RUN, "started": "2026-11-26T16:33:54Z", "environment": "prod",
        "build": "prod 2026-11-26 (3dbe31e7)", "ff": None, "num_trials": 3,
        "methodology_note": None,
        "benchmark": {"path": "benchmarks/2026.json", "version": "2026"},
        "results": [
            {"uid": "uid-a", "trials": trials_for([PLACE_OK] * 3), "reasons": {}, "actuals": {}},
            {"uid": "uid-b", "trials": trials_for([PLACE_BAD, PLACE_OK, PLACE_BAD]),
             "reasons": {"aoi_id_match": "picked COD.3"}, "actuals": {}},
            {"uid": "uid-c", "trials": trials_for([PLACE_OK, {"aoi_id_match": None,
                                                             "expected_text_match": 0.0}, PLACE_OK]),
             "reasons": {}, "actuals": {}},
            {"uid": "uid-d", "trials": trials_for([PLACE_BAD, PLACE_BAD, {}], no_answer={2}),
             "reasons": {}, "actuals": {}},
        ],
    }
    (res / "runs" / f"{RUN}.json").write_text(json.dumps(run))
    for uid in ("uid-a", "uid-b", "uid-c", "uid-d"):
        for t in (1, 2, 3):
            if uid == "uid-d" and t == 3:
                continue  # no reply, no state
            answer = "" if (uid == "uid-d" and t == 2) else f"Reply {uid} {t}"
            state = {"final_answer": answer, "trace_url": f"https://trace/{uid}/{t}",
                     "aoi_selection": {"aois": [{"name": "Kinshasa", "src_id": "COD.2"}]}}
            with gzip.open(fs.state_path(res / "artifacts", RUN, uid, t), "wt") as f:
                json.dump(state, f)
    return root


def build(repo, tmp_path, **kw):
    out = tmp_path / "out.xlsx"
    summary = fs.build(repo / "results/benchmark/runs" / f"{RUN}.json", out, repo=repo, **kw)
    return summary, load_workbook(out)


def table(ws):
    rows = list(ws.iter_rows(values_only=True))
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def readme(wb):
    return [r[0] for r in wb["Read me"].iter_rows(values_only=True) if r[0]]


def test_only_questions_not_right_every_time_wrong_first(repo, tmp_path):
    summary, wb = build(repo, tmp_path)
    ids = [r["ID"] for r in table(wb["Questions"])]
    assert ids == ["ch-d", "ch-b", "ch-c"]
    assert summary["questions"] == 3 and summary["wrong_on_most"] == 2
    assert len(table(wb["Attempts"])) == 9


def test_failing_checks_marked_per_attempt_and_info_only_left_out(repo, tmp_path):
    _, wb = build(repo, tmp_path)
    rows = {r["ID"]: r for r in table(wb["Questions"])}
    assert rows["ch-b"]["Checks that failed (attempts 1, 2, 3)"] == "Picked the right place ✗✓✗"
    assert rows["ch-c"]["Checks that failed (attempts 1, 2, 3)"] == "Reply says what it must –✗–"
    assert "Data covers" not in (rows["ch-b"]["Checks that failed (attempts 1, 2, 3)"] or "")
    assert rows["ch-b"]["Expected dataset"] == "4 Tree cover loss | 8 Tree cover loss by driver"
    assert rows["ch-b"]["Use cases"] == "UC1 Alert monitoring and response"


def test_default_comparison_is_newest_earlier_canonical_run(repo, tmp_path):
    summary, wb = build(repo, tmp_path)
    assert summary["vs"] == PREV
    rows = {r["ID"]: r for r in table(wb["Questions"])}
    assert rows["ch-b"]["Since 20 Nov"] == "Newly wrong"
    assert rows["ch-b"]["20 Nov attempts right"] == "2 of 3"
    assert rows["ch-c"]["Since 20 Nov"] == "Was right every time"
    assert rows["ch-d"]["Since 20 Nov"] == "Still wrong"
    assert any(line.startswith("Since 20 Nov (by majority verdict): 1 newly wrong, 1 still wrong")
               for line in readme(wb))


def test_vs_none_leaves_the_comparison_out(repo, tmp_path):
    summary, wb = build(repo, tmp_path, vs="none")
    assert summary["vs"] is None
    header = [c.value for c in wb["Questions"][1]]
    assert not any(h.startswith("Since") for h in header)


def test_vs_must_be_comparable(repo, tmp_path):
    p = repo / "results/benchmark/pages" / f"{OLDER}.json"
    p.write_text(json.dumps(page(OLDER, "2026-11-19T11:55:11Z",
                                 [question("ch-a", "uid-a", [True])], trials=1)))
    with pytest.raises(fs.SheetError, match="num_trials"):
        build(repo, tmp_path, vs=OLDER)


def test_missing_state_for_a_reply_stops_the_tool(repo, tmp_path):
    fs.state_path(repo / "results/benchmark/artifacts", RUN, "uid-b", 2).unlink()
    with pytest.raises(fs.SheetError, match="1 saved agent state"):
        build(repo, tmp_path)


def test_no_reply_and_empty_reply_are_named(repo, tmp_path):
    summary, wb = build(repo, tmp_path)
    d = {r["Attempt"]: r for r in table(wb["Attempts"]) if r["ID"] == "ch-d"}
    assert d[3]["Attempt right"] == fs.NO_REPLY and d[3]["Response"] == "(no reply)"
    assert d[2]["Response"] == fs.EMPTY_REPLY
    assert summary["empty_replies"] == ["ch-d attempt 2"]
    assert d[1]["Trace"] == "https://trace/uid-d/1"
    assert d[1]["Places picked"] == "Kinshasa (COD.2)"


def test_voided_question_named_in_read_me(repo, tmp_path):
    _, wb = build(repo, tmp_path)
    assert any(line.startswith("Voided since this run: ch-d (erratum of 2026-11-27).")
               for line in readme(wb))


def test_notes_add_one_titled_column(repo, tmp_path):
    notes = tmp_path / "notes.yaml"
    notes.write_text("title: Review (27 Nov)\nabout: Tickets from the review.\n"
                     "questions:\n  ch-b: PZB-1\n  ch-d:\n    - PZB-2\n    - PZB-3\n")
    _, wb = build(repo, tmp_path, notes_path=notes)
    rows = {r["ID"]: r for r in table(wb["Questions"])}
    assert rows["ch-d"]["Review (27 Nov)"] == "PZB-2\nPZB-3"
    assert rows["ch-c"]["Review (27 Nov)"] is None
    assert "Review (27 Nov): Tickets from the review." in readme(wb)


@pytest.mark.parametrize("text, message", [
    ("questions:\n  ch-a: right every time\n", "not in the sheet"),
    ("questions:\n  ch-b: 3\n", "string or a list"),
    ("question:\n  ch-b: x\n", "'questions' mapping"),
    ("questions:\n  ch-b: x\ncolour: red\n", "unknown keys"),
    ("title: Verdict\nquestions:\n  ch-b: x\n", "another column"),
])
def test_bad_notes_are_refused(repo, tmp_path, text, message):
    notes = tmp_path / "notes.yaml"
    notes.write_text(text)
    with pytest.raises(fs.SheetError, match=message):
        build(repo, tmp_path, notes_path=notes)


def test_checks_sheet_counts_failures_in_the_sheet(repo, tmp_path):
    _, wb = build(repo, tmp_path)
    rows = {r["Key"]: r for r in table(wb["Checks"])}
    assert rows["aoi_id_match"]["Failed attempts (in this sheet)"] == 4
    assert rows["aoi_id_match"]["Attempts it applied to (in this sheet)"] == 7
    assert rows["date_coverage"]["Counts toward the verdict"] == "No (info only)"
    assert rows["expected_text_match"]["Scored by"] == "AI reviewer"


def test_main_reports_errors_without_a_traceback(repo, tmp_path, capsys):
    code = fs.main([str(repo / "results/benchmark/runs/missing.json"), "--out",
                    str(tmp_path / "x.xlsx")])
    assert code == 1
    assert "not found" in capsys.readouterr().err
