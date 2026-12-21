"""Evaluator registry: the ordered list of evaluators run on every agent state.

The runner calls each spec in order and merges the result dicts, so a later
evaluator overwrites an earlier one's key on a collision. Keep the order
stable.

Bucket membership is not declared here. Tag every new score field in
``buckets.py`` (``DEDICATED``, ``SHARED`` or ``INFO_ONLY``);
``tests/test_buckets.py`` fails if one is missing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from goldset.eval_types import ExpectedData
from goldset.evaluators import (
    evaluate_aoi_selection,
    evaluate_clarification,
    evaluate_dashboard_aoi,
    evaluate_dashboard_created,
    evaluate_dashboard_widgets,
    evaluate_data_pull,
    evaluate_dataset_selection,
    evaluate_date_extraction,
    evaluate_date_selection,
    evaluate_final_answer,
    evaluate_nudge,
    evaluate_suggested_datasets,
)
from goldset.evaluators.accepted_blog import evaluate_accepted_blog
from goldset.evaluators.accepted_nudge import evaluate_accepted_nudge
from goldset.evaluators.analysis_checks import (
    evaluate_chart_integrity,
    evaluate_class_values,
)
from goldset.evaluators.citation_checks import (
    evaluate_cited_claims,
    evaluate_cited_claims_in_search,
    evaluate_cited_links,
)
from goldset.evaluators.codeact_checks import (
    evaluate_chart_data,
    evaluate_chart_route,
)
from goldset.evaluators.domain_checks import evaluate_domain_pitfalls
from goldset.evaluators.explanation_checks import evaluate_answer_traceability
from goldset.evaluators.figures import (
    evaluate_answer_period,
    evaluate_figure_claim,
    evaluate_figures,
)
from goldset.evaluators.groundtruth_checks import evaluate_ground_truth
from goldset.evaluators.guards import evaluate_guards
from goldset.evaluators.output_checks import (
    evaluate_chart_type,
    evaluate_chart_well_formed,
)
from goldset.evaluators.presentation_checks import (
    evaluate_chart_categories,
    evaluate_internal_text,
    evaluate_stray_dollar,
    evaluate_style_words,
)
from goldset.evaluators.reply_language import evaluate_reply_language
from goldset.evaluators.scope_checks import evaluate_scope
from goldset.evaluators.tool_checks import evaluate_forbidden_tools

EvaluatorFn = Callable[
    [dict[str, Any], ExpectedData, str, dict[str, Any] | None],
    dict[str, Any],
]


@dataclass(frozen=True)
class EvaluatorSpec:
    name: str
    kind: str  # "deterministic" | "llm_judge" | "mixed"
    score_fields: tuple[str, ...]
    run: EvaluatorFn
    # Its checks only make sense after a data pull, so an attempt judged on
    # the accepted-nudge path skips it and records null (accepted_nudge.py).
    presumes_pull: bool = False
    # Its checks only make sense once an area is chosen, so an attempt that
    # stopped at an accepted aoi_choice nudge skips it too.
    presumes_area: bool = False


def info_only(score_fields: tuple[str, ...], run: EvaluatorFn) -> EvaluatorFn:
    """Run an info-only evaluator so that its own failure cannot touch a verdict.

    An evaluator that raises turns the trial into an unscored error
    (``runner.api``), which changes the row's verdict. For the review-round
    checks, which must change none, an unexpected exception instead scores
    their checks ``null`` and says why in each check's reason, so the fault
    is still visible in the ledger.
    """

    def guarded(state, expected, query, dashboard):
        try:
            return run(state, expected, query, dashboard)
        except Exception as error:  # recorded in the reasons, never a verdict
            why = f"check failed, not scored: {type(error).__name__}: {error}"
            out: dict[str, Any] = {}
            for field in score_fields:
                out[field] = None
                out[f"{field.removesuffix('_score')}_reason"] = why
            return out

    return guarded


_PRESENTATION = (
    "style_words_absent_score",
    "internal_text_absent_score",
    "stray_dollar_absent_score",
    "chart_categories_named_score",
)
_CITED_LINKS = ("cited_links_resolve_score",)
_CITED_CLAIMS = ("cited_claims_supported_score",)
_DOMAIN_PITFALLS = ("domain_pitfalls_avoided_score",)
_CITED_IN_SEARCH = ("cited_claims_in_search_result_score",)

EVALUATORS: tuple[EvaluatorSpec, ...] = (
    EvaluatorSpec(
        name="clarification",
        kind="llm_judge",
        score_fields=("clarification_requested_score",),
        run=lambda state, expected, query, dashboard: evaluate_clarification(
            state, expected.expected_clarification, query
        ),
    ),
    EvaluatorSpec(
        name="aoi",
        kind="deterministic",
        score_fields=("aoi_id_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_aoi_selection(
            state, expected.expected_aoi_ids, query
        ),
        presumes_area=True,
    ),
    EvaluatorSpec(
        name="dataset",
        kind="deterministic",
        score_fields=(
            "dataset_id_match_score",
            "dataset_parameter_match_score",
            "context_layer_match_score",
        ),
        run=lambda state, expected, query, dashboard: evaluate_dataset_selection(
            state,
            expected.expected_dataset_id,
            expected.expected_dataset_parameters,
            expected.expected_context_layer,
            query,
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="date_coverage",
        kind="deterministic",
        score_fields=("date_coverage_score",),
        run=lambda state, expected, query, dashboard: evaluate_date_selection(
            state,
            expected_start_date=expected.expected_start_date,
            expected_end_date=expected.expected_end_date,
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="date_extraction",
        kind="deterministic",
        score_fields=("date_extraction_score",),
        run=lambda state, expected, query, dashboard: evaluate_date_extraction(
            state,
            expected_start_date=expected.expected_start_date,
            expected_end_date=expected.expected_end_date,
            tolerance_days=expected.expected_date_tolerance_days,
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="data_pull",
        kind="deterministic",
        score_fields=("data_pull_exists_score",),
        run=lambda state, expected, query, dashboard: evaluate_data_pull(
            state, expects_data_pull=expected.expects_data_pull(), query=query
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="answer",
        kind="mixed",
        score_fields=(
            "charts_answer_score",
            "charts_answer_judge_score",
            "agent_answer_score",
            "expected_text_match_score",
        ),
        run=lambda state, expected, query, dashboard: evaluate_final_answer(
            state, expected.expected_answer, expected.expected_text, query
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="ground_truth",
        kind="mixed",
        score_fields=("ground_truth_match_score", "ground_truth_answer_score"),
        run=lambda state, expected, query, dashboard: evaluate_ground_truth(
            state, expected
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="suggested_datasets",
        kind="deterministic",
        score_fields=("suggested_datasets_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_suggested_datasets(
            state, expected.expected_suggested_datasets
        ),
    ),
    EvaluatorSpec(
        name="nudge",
        kind="deterministic",
        score_fields=("nudge_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_nudge(
            state, expected.expected_nudge_type, expected.expected_nudge_options
        ),
    ),
    EvaluatorSpec(
        name="dashboard_created",
        kind="deterministic",
        score_fields=("dashboard_created_score",),
        run=lambda state, expected, query, dashboard: evaluate_dashboard_created(
            state, expected.expected_dashboard_created, expected.expected_accept_dashboard
        ),
    ),
    EvaluatorSpec(
        name="dashboard_aoi",
        kind="deterministic",
        score_fields=("dashboard_aoi_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_dashboard_aoi(
            dashboard, expected.expected_aoi_ids, expected.expected_aoi_source
        ),
    ),
    EvaluatorSpec(
        name="dashboard_widgets",
        kind="deterministic",
        score_fields=(
            "dashboard_widgets_match_score",
            "dashboard_widgets_valid_score",
        ),
        run=lambda state, expected, query, dashboard: evaluate_dashboard_widgets(
            dashboard, expected.expected_dashboard_widgets
        ),
    ),
    EvaluatorSpec(
        name="guards",
        kind="deterministic",
        score_fields=(
            "chart_produced_score",
            "answered_without_data_score",
            "web_fallback_score",
            "pull_source_match_score",
        ),
        run=lambda state, expected, query, dashboard: evaluate_guards(
            state,
            expects_data_pull=expected.expects_data_pull(),
            expected_answer=expected.expected_answer,
            expected_dataset_id=expected.expected_dataset_id,
            accepted_blog_sources=expected.expected_accept_blog_sources,
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="analysis_checks",
        kind="deterministic",
        score_fields=("class_value_match_score", "chart_integrity_score"),
        run=lambda state, expected, query, dashboard: {
            **evaluate_class_values(state, expected.expected_class_values),
            **evaluate_chart_integrity(state),
        },
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="traceability",
        kind="deterministic",
        score_fields=("answer_traceability_score",),
        run=lambda state, expected, query, dashboard: (
            evaluate_answer_traceability(state)
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="output_checks",
        kind="deterministic",
        score_fields=("chart_well_formed_score", "chart_type_match_score"),
        run=lambda state, expected, query, dashboard: {
            **evaluate_chart_well_formed(state),
            **evaluate_chart_type(state, expected.expected_chart_type),
        },
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="scope",
        kind="deterministic",
        score_fields=("scope_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_scope(
            state, expected.expected_scope
        ),
    ),
    EvaluatorSpec(
        name="accepted_nudge",
        kind="deterministic",
        score_fields=("accepted_nudge_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_accepted_nudge(
            state,
            expected.expected_accept_nudge_offering,
            expected.expected_accept_aoi_nudge_offering,
        ),
    ),
    EvaluatorSpec(
        name="accepted_blog",
        kind="deterministic",
        score_fields=("accepted_blog_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_accepted_blog(
            state, expected.expected_accept_blog_sources
        ),
    ),
    EvaluatorSpec(
        name="tool_scope",
        kind="deterministic",
        score_fields=("forbidden_tools_absent_score",),
        run=lambda state, expected, query, dashboard: evaluate_forbidden_tools(
            state, expected.expected_forbidden_tools
        ),
    ),
    # Draft-5 (AJ, 2026-10-27): the asked figure, recomputed from the agent's
    # own pulled table; the conclusion the data supports; and the period the
    # answer's figures cover. Data quality itself is out of scope.
    EvaluatorSpec(
        name="figures",
        kind="deterministic",
        score_fields=("figure_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_figures(
            state, expected.expected_figure, expected.language
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="figure_claim",
        kind="llm_judge",
        score_fields=("figure_claim_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_figure_claim(
            state, expected.expected_figure, expected.expected_figure_claim
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="answer_period",
        kind="llm_judge",
        score_fields=("answer_period_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_answer_period(
            state,
            query,
            expected.expected_start_date,
            expected.expected_end_date,
            expected.expected_date_tolerance_days,
            expected.expected_accept_fixed_period,
            bool(expected.expected_chart_route or expected.expected_chart_series),
        ),
        presumes_pull=True,
    ),
    # CodeAct cases (AJ, 2026-11-26): the chart route the attempt took, and
    # the chart's values recomputed from the agent's own pulled table.
    EvaluatorSpec(
        name="chart_route",
        kind="deterministic",
        score_fields=("chart_route_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_chart_route(
            state, expected.expected_chart_route
        ),
        presumes_pull=True,
    ),
    EvaluatorSpec(
        name="chart_series",
        kind="deterministic",
        score_fields=("chart_data_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_chart_data(
            state, expected.expected_chart_series
        ),
        presumes_pull=True,
    ),
    # Runs on every case, English included, so each language has a rate to
    # read beside the others. It presumes no pull: a nudge is a reply too.
    EvaluatorSpec(
        name="reply_language",
        kind="deterministic",
        score_fields=("reply_language_match_score",),
        run=lambda state, expected, query, dashboard: evaluate_reply_language(
            state, expected.language, query
        ),
    ),
    # BENCHMARK review of the 26 Nov 2026 run: what a reader sees, reported
    # as issues beside the verdict. All info-only (buckets.INFO_ONLY) and
    # expectation-free; no pull is presumed, since a nudge is read too. Each
    # runs under `info_only`, so its own failure cannot touch a verdict.
    EvaluatorSpec(
        name="presentation",
        kind="deterministic",
        score_fields=_PRESENTATION,
        run=info_only(_PRESENTATION, lambda state, expected, query, dashboard: {
            **evaluate_style_words(state),
            **evaluate_internal_text(state),
            **evaluate_stray_dollar(state),
            **evaluate_chart_categories(state),
        }),
    ),
    # Citations: the reply's links open, and the cited pages say what the
    # reply credits to them. Both fetch the pages at scoring time
    # (evaluators/citation_checks.py, "Network").
    EvaluatorSpec(
        name="cited_links",
        kind="deterministic",
        score_fields=_CITED_LINKS,
        run=info_only(_CITED_LINKS, lambda state, expected, query, dashboard: (
            evaluate_cited_links(state)
        )),
    ),
    EvaluatorSpec(
        name="cited_claims",
        kind="llm_judge",
        score_fields=_CITED_CLAIMS,
        run=info_only(_CITED_CLAIMS, lambda state, expected, query, dashboard: (
            evaluate_cited_claims(state, query)
        )),
    ),
    # Specialist rules an AI reviewer applies when the reply touches their
    # topic (evaluators/domain_checks.py, PITFALLS).
    EvaluatorSpec(
        name="domain_pitfalls",
        kind="llm_judge",
        score_fields=_DOMAIN_PITFALLS,
        run=info_only(_DOMAIN_PITFALLS, lambda state, expected, query, dashboard: (
            evaluate_domain_pitfalls(state, query)
        )),
    ),
    # Whether the blog search the agent ran states what the reply credits to
    # each cited article. No network: it reads the stored search output, so
    # beside cited_claims it tells whether a wrong attribution came from the
    # search step or the reply (evaluators/citation_checks.py).
    EvaluatorSpec(
        name="cited_claims_in_search",
        kind="llm_judge",
        score_fields=_CITED_IN_SEARCH,
        run=info_only(_CITED_IN_SEARCH, lambda state, expected, query, dashboard: (
            evaluate_cited_claims_in_search(state, query)
        )),
    ),
)

EVALUATOR_NAMES: frozenset[str] = frozenset(spec.name for spec in EVALUATORS)

ALL_SCORE_FIELDS: tuple[str, ...] = tuple(
    field for spec in EVALUATORS for field in spec.score_fields
)
