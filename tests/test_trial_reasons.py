"""Every attempt keeps its own reasons and actuals (cli.merge_trials).

Before 2026-12-18 a multi-trial row kept the scorer's reasons for its last
attempt only, so reviewers of the 26 Nov 2026 BENCHMARK run could not see
why attempts 1 and 2 failed and marked 21 of them Can't tell.
"""

from __future__ import annotations

import copy
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import rescore_run  # noqa: E402

from goldset.buckets import row_verdict  # noqa: E402
from goldset.cli import attempt_reasons, merge_trials  # noqa: E402
from goldset.runner.artifacts import artifact_name  # noqa: E402

RUN = Path(__file__).resolve().parent.parent / "results/benchmark/runs/20261126T163354Z_prod.json"


def _attempt(score, reason=None, actual=None, **extra):
    entry = {"uid": "u1", "id": "ch-x-001", "checks": {"figure_match": score},
             "latency_s": 10.0, "trace_url": "http://t", **extra}
    if reason:
        entry["reasons"] = {"figure_match": reason}
    if actual:
        entry["actuals"] = {"figure_match": actual}
    return entry


def test_each_trial_keeps_its_own_reasons_and_actuals():
    merged = merge_trials([
        _attempt(0.0, "= 12 ha: not in the reply", "closest 15 ha"),
        _attempt(1.0, "= 12 ha: reply states 12 ha"),
        _attempt(1.0, "= 12 ha: reply states 12.0 ha"),
    ])
    trials = merged["trials"]
    assert [t["reasons"] for t in trials] == [
        {"figure_match": "= 12 ha: not in the reply"},
        {"figure_match": "= 12 ha: reply states 12 ha"},
        {"figure_match": "= 12 ha: reply states 12.0 ha"},
    ]
    assert trials[0]["actuals"] == {"figure_match": "closest 15 ha"}
    assert "actuals" not in trials[1]
    # The row still carries the last trial's, for readers of older runs.
    assert merged["reasons"] == {"figure_match": "= 12 ha: reply states 12.0 ha"}


def test_a_trial_without_reasons_records_an_empty_map():
    """``reasons`` is always written, so a reader can tell "none" from "not
    recorded" (runs before 2026-12-18 have no key)."""
    merged = merge_trials([_attempt(1.0), _attempt(None, no_answer="ReadTimeout")])
    assert [t["reasons"] for t in merged["trials"]] == [{}, {}]


def test_a_conversation_flattens_its_turn_reasons_under_the_turn_prefix():
    entry = {"uid": "u", "id": "mt-1", "checks": {"t1.aoi_id_match": 1.0},
             "turns_detail": [{"query": "a", "reasons": None},
                              {"query": "b", "reasons": {"state_delta": "kept"}}]}
    assert attempt_reasons(entry) == {"t2.state_delta": "kept"}


def test_one_trial_rows_are_unchanged():
    entry = _attempt(1.0, "r")
    assert merge_trials([entry]) is entry


def _write_run(tmp_path, results):
    run_id = "20261218T000000Z_prod"
    path = tmp_path / "runs" / f"{run_id}.json"
    path.parent.mkdir()
    from goldset.buckets import summarize_buckets

    record = {"run_id": run_id, "started": "2026-12-18T00:00:00Z", "environment": "prod",
              "build": None, "ff": None, "harness": {"repo": "x", "sha": "old"},
              "judge_model": "m", "num_trials": 3, "caseset_version": "v",
              "results": results, "buckets": summarize_buckets(results)}
    path.write_text(json.dumps(record))
    return path, record, tmp_path / "artifacts" / run_id


def test_rescore_rebuilds_and_updates_every_trials_reason(tmp_path):
    good = [{"type": "bar", "xAxis": "x", "yAxis": "y", "data": [{"x": 1, "y": 2}]}]
    bad = [{"type": "bar", "xAxis": "x", "yAxis": "y", "data": []}]
    entries = [
        {"uid": "a1", "id": "id-a1", "checks": {"chart_well_formed": 0.0},
         "reasons": {"chart_well_formed": "old reason 1"}, "latency_s": 1.0},
        {"uid": "a1", "id": "id-a1", "checks": {"chart_well_formed": 1.0}, "latency_s": 2.0},
        {"uid": "a1", "id": "id-a1", "checks": {"chart_well_formed": 1.0}, "latency_s": 3.0},
    ]
    row = merge_trials(entries)
    path, record, art = _write_run(tmp_path, [row])
    art.mkdir(parents=True)
    for n, charts in enumerate((good, bad, good), start=1):
        with gzip.open(art / artifact_name("a1", n), "wt") as handle:
            json.dump({"charts_data": charts}, handle)
    new, counts, _flips = rescore_run.rescore_record(record, "chart_well_formed", art)
    trials = new["results"][0]["trials"]
    assert [t["checks"]["chart_well_formed"] for t in trials] == [1.0, 0.0, 1.0]
    assert trials[0]["reasons"] == {}
    assert trials[1]["reasons"] == {"chart_well_formed": "chart 0 (bar): empty data"}
    assert counts["trials_changed"] == 2


def test_rescore_still_refolds_every_row_of_a_run_written_before_trial_reasons():
    """The committed 26 Nov 2026 BENCHMARK run predates per-trial reasons:
    every row must still rebuild exactly, so rescore keeps working on it."""
    record = json.loads(RUN.read_text(encoding="utf-8"))
    for result in record["results"]:
        assert not rescore_run.keeps_trial_reasons(result)
        entries = rescore_run.trial_entries(result)
        assert rescore_run.refold(copy.deepcopy(entries), False) == result, result["id"]


def test_recording_reasons_per_trial_changes_no_verdict():
    """Merging the 26 Nov 2026 run's rows again with per-trial reasons gives
    every member the verdict it was recorded with."""
    record = json.loads(RUN.read_text(encoding="utf-8"))
    for result in record["results"]:
        remerged = rescore_run.refold(rescore_run.trial_entries(result))
        assert row_verdict(remerged) == row_verdict(result), result["id"]
        assert remerged["checks"] == result["checks"], result["id"]
