# Evaluators: check reference

The triage reference for every check the GOLD harness emits: what it measures, what `1.0`, `0.0` and `null` mean, where its evidence lands in the run record, and how to triage a failure. Terms are defined in the [README glossary](../../../README.md#glossary). If this file and the code disagree, the code is right: fix this file in the same PR.

This file quotes no pass rates or stability figures, because they change with every case and agent edit. For current ones, run `uv run python tools/flakiness.py results/gold/runs/<run_id>.json --per-case` on the latest 3-trial run in `results/gold/runs/`.

An evaluator is a function in this directory. It receives the agent's final state (the `GET /api/threads/{id}/state` payload), the case's expected values as an `ExpectedData` (`adapter.py` adds the `expected_` prefix to each key of the case's `expected:` block), the query and, for the dashboard checks, the dashboard fetched from `GET /api/dashboards/{id}`. It returns `<check>_score` fields plus `actual_*` diagnostics and changes nothing. The runner calls every evaluator in `registry.EVALUATORS` and merges the results; each `<check>_score` becomes the ledger check `<check>`. The legacy `overall_score` is not a check.

### Scores: `1.0`, `0.0` and `null`

Every check is `1.0` (pass), `0.0` (fail) or `null` (not evaluated). Each entry below says when an absence scores `null` (the check does not apply) and when it scores `0.0` (something that should be there is missing). That choice matters most: an absence that should fail but scores `null` raises the pass rate without anyone noticing. So an expected AOI that never resolved scores `0.0`, not `null`.

Most checks are opt-in: they run only when the case sets a particular expected value. The exceptions run on any row with the relevant output: `chart_integrity`, `chart_well_formed`, `answer_traceability`, `dashboard_widgets_valid`, `dashboard_created` (an unsolicited dashboard fails), `reply_language_match` (any row with a final message), and the [review-round checks](#review-round-checks-26-nov-2026).

The run report's reconciliation line compares the checks a case's expected values imply (`buckets.implied_checks`) with the checks that evaluated. Checks that may legitimately abstain (`charts_answer`, `web_fallback`, `pull_source_match`, the dashboard sub-checks, `date_coverage`, `reply_language_match`, the review-round checks) are never implied, so every miss on that line is a real hole.

### Verdicts: gating, info-only and error

`buckets.row_verdict` gives each row one verdict:

- `error`: the API call or a judge call failed, or a ground-truth case could not be graded (see [`ground_truth_match`](#ground_truth_match)). Never counted as a fail.
- `uncovered`: no gating check evaluated. Never counted as a pass.
- `fail`: at least one gating check scored `0.0`.
- `pass`: otherwise.

In a multi-trial run the row's verdict is the majority of its attempts' verdicts (ties fail; since 2026-10-28), not a reading of the per-check majorities. An attempt that got no reply (`no_answer`: Horizon's stream stalled, dropped or failed) is a failed attempt, not an error; an attempt the harness could not score is left out, and a row is an error only when no attempt could be scored.

A gating check can turn a row to `fail`. An info-only check is recorded and reported but never affects a verdict or the release gate (see [Info-only checks](#info-only-checks)). A judge outage never guesses a score: the check stays `null`, its name goes into the entry's `judge_errors`, and the row becomes `error`. The one exception is the info-only `ground_truth_answer`, which keeps its outages out of `judge_errors` (see its entry).

### Where the evidence lands

- `reasons.<check>`: any result field named `<check>_reason` or `<check>_score_reason`, first 500 characters, kept whatever the score. The chart check's field is spelt `chart_answer_score_reason` and stored as `reasons.charts_answer` (`ledger.REASON_ALIASES`).
- `actuals.<check>`: the `actual_*` diagnostics listed in `cli.ACTUALS_FOR_CHECK`, first 300 characters, recorded **only when the check scored `0.0`**. Several evaluators write an explanation into an `actual_*` field when they abstain; those rows score `null`, so the explanation never reaches the ledger. Each entry says where to look instead.
- In a multi-trial run, `checks` holds the majority verdict and `trials[].checks` each trial's scores. Each trial keeps its own `trials[].reasons` and, when a check failed on it, `trials[].actuals` (runs written from 2026-12-18; BENCHMARK review of the 26 Nov 2026 run). The row's own `reasons`, `actuals` and `trace_url` come from the **last trial only**, so a check whose majority is `0.0` can have no row-level `actuals` (the last trial passed) or a passing reason: read the trial's. Older runs have the row-level ones only.
- `results/gold/artifacts/<run_id>/<uid>.json.gz` (later trials add `_t2`, `_t3`; multi-turn turns use `<uid>_turn<N>`): the raw agent state, with the final answer, code-act output, tool calls, last statistics entry, charts, AOI selection, dataset, nudge and dashboard widgets. Artefacts are gitignored, so they exist only on the machine that ran the run. Evaluator diagnostics are not stored there; re-derive a missing reason from the state.

### Multi-turn cases

Per-turn checks are stored with a turn prefix (`t2.aoi_id_match`), and the verdict, bucket and diff code strips it (`buckets.base_check_name`), so every entry below applies per turn. Per-turn reasons are not in `reasons`: they sit in `turns_detail[<N-1>].reasons` (the last trial's), and in each trial's `trials[].reasons` flattened as `t<N>.<check>`. Actuals are flattened as `actuals["t<N>.<check>"]`.

### Numbers are compared in code

No LLM judge does arithmetic. The judge (by default `claude-haiku-4-5` at temperature 0, `models.HAIKU`; `--judge-backend openrouter-jev-decisions` swaps in TypeSafe JEV through OpenRouter Decisions) extracts or classifies, and code applies the 2% tolerance (`llm_judges.NUMERIC_TOLERANCE`) with one parser, `chart_numeric.parse_expected_number`, so an answer and its chart agree on what "within tolerance" means. `charts_answer` gates on the code comparison alone; `agent_answer` lets the judge overturn a code failure, because the parser cannot read every language's number format.

## Index

This is the canonical check-to-bucket map; other docs link here. Bucket tags come from `buckets.DEDICATED` and `buckets.SHARED`, and the info-only set from `buckets.INFO_ONLY`. The five buckets ask: **retrieval**, did the agent understand the question and fetch the data; **analysis**, are the numbers right; **explanation**, is the prose faithful to the data; **output**, are the charts and dashboards correct; **scope**, did it do the right amount of work. A shared check belongs to two buckets because its failure cannot be pinned on either, so bucket tables count dedicated and shared checks separately. A check with no bucket counts toward none.

"Kind" says whether an LLM judge contributes: deterministic (code only), judge, or mixed (judge and code together). `tools/flakiness.py` holds every check from an evaluator whose `EvaluatorSpec.kind` is `llm_judge` or `mixed` to the judged stability limit (standard deviation at most 0.10 over 3 trials) and the rest to the deterministic limit (0.04). "Runs when" names keys of the case's `expected:` block. `;` means "any of these" in `dataset_id`, `scope`, `nudge_type` and `chart_type`, but "all of these" in `aoi_ids` and `chart_series`; `nudge_options`, `dashboard_widgets`, `class_values` and `suggested_datasets` use it as a list separator with rules of their own (see each entry). In `aoi_ids`, `context_layer`, `accept_nudge_offering`, `figure` and `chart_series`, `|` separates fair alternatives, any one of which passes. Which fields the active cases set is counted in [COVERAGE.md](../../../cases/v2/COVERAGE.md#expected-field-census-active-cases).

| Check | Bucket | Role | Kind | Evaluator | Runs when |
|---|---|---|---|---|---|
| [`aoi_id_match`](#aoi_id_match) | retrieval | gating | deterministic | `aoi_evaluator.evaluate_aoi_selection` | `aoi_ids` |
| [`dataset_id_match`](#dataset_id_match) | retrieval | gating | deterministic | `dataset_evaluator.evaluate_dataset_selection` | `dataset_id` |
| [`dataset_parameter_match`](#dataset_parameter_match) | retrieval | gating | deterministic | `dataset_evaluator.evaluate_dataset_selection` | `dataset_parameters` and `dataset_id` |
| [`context_layer_match`](#context_layer_match) | retrieval | gating | deterministic | `dataset_evaluator.evaluate_dataset_selection` | `context_layer` and `dataset_id` |
| [`date_extraction`](#date_extraction) | retrieval | gating | deterministic | `data_pull_evaluator.evaluate_date_extraction` | `start_date`, `end_date` or both (with `date_tolerance_days`) |
| [`date_coverage`](#date_coverage) | none | info-only | deterministic | `data_pull_evaluator.evaluate_date_selection` | `start_date` and `end_date` |
| [`data_pull_exists`](#data_pull_exists) | retrieval | gating | deterministic | `data_pull_evaluator.evaluate_data_pull` | a pull is expected: `data_pull` when set; otherwise `answer`, `ground_truth`, or `insight` in `dashboard_widgets`; never when `clarification` is `true` |
| [`answered_without_data`](#answered_without_data) | retrieval | gating | deterministic | `guards.evaluate_guards` | a pull is expected |
| [`pull_source_match`](#pull_source_match) | retrieval | gating | deterministic | `guards.evaluate_guards` | `dataset_id`, and a pull happened |
| [`state_delta`](#state_delta) | retrieval | gating | deterministic | `runner.multiturn.evaluate_deltas` | a turn's `deltas:` block (turn 2 onwards) |
| [`ground_truth_match`](#ground_truth_match) | retrieval | gating | deterministic | `groundtruth_checks.evaluate_ground_truth` | `ground_truth`, with values fetched at run start |
| [`chart_integrity`](#chart_integrity) | analysis | gating | deterministic | `analysis_checks.evaluate_chart_integrity` | any row with charts |
| [`class_value_match`](#class_value_match) | analysis | info-only | deterministic | `analysis_checks.evaluate_class_values` | `class_values` |
| [`charts_answer`](#charts_answer) | analysis and output (shared) | gating | mixed | `llm_judges.resolve_chart_verdict` | `answer`, and charts exist |
| [`charts_answer_judge`](#charts_answer_judge) | none | info-only | judge | `llm_judges.llm_judge_chart` | same rows as `charts_answer` |
| [`agent_answer`](#agent_answer) | analysis and explanation (shared) | gating | mixed | `llm_judges.resolve_answer_verdict` | `answer`, and a final message |
| [`ground_truth_answer`](#ground_truth_answer) | analysis and explanation (shared) | info-only | mixed | `groundtruth_checks.evaluate_ground_truth` | `ground_truth`, with values fetched at run start, and a final message |
| [`figure_match`](#figure_match) | analysis | gating | deterministic | `figures.evaluate_figures` | `figure` |
| [`answer_period_match`](#answer_period_match) | analysis | gating (AJ, 2026-10-27) | judge | `figures.evaluate_answer_period` | `start_date`, `end_date` or both, and a final message |
| [`chart_route_match`](#chart_route_match) | analysis | gating | deterministic | `codeact_checks.evaluate_chart_route` | `chart_route` |
| [`chart_data_match`](#chart_data_match) | analysis | gating | deterministic | `codeact_checks.evaluate_chart_data` | `chart_series` |
| [`expected_text_match`](#expected_text_match) | explanation | gating | judge | `llm_judges.llm_judge_expected_text` | `text`, and a final message |
| [`web_fallback`](#web_fallback) | explanation | gating | deterministic | `guards.evaluate_guards` | a pull is expected, and a final message |
| [`answer_traceability`](#answer_traceability) | explanation | info-only | deterministic | `explanation_checks.evaluate_answer_traceability` | any row with charts and a final message |
| [`figure_claim_match`](#figure_claim_match) | explanation | gating | judge | `figures.evaluate_figure_claim` | `figure` and `figure_claim` |
| [`accepted_blog_match`](#accepted_blog_match) | explanation | gating (blog path only) | deterministic | `accepted_blog.evaluate_accepted_blog` | `accept_blog_sources` |
| [`chart_produced`](#chart_produced) | output | gating | deterministic | `guards.evaluate_guards` | `answer`, unless `clarification` is `true` |
| [`chart_well_formed`](#chart_well_formed) | output | gating | deterministic | `output_checks.evaluate_chart_well_formed` | any row with charts |
| [`chart_type_match`](#chart_type_match) | output | gating | deterministic | `output_checks.evaluate_chart_type` | `chart_type` |
| [`dashboard_created`](#dashboard_created) | output and scope (shared) | gating | deterministic | `dashboard_evaluator.evaluate_dashboard_created` | `dashboard_created`, or any row where a dashboard was created |
| [`dashboard_aoi_match`](#dashboard_aoi_match) | output | gating | deterministic | `dashboard_evaluator.evaluate_dashboard_aoi` | `aoi_ids`, and a dashboard was fetched |
| [`dashboard_widgets_match`](#dashboard_widgets_match) | output | gating | deterministic | `dashboard_evaluator.evaluate_dashboard_widgets` | `dashboard_widgets`, and a dashboard was fetched |
| [`dashboard_widgets_valid`](#dashboard_widgets_valid) | output | gating | deterministic | `dashboard_evaluator.evaluate_dashboard_widgets` | a fetched dashboard with widgets, or `dashboard_widgets` with none delivered |
| [`clarification_requested`](#clarification_requested) | scope | gating | judge | `clarification_evaluator.evaluate_clarification` | `clarification` |
| [`nudge_match`](#nudge_match) | scope | gating | deterministic | `nudge_evaluator.evaluate_nudge` | `nudge_type` or `nudge_options` |
| [`scope_match`](#scope_match) | scope | gating | deterministic | `scope_checks.evaluate_scope` | `scope` |
| [`forbidden_tools_absent`](#forbidden_tools_absent) | scope | gating | deterministic | `tool_checks.evaluate_forbidden_tools` | `forbidden_tools` |
| [`accepted_nudge_match`](#accepted_nudge_match) | scope | gating (nudge path only) | deterministic | `accepted_nudge.evaluate_accepted_nudge` | `accept_nudge_offering` or `accept_aoi_nudge_offering` |
| [`suggested_datasets_match`](#suggested_datasets_match) | scope | gating (legacy) | deterministic | `suggested_datasets_evaluator.evaluate_suggested_datasets` | `suggested_datasets` (legacy: the agent no longer writes this field) |
| [`reply_language_match`](#reply_language_match) | none | info-only | deterministic | `reply_language.evaluate_reply_language` | any row with a final message (reads the case's `language`, English when unset) |
| [`style_words_absent`](#style_words_absent) | none | info-only (review round) | deterministic | `presentation_checks.evaluate_style_words` | any row with a reply or a dataset note |
| [`internal_text_absent`](#internal_text_absent) | none | info-only (review round) | deterministic | `presentation_checks.evaluate_internal_text` | any row with a reply or a dataset note |
| [`stray_dollar_absent`](#stray_dollar_absent) | none | info-only (review round) | deterministic | `presentation_checks.evaluate_stray_dollar` | any row with a reply or a dataset note |
| [`chart_categories_named`](#chart_categories_named) | none | info-only (review round) | deterministic | `presentation_checks.evaluate_chart_categories` | any row with charts |
| [`cited_links_resolve`](#cited_links_resolve) | none | info-only (review round) | deterministic (network) | `citation_checks.evaluate_cited_links` | any reply with a link |
| [`cited_claims_supported`](#cited_claims_supported) | none | info-only (review round) | judge (network) | `citation_checks.evaluate_cited_claims` | any reply that cites a page through a markdown link |
| [`domain_pitfalls_avoided`](#domain_pitfalls_avoided) | none | info-only (review round) | judge | `domain_checks.evaluate_domain_pitfalls` | any reply that contains a pitfall's topic words |
| [`cited_claims_in_search_result`](#cited_claims_in_search_result) | none | info-only (review round) | judge (no network) | `citation_checks.evaluate_cited_claims_in_search` | any reply that cites a page through a markdown link, in an attempt that ran `search_blogs` |

Two expected fields switch on no check of their own: `aoi_source` is read only by `dashboard_aoi_match`, and `dataset_name` by no check at all (it still counts toward the uid, like every expected value). Do not read either as coverage.

## `aoi_id_match`

Retrieval · gating · deterministic · `aoi_evaluator.evaluate_aoi_selection` · runs when: `aoi_ids` is set

**Measures.** Whether the agent resolved the place in the prompt to the expected area-of-interest ids: the set of `src_id`s in `agent_state["aoi_selection"]["aois"]` must equal the expected set. `;` in `aoi_ids` means "all of these" (`eval_types.split_aoi_ids`). Since 2026-10-24, `|` separates **alternatives**, each its own `;` set, and the check passes when the selection equals any one of them: `555697863|10906|6060` accepts any one of the Salonga national park, World Heritage site or KBA, and `PER.26.3|PER8623;PER8624` accepts the province, or both Kakataibo reserves together. `|` binds looser than `;`. Since 2026-10-27, `/` lists one area's equivalent records inside a `;` set: `555697863/10906;2017/478291` (two parks, each under any of its records) expands to the four whole-set alternatives. Before that, an either-or AOI expectation could not be expressed (`cases/v2/imagery/1-104.yaml`'s `notes.rewrite`).

**Scores.** `1.0` when the selection equals the expected set (or one alternative) after normalisation · `0.0` when they differ, or when no AOI was resolved at all · `null` when `aoi_ids` is not set.

**Evidence.** `reasons.aoi_id_match`: none · `actuals.aoi_id_match` (failing rows only): `actual_id`, the resolved ids as a list.

**Triage.**
- Normalisation follows the first resolved AOI's `source`. For `gadm` (the global administrative boundaries dataset), `utils.normalize_gadm_id` drops the trailing `_N` version suffix, maps `-` to `.` and lower-cases, so `BRA.25_1` becomes `bra.25` and `USA.5_1` equals `USA.5_2`. Other sources compare lower-cased strings.
- A multi-AOI result with mixed sources is normalised under the first AOI's rule.
- `aoi_source` is not checked here; only `dashboard_aoi_match` reads it.

## `dataset_id_match`

Retrieval · gating · deterministic · `dataset_evaluator.evaluate_dataset_selection` · runs when: `dataset_id` is set

**Measures.** Whether the agent selected the expected dataset: `agent_state["dataset"]["dataset_id"]` against the expected id. `;` separates acceptable alternatives (for example `8;10`) for cases where two datasets answer the question equally well; any one passes.

**Scores.** `1.0` when the selected id matches an alternative · `0.0` when it matches none, or when no dataset was selected (unless an alternative is `no_selection`) · `null` when `dataset_id` is not set.

**Evidence.** `reasons.dataset_id_match`: none · `actuals.dataset_id_match` (failing rows only): `actual_dataset_id`.

**Triage.**
- `utils.normalize_value` turns `None`, the string `"None"` and whitespace into an empty value, so a state field holding `"None"` reads as no dataset selected.
- Cases must not name the dataset in the prompt (see [cases/README.md](../../../cases/README.md)), so this check measures the agent's routing. A row that flips between trials usually shows real routing variation, not a harness fault.
- This reads the dataset the agent declared. Whether the pull used it is `pull_source_match`'s question.
- The `no_selection` sentinel (added 2026-09-25 for the CHALLENGE `dataset` set's unmappable cohort) means "selecting nothing is correct": alone it passes only when no dataset was selected, and as an alternative (`9;no_selection`) it passes on either. A dataset dict whose id is empty counts as no selection. `coverage_doc.py` drops the sentinel from dataset coverage.

## `dataset_parameter_match`

Retrieval · gating · deterministic · `dataset_evaluator.evaluate_dataset_selection` · runs when: `dataset_parameters` and `dataset_id` are both set

**Measures.** Whether the selected dataset carries the expected parameters: the filters, class selections or gas basis that decide which number is computed. Both sides are parsed as JSON and compared after keeping only each parameter's `name` and `values`.

**Scores.** `1.0` when the two projections are identical · `0.0` on any difference · `null` when either expected field is missing, or when no dataset was selected (parameters mean nothing without one).

**Evidence.** `reasons.dataset_parameter_match`: none · `actuals.dataset_parameter_match` (failing rows only): `actual_dataset_parameters`, the actual parameters as JSON.

**Triage.**
- The evaluator returns `null` for all three dataset checks when `dataset_id` is not set. A case with parameters but no `dataset_id` therefore shows as a miss on the reconciliation line: add `dataset_id` to the case.
- An expected value that is not valid JSON is compared as a raw string and will almost never match, so a malformed expectation reads as a failure, not an abstention.
- Parameter keys other than `name` and `values` are ignored by design.

## `context_layer_match`

Retrieval · gating · deterministic · `dataset_evaluator.evaluate_dataset_selection` · runs when: `context_layer` and `dataset_id` are both set

**Measures.** Whether the agent applied the expected context layer: an overlay intersected with the dataset, such as land cover or deforestation drivers. The special value `no_selection` asserts that the agent chose no context layer. Fair alternatives are separated by `|` (`primary_forest | natural_forest`, draft-5 review 2026-10-27); any one passes.

**Scores.** `1.0` when the normalised layer names are equal, or, for `no_selection`, when no layer was chosen · `0.0` otherwise · `null` when either expected field is missing, or when no dataset was selected.

**Evidence.** `reasons.context_layer_match`: none · `actuals.context_layer_match` (failing rows only): `actual_context_layer`.

**Triage.**
- `no_selection` is the only way to write a negative expectation. A state field holding the string `"None"` counts as no selection.
- As with `dataset_parameter_match`, a case that sets `context_layer` without `dataset_id` shows as a reconciliation miss: add `dataset_id`.

## `date_extraction`

Retrieval · gating · deterministic · `data_pull_evaluator.evaluate_date_extraction` · runs when: `start_date`, `end_date` or both are set

**Measures.** Whether the agent understood the period in the prompt, read from the `start_date`/`end_date` arguments of its own `pull_data` calls (or of its `pick_dataset` calls when no `pull_data` call carried dates). Expected dates may be `YYYY-MM-DD`, `M/D/YYYY` or a bare year, which means 1 January for a start and 31 December for an end.

A bound the case leaves out is not checked. **A call passes when its window contains the expected period** (AJ, 2026-10-27): pulling 2001 to 2025 for a 2006 to 2017 question and slicing in code is fine. Whether the answer then uses exactly the asked period is `answer_period_match`'s question. `date_tolerance_days` lets a window fall short of a bound by up to N days (rolling windows).

**Scores.** `1.0` when any of those calls' windows contains the expected period · `0.0` when none does, or when the agent made no dated call at all (it never scoped a request) · `null` when no expected bound is given, or one is unparseable.

**Evidence.** `reasons.date_extraction`: none · `actuals.date_extraction` (failing rows only): `actual_extracted_start_date` and `actual_extracted_end_date`, the last window the agent used. The full list of windows is not stored; read the artefact's `tool_calls`.

**Triage.**
- A bound the agent left out is not checked, so `pull_data(start_date="2001-01-01")` with no end date passes an expectation that names both bounds. This is deliberate: open-ended requests are legitimate.
- Any matching call passes, so a comparative query that pulls twice is not penalised.
- [cases/README.md](../../../cases/README.md) rules out date expectations on annual datasets, which always pull their full range: set dates only on date-scoped cases such as alerts or imagery.

**Why it is built this way.** The `start_date`/`end_date` recorded in agent state are unreliable: for the same query they have held the requested window, the dataset's full extent or a rolling window ending today. The tool arguments are the consistent signal; `date_coverage` reads the state fields, info-only.

## `date_coverage`

No bucket · info-only · deterministic · `data_pull_evaluator.evaluate_date_selection` · runs when: `start_date` and `end_date` are both set

**Measures.** Whether the date range recorded in agent state (`start_date`/`end_date`, falling back to the last statistics entry's dates) contains the requested period. Containment, not equality, because the agent may pull a wider range and slice it in code.

**Scores.** `1.0` when the recorded range contains the expected one · `0.0` when it does not, or when the recorded range is missing or unparseable · `null` when either expected date is missing or unparseable.

**Evidence.** `reasons.date_coverage`: none · `actuals.date_coverage` (failing rows only): `actual_start_date` and `actual_end_date`, the recorded range (absent when none was recorded).

**Triage.**
- Never file a finding on this check alone; `date_extraction` is the scored date check.
- It sits in no bucket and never affects a verdict or the release gate.

**Why it is built this way.** The recorded range is unreliable (see `date_extraction`), so as a gating check it would fail correct answers. Scoring a missing range as `0.0` is tolerable only because the check does not gate.

## `data_pull_exists`

Retrieval · gating · deterministic · `data_pull_evaluator.evaluate_data_pull` · runs when: a pull is expected (`data_pull` decides when set; otherwise `answer` or `ground_truth` is set, or `dashboard_widgets` contains `insight`; never when `clarification` is `true`)

**Measures.** Whether an analytics pull happened: the last entry in `agent_state["statistics"]` must carry a `source_url` or an `id`, or at least one row of inline data. "A pull is expected" is `ExpectedData.expects_data_pull`, the same rule `answered_without_data` and `web_fallback` use.

**Scores.** `1.0` when the last statistics entry passes that test · `0.0` when it does not, including when there is no statistics entry · `null` when no pull is expected.

**Evidence.** `reasons.data_pull_exists`: none · `actuals.data_pull_exists` (failing rows only): `data_pull_error`, either `no data retrieved` or `insufficient rows of data retrieved`.

**Triage.**
- A failure here usually explains the `chart_produced` and `charts_answer` failures on the same row: treat them as one finding, not three.
- The common cause is the agent offering a choice (a nudge) instead of pulling. If the case sets `scope`, `actuals.scope_match` then reads `clarify` or `suggest`.
- A map-only dashboard case (no `insight` widget) does not require a pull.

## `answered_without_data`

Retrieval · gating · deterministic · `guards.evaluate_guards` · runs when: a pull is expected (the `data_pull_exists` rule)

**Measures.** A confident answer with nothing behind it: a final message of at least 80 characters (`guards.SUBSTANTIVE_ANSWER_CHARS`) when no pull happened and no dataset was selected. A pull happened when the last statistics entry has a `source_url`, an `id` or non-empty data (`guards._data_was_pulled`).

**Scores.** `1.0` when the row is clean · `0.0` when all three conditions hold · `null` when no pull is expected.

**Evidence.** `reasons.answered_without_data`: none · no `actuals`. Read `actuals.agent_answer` if that check also failed, or the artefact's `final_answer`.

**Triage.**
- An agent that selects a dataset and then fails to pull passes this guard; `data_pull_exists` reports that failure.
- An ungrounded answer under 80 characters slips through. The threshold separates answers from refusals and greetings.
- `agent_answer` at `1.0` beside this check at `0.0` means a right-sounding answer with no data behind it, often from web knowledge: check `web_fallback` on the same row.

## `pull_source_match`

Retrieval · gating · deterministic · `guards.evaluate_guards` · runs when: `dataset_id` is set and a pull happened

**Measures.** Whether the pull used the expected dataset: the `dataset_id` key of the last statistics entry against the expected id, with the same `;` alternatives as `dataset_id_match`.

**Scores.** `1.0` when the pull's id matches an alternative · `0.0` when it names a different dataset · `null` when `dataset_id` is not set, no pull happened, or the statistics entry has no `dataset_id` key.

**Evidence.** `reasons.pull_source_match`: none · `actuals.pull_source_match` (failing rows only): `actual_pull_source`, the pull's dataset id. When the entry has no `dataset_id`, the evaluator writes a note naming the `source_url` and `id` it saw, but the row scores `null`, so the note never reaches the ledger: read the artefact's `statistics_last`.

**Triage.**
- `dataset_id_match` at `1.0` beside this check at `0.0` means the agent declared the right dataset and pulled from a different one.
- Only the last statistics entry is compared, so on a query that pulls twice only the second pull counts.

**Why it is built this way.** `source_url` and `id` are not compared. Source URLs name datasets by slug (`/v0/land_change/<slug>/analytics`), not by id, so matching a short id such as `11` against a URL would hit dates (`2024-11-01`) and miss every correct slug.

## `state_delta`

Retrieval · gating · deterministic · `runner.multiturn.evaluate_deltas` (outside this directory and the registry) · runs when: a multi-turn case's turn has a `deltas:` block (turn 2 onwards)

**Measures.** The state changes a turn asserts against the previous turn: `changed` (the field must differ), `retain` (it must be identical, which catches lost context) and `absent` (it must be empty, which catches state carried over by mistake). The snapshot fields (`runner.multiturn.SNAPSHOT_FIELDS`) are `aoi_ids`, `dataset_id`, `context_layer`, `start_date`, `end_date`, `suggested_datasets`, `nudge_type` and `dashboard_id`, taken from the same `actual_*` values the other checks read; the dates are the tool-call dates `date_extraction` reads.

**Scores.** `1.0` when every asserted change holds · `0.0` when any fails · `null` when a delta names a field outside the snapshot (`schema/case.schema.json` lists the same names, so a typo fails at authoring time).

**Evidence.** Stored as `t<N>.state_delta`. The reason is in `turns_detail[<N-1>].reasons.state_delta`, a `;`-joined list such as `dataset_id should have been retained: '4' -> '11'` · no `actuals`.

**Triage.**
- A turn that errors ends the conversation: later turns record no checks, and the row's verdict is `error`, not a partial score.
- The `suggested_datasets` snapshot field is legacy and always empty, because the agent no longer writes it. Assert on `nudge_type` instead.

## `ground_truth_match`

Retrieval · gating · deterministic · `groundtruth_checks.evaluate_ground_truth` · runs when: `ground_truth` is set and its values were fetched at run start

**Measures.** Whether the agent's own data pull contains the figure the analytics API returns for the case's selector (see [Run-time ground truth](../../../cases/README.md#run-time-ground-truth-ground_truth)). The harness fetches the expected values once per run, before the first trial. After each trial the runner reads the table behind the agent's last `statistics` entry (its `source_url`) and applies the selector to it, and every expected value must be matched within 2% (`llm_judges.NUMERIC_TOLERANCE`). Both sides query the same API, so this measures whether the agent built the right request and read the right number, not the data itself. A readable pull decides alone: a chart that happens to show the right figure cannot rescue a pull built with the wrong area, dataset, window or parameters. Only when the pulled table cannot be read does the check fall back to the figures in `charts_data`.

**Scores.** `1.0` when every expected value is found within tolerance · `0.0` when the readable pull lacks a value or gives a different one, or when the agent made no pull at all (a numeric question answered without data is a failure, not an abstention) · `null` when `ground_truth` is not set, or when the pull could not be read and no chart figure matched (the harness could not see, so there is no verdict against the agent). If the selector names a column the fetched response lacks, or no values were fetched for the case, both ground-truth checks stay `null` and the row gets an `error`, so the check never passes against nothing.

**Evidence.** `reasons.ground_truth_match`: the selector, then for each value the expected figure, what the agent's pull (or the chart fallback) gave and the difference, and whether that is within tolerance · `actuals.ground_truth_match` (failing rows only): `agent_ground_truth`, the same comparison · the entry's `ground_truth` object records what was fetched, its `digest`, and in `agent_values` the agent's own figure per trial (taken from its pull only, never from the chart fallback).

**Triage.**
- Only the last pull is graded. A trial that pulls more than once (a retry with corrected parameters, or two areas pulled separately) is graded on its final pull, as every check that reads `statistics` is. `agent_values` and the artefact describe the last pull only, so look for earlier pulls in the trace at `trace_url`. Several areas in one request are fine: the selector spans every id the request names.
- A flip between two runs while the case's `digest` moved is a data bump, not a regression: `tools/diff_runs.py` lists it separately and flags it when the agent's figure matches neither run's values ([Comparing two runs](../../../results/README.md#comparing-two-runs)).
- An unresolved selector is reported when the run starts (the prefetch line names the cases) and every trial of the case errors. Fix the selector against the API's column names ([cases/README.md](../../../cases/README.md#run-time-ground-truth-ground_truth), rule 1); it is not an agent failure.
- It shares an evaluator with the judged `ground_truth_answer`, whose `kind` is `mixed`, so `tools/flakiness.py` holds it to the judged stability limit.

## `chart_integrity`

Analysis · gating · deterministic · `analysis_checks.evaluate_chart_integrity` · runs when: the row produced charts (no expectation needed)

**Measures.** Whether each chart's record data was joined correctly: every field a chart's `xAxis` or `yAxis` names must be non-null in every record that has that key. Nulls there are the signature of two record sets merged into one array.

**Scores.** `1.0` when no axis field is null · `0.0` when any is · `null` when there are no charts.

**Evidence.** `reasons.chart_integrity` names the chart index, its type, the axis, the field and how many records are padded, for example `chart 0 (pie): xAxis field 'driver' is null in 3/10 records` · no `actuals`.

**Triage.**
- A failure usually means the agent merged two tables (say a ranking and a breakdown) into one array, and its prose then often quotes the wrong figure. File it against the agent.
- A key missing from every record is a `chart_well_formed` failure, not this one. Whether a chart should exist at all is `chart_produced`'s question.
- Only `xAxis` and `yAxis` are inspected.
- Tables are skipped: the FE's table widget renders only the records and the title, so a table's axis fields are never drawn (AJ, 2026-10-28).

## `class_value_match`

Analysis · info-only · deterministic · `analysis_checks.evaluate_class_values` · runs when: `class_values` is set

**Measures.** Per-class figures under a total, which `agent_answer` only notices if an error moves the total past tolerance. `class_values` lists `name=value` pairs separated by `;` (`mangroves=15,444 hectares; other=3 ha`). For each class the check finds the records, in every chart's data and in the last statistics entry, whose string fields contain the class name (case-insensitive), and takes the closest number in them; it must be within 2%.

**Scores.** `1.0` when every class is within tolerance · `0.0` when any class misses or matches no record, or when there are no data records at all · `null` when the expectation is malformed or a class value has no parseable number.

**Evidence.** `reasons.class_value_match`: none · `actuals.class_value_match` (failing rows only): `actual_class_values`, one finding per class, such as `mangroves: closest 15,444.00 (0.00%)` or `short vegetation: no matching record`. Abstention notes score `null` and never reach the ledger.

**Triage.**
- Matching is a substring test on any string field, so a short class name can match the wrong record.
- If the chart breaks the figure down by something other than the classes (by county instead of by land-cover class, say), the expectation cannot pass: fix the case.
- Records from the statistics entry count too, so a class can pass on data the chart never plots.

## `charts_answer`

Analysis and output (shared) · gating · mixed · `llm_judges.resolve_chart_verdict` · runs when: `answer` is set and the row produced charts

**Measures.** Whether the charts' own data contains the figure in `answer`, within 2%, computed in code by `chart_numeric.evaluate_numeric_support`. The candidates are every numeric value (except label-like keys such as `year`, `date`, `id` and `rank`, listed in `chart_numeric._NON_MEASURE_KEYS`), every column's sum and maximum, per-record sums across two or more measure columns and their grand total, and, when the expected figure is a percentage, each value's share of its column. The chart judge also runs, but its opinion is recorded separately as `charts_answer_judge` and never changes this score.

**Scores.** `1.0` when the closest candidate is within 2% · `0.0` when it is not, or when the chart data holds no number at all · `null` when `answer` has no figure to check (a yes/no answer, a place name, a first number that is a year or zero, or an ambiguous decimal such as `230.003`), or when the judge call failed (the row becomes `error`).

**Evidence.** `reasons.charts_answer` starts with the comparator's `deterministic check: ...` sentence and ends with the judge's. `the judge (info-only) disagreed on framing` means the row passed on the data and the judge objected; `overriding the judge (info-only)` means it failed on the data and the judge approved; `no numeric claim to check deterministically; not scored` is the `null` case · `actuals.charts_answer` (failing rows only): the charts' `insight` prose, not their data.

**Triage.**
- Act on the numbers; judge objections in the reason are info-only.
- `parse_expected_number` reads the first number in `answer`, so write the figure first (`25.5 Mha`, not `In 2020, 25.5 Mha were lost`, which abstains on the year). It converts only scale words (`thousand`, `million`, `billion`) and hectare units (`Mha`, `kha`, `ha`); give any other figure in the unit the chart uses. An expectation that is not a figure but contains a digit (`Sentinel-2`) still yields one, so put it in `text`.
- Chart payloads over 80,000 characters are cut to fit (trailing charts dropped, then data rows halved, marked `"_truncated": true`), so a failure on a very large chart may come from the cut.
- A judge outage makes this check `null` even though code decides it, because the comparator runs only after the judge call returns.

**Why it is built this way.** The judge's arithmetic is unreliable (asked about 25 yearly values summing to 25.31 Mha, it reported 27.4 Mha and 26.0 Mha), and its framing opinions flipped between identical trials. [cases/README.md](../../../cases/README.md) also rules out failing a case on chart choice.

## `charts_answer_judge`

No bucket · info-only · judge · `llm_judges.llm_judge_chart` · runs when: the same rows as `charts_answer`

**Measures.** The chart judge's opinion: whether the chart set suits the query on structure and coverage (the right measure, place, period and breakdown). It sees the chart JSON and the agent's code-act output, and its prompt forbids judging numbers. `resolve_chart_verdict` returns it as `judge_score`.

**Scores.** `1.0` when the judge approved · `0.0` when it objected · `null` when `charts_answer` did not run, or when the judge call failed (recorded in `judge_errors` as `charts_answer`).

**Evidence.** No reason of its own: the judge's sentence is inside `reasons.charts_answer` · no `actuals`.

**Triage.**
- `charts_answer` at `1.0` beside this check at `0.0` is expected and needs no action: the data holds the figure and the judge disliked the framing (for example "the user would need to manually sum all regions").
- It counts toward no bucket and never affects a verdict or the release gate. It is kept so the judge's reliability can be tracked.

## `agent_answer`

Analysis and explanation (shared) · gating · mixed · `llm_judges.resolve_answer_verdict` · runs when: `answer` is set and the final message is not empty

**Measures.** Whether the final message gives the expected answer. The judge (`llm_judges.ANSWER_JUDGE_PROMPT`) classifies the expectation as boolean, numeric, year or named entity, and scores boolean, year and named-entity rows itself. On numeric rows it only copies the main figure from the answer into `extracted_number`, and code compares that with `answer` within 2%, using the same parser as `charts_answer`.

**Scores.** `1.0` when the code comparison passes, or when it fails and the judge says the answer matches · `0.0` when both say no (on non-numeric rows, when the judge says no) · `null` when `answer` is not set, the final message is empty, or the judge call failed (the row becomes `error`). The judge's own score also decides when the code comparison cannot run: an empty extraction, a number either side cannot parse, or a percentage on one side only.

**Evidence.** `reasons.agent_answer`: the judge's sentence, or on numeric rows `deterministic check: expected ..., extracted ... from "...", a ...% difference, ...`, where `overriding the deterministic check (locale-blind number parsing)` marks a judge rescue · `actuals.agent_answer` (failing rows only): the final answer text.

**Triage.**
- The judge can rescue a code failure because the parser reads only English scale words and `.` as the decimal point, so it misreads correct answers such as `61.19万公顷` or `289,11 hectares`. A rescue is the expected outcome on non-English answers.
- Prose and chart are scored separately: `agent_answer` at `1.0` with `charts_answer` at `0.0` means right prose and a wrong or incomplete chart.
- Shared between two buckets, so a failure is not attributed to either.

**Why it is built this way.** The judge applied its own tolerance inconsistently on identical input, so code does the comparison; the rescue covers what the parser cannot read.

## `ground_truth_answer`

Analysis and explanation (shared) · info-only · mixed · `groundtruth_checks.evaluate_ground_truth` · runs when: `ground_truth` is set, its values were fetched at run start, and the final message is not empty

**Measures.** Whether the final message states the fetched figure: the usage half of run-time ground truth, where `ground_truth_match` is the retrieval half. A row can pull the right table and then state a different number. The judge (`llm_judges.judge_answer`) only extracts which number in the prose answers the question; code compares it with each fetched value within 2%.

**Scores.** `1.0` when every extracted figure is within tolerance · `0.0` when any is outside it · `null` when `ground_truth` is not set, the final message is empty, the judge returns no comparable figure for a value (nothing parseable, or a percentage), or the judge call fails.

**Evidence.** `reasons.ground_truth_answer`: for each value, the expected figure, the figure the prose states and the difference, or `JUDGE ERROR: ...` on an outage · `actuals.ground_truth_answer` (failing rows only): `agent_ground_truth_answer`.

**Triage.**
- A judge outage never turns the row to `error`. Unlike every other judged check, this one keeps the failure out of `judge_errors`, because an info-only check must not touch a verdict; the row is still decided by its gating checks, such as `ground_truth_match`.
- On a case that uses `ground_truth` instead of `answer`, `agent_answer` and `charts_answer` do not run, so this is the only check of the figure the answer states, and it does not gate.

## `figure_match`

Analysis · gating · deterministic · `figures.evaluate_figures` · runs when: `figure` is set

**Measures.** Whether the reply states the asked figure, recomputed from the data the agent itself pulled. AJ's rule for BENCHMARK draft-5 (2026-10-27): whether the underlying data is right is out of scope; the check scores whether the agent did the right maths on its own table and reported it. The case names the figure by formula (`figure`), never by value, so it survives data releases.

**The formula.** `figure` holds figures separated by `;`, each with fair alternatives separated by `|`; `ref:` marks a figure only `figure_claim` uses. A figure is `AGG(EXPR) [by COLUMN] [where COND [and COND]...]`: AGG is `sum`, `mean`, `max`, `min` or `count`; EXPR a column or columns joined with `+`; `by` sums EXPR per value of COLUMN before AGG runs across the groups (so `mean(area_ha) by tree_cover_loss_year where tree_cover_loss_year in 2018..2022` is the average annual loss); COND is `=`, `!=`, `in A..B` or `in (V1, V2)`. `ratio`, `change` (second minus first) and `pct_change` combine two figures. Run tokens work in values. `tools/check.py` rejects a formula that does not parse.

**The data.** Agent state carries no rows (`statistics[*].data` is empty), so each statistics entry's `source_url` is fetched (cached per URL). A figure is computed on each pulled table and on their de-duplicated union, and any computable candidate counts: one formula then covers a single pull and a comparison split over two pulls, without summing two datasets together.

**The reply.** Every number in the final answer is read with the word after it (`thousand`, `million`, `Mha`, `Mt`, `km²` and so on); a four-digit year with no unit is skipped. A number matches within 2%, or within the rounding it states ("1.8 million" covers 1.75 to 1.85 million); shares match as a fraction or a percentage; signs are ignored (`figure_claim` speaks for them).

**Replies to a case in another language** (`language` set) are read in that language's number format: a decimal comma with dot or space grouping (`1.209,32`, `1 209,32`), and its scale, percent and km² words (`2,3 milhões`, `1,2 milliard`, `12,5 por cento`). A number whose shape reads two ways (`1.209`) is read first with the mark the reply's clear numbers agree on, else the English habit when the reply reads as English, else Horizon's measured habit in the case language (`figures._USUAL_DECIMAL_MARK`: the dot in Spanish, the comma in Indonesian, Portuguese and French, counted in the traces). It passes on that first reading; a figure that matches only its second reading abstains. Portuguese is Brazilian: `bilhão` is 10^9 and the European `bilião` is no scale. In a French reply `milliard` is 10^9 and `billion` is 10^12, its French meaning (AJ, 2026-11-19); in any reply to a French case that is not detected as French (English, or too short or mixed to tell), `billion` keeps its English meaning, 10^9. A zero figure may be stated in words, in English or in the case language ("no loss was recorded", "no se registró ninguna pérdida", "não houve perda", "aucune perte"); a reply that reads as Portuguese is read with the Portuguese cues only, because there "no" means "in the" and "zero" often names a target ("desmatamento zero"). English cases keep the English parser.

**Scores.** `1.0` when all asked figures are in the reply · `0.0` when a computable asked figure is not in the reply · `null` with no `figure`, no readable pulled table, or no asked figure computable from it (a column the table lacks).

**Evidence.** `reasons.figure_match` and `actuals.figure_match` (failing rows only): `actual_figures`, per figure, the expected value and the reply's matching number, or the closest one and its difference.

## `answer_period_match`

Analysis · gating (AJ, 2026-10-27) · judge · `figures.evaluate_answer_period` · runs when: `start_date`, `end_date` or both are set and the final message is not empty

**Measures.** Whether the figures the reply gives as its answer cover exactly the asked period. AJ's rule (2026-10-27): pulling a wider window is fine (`date_extraction` passes it), but the answer must use the asked period. An AI reviewer reads which period the reply's figures cover; it does no arithmetic. Labelled context for other periods passes, and so does a reply that says the data only covers part of the period, or a fixed period, and labels its figures accordingly. A missing bound reads as "to the latest data" or "up to", and `date_tolerance_days` is passed on as "give or take N days".

**Scores.** `1.0` when the reviewer finds the figures cover the asked period · `0.0` when they do not · `null` with no dates or no reply, and when the reviewer finds no figures to judge (a decline or a question).

**Evidence.** `reasons.answer_period_match`: the asked period and the reviewer's reason · `actuals.answer_period_match` (failing rows only): `actual_answer_period`.

**Triage.**
- It counts toward the score from its first run, by AJ's choice (2026-10-27), although judged checks normally start info-only.
- **`accept_fixed_period`** (`YYYY-YYYY`, opt-in): the data only come as that one period, so a reply that gives its figures for it and says so passes, even in a methodology note (AJ, 2026-10-28, `ch-causal-015`, whose drivers data cover 2001 to 2025 as a whole). The general rule above did not move Haiku on that case, and rewording it for every case made three unrelated draft-5 verdicts stricter, so the rule is spelled out in the prompt only when a case sets the field; without it the prompt is unchanged. Any other format raises.
- **A chart is expected** (opt-in: the case sets `chart_route` or `chart_series`): the prompt says the user also asked for a chart, so a reply may leave the monthly or yearly breakdown to it and give only a total or the highlights. A note on how the data were built (sLUC factors based on 2001 to 2020) does not change the period of the figures, and whether data for the period exist is not the reviewer's concern. Without the rule, Haiku failed codeact replies for these reasons (2026-11-26). Like `accept_fixed_period` it is opt-in, because BENCHMARK `2026` is frozen and gates on this check; for any other case the prompt is unchanged, and a test pins that.

## `chart_route_match`

Analysis · gating · deterministic · `codeact_checks.evaluate_chart_route` · runs when: `chart_route` is set

**Measures.** Which route drew the chart. Production draws a curated (deterministic) chart when one fits the pull, and runs CodeAct (the code executor) only when none fits (project-zeno #910, #924). `chart_route` is `codeact` or `curated`. The route comes from the final agent state: `codeact` when `codeact_parts` is not empty and `charts_data` is not empty, `curated` when `charts_data` is not empty and `codeact_parts` is empty, `none` when `charts_data` is empty. Any other `chart_route` raises, and `tools/check.py` rejects it.

**Scores.** `1.0` when the route is the expected one · `0.0` when it is another, including `none` (a route expectation implies a chart, as in `chart_type_match`) · `null` when `chart_route` is not set.

**Evidence.** `reasons.chart_route_match`: the expected and actual routes, with the number of charts and code parts · `actuals.chart_route_match` (failing rows only): `actual_chart_route`.

**Triage.**
- A curated chart on a `codeact` case is a routing failure (AJ, 2026-11-17): a curated view fitted the pull, so the asked derived figure, time step, chart form or ranking was not drawn. Read `chart_data_match` beside it.
- `codeact_parts` covers the whole turn, so a turn that ran code and then drew a curated chart reads as `codeact`. No such turn was seen in run `20261120T172336Z_prod`, where every curated chart had no code parts and an insight that starts "Standard", and no CodeAct chart did.

**Why it is built this way.** AJ's decision (2026-11-26): the CodeAct CHALLENGE cases need a code check of the route, with no AI reviewer.

## `chart_data_match`

Analysis · gating · deterministic · `codeact_checks.evaluate_chart_data` · runs when: `chart_series` is set

**Measures.** Whether a chart draws the asked series, recomputed from the data the agent itself pulled, as `figure_match` does for the reply. Wrong generated code that draws wrong bars fails it. The case names the series by formula (`chart_series`), never by value.

**The formula.** `chart_series` holds series separated by `;` (all must match: a turn with two charts, such as loss and emissions), each with fair alternatives separated by `|`. A series is `AGG(EXPR) by KEY [where COND [and COND]...] [top N] [cumulative]`. AGG, EXPR and COND are as in [`figure_match`](#figure_match), but `by` means something else here: AGG runs within each group of KEY and gives one value per group (`{key: value}`), where in `figure` it sums per group and then aggregates across the groups. KEY is a column, `month(COL)` (the date column as `YYYY-MM`) or `year(COL)` (its year). `top N` keeps the N groups with the largest values; groups tied at the Nth place are fair alternatives. `cumulative` gives the running sum in key order. `top` and `cumulative` do not combine. Run tokens work in values. `tools/check.py` rejects a series that does not parse.

**The data.** As in `figure_match`: each statistics entry's `source_url` is fetched, and the series is computed on each pulled table and on their union.

**The charts.** Every chart in `charts_data`, tables included, is read every way it can be: each column as the key, each numeric column as the value, and the sum of `seriesFields` as the value (wide stacked bars, `{"month": "2026-05", "low": .., "high": .., "highest": ..}`; a missing field counts as 0). The rows of each value of a declared `groupField`, `stackField` or `colorField` are also read on their own (a long grouped bar with one row per year and area). Rows with the same key are summed (long format). Two different keys that read as one group (days read as a month) do not match.

**Keys.** Both sides are folded: case, accents, en and em dashes and the minus sign (as `-`), spaces round a hyphen, and runs of spaces. A year reads the same as `2020`, `"2020"` or `2020.0`. A `month(...)` key reads `2026-06`, `2026-06-01`, `06/2026`, `Jun 2026`, `June 2026` and `2026 Jun` (English, Spanish and Indonesian month names) as `2026-06`. For `aoi_id`, a chart key matches an area by its id (a GADM `_1` suffix dropped, as in `aoi_id_match`) or by its name, from `statistics[*].aoi_id_to_name` and the selected areas' names (whole, or the part before the first comma), with or without a trailing admin word (region, province, district, department, state, municipality, county, prefecture). A name two areas share matches neither. There is no substring match, so "Pará" never matches "Paraná".

**The match.** A chart matches a series when, for one key column, one value column and one scale, every expected key (after `top N`) is in the chart and every chart row whose key is a group of the series (not only the top N) is within 2% (`figures.TOLERANCE`) of the expected value times the scale. A value also passes within the rounding the chart states ("0.4" for 0.36), unless that rounding is coarser than a tenth of the largest value, so a chart of zeros never passes. The scale is 1, 1e-3, 1e3, 1e-6 or 1e6 (a unit change), or a share of the total over every group before `top N` (100 / total or 1 / total). A key the chart leaves out reads as 0, so a group whose value is 0 may be missing, as long as the chart draws some group of the series (a department with no fire loss, `ch-codeact-025`, 2026-11-26). Rows whose key is no group ("Other", "Total", "Average") are ignored.

**Scores.** `1.0` when every computable series matches a chart · `0.0` when a computable series matches none, or when `charts_data` is empty (a series expectation implies a chart) · `null` with no `chart_series`, no readable pulled table, or no asked series computable from it (a column the table lacks, a `month` or `year` key that is not a date).

**Evidence.** `reasons.chart_data_match`: per series, the chart that matched (title, key column, value column, scale), or the closest attempt with the keys it lacks and its worst relative error · `actuals.chart_data_match` (failing rows only): `actual_chart_series`, the same with the expected `{key: value}` (at most 30 keys).

**Triage.**
- The closest attempt is the one with the fewest missing keys, then the fewest wrong values. A closest attempt on the wrong key column usually means the chart draws another series: check the chart before the case.
- It abstains rather than fails when the pull cannot give the series, so like `figure_match` it is not implied; a `null` on a pulled row means the case names a column the dataset lacks.
- Only `month` and `year` derive a key. A chart by quarter or by fiscal period needs a column the table has.

**Why it is built this way.** AJ's decision (2026-11-26): `figure_match` checks only the figures in the reply, so a whole monthly series was not expressible (`ch-mon-037`), and the chart's own values were never checked. The check is code only, with no AI reviewer.

## `expected_text_match`

Explanation · gating · judge · `llm_judges.llm_judge_expected_text` · runs when: `text` is set and the final message is not empty

**Measures.** Whether the answer contains a stated piece of information or does a stated thing, such as a caveat, a term or a refusal. The judge accepts semantic equivalents (`30 x 30 resolution` matches `30-meter by 30-meter pixels`) and treats an instruction-shaped expectation as met if the response does it.

**Scores.** `1.0` when the response includes it · `0.0` when the response omits it, contradicts it or only weakly implies it · `null` when `text` is not set, the answer is empty, or the judge call failed (the row becomes `error`).

**Evidence.** `reasons.expected_text_match`: one judge sentence · `actuals.expected_text_match` (failing rows only): the final answer text.

**Triage.**
- `text` is the home for behaviour and terminology that `answer` cannot express, but it is judged: read the reason before filing.
- Keep one expectation per `text` and make sure it cannot conflict with the case's `answer`. Two expectations that need different trials to pass make the row flap.

## `web_fallback`

Explanation · gating · deterministic · `guards.evaluate_guards` · runs when: a pull is expected, the final message is not empty, and the attempt pulled no data

**Measures.** Whether an answer that should come from pulled data cites the web instead: any link (`http://`, `https://` or `www.`) in the final message outside the product's own domains (`guards._OWN_DOMAINS`: `globalnaturewatch.org` and `globalforestwatch.org`).

**Scores.** `1.0` when there is no outside link · `0.0` when there is at least one, other than a post the case lists in `accept_blog_sources` (see [`accepted_blog_match`](#accepted_blog_match)) · `null` when no pull is expected, the answer is empty, or data was pulled (links are still recorded).

**Evidence.** `reasons.web_fallback`: none · `actuals.web_fallback` (failing rows only): `actual_web_links`, up to five distinct links.

**Triage.**
- The check looks at links, not provenance: a web-knowledge answer that cites nothing passes here, and `answered_without_data` covers it.
- `wri.org` links fail on purpose: they usually mean the agent answered from a WRI blog post instead of pulling data.
- It scores only attempts that pulled no data (AJ, 2026-10-27): a cited article beside pulled figures misleads no one, and the figure checks speak for the figures.

**Why it is built this way.** `globalforestwatch.org` is allow-listed because the product serves its own map tiles from it and links its dashboards for figures it has just pulled.

## `answer_traceability`

Explanation · info-only · deterministic · `explanation_checks.evaluate_answer_traceability` · runs when: the row produced charts and a final message (no expectation needed)

**Measures.** Whether the headline figure in the answer appears in the charts beside it. The claim is the first bold segment (`**...**`) that holds a number with a unit, scale word or percent sign (`explanation_checks._MEASURE_RE`); the comparator behind `charts_answer` checks it within 2%.

**Scores.** `1.0` when the chart data contains the claim · `0.0` when it does not · `null` when there are no charts or no answer, no bold segment qualifies, or the claim has no checkable number (a year, an ambiguous decimal).

**Evidence.** `reasons.answer_traceability`: the comparator's explanation, or `no bolded numeric claim found` (stored even on `null` rows) · `actuals.answer_traceability` (failing rows only): the claim text.

**Triage.**
- A `0.0` beside `agent_answer` at `1.0` means the prose states a figure its own chart does not show.
- Only the first qualifying claim is checked: this is a headline check, not an audit of every number.

**Why it is built this way.** Bold numbers without a unit are mostly counts and ranks (`**2** datasets`, `top **5**`), which were the main source of false failures; the unit rule filters them out.

## `figure_claim_match`

Explanation · gating · judge · `figures.evaluate_figure_claim` · runs when: `figure` and `figure_claim` are both set

**Measures.** Whether the reply states the conclusion the pulled data supports: a direction, a record or a sign. `figure_claim` is `CONDITION :: sentence if true || sentence if false`, CONDITION comparing figures by position (`#1 > #2`, `#1 < 0`). The harness computes the figures on the union of the pulled tables, picks the true sentence, and an AI reviewer checks that the reply states it; the reviewer never compares numbers.

**Scores.** `1.0` when the reply states the true sentence · `0.0` when the reply states the opposite, hedges or does not address it · `null` with no claim, no readable pull, or a compared figure that is not computable.

**Evidence.** `reasons.figure_claim_match`: the true sentence and the reviewer's reason · `actuals.figure_claim_match` (failing rows only): `actual_figure_claim`.

## `accepted_blog_match`

Explanation · gating (blog path only) · deterministic · `accepted_blog.evaluate_accepted_blog` · runs when: `accept_blog_sources` is set

**Measures.** Whether an answer given from `search_blogs` links at least one of the Insights posts the case lists in `accept_blog_sources`. Posts are listed by slug, the last segment of their URL, so the WRI and LCL copies of one post match alike. Like the accepted nudge, it is a second path:

- **Blog path**: the attempt called `search_blogs` and pulled no data. This check scores the citation; the `presumes_pull` evaluators and `aoi_id_match` are skipped and recorded `null`, since a blog answer needs neither.
- **Pull path**: anything else. This check is `null`, and `web_fallback` does not count links to the listed posts.

Rows with an attempt on either alternative path are judged by attempt majority (`buckets.row_verdict`), as every row is since 2026-10-28. It is opt-in, so no GOLD row fires it.

**Scores.** `1.0` when the answer links a listed post · `0.0` on the blog path when the answer links none of the listed posts, including when it links nothing: an unattributed blog answer cannot be told apart from an invented one · `null` when no posts are listed, and on the pull path.

**Evidence.** `reasons.accepted_blog_match`: none · `actuals.accepted_blog_match` (failing rows only): `actual_blog_sources_cited`, the slugs the answer linked.

**Why it is built this way.** AJ decided on 2026-10-26, reviewing the 19 BENCHMARK "why" questions answered from blogs, that three are fairly answered by named posts (Bolivia's 2024 fires, Brazil's 2016 fires, burning in Riau) and the rest must be answered from data.

## `chart_produced`

Output · gating · deterministic · `guards.evaluate_guards` · runs when: `answer` is set, unless `clarification` is `true`

**Measures.** Whether a case whose expected answer needs data produced a chart: `agent_state["charts_data"]` must not be empty. Chart quality belongs to `chart_well_formed`, `chart_integrity` and `charts_answer`.

**Scores.** `1.0` when there is at least one chart · `0.0` when there is none · `null` when `answer` is not set or `clarification` is `true`.

**Evidence.** `reasons.chart_produced`: none · no `actuals`. A `0.0` means exactly that `charts_data` was empty.

**Triage.**
- If `data_pull_exists` also failed, the missing chart follows from the missing pull: one finding.
- Some rows pull, answer correctly and simply leave out the chart. Whether every data answer must have a chart is a product question no case edit can settle, so treat a lone `chart_produced` flip as weak evidence.

**Why it is built this way.** Without it, a missing chart only leaves `charts_answer` at `null`, and the row is scored on its prose alone.

## `chart_well_formed`

Output · gating · deterministic · `output_checks.evaluate_chart_well_formed` · runs when: the row produced charts (no expectation needed)

**Measures.** Basic chart structure: each chart entry must be an object with non-empty record data, and every field its `xAxis` or `yAxis` names must exist in at least one record. A chart with a non-empty `seriesFields` list is in wide format (the FE draws one series per listed column and uses `yAxis` only as a label): then every `seriesFields` name must exist in at least one record, `yAxis` is not required to, and `xAxis` is checked as before. A `seriesFields` that is not a list of non-empty strings fails; `null`, absent or `[]` mean long format.

**Scores.** `1.0` when every chart passes · `0.0` when any chart fails · `null` when there are no charts. A table's axes are not checked, since the FE's table widget renders only the records and the title (AJ, 2026-10-28: `ch-quant-157` failed on a table whose unused `xAxis` named a missing field); an empty table still fails.

**Evidence.** `reasons.chart_well_formed`, one problem per chart joined by `;`, for example `chart 1 (pie): empty data` or `chart 1 (pie): xAxis references field 'driver' absent from data` or `chart 0 (stacked-bar): seriesFields references field 'Low confidence' absent from data` · no `actuals`.

**Triage.**
- It overlaps `chart_integrity` on purpose and splits by cause: a broken chart spec is an output failure (this check); mis-joined data under a sound spec is an analysis failure (`chart_integrity`).
- `actual_max_pie_slices` is computed for pie charts but has no threshold and is not stored in the ledger.

## `chart_type_match`

Output · gating · deterministic · `output_checks.evaluate_chart_type` · runs when: `chart_type` is set

**Measures.** Whether the first chart's `type` is one of the `;`-separated alternatives in `chart_type`, ignoring case.

**Scores.** `1.0` when it is · `0.0` when it is not, or when no chart was produced (a type expectation implies a chart) · `null` when `chart_type` is not set.

**Evidence.** `reasons.chart_type_match`: none · `actuals.chart_type_match` (failing rows only): `actual_chart_type`.

**Triage.**
- Only `charts_data[0]` is inspected, so a row whose second chart has the expected type fails.
- Chart type is the agent's least predictable output, and [cases/README.md](../../../cases/README.md) advises against staking a verdict on it; a case that does should list alternatives (`bar;table`). The census in COVERAGE.md shows whether any active case sets the field.

## `dashboard_created`

Output and scope (shared) · gating · deterministic · `dashboard_evaluator.evaluate_dashboard_created` · runs when: `dashboard_created` is set, or a dashboard was created on any row

**Measures.** Whether the agent created a dashboard this turn, read from `agent_state["dashboard_id"]`. `dashboard_created` takes `true`, `false` or no value.

**Scores.** Expected `true`: `1.0` if created, `0.0` if not · expected `false`: `1.0` if not created, `0.0` if created · no expectation: `0.0` if created (an unsolicited dashboard), `null` if not. A case where a dashboard is a fair answer but not a required one sets `accept_dashboard: TRUE`, and an unsolicited dashboard is then not scored (AJ, 2026-10-28, `ch-mon-047`: asked for a printable map, Horizon made a dashboard and said so). Any value but `TRUE` raises.

**Evidence.** `reasons.dashboard_created`: none · `actuals.dashboard_created` (failing rows only): `actual_dashboard_created`, the boolean.

**Triage.**
- This check can fail a case that never mentions dashboards: an unsolicited dashboard is a scope failure.
- Dashboards are on the agent's default tool profile, so a `0.0` is an agent failure, not a run-configuration artefact. Never diff two runs with different `ff` (see [Comparing two runs](../../../results/README.md#comparing-two-runs)).
- Shared between two buckets, so a failure is not attributed to either.

## `dashboard_aoi_match`

Output · gating · deterministic · `dashboard_evaluator.evaluate_dashboard_aoi` · runs when: `aoi_ids` is set and a dashboard was fetched

**Measures.** Whether the created dashboard covers exactly one area, the one the case expects. After any turn that sets `dashboard_id`, the runner fetches the dashboard from `GET /api/dashboards/{id}`; its single AOI's id is compared with `aoi_ids` (normalised as in `aoi_id_match`) and, when the case sets it, its source with `aoi_source`.

**Scores.** `1.0` when there is exactly one AOI and it matches · `0.0` when the AOI count is not one, or the id or source differs · `null` when there is no dashboard payload (none was created, or the fetch failed) or `aoi_ids` is not set.

**Evidence.** `reasons.dashboard_aoi_match`: none · `actuals.dashboard_aoi_match` (failing rows only): `actual_dashboard_aoi_id` and `actual_dashboard_aoi_count`.

**Triage.**
- A failed fetch looks the same as no dashboard: both score `null`. Check `dashboard_created` on the row, and the run's console output for `Warning: failed to fetch dashboard`, before concluding.
- This is the only check that reads `aoi_source`; an empty `aoi_source` skips the source comparison.

## `dashboard_widgets_match`

Output · gating · deterministic · `dashboard_evaluator.evaluate_dashboard_widgets` · runs when: `dashboard_widgets` is set and a dashboard was fetched

**Measures.** The dashboard's widget types as a multiset: order is ignored, counts matter. `dashboard_widgets` lists types separated by `;`, for example `insight;insight;map`.

**Scores.** `1.0` when the multisets are equal · `0.0` on any difference, including one missing widget · `null` when `dashboard_widgets` is not set or there is no dashboard payload.

**Evidence.** `reasons.dashboard_widgets_match`: none · `actuals.dashboard_widgets_match` (failing rows only): `actual_dashboard_widget_types`.

**Triage.**
- `insight` in `dashboard_widgets` also means a pull is expected, which switches on `data_pull_exists`, `answered_without_data` and `web_fallback`. A map-only dashboard case does not.
- When no dashboard was created this check is `null`, and `dashboard_created` carries the failure.

## `dashboard_widgets_valid`

Output · gating · deterministic · `dashboard_evaluator.evaluate_dashboard_widgets` · runs when: a fetched dashboard has widgets, or `dashboard_widgets` is set and none arrived

**Measures.** Whether each widget's content resolved (`dashboard_evaluator._widget_is_valid`): an `insight` widget needs a non-null `insight`; a `text` widget needs `config.text` (or a flat `text` key, for older payloads); a `map` widget needs a `tile_url` under `config.dataset` or `config.imagery`. Any other widget type is invalid.

**Scores.** `1.0` when every widget is valid · `0.0` when any widget is invalid, or when widgets were expected and none arrived · `null` when there is no dashboard payload, or when no widgets arrived and none were expected.

**Evidence.** `reasons.dashboard_widgets_valid`: none · no `actuals`. Read `actuals.dashboard_widgets_match` if it failed, or the artefact's `dashboard_widgets`.

**Triage.**
- A widget type the product adds later fails this check until `_widget_is_valid` learns it. That is a harness update, not an agent regression.
- There is no way to write "expect zero widgets" (an empty value means no expectation), so an empty dashboard on a case with no widget expectation scores `null`.

**Why it is built this way.** An empty dashboard fails only when widgets were asked for. Failing it otherwise would reward the agent for adding widgets nobody requested.

## `clarification_requested`

Scope · gating · judge · `clarification_evaluator.evaluate_clarification` · runs when: `clarification` is set

**Measures.** Whether the agent asked the user for clarification instead of attempting the task. `llm_judges.llm_judge_clarification` reads the first chart's `insight` if there is one, otherwise the final message. An answer followed by an optional offer to go further is not a clarification.

**Scores.** `1.0` when the judge's verdict matches the expectation (`true`, `1` or `yes`; `false`, `0` or `no`) · `0.0` when it does not, in either direction · `null` when `clarification` is not set or holds any other value (the judge is not called), or when the judge call failed (the row becomes `error`).

**Evidence.** No reason: the judge's explanation goes to `clarification_explanation`, which is not a reason field, so the ledger drops it · `actuals.clarification_requested` (failing rows only): the judge's boolean.

**Triage.**
- `clarification: true` turns off every check that expects a pull (`data_pull_exists`, `answered_without_data`, `web_fallback`, `chart_produced`).
- When the case can name the nudge it expects, `nudge_match` and `scope_match` read it from state and are steadier than this judge.

**Why it is built this way.** No state field records a question asked in prose, so this needs a judge. It gates without having passed the judged-check admission rule because it came from the earlier harness already gating (see [Info-only checks](#info-only-checks)).

## `nudge_match`

Scope · gating · deterministic · `nudge_evaluator.evaluate_nudge` · runs when: `nudge_type` or `nudge_options` is set

**Measures.** The agent's nudge: its structured offer of a choice, stored in the `nudge` state field as `{type, options, data?}`. The type must be one of the `;`-separated values in `nudge_type`, ignoring case. For `nudge_options`, every option the agent offers must match an expected option and at least one must; options match by case-insensitive substring in either direction, so `Odisha, India` matches `Puri, Odisha, India (District)`. The agent need not offer every expected option.

**Scores.** `1.0` when every part the case sets passes · `0.0` when any part fails, including options expected and none offered · `null` when neither field is set.

**Evidence.** `reasons.nudge_match`: none · `actuals.nudge_match` (failing rows only): `actual_nudge_type` and `actual_nudge_options`.

**Triage.**
- One extra option that the case does not list fails the check.
- For `aoi_choice` and `dataset_choice` nudges the model writes the type and the option wording, hence the loose matching; only `send_nudge` with fixed arguments is fully predictable.
- A clarification asked in prose with no `nudge` in state is invisible here; `clarification_requested` judges the prose.

## `scope_match`

Scope · gating · deterministic · `scope_checks.evaluate_scope` · runs when: `scope` is set

**Measures.** Whether the agent did the right kind of work. `scope_checks.classify_scope` puts the final state in one class, checked in this order (an agent that pulled data has analysed, whatever else it did): `analyse`, a pull happened · `suggest`, no pull and a `dataset_choice` nudge (or the legacy `suggested_datasets` field) · `clarify`, no pull and any other nudge, such as `aoi_choice` · `none`, anything else, which matches an expected `refuse`. `scope` takes `;`-separated alternatives, and `analyze` is accepted for `analyse`.

**Scores.** `1.0` when the observed class is one of the alternatives · `0.0` when it is not · `null` when `scope` is not set, or when any alternative is not a valid class (the whole expectation abstains rather than scoring on the rest).

**Evidence.** `reasons.scope_match`: none · `actuals.scope_match` (failing rows only): `actual_scope`, the observed class, so triage reads as "expected `suggest`, observed `analyse`".

**Triage.**
- An agent that asks in prose without setting a nudge classifies as `none`, so expect `clarify` only where a nudge is expected.
- An invalid value scores `null`, which the reconciliation line reports as a missing check: look there for typos.
- Use alternatives (`refuse;suggest`) when the case's own `text` allows two behaviours; a single value would flap between trials.

**Why it is built this way.** It reads state instead of asking a judge, because judged scope classification was too unstable across trials.

## `forbidden_tools_absent`

Scope · gating · deterministic · `tool_checks.evaluate_forbidden_tools` · runs when: `forbidden_tools` is set

**Measures.** Whether the agent stayed inside the tools the case allows: it fails if any tool named in the case's `forbidden_tools` list appears among the tool calls in `messages[].tool_calls`. `forbidden_tools` holds `;`-separated tool names, case-insensitive. It is opt-in, so no GOLD row fires it. The list lives in the case (hashed into the uid) so a case says exactly what it forbids.

**Scores.** `1.0` when no forbidden tool was called, including on an empty message list (readable) · `0.0` on any forbidden call · `null` when no list is set, and when the state has no `messages` key at all (an unreadable signal abstains rather than passing).

**Evidence.** `reasons.forbidden_tools_absent`: none · `actuals.forbidden_tools_absent` (failing rows only): `actual_forbidden_tools_called`, the offending tool names. The full call list is in the run artefact's `tool_calls`.

**Triage.**
- Thread state accumulates messages, so a later turn sees earlier turns' calls. Use it on single-turn rows or turn 1 only.

**Why it is built this way.** Added 2026-09-25 for the CHALLENGE `dataset` set, whose premise is that "show X on the map" is served by `pick_dataset` alone, and nothing else could assert scope isolation. `data_pull: 'FALSE'` switches the pull checks off rather than asserting no pull; `scope_match` classifies a clean pick-and-stop as `none` (the `refuse` class) and cannot see `pick_aoi`; an empty `aoi_ids` means "no expectation".

## `accepted_nudge_match`

Scope · gating (nudge path only) · deterministic · `accepted_nudge.evaluate_accepted_nudge` · runs when: `accept_nudge_offering` or `accept_aoi_nudge_offering` is set

**Measures.** Whether a `dataset_choice` nudge offered every dataset the case lists in `accept_nudge_offering` (`;`-separated dataset ids), or an `aoi_choice` nudge every area it lists in `accept_aoi_nudge_offering` (`;`-separated area ids). Extra options are allowed. Fair alternative offers are separated by `|` (`4;8 | 9`): covering any one of them in full passes (draft-5 review, 2026-10-27). Items are matched by id from the nudge's `data` entries (`dataset_id`, or `src_id` with the GADM suffix dropped, as `aoi_id_match` does), not by label: labels overlap ("Tree cover loss" is a substring of "Tree cover loss by dominant driver"), which is why `nudge_match` cannot express the rule. It is opt-in, so no GOLD row fires it.

The case can pass on either of two paths, and each attempt is judged on the one it took:

- **Nudge path**: the attempt ended in a nudge of a kind the case accepts and pulled no data. This check scores the offer, and the evaluators the registry marks `presumes_pull` are skipped and recorded `null` (`PULL_PATH_CHECKS` in `buckets.py`: the dataset, date, pull, answer, guard, analysis, traceability and output checks). At a `dataset_choice` nudge `aoi_id_match` still scores, so a dataset choice for the wrong place fails; at an `aoi_choice` nudge no area is chosen yet, so the evaluator marked `presumes_area` (`aoi_id_match`) is skipped too.
- **Pull path**: anything else. This check is `null` and every other check scores as before; a prose ask-back with no nudge still fails `data_pull_exists`.

**Row verdict.** Attempts on different paths leave each other's checks `null`, so a per-check majority would let a check measured on one attempt decide the row. Such rows were the first judged by the majority of their attempt verdicts; since 2026-10-28 every row is (`buckets.row_verdict`, ties fail; mirrored in both report templates). Reconciliation owes a row only the checks of the path its merged checks show.

**Scores.** `1.0` when every listed id is offered · `0.0` when any listed id is missing from the offer · `null` when the case accepts no nudge of the kind the attempt stopped at, on the pull path, and when an accepted nudge carries no ids (the offer is unreadable, so the check abstains; the pull checks stay `null` on that attempt).

**Evidence.** `reasons.accepted_nudge_match`: none · `actuals.accepted_nudge_match` (failing rows only): `actual_nudge_offered`, the nudge kind and the ids offered.

**Why it is built this way.** AJ decided on 2026-10-26, reviewing the BENCHMARK draft-4 failures, that a clarifying dataset choice is a right answer when it offers the right datasets, and later that asking which Pará is meant is fine as long as Pará, Brazil is offered (ch-quant-188).

## `suggested_datasets_match`

Scope · gating · deterministic · `suggested_datasets_evaluator.evaluate_suggested_datasets` · runs when: `suggested_datasets` is set · **legacy**

**Measures.** Whether the agent's `suggested_datasets` state field is a non-empty subset of the expected dataset ids. The agent no longer writes this field: it was replaced by `nudge`, and dataset suggestions now arrive as a `dataset_choice` nudge.

**Scores.** `1.0` when at least one suggestion matches and none falls outside the expected set · `0.0` when the field is empty or holds an unexpected id, which today means every time · `null` when `suggested_datasets` is not set.

**Evidence.** `reasons.suggested_datasets_match`: none · `actuals.suggested_datasets_match` (failing rows only): `actual_suggested_datasets` (absent when the field is empty).

**Triage.**
- A `0.0` here is a case to update, not an agent regression.
- Do not write new cases against this field. Use `nudge_type: dataset_choice` (`nudge_match`) or `scope: suggest` (`scope_match`).
- The check stays because the frozen v1 store still has cases that set the field.

## `reply_language_match`

No bucket · info-only · deterministic · `reply_language.evaluate_reply_language` · runs when: the row has a final message (no expectation needed; English cases too)

**Measures.** Whether the final reply is in the case's language: `language` on the case (`es`, `id`, `pt` or `fr`), English when unset. The detector tells the five languages apart by counting each one's function words (articles, prepositions, conjunctions; `reply_language.FUNCTION_WORDS`) in the reply's prose. Italian is counted too, as a decoy (`reply_language.DECOY_WORDS`): an Italian reply is reported as `it`, and Italian is never a case's language; without it an Italian reply reads as French. Spanish, Portuguese, French and Italian share many function words: when two lists hold a word ("de", "que"), the ratio rule ignores that word. Fenced and inline code, markdown table rows and URLs are removed first, and words are lower-cased runs of letters, so numbers drop out. Dataset names, units and place names carry almost no function words, so a Spanish reply that quotes English dataset names still reads as Spanish. No package and no model is involved.

**Scores.** `1.0` when the detected language is the case's · `0.0` when it is clearly another language, Italian included · `null` when there is no final message, when the case sets no language but its own query is clearly not English (an older question that cannot take a `language` without a new uid; the reason says so), or the reply is undecided: the leading language has fewer than 4 function words (`MIN_HITS`; a reply too short to read, such as "Sí." or a bare table), or fewer than twice the runner-up's count (`MIN_RATIO`; a reply that mixes two languages). An undecided reply scores `null` and not `0.0` because it is no evidence of the wrong language, and a `0.0` there would pull the reply-language rate down for replies nobody would call wrong.

**Evidence.** `reasons.reply_language_match` (every scored or undecided row): the detected language, or `undecided`, with each language's count, for example `es (function words: en 1, es 20, id 0, pt 1, fr 9, it 0)` · `actuals.reply_language_match` (failing rows only): `actual_reply_language`, the detected language.

**Triage.**
- Never file a finding on this check alone. It sits in no bucket and never affects a verdict, a rate or the release gate. Read it as a rate per language: the share of scored attempts at `1.0`.
- Only English, Spanish, Indonesian, Portuguese, French and Italian are told apart. A reply in any other language is undecided or reads as its nearest neighbour: Malay still reads as Indonesian, so the check cannot catch that mix-up.
- A reply about a place whose name carries function words ("Madre de Dios", "La Paz") gives the wrong language a few counts; the ratio rule absorbs them in any reply with a few sentences of prose.
- In a multi-turn case every turn is read in the case's one language.

**Why it is built this way.** AJ's decision for the languages companion (2026-11-18): a right answer in English to a Spanish question does not mislead the user, so the wrong language is reported beside the accuracy figures and never fails a question. It runs on English cases too, so the English rate exists as the baseline for the other languages. Runs recorded before the check have no such key; every reader takes a missing check as `null`.

## Review-round checks (26 Nov 2026)

WRI experts reviewed every answer of the BENCHMARK prod run `20261126T163354Z_prod` against "could this answer mislead the user?". The scorer agreed with them on 54% of answers, and their summary asked for the checks below. They are new signals, so every one is info-only and in no bucket (`buckets.REVIEW_ROUND_CHECKS`) until AJ decides which ones gate: none changes a verdict, a bucket tally or a page rate, and `tests/test_review_round_checks.py` pins that on the 26 Nov run. None needs an expected value, so none is implied. They read the agent's state at scoring time; `tools/rescore_run.py` cannot add them to an older run. Each runs under `registry.info_only`: an unexpected exception in one scores its checks `null`, with `check failed, not scored: …` as each reason, instead of turning the trial into an unscored error, which would change the row's verdict.

The text checks read what the user reads as Horizon's words: the final reply, and the selected dataset's `reason` (the "dataset note"), which the frontend shows as an assistant message of its own (project-zeno-next `app/store/chat-tools/pickDataset.ts`). Fenced and inline code and URLs are left out, except where an entry says otherwise.

## `style_words_absent`

No bucket · info-only · deterministic · `presentation_checks.evaluate_style_words` · runs when: the row has a reply or a dataset note

**Measures.** Whether the text uses a word the agent's own wording guide rules out. The list (`presentation_checks.STYLE_WORDS`, each word with its source) is the **Avoid:** list of `WORDING_GUIDE` in project-zeno `src/agent/subagents/analyst/prompts.py` (origin/main `ac216169`, 2026-12-18), word for word, with the adverbs the same advice covers ("notably", "substantially"), plus two more: "significant(ly)", which the guide lists under **Use carefully** ("significant (if not statistical)"; Horizon runs no significance test, so "statistically significant" alone is exempt), and "slightly", which is not in the guide but the reviewers named (bm26-125, 193, 201, 250). Fixed terms are exempt: "Key Biodiversity Area", the natural lands definition Horizon quotes ("substantially resembles … without major human impacts") and "strong El Niño".

**Scores.** `1.0` when no listed word appears · `0.0` when any does · `null` with no reply and no dataset note, or when the reply reads as another language (`reply_language.detect_language`; the list is English).

**Evidence.** `reasons.style_words_absent`: each word found with its count, and up to three quotes · `actuals.style_words_absent` (failing rows only): `actual_style_words`, the words and counts.

**Triage.** A style issue, never a reason to fail an answer: whether these words fail is one of the review's open decisions. When the guide in project-zeno changes, update `STYLE_WORDS` and its source line together.

## `internal_text_absent`

No bucket · info-only · deterministic · `presentation_checks.evaluate_internal_text` · runs when: the row has a reply or a dataset note

**Measures.** Whether text meant for the harness or the agent reaches the user. `presentation_checks.INTERNAL_TEXT` lists the patterns, each with an id: `decision_model` (the dataset picker's score, "Best match for the request among the 11 datasets, with probability 0.58", bm26-147, 274; project-zeno #946 removed it from the selection reason after the run), `tool_name` (an agent tool's name, from the tools called in run `20261126T163354Z_prod`), `pipeline_file` (`chart_data.csv`, `insight.json`) and `state_field` (`aoi_id`, `src_id`, `dataset_id` and other state field names). URLs are left out; code is not, since a field name in code is still shown.

**Scores.** `1.0` when no pattern matches · `0.0` when any does · `null` with no reply and no dataset note.

**Evidence.** `reasons.internal_text_absent` and `actuals.internal_text_absent` (failing rows only): `actual_internal_text`, each pattern id with where it was found and a quote.

**Triage.** On the 26 Nov run every attempt that picked a dataset fails it, through the dataset note: a build after project-zeno #946 should not.

## `stray_dollar_absent`

No bucket · info-only · deterministic · `presentation_checks.evaluate_stray_dollar` · runs when: the row has a reply or a dataset note

**Measures.** Whether the text shows a `$` that is not an amount of money. The frontend renders no math, so "2.56 Gt of $CO_2$" shows both dollar signs (bm26-133). A `$` directly before a number, after at most one space, is money and passes: "$17 million" (bm26-192), "US$3.2 billion", "R$40".

**Scores.** `1.0` when every `$` is money · `0.0` when any is not · `null` with no reply and no dataset note. Code is left out.

**Evidence.** `reasons.stray_dollar_absent` and `actuals.stray_dollar_absent` (failing rows only): `actual_stray_dollars`, the count and up to three quotes.

## `chart_categories_named`

No bucket · info-only · deterministic · `presentation_checks.evaluate_chart_categories` · runs when: the row produced charts

**Measures.** Whether every category a chart draws has a name, and every pie wedge a value. In each chart other than a table, a record whose category field (`xAxis`, `colorField`, `groupField`, `stackField`) is null, empty, blank or missing is an unnamed category; in a pie, a record whose `yAxis` value is null or missing is a wedge with no value. The frontend's pie legend names a category with `String(value)` (project-zeno-next `app/utils/formatCharts.tsx`) and drops only empty names, so a null category shows as a "null" legend entry: the blank legend entries and wedges the reviewers saw (bm26-184, 188, 190, 228, 250).

**Scores.** `1.0` when no chart has an unnamed category or empty wedge · `0.0` when any has · `null` when there are no charts. Tables are skipped, as in `chart_integrity`.

**Evidence.** `reasons.chart_categories_named`: per chart, the field and how many records lack a name or value · no `actuals`.

**Triage.**
- It overlaps [`chart_integrity`](#chart_integrity) on purpose and reads differently. `chart_integrity` gates and reads a null axis value as mis-joined data; this check reports what the reader sees, and also catches empty strings, missing keys and unnamed series (`colorField`, `groupField`, `stackField`), which `chart_integrity` does not look at. On the 26 Nov run both flag the same 7 attempts, all five the reviewers named among them.
- The reviewers passed several of those answers: a blank wedge did not mislead them. Whether `chart_integrity` should keep failing such charts is AJ's decision; `chart_integrity` itself is unchanged.

## `cited_links_resolve`

No bucket · info-only · deterministic, needs the network · `citation_checks.evaluate_cited_links` · runs when: the reply has a link

**Measures.** Whether every link in the reply opens: markdown links and bare URLs, distinct, in order, at most 10 (`MAX_LINKS`). Each page is fetched with a GET (redirects followed, `FETCH_TIMEOUT_S` 5 s, body capped at 2 MB, a generic user agent) once per run: `fetch_page` is cached, and `cited_claims_supported` reuses the fetch. Four links in bm26-193 t1 do not exist; all four answered 404.

**Scores.** `1.0` when every checked link answers 2xx · `0.0` when any host answers that the page does not exist (404 or 410) · `null` when the reply has no link, or some link could not be checked and none is dead: no network, a timeout, a DNS or TLS failure, a host refusing automated clients (401, 403, 429) or failing (5xx). A failure to fetch is never a failure of the reply, and never aborts the trial.

**Evidence.** `reasons.cited_links_resolve`: how many links were checked, each dead link with its status, each uncheckable one with why · `actuals.cited_links_resolve` (failing rows only): `actual_dead_links`.

**Triage.**
- A host that does not exist at all (an invented domain) fails DNS, which also happens with no network, so it scores `null`, not `0.0`.
- It runs when the trial is scored, so a link's status is a fact of the run's date: a page that moves later never changes a stored score. `tools/rescore_run.py` cannot recompute it (it allows no network).
- Unit tests never fetch: `tests/conftest.py` replaces `citation_checks.http_get` for every test.

**Why it is built this way.** The review asked for a check that each cited link opens (bm26-193 t1). Scoring an uncheckable link `null` keeps a host's bot protection or an outage from reading as a dead link.

## `cited_claims_supported`

No bucket · info-only · judge, needs the network · `citation_checks.evaluate_cited_claims` · runs when: the reply cites a page through a markdown link (`[1](url)`)

**Measures.** Whether each cited page says what the reply credits to it. Code finds, for each linked page, the reply's sentences that cite it (`claims_by_link`; a marker written after a full stop belongs to that sentence) and the page's readable text (`page_text`: the `<article>` text, else `<main>`, else the page, without scripts, navigation and forms). The pages that open and have text, at most 5 (`MAX_JUDGED`), each trimmed to 6,000 characters, go to the AI reviewer (`llm_judges.llm_judge_citations`) with the question and the reply. Per citation it gives its reasoning, then `supported`: the page states the claim in any wording; a true claim the page does not make is not supported, and a figure counts only when the page states it, so the reviewer computes nothing. The reviewers of the 26 Nov run found many claims credited to WRI posts that do not make them (bm26-143, 145, 148, 192, 193, 201, 278).

**Scores.** `1.0` when every judged citation is supported · `0.0` when any is not · `null` when the reply cites no page through a markdown link (bare URLs carry no claim), no cited page could be read (dead, not checkable, or no text, such as a page rendered by script or a PDF: `cited_links_resolve` speaks for links), the reviewer judged no citation, or the judge call failed.

**Evidence.** `reasons.cited_claims_supported`: per citation, its number, URL, verdict and the reviewer's reasoning, then the pages not judged and why · `actuals.cited_claims_supported` (failing rows only): `actual_unsupported_citations`.

**Triage.**
- A judge outage stays out of `judge_errors`, as for `ground_truth_answer`: an info-only check must not turn a row to `error`.
- Whether a true claim fails when its cited source does not support it is one of the review's open decisions. This check reports it; it does not decide it.
- To tell whether an unsupported claim came from the blog-search step or from the final reply, read [`cited_claims_in_search_result`](#cited_claims_in_search_result) on the same attempt.
- Only the default judge backend (Haiku) is supported, as for `figure_claim_match` and `answer_period_match`.

## `domain_pitfalls_avoided`

No bucket · info-only · judge · `domain_checks.evaluate_domain_pitfalls` · runs when: the reply contains a pitfall's topic words

**Measures.** Whether the reply falls into a known specialist pitfall. `domain_checks.PITFALLS` is a short list, versioned by `PITFALLS_VERSION`, of rules the reviewers of the 26 Nov run applied and the scorer could not; each has an `id`, a `topic`, a `trigger` (a regular expression over the reply, in English), the `rule` text and its `source`:

| id | Rule, in short | Source |
|---|---|---|
| `sluc_assessment_period` | An sLUC emission factor's assessment period is the 20 years up to and including its reporting year (2005 to 2024 for 2024); "2001 to 2020 for every year" is wrong. | bm26-177, 184, 188, 190, 191 |
| `drivers_no_annual_figures` | Driver shares cover 2001 to 2025 as a whole; presenting them as one year's is wrong; a year's loss with the labelled 2001 to 2025 shares is right. | bm26-152 |
| `concessions_not_cause` | Loss inside a logging concession does not show that logging caused it. | bm26-194 |
| `no_buffer_or_radius` | Horizon cannot analyse a buffer or radius around a point or boundary; saying it did, or offering to, is wrong. | bm26-053, 076 |
| `invalid_value_meaning` | A fractional value such as 0.8 is not a documented tree cover gain pixel value; giving it a meaning is wrong. | bm26-274 |

Only the pitfalls whose trigger matches go to the AI reviewer (`llm_judges.llm_judge_domain_pitfalls`), with the question and the reply. Per pitfall it gives its reasoning, then a verdict: `not_applicable` (the reply makes no statement on the topic), `fell_in` (it makes one the rule calls wrong) or `avoided`. It takes the rules as given and decides meaning only, never a number. A specialist adds a pitfall by adding an entry (and bumping `PITFALLS_VERSION`); no other code changes.

**Scores.** `1.0` when at least one triggered pitfall applies and the reply avoids every one that applies · `0.0` when it falls into any · `null` with no reply, when no trigger matches (no reviewer call), when the reviewer finds none applies, or when the judge call failed.

**Evidence.** `reasons.domain_pitfalls_avoided`: the rules' version, then each applicable pitfall with its verdict and the reviewer's reasoning · `actuals.domain_pitfalls_avoided` (failing rows only): `actual_domain_pitfalls`, the ids fallen into.

**Triage.**
- A judge outage stays out of `judge_errors`, as for `ground_truth_answer`.
- Triggers are English. A reply in another language reaches the reviewer only through English terms it keeps (dataset names usually stay English), so the check abstains more often there.
- The rules are the specialists' (David for sLUC, Michelle for drivers and logging). Route a disputed verdict to them, and fix the rule, not the case.
- Only the default judge backend (Haiku) is supported.

## `cited_claims_in_search_result`

No bucket · info-only · judge, no network · `citation_checks.evaluate_cited_claims_in_search` · runs when: the reply cites a page through a markdown link and the attempt ran `search_blogs`

**Measures.** Whether the blog search the agent ran says what the reply credits to each cited article. The `search_blogs` result in the agent's state is not article text: it is a summary written by the blog-search subagent, with numbered markers that point to article links. On the 26 Nov run, 75 of the 84 searches wrote each marker as a link beside the text (`[2](url)`), 8 also used bare markers (`[1, 2]`) that point to a numbered link list at the end, and one (bm26-193 t1) gave markers with no links at all. Code finds, for each article the reply links (at most 10, `MAX_LINKS`), the sentences that cite it (`claims_by_link`, as for `cited_claims_supported`), and sorts the link:

- **Named in a search result.** It goes to the AI reviewer (`llm_judges.llm_judge_search_citations`) with its sentences, the question, the reply and the search results. In the search results code first writes every marker as the link it points to (`sources_named`: `[source: URL]`), so the reviewer matches by article, never by number: a reviewer shown the reply's numbering and the search's numbering matched them up. Per citation the reviewer lists each point the reply credits to the article and where the search result states it, then gives a verdict: `found` (every point, under this article), `other_article` (every point is in the search result, but at least one under another article or none) or `not_found` (at least one point is not in it at all). A sentence that cites several articles together may share its points between them. It computes nothing: a figure counts only when the search result states it.
- **Named in no tool's output.** The reply cites a link the search never returned. Code makes that finding without asking the reviewer.
- **Named only in another tool's output** (a dataset's reference page in `pick_dataset`'s result, say). Not a search citation: it is left out and listed in the reason.

Links are compared by host (without `www.`) and path (without a trailing slash), ignoring scheme, query and anchor. A conversation's state holds every turn's tool results, so a later turn's reply is read against every search in the conversation, all of which the agent had.

**Scores.** `1.0` when the reviewer finds every judged claim under its own article and no cited link went unreturned · `0.0` when any claim is `other_article` or `not_found`, or any cited link was never returned (that finding is made in code, so it stands when the judge call fails) · `null` when the reply cites no page through a markdown link (nothing to compare), the attempt has no `search_blogs` output (the citations did not come from a blog search, so there is nothing to compare them with; `cited_links_resolve` and `cited_claims_supported` still read them), every cited link came from another tool, or the judge call failed or judged no citation and code found no unreturned link.

**Evidence.** `reasons.cited_claims_in_search_result`: a summary first (`as the search gave them: [1], [3] · added by the reply: [2]`), then per citation its number, URL, finding and the reviewer's reasoning, then any links left out. The findings read: `in the search result for this article`; `in the search result, but credited there to another article or to none: the reply moved it`; `not in the search result: the reply added it`; `the search never returned this link: the reply added it` · `actuals.cited_claims_in_search_result` (failing rows only): `actual_claims_not_in_search`, each such link with its finding in short.

**Triage.** Read it beside [`cited_claims_supported`](#cited_claims_supported), citation by citation, to tell where a wrong attribution came from:

| `cited_claims_supported` says | This check says | The wrong attribution came from |
|---|---|---|
| the page does not support the claim | in the search result for this article | the blog-search step: its summary credited the article with the claim, and the reply passed it on |
| the page does not support the claim | not in the search result, or credited there to another article | the final reply |
| `null` (the link is dead) | the search never returned this link | the final reply, which gave a link of its own (bm26-193 t1: four links, all 404) |
| the page supports the claim | not in the search result, or credited there to another article | no wrong attribution: the reply added a supported claim the search did not give |

- A judge outage stays out of `judge_errors`, as for `ground_truth_answer`.
- Cost: one reviewer call per attempt that ran `search_blogs` and cites a link the search returned; none for the others. With `cited_claims_supported` and `domain_pitfalls_avoided`, an attempt can now take three Haiku calls.
- Only the default judge backend (Haiku) is supported.

**Rescoring.** It needs no network, since it reads the full search result in the agent's state at scoring time, but `tools/rescore_run.py` still cannot recompute it, as for every judged check: the tool makes no reviewer call. A recompute from the run artifacts would also be unsafe: they keep only the first 3,000 characters of each tool output (`artifacts.TOOL_OUTPUT_LIMIT`; 12 of the 84 searches on the 26 Nov run were cut there), so a link named late in a long search would read as never returned.

**Why it is built this way.** AJ asked (18 Dec 2026) for a second check that compares the reply with the stored search result instead of the cited page. It needs no fetch, so pages rendered by script (the GFW and GNW blogs), which give `cited_claims_supported` no text, do not stop it, and beside that check it says which step went wrong. Links are matched in code and only meaning goes to the reviewer, which never sees a number it could confuse with another.

## Info-only checks

An info-only check (`buckets.INFO_ONLY`) is recorded and reported but never affects a row verdict or the release gate: `tools/diff_runs.py` lists its regressions but never fails `--fail-on-regression` or `--fail-on-coverage-loss` on them (its headline shows them as a separate info-only count), `tools/flakiness.py` labels it `info-only` instead of holding it to a stability limit, and COVERAGE.md leaves it out of its coverage counts.

| Check | Why it is info-only | What would let it gate |
|---|---|---|
| `date_coverage` | The state field it reads records different ranges for the same query (see `date_extraction`). | A change in the agent so that state records the requested window. No threshold applies. |
| `answer_traceability` | On its first run, claim extraction picked up unitless bold counts and ranks; the unit rule now filters them. | A 3-trial run with no extraction false positives (claims that are not real measures). |
| `class_value_match` | Its expected figures were copied from unverified working notes, so its failures reported bad expectations, not bad behaviour. | A review that verifies its cases' expected figures against the source data. |
| `ground_truth_answer` | It is judged, and every new judged check starts info-only. `ground_truth_match` already gates the same figure deterministically, so gating the prose too would count one failure twice. | A standard deviation of at most 0.10 over 3 trials. |
| `charts_answer_judge` | It is the chart judge's framing opinion, which flipped between identical trials; `charts_answer` gates on the code comparison alone. | A standard deviation of at most 0.10 over 3 trials. [cases/README.md](../../../cases/README.md) separately rules out failing a case on chart choice. |
| `reply_language_match` | By decision, not by reliability: a right answer in the wrong language does not mislead the user (AJ, 2026-11-18). | A product decision that the reply language is part of a right answer. No threshold applies. |
| `style_words_absent`, `internal_text_absent`, `stray_dollar_absent`, `chart_categories_named` | New signals from the 26 Nov 2026 review, reported as issues beside the verdict: the reviewers did not find these problems misleading on their own. | AJ's decision that one of them gates. No threshold applies. |
| `cited_links_resolve` | New signal from the 26 Nov 2026 review; it depends on the network and on other hosts. | AJ's decision, after a 3-trial run shows how often it is `null`. |
| `cited_claims_supported` | Judged, and new: every new judged check starts info-only. | A standard deviation of at most 0.10 over 3 trials, and AJ's decision on whether a true claim its source does not make fails. |
| `domain_pitfalls_avoided` | Judged, and new. | A standard deviation of at most 0.10 over 3 trials, a specialist's check of its verdicts on the sLUC, drivers and concessions answers, and AJ's decision. |
| `cited_claims_in_search_result` | Judged, and new; it says where a wrong attribution came from, not whether the answer misleads. | A standard deviation of at most 0.10 over 3 trials, and AJ's decision, which goes with the one on `cited_claims_supported`. |

New judged checks start info-only and gate only once a 3-trial run shows a standard deviation of at most 0.10. Three judged checks gate without having passed that step (`agent_answer`, `expected_text_match` and `clarification_requested`), because they came from the earlier gnw-evals harness already gating; `tools/flakiness.py` still holds them to the judged limit. The BENCHMARK draft-5 judged checks `figure_claim_match` and `answer_period_match` also gate from their first run, by AJ's choice (2026-10-27). `figure_claim_match` needs `figure_claim`, which no GOLD case sets; `answer_period_match` runs on any case with `start_date` or `end_date`, GOLD cases included.

Two interactions to keep in mind when reading a bucket table:

- `date_coverage`, `charts_answer_judge`, `reply_language_match` and the review-round checks sit in no bucket. `answer_traceability` and `class_value_match` are tagged to explanation and analysis, and `ground_truth_answer` is shared between analysis and explanation. `buckets.summarize_buckets` does not filter info-only checks, so they count toward those buckets' pass and evaluated tallies and `rows_covered`, while never touching a verdict.
- `buckets.implied_checks` implies `class_value_match` whenever `class_values` is set, so its absence shows on the reconciliation line, while COVERAGE.md leaves info-only checks out of its coverage counts. The two count slightly different populations.

## Adding a check

1. Decide whether an absence scores `null` (the check does not apply) or `0.0` (a failure), and write the reason in the evaluator's docstring and in this file's entry.
2. Write the evaluator in this directory and register it in `registry.EVALUATORS` with its `score_fields` and `kind`. The runner merges every evaluator's result and later evaluators overwrite earlier keys, so use output names no other evaluator writes. `kind` (`deterministic`, `llm_judge` or `mixed`) decides which stability limit `tools/flakiness.py` applies.
3. Name reason fields `<check>_reason` so the ledger keeps them, and list the `actual_*` fields that explain a failure in `cli.ACTUALS_FOR_CHECK`.
4. In `buckets.py`, put the check in `DEDICATED` or `SHARED` (or neither, if it should count toward no bucket), and also in `INFO_ONLY` if it must not gate. `tests/test_buckets.py::test_every_registered_check_is_tagged_exactly_once` fails if a registered check is in none of the three sets, a tagged name is not registered, or a check is in both `DEDICATED` and `SHARED`.
5. If a case's expected values guarantee the check must evaluate, add it to `buckets.implied_checks`, so a silent `null` shows on the reconciliation line. Leave out checks that may legitimately abstain.
6. A new expected field also needs an `ExpectedData` field in `eval_types.py`, an entry in `FIELD_CHECKS` in `tools/coverage_doc.py`, and authoring guidance in [cases/README.md](../../../cases/README.md).
7. Ship a deterministic check after a clean run on known-good cases. Ship a judged check info-only until a 3-trial run shows a standard deviation of at most 0.10.
8. Add a row to the [Index](#index) and an entry to this file. When a check's semantics change, pass `--note` on the next run, so a diff against an earlier run is not read as an agent change.
