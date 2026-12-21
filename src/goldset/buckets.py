"""The five-bucket scoring model.

Buckets answer "which part of the pipeline broke": Retrieval (did the agent
extract the right things from the prompt), Analysis (right computation),
Explanation (prose faithful to the data), Output (artefacts presented
correctly), Scope (right amount of work).

Every check is tagged below: ``DEDICATED`` (it speaks for one bucket),
``SHARED`` (its failure straddles two buckets and cannot be attributed to
either, so the bucket table reports shared checks separately) or
``INFO_ONLY`` (recorded, never part of a verdict). An info-only check that
also has a ``DEDICATED`` tag still counts in that bucket's tallies.

Row verdicts (``row_verdict``), in order of precedence:

- error: the trial errored or a judge call failed. Never counted as a fail.
- uncovered: no gating check produced a score. Never counted as a pass.
- fail: a gating check scored 0.0.
- pass: otherwise.

``summarize_buckets`` always emits all five buckets, so a bucket with no
scored checks shows as unmeasured instead of disappearing.

A row passes when most of its attempts pass, each attempt judged on all the
checks it scored (``row_verdict``; AJ, 2026-10-28). The per-check majorities
the ledger stores under ``checks`` still drive the bucket tallies and
regression diffs.

An attempt that got no reply (``no_answer``: Horizon stopped sending,
dropped the connection or failed) is a failed attempt, not an error: the
user got nothing (AJ, 2026-10-27). Only a row with no attempt the harness
could score is an error (``cli.merge_trials``).
"""

from __future__ import annotations

import re
from typing import Any

RETRIEVAL = "retrieval"
ANALYSIS = "analysis"
EXPLANATION = "explanation"
OUTPUT = "output"
SCOPE = "scope"
BUCKETS = (RETRIEVAL, ANALYSIS, EXPLANATION, OUTPUT, SCOPE)

# Checks that speak for exactly one bucket (ledger names, no _score suffix).
DEDICATED: dict[str, str] = {
    "aoi_id_match": RETRIEVAL,
    "dataset_id_match": RETRIEVAL,
    "dataset_parameter_match": RETRIEVAL,
    "context_layer_match": RETRIEVAL,
    "date_extraction": RETRIEVAL,
    "data_pull_exists": RETRIEVAL,
    "pull_source_match": RETRIEVAL,
    "answered_without_data": RETRIEVAL,
    "expected_text_match": EXPLANATION,
    "web_fallback": EXPLANATION,
    "chart_produced": OUTPUT,
    "dashboard_aoi_match": OUTPUT,
    "dashboard_widgets_match": OUTPUT,
    "dashboard_widgets_valid": OUTPUT,
    "clarification_requested": SCOPE,
    "suggested_datasets_match": SCOPE,
    "nudge_match": SCOPE,
    "class_value_match": ANALYSIS,
    "chart_integrity": ANALYSIS,
    "answer_traceability": EXPLANATION,
    "chart_well_formed": OUTPUT,
    "chart_type_match": OUTPUT,
    "scope_match": SCOPE,
    # CHALLENGE dataset set: opt-in tool-scope isolation
    "forbidden_tools_absent": SCOPE,
    # Opt-in: a dataset_choice nudge offering every listed dataset passes
    "accepted_nudge_match": SCOPE,
    # Opt-in: an answer from search_blogs citing an accepted post passes
    "accepted_blog_match": EXPLANATION,
    # Draft-5: the maths on the agent's own pull, the period the answer uses,
    # and the conclusion the data supports (evaluators/figures.py)
    "figure_match": ANALYSIS,
    "answer_period_match": ANALYSIS,
    "figure_claim_match": EXPLANATION,
    # CodeAct cases: the chart route, and the chart's values recomputed from
    # the agent's own pull (evaluators/codeact_checks.py)
    "chart_route_match": ANALYSIS,
    "chart_data_match": ANALYSIS,
    # Multi-turn: scored by runner/multiturn.py, not by a registry evaluator.
    "state_delta": RETRIEVAL,
    # Run-time ground truth. Every way it scores 0.0 is a retrieval failure:
    # a readable pull lacking the value, or no pull at all.
    "ground_truth_match": RETRIEVAL,
}

