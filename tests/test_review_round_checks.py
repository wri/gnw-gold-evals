"""The checks from the BENCHMARK review of the 26 Nov 2026 run change no
verdict (buckets.REVIEW_ROUND_CHECKS).

They are new signals, so every one is info-only and in no bucket until AJ
decides which ones gate. The proof below takes the committed run
20261126T163354Z_prod, adds every review-round check to every attempt as a
failure (the worst case) or a pass, and requires every reader of a verdict
to give each member exactly what it gives on the run as recorded.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import benchmark_page as bp  # noqa: E402
import challenge_rollup as cr  # noqa: E402

from goldset.buckets import (  # noqa: E402
    DEDICATED,
    INFO_ONLY,
    REVIEW_ROUND_CHECKS,
    SHARED,
    attempt_verdict,
    row_verdict,
    summarize_buckets,
)
from goldset.registry import ALL_SCORE_FIELDS  # noqa: E402

RUN = ROOT / "results" / "benchmark" / "runs" / "20261126T163354Z_prod.json"


def test_the_proof_covers_every_review_round_check():
    # Pinned so that adding a check is a deliberate, visible edit: every
    # check listed here goes through the proof below on the 26 Nov run.
    assert REVIEW_ROUND_CHECKS == {
        "style_words_absent",
        "internal_text_absent",
        "stray_dollar_absent",
        "chart_categories_named",
        "cited_links_resolve",
        "cited_claims_supported",
        "domain_pitfalls_avoided",
        "cited_claims_in_search_result",
    }


def test_review_round_checks_are_registered_info_only_and_in_no_bucket():
    registered = {field.removesuffix("_score") for field in ALL_SCORE_FIELDS}
    assert REVIEW_ROUND_CHECKS <= registered
    assert REVIEW_ROUND_CHECKS <= INFO_ONLY
    assert not REVIEW_ROUND_CHECKS & (set(DEDICATED) | set(SHARED))


def _with_review_checks(record: dict, value: float) -> dict:
    out = copy.deepcopy(record)
    for entry in out["results"]:
        for checks in (entry["checks"], *(t["checks"] for t in entry.get("trials") or [])):
            checks.update(dict.fromkeys(REVIEW_ROUND_CHECKS, value))
    return out


def _readings(record: dict) -> list[tuple]:
    """Everything that reads a verdict, per member."""
    out = []
    for entry in record["results"]:
        verdict = row_verdict(entry)
        trials = entry.get("trials") or []
        out.append((
            entry["uid"],
            verdict,
            tuple(attempt_verdict(t) for t in trials),
            tuple(bp.trial_ok(t) for t in trials),
            tuple(f["check"] for f in bp.failed_checks(entry)),
            cr.strict_clean(entry),
            cr.primary_failure(entry) if verdict == "fail" else None,
            cr.failure_stage(entry) if verdict in ("pass", "fail") else None,
        ))
    return out


@pytest.mark.parametrize("value", [0.0, 1.0], ids=["all-fail", "all-pass"])
def test_no_member_verdict_changes_on_the_26_nov_run(value):
    record = json.loads(RUN.read_text(encoding="utf-8"))
    scored = _with_review_checks(record, value)
    assert _readings(scored) == _readings(record)
    assert summarize_buckets(scored["results"]) == summarize_buckets(record["results"])
    assert bp.group_stats(scored["results"]) == bp.group_stats(record["results"])


def test_a_review_round_check_that_raises_scores_null_and_says_why(monkeypatch):
    """Its own fault must not turn the trial into an unscored error."""
    from types import SimpleNamespace

    from goldset import registry
    from goldset.eval_types import ExpectedData
    from goldset.runner.base import BaseTestRunner

    class Probe(BaseTestRunner):
        async def run_test(self, query, expected_data):  # pragma: no cover
            raise NotImplementedError

    def broken(state):
        raise KeyError("boom")

    # The registry's lambdas look the evaluator up in its module at call time.
    monkeypatch.setattr(registry, "evaluate_stray_dollar", broken)
    state = {"messages": [SimpleNamespace(content="Loss was 12 ha.")], "charts_data": []}
    evaluations = Probe()._run_evaluations(state, ExpectedData(), "q", None)
    for check in ("style_words_absent", "internal_text_absent", "stray_dollar_absent"):
        assert evaluations[f"{check}_score"] is None
        assert evaluations[f"{check}_reason"].startswith("check failed, not scored: KeyError")
    assert evaluations["judge_errors"] == []


def test_the_search_citation_check_runs_in_the_registry_without_network_or_judge():
    """bm26-193 t1 cites four links its blog search never returned: a finding
    made in code, so it scores with the network and the reviewer switched
    off (tests/conftest.py), and adds nothing to judge_errors."""
    from types import SimpleNamespace

    from goldset.eval_types import ExpectedData
    from goldset.runner.base import BaseTestRunner

    class Probe(BaseTestRunner):
        async def run_test(self, query, expected_data):  # pragma: no cover
            raise NotImplementedError

    item = json.loads(
        (ROOT / "tests" / "fixtures" / "review_2026_11_26.json").read_text(encoding="utf-8")
    )["bm26-193_t1"]
    [output] = item["search_blogs"]
    state = {"messages": [
        SimpleNamespace(content="", tool_calls=[{"name": "search_blogs", "args": {}, "id": "s"}]),
        SimpleNamespace(content=output, tool_call_id="s"),
        SimpleNamespace(content=item["final_answer"]),
    ], "charts_data": []}
    evaluations = Probe()._run_evaluations(state, ExpectedData(), item["query"], None)
    assert evaluations["cited_claims_in_search_result_score"] == 0.0
    assert evaluations["actual_claims_not_in_search"].count("link not returned") == 4
    assert evaluations["cited_claims_supported_score"] is None  # pages not fetched
    assert evaluations["judge_errors"] == []