# Checks whose failure straddles two buckets and cannot be attributed.
SHARED: dict[str, tuple[str, str]] = {
    "charts_answer": (ANALYSIS, OUTPUT),
    "agent_answer": (ANALYSIS, EXPLANATION),
    "dashboard_created": (OUTPUT, SCOPE),
    "ground_truth_answer": (ANALYSIS, EXPLANATION),
}

# Recorded for diagnosis, never part of a verdict. Why each check is here, and
# what re-admits it: src/goldset/evaluators/README.md#info-only-checks
# date_coverage: the state field it reads is unreliable (see data_pull_evaluator).
# answer_traceability: its claim extraction gave false positives.
# class_value_match: its expected figures are not all verified yet.
# charts_answer_judge: the judge's view of chart choice, which flaps between trials.
# ground_truth_answer: judged, so info-only until it shows std <= 0.10 over 3 trials.
# reply_language_match: a right answer in the wrong language does not mislead.
# The checks from the BENCHMARK review of the 26 Nov 2026 run are new signals:
# info-only, in no bucket, until AJ decides which ones gate (REVIEW_ROUND_CHECKS).
REVIEW_ROUND_CHECKS: frozenset[str] = frozenset(
    {
        "style_words_absent",
        "internal_text_absent",
        "stray_dollar_absent",
        "chart_categories_named",
        "cited_links_resolve",
        "cited_claims_supported",
        "domain_pitfalls_avoided",
        "cited_claims_in_search_result",
    }
)
INFO_ONLY: frozenset[str] = frozenset(
    {
        "date_coverage",
        "answer_traceability",
        "class_value_match",
        "charts_answer_judge",
        "ground_truth_answer",
        "reply_language_match",
        *REVIEW_ROUND_CHECKS,
    }
)


# Checks that presuppose a data pull: the evaluators the registry marks
# ``presumes_pull``. On an attempt judged on the accepted-nudge path they
# are null (not applicable), and accepted_nudge_match speaks instead.
PULL_PATH_CHECKS: frozenset[str] = frozenset(
    {
        "dataset_id_match",
        "dataset_parameter_match",
        "context_layer_match",
        "date_coverage",
        "date_extraction",
        "data_pull_exists",
        "charts_answer",
        "charts_answer_judge",
        "agent_answer",
        "expected_text_match",
        "chart_produced",
        "answered_without_data",
        "web_fallback",
        "pull_source_match",
        "class_value_match",
        "chart_integrity",
        "answer_traceability",
        "chart_well_formed",
        "chart_type_match",
        "figure_match",
        "figure_claim_match",
        "answer_period_match",
        "ground_truth_match",
        "ground_truth_answer",
        "chart_route_match",
        "chart_data_match",
    }
)
ACCEPTED_NUDGE = "accepted_nudge_match"
# One check per accepted alternative path; an attempt that took one leaves
# the pull-path checks null (see row_verdict).
ALTERNATIVE_PATH_CHECKS: frozenset[str] = frozenset({ACCEPTED_NUDGE, "accepted_blog_match"})


_TURN_PREFIX = re.compile(r"^t\d+\.")


def base_check_name(check: str) -> str:
    """``t2.aoi_id_match`` -> ``aoi_id_match`` (multi-turn entries flatten
    per-turn checks under a turn prefix)."""
    return _TURN_PREFIX.sub("", check)


def is_info_only(check: str) -> bool:
    return base_check_name(check) in INFO_ONLY


def buckets_for(check: str) -> tuple[str, ...]:
    check = base_check_name(check)
    if check in DEDICATED:
        return (DEDICATED[check],)
    return SHARED.get(check, ())


def _took_alternative_path(checks: dict[str, Any]) -> bool:
    return any(
        base_check_name(name) in ALTERNATIVE_PATH_CHECKS and value is not None
        for name, value in checks.items()
    )


def attempt_verdict(trial: dict[str, Any]) -> str:
    """One attempt's verdict: fail when it got no reply, error when the
    harness could not score it, else its checks' verdict."""
    if trial.get("no_answer"):
        return "fail"
    if trial.get("error"):
        return "error"
    return row_verdict({"checks": trial.get("checks") or {}})


def row_verdict(entry: dict[str, Any]) -> str:
    """pass | fail | error | uncovered, per the rules above.

    A row is judged by its attempts: it passes when the majority of its
    scored attempts pass (ties fail, as in ``ledger.majority``), and an
    attempt passes when every gating check it scored passed. An attempt
    that got no reply counts as a failed attempt; one the harness could not
    score (its trial's ``error``) is left out. A row without per-trial
    detail (a one-trial run) is judged on its own checks.

    AJ, 2026-10-28: the per-check majority used before let a check scored
    on one attempt decide the row, failing rows right on 2 of 3 attempts
    (the nudge, blog and no-pull paths leave the other path's checks null),
    and passed rows right on 1 of 3 whose attempts failed different checks.
    """
    if entry.get("error") or entry.get("judge_errors"):
        return "error"
    if entry.get("no_answer"):  # a single attempt, unmerged
        return "fail"
    # The ledger writes a list (cli.merge_trials); older fixtures a dict.
    trials = entry.get("trials") or []
    if isinstance(trials, dict):
        trials = list(trials.values())
    trials = [trial for trial in trials if isinstance(trial, dict)]
    if trials:
        verdicts = [attempt_verdict(trial) for trial in trials]
        scored = [verdict for verdict in verdicts if verdict in ("pass", "fail")]
        if not scored:
            return "uncovered"
        passes = sum(1 for verdict in scored if verdict == "pass")
        return "pass" if passes * 2 > len(scored) else "fail"
    evaluated = {
        name: value
        for name, value in entry.get("checks", {}).items()
        if not is_info_only(name) and value is not None
    }
    if not evaluated:
        return "uncovered"
    return "fail" if any(value == 0.0 for value in evaluated.values()) else "pass"


def _tally(entries: list[dict], names: set[str], bucket: str) -> dict:
    passed = evaluated = 0
    for entry in entries:
        for name, value in entry.get("checks", {}).items():
            if base_check_name(name) in names and bucket in buckets_for(name) and value is not None:
                evaluated += 1
                passed += value == 1.0
    return {"passed": passed, "evaluated": evaluated}


def summarize_buckets(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The per-run bucket block stored in the ledger and rendered in reports."""
    # Errored entries are errors, not measurements (row_verdict parity): a
    # conversation that died at turn N must not bank its earlier turns'
    # pass/fail counts into bucket tallies or coverage. Verdicts still see
    # every entry, so the error remains visible.
    scored = [entry for entry in entries if not entry.get("error")]
    summary: dict[str, Any] = {}
    for bucket in BUCKETS:
        dedicated = _tally(scored, set(DEDICATED), bucket)
        shared = _tally(scored, set(SHARED), bucket)
        rows_covered = sum(
            1
            for entry in scored
            if any(
                bucket in buckets_for(name) and value is not None
                for name, value in entry.get("checks", {}).items()
            )
        )
        summary[bucket] = {
            "dedicated": dedicated,
            "shared": shared,
            "rows_covered": rows_covered,
        }
    verdicts: dict[str, int] = {"pass": 0, "fail": 0, "error": 0, "uncovered": 0}
    for entry in entries:
        verdicts[row_verdict(entry)] += 1
    summary["rows_total"] = len(entries)
    summary["verdicts"] = verdicts
    return summary


# ---------------------------------------------------------------------------
# Reconciliation: checks the case set implies vs checks that actually ran.

def _tri(value: str | None) -> bool | None:
    text = str(value or "").strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def _case_expects_data_pull(expected: dict[str, str]) -> bool:
    if _tri(expected.get("clarification")) is True:
        return False
    explicit = _tri(expected.get("data_pull"))
    if explicit is not None:
        return explicit
    if expected.get("answer") or expected.get("ground_truth"):
        return True
    return "insight" in (expected.get("dashboard_widgets") or "")


def implied_checks(expected: dict[str, str]) -> set[str]:
    """Checks that MUST evaluate given a case's expectations. Conditional
    checks (charts_answer, web_fallback, pull_source_match, dashboard
    sub-checks, date_coverage) may legitimately abstain and are never
    implied, so every reconciliation miss is a real hole."""
    implied: set[str] = set()
    if expected.get("aoi_ids"):
        implied.add("aoi_id_match")
    if expected.get("dataset_id"):
        implied.add("dataset_id_match")
    if expected.get("dataset_parameters"):
        implied.add("dataset_parameter_match")
    if expected.get("context_layer"):
        implied.add("context_layer_match")
    if expected.get("start_date") or expected.get("end_date"):
        implied.add("date_extraction")
    if expected.get("answer"):
        implied.update({"agent_answer", "chart_produced"})
    if expected.get("ground_truth"):
        # Abstains only when the harness cannot read the agent's pull — a hole
        # reconciliation should surface, not excuse.
        implied.add("ground_truth_match")
    if _case_expects_data_pull(expected):
        implied.update({"data_pull_exists", "answered_without_data"})
    if expected.get("text"):
        implied.add("expected_text_match")
    if _tri(expected.get("clarification")) is not None:
        implied.add("clarification_requested")
    if expected.get("suggested_datasets"):
        implied.add("suggested_datasets_match")
    if expected.get("nudge_type") or expected.get("nudge_options"):
        implied.add("nudge_match")
    if _tri(expected.get("dashboard_created")) is not None:
        implied.add("dashboard_created")
    if expected.get("dashboard_widgets"):
        implied.add("dashboard_widgets_match")
    if expected.get("class_values"):
        implied.add("class_value_match")
    if expected.get("chart_type"):
        implied.add("chart_type_match")
    if expected.get("chart_route"):
        implied.add("chart_route_match")
    if expected.get("scope"):
        implied.add("scope_match")
    if expected.get("forbidden_tools"):
        implied.add("forbidden_tools_absent")
    if expected.get("accept_nudge_offering") or expected.get("accept_aoi_nudge_offering"):
        implied.add(ACCEPTED_NUDGE)
    if expected.get("accept_blog_sources"):
        implied.add("accepted_blog_match")
    return implied


def _implied_for_entry(implied: set[str], checks: dict[str, Any]) -> set[str]:
    """A case that accepts a nudge or a blog answer implies every path's
    checks; a row only owes the checks of the path it took (see
    ``row_verdict``)."""
    if not any(base_check_name(check) in ALTERNATIVE_PATH_CHECKS for check in implied):
        return implied
    if _took_alternative_path(checks):
        # An area-choice nudge or a blog answer also leaves aoi_id_match
        # null: no area is chosen on those paths.
        skipped = PULL_PATH_CHECKS | (
            {"aoi_id_match"} if checks.get("aoi_id_match") is None else set()
        )
        taken = {name for name in ALTERNATIVE_PATH_CHECKS if checks.get(name) is not None}
        skipped |= ALTERNATIVE_PATH_CHECKS - taken
        return {c for c in implied if base_check_name(c) not in skipped}
    return {c for c in implied if base_check_name(c) not in ALTERNATIVE_PATH_CHECKS}


def implied_checks_for_case(case: Any) -> set[str]:
    """Implied checks for a store Case, multi-turn cases included.
    Multi-turn cases imply their per-turn checks under ``t<N>.`` prefixes,
    plus ``t<N>.state_delta`` for every turn carrying delta assertions;
    without this they contribute zero implied checks and a conversation
    whose checks all vanished would pass reconciliation silently."""
    if not getattr(case, "is_multiturn", False):
        return implied_checks(case.expected)
    implied: set[str] = set()
    for number, turn in enumerate(case.turns, start=1):
        for check in implied_checks(turn.get("expected") or {}):
            implied.add(f"t{number}.{check}")
        if turn.get("deltas"):
            implied.add(f"t{number}.state_delta")
    return implied


def reconcile(
    entries: list[dict[str, Any]], implied_by_uid: dict[str, Any]
) -> dict[str, Any]:
    """Implied-vs-evaluated ledger line. ``missing`` must be empty or every
    item explained: silent non-measurement is the bug class this catches.
    Values in ``implied_by_uid`` may be a raw expected-dict (legacy) or a
    precomputed set of check names."""
    implied_total = evaluated_of_implied = 0
    missing: list[dict[str, str]] = []
    unmatched_rows = 0
    for entry in entries:
        expected = implied_by_uid.get(entry.get("uid") or "")
        if expected is None:
            unmatched_rows += 1
            continue
        implied = expected if isinstance(expected, set) else implied_checks(expected)
        implied = _implied_for_entry(implied, entry.get("checks", {}))
        for check in sorted(implied):
            implied_total += 1
            if entry.get("checks", {}).get(check) is not None:
                evaluated_of_implied += 1
            else:
                missing.append(
                    {"id": entry.get("id", "?"), "uid": entry["uid"], "check": check}
                )
    return {
        "implied": implied_total,
        "evaluated_of_implied": evaluated_of_implied,
        "missing": missing,
        "rows_not_in_store": unmatched_rows,
    }
