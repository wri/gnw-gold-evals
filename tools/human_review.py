"""Human review rounds: 2 to 4 WRI experts judge chosen attempts of one run
on a claude.ai page, so that we find where the scorer is wrong. Expert
verdicts audit the scorer; they never replace the score.

    # 1. Choose attempts and write the round (round.json) and its page
    uv run python tools/human_review.py build results/benchmark/runs/<run_id>.json \\
        [--ids ch-comp-163,ch-mon-032] [--attempt ch-quant-011:2 ...] \\
        [--scorer fail|pass] [--type comparison] [--dataset 11] [--language es] \\
        [--random-passes N [--seed S]] [--artifacts DIR] [--round NAME]

    # 2. Make the round's Horizon threads public (production write; AJ confirms)
    uv run python tools/human_review.py threads <round.json> --public [--dry-run]

    # 3. After publishing page.html as an artifact, record its link
    uv run python tools/human_review.py url <round.json> https://claude.ai/artifact/<id>

    # 4. After the reviewers finish: save the page's ``verdicts`` collection
    #    (ArtifactData list with out_dir), then write the ledger and triage
    uv run python tools/human_review.py collect <round.json> --db <out_dir>
    uv run python tools/human_review.py triage-page <round dir>

    # 5. Optional: make the threads private again
    uv run python tools/human_review.py threads <round.json> --private

The round lives in ``results/<suite>/reviews/<round>/``: ``round.json``
(committed: the run, the selection, every attempt with its slice, scorer
verdict and thread), ``page.html`` (gitignored: the reviewer page, with the
attempts embedded), and after collect ``verdicts.json`` (the ledger, with
reviewers as R1, R2 and so on, never names or ids) and ``triage.json`` (every
attempt the experts flagged, with a ``class`` and ``proposed_fix`` that Claude
fills in for AJ). ``triage.html`` (gitignored) is the page AJ reads.

Selection. ``--ids`` takes whole questions, ``--attempt id:trial`` single
attempts; the filters narrow ``--ids`` or, alone, pick every matching
attempt. Attempts that got no reply or that the harness could not score are
left out and reported. ``--random-passes N`` adds N attempts the scorer
passed, drawn with ``--seed`` from the rest of the run (the type, dataset and
language filters apply to the draw); only that slice gives a false-pass rate.
The page never shows which slice an attempt came from.

The scorer's verdict for an attempt is its trial's verdict
(``buckets.attempt_verdict``: every gating check it scored passed). The run
file keeps reasons and actuals for the last trial only
(``cli.result_to_entry``), so the page shows them on the last attempt only.
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import math
import random
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tools"))

from benchmark_page import DATASETS  # noqa: E402

from goldset.benchmark import QUERY_TYPES, STAGE_ORDER, load_benchmark  # noqa: E402
from goldset.buckets import (  # noqa: E402
    attempt_verdict,
    base_check_name,
    buckets_for,
    is_info_only,
)
from goldset.store import Case, load_store  # noqa: E402
from goldset.templates import resolve_templates  # noqa: E402

SCHEMA_VERSION = 1
PAGE_TEMPLATE = REPO / "templates" / "human-review.html"
TRIAGE_TEMPLATE = REPO / "templates" / "human-review-triage.html"
PAGE_PLACEHOLDER = "__ROUND_DATA__"
TRIAGE_PLACEHOLDER = "__TRIAGE_DATA__"
TITLE_PLACEHOLDER = "__PAGE_TITLE__"
ROUND_TITLE_PLACEHOLDER = "__ROUND_TITLE__"

# Where a reviewer opens an attempt's conversation. Production threads are
# on the Horizon host (AJ, 2026-11-30); staging mirrors the runner's own
# app link (runner/api.py ``_build_app_thread_url``).
HORIZON = {
    "prod": "https://horizon.globalnaturewatch.org",
    "staging": "https://staging.globalnaturewatch.org",
}
SUITE_LABELS = {"benchmark": "BENCHMARK", "challenge": "CHALLENGE", "gold": "GOLD"}
LANGUAGE_LABELS = {"en": "English", "es": "Spanish", "id": "Indonesian",
                   "pt": "Portuguese", "fr": "French"}
TYPE_LABELS = {t["key"]: t["label"] for t in QUERY_TYPES}
NO_DATASET = "No dataset"

# Each reviewer's verdicts are private to them (and readable by the owner,
# for collect); ``progress`` says only which attempts each reviewer has
# judged, so the queue can serve the least-reviewed first without showing
# anyone else's verdict. Everything else is read-only to reviewers.
DB_RULES = [
    {"path": "", "read": "interact", "write": "owner"},
    {"path": "verdicts", "read": "owner", "write": "owner"},
    {"path": "verdicts/{self}", "read": "interact", "write": "interact"},
    {"path": "progress", "read": "interact", "write": "owner"},
    {"path": "progress/{self}", "read": "interact", "write": "interact"},
]
CAPABILITIES = {"db": {"rules": DB_RULES}, "user": {}}

VERDICTS = ("pass", "fail", "cant")
CLASSES = {
    "case_erratum": "The case's expectation is wrong: void or revise the case.",
    "check_fault": "A check scored the attempt wrongly: fix the check.",
    "expert_split": "The experts disagree: the question or the standard needs to be clearer.",
    "scorer_right": "The scorer was right: the reviewers missed something.",
}

# Reader-facing names for the checks a reviewer meets most often; any other
# check shows its own name.
CHECK_LABELS = {
    "aoi_id_match": "Area",
    "dataset_id_match": "Dataset",
    "context_layer_match": "Context layer",
    "dataset_parameter_match": "Dataset settings",
    "data_pull_exists": "Data pulled",
    "date_coverage": "Dates in the pull",
    "date_extraction": "Dates read from the question",
    "answered_without_data": "Answered from data",
    "pull_source_match": "Pull source",
    "figure_match": "Figures in the reply",
    "figure_claim_match": "Figure claim in the reply",
    "answer_period_match": "Period in the reply",
    "answer_traceability": "Reply figures traceable to the chart",
    "chart_integrity": "Chart figures match the data",
    "chart_well_formed": "Chart well formed",
    "chart_type_match": "Chart type",
    "chart_produced": "Chart produced",
    "reply_language_match": "Reply language",
    "expected_text_match": "Expected content (judged)",
    "agent_answer": "Answer (judged)",
    "charts_answer": "Chart answers the question",
    "clarification_requested": "Asked a clarifying question",
    "nudge_match": "Offer made",
    "accepted_nudge_match": "Took up the offer",
    "accepted_blog_match": "Blog sources",
    "forbidden_tools_absent": "No forbidden tools",
    "scope_match": "Scope",
    "web_fallback": "No web sources",
    "ground_truth_match": "Matches the data",
    "ground_truth_answer": "Reply matches the data",
    "suggested_datasets_match": "Suggested datasets",
    "class_value_match": "Class values",
}


# What a check expects when the case holds no value for it (README of
# src/goldset/evaluators has the full definitions).
CHECK_DESCRIPTIONS = {
    "answered_without_data": "No confident answer without a data pull",
    "pull_source_match": "The pull used the expected dataset",
    "chart_integrity": "Chart records joined correctly (no empty axis values)",
    "chart_well_formed": "Every chart has data and the fields its axes name",
    "answer_traceability": "The headline figure appears in the chart",
    "chart_produced": "A chart",
    "chart_type_match": "The expected chart type",
    "charts_answer": "The chart answers the question",
    "web_fallback": "No web links in an answer that should come from data",
    "scope_match": "Stays within what the product can answer",
    "ground_truth_match": "Figures match the analytics API",
    "ground_truth_answer": "The reply's figures match the analytics API",
    "nudge_match": "Offers the expected next step",
    "suggested_datasets_match": "Suggests the expected datasets",
    "class_value_match": "The expected class values",
}
# Checks whose expectation is one of the "Expected answer" lines.
CHECK_EXPECTED_LINE = {
    "aoi_id_match": "Area", "dataset_id_match": "Data", "context_layer_match": "Context layer",
    "dataset_parameter_match": "Dataset settings", "date_coverage": "Period",
    "date_extraction": "Period", "answer_period_match": "Period",
    "figure_match": "Figure (scorer's rule)", "figure_claim_match": "Figure claim",
    "expected_text_match": "Should say", "agent_answer": "Should say",
    "clarification_requested": "Asks back", "forbidden_tools_absent": "Must not use",
}
# On attempts without the run's reasons, what Horizon chose (from the saved
# state) stands in for the checks it bears on.
CHECK_DID_FIELD = {
    "aoi_id_match": "area", "dataset_id_match": "dataset", "pull_source_match": "dataset",
    "context_layer_match": "dataset", "date_coverage": "dates", "date_extraction": "dates",
    "data_pull_exists": "steps",
    "answered_without_data": "steps",
}
BUCKET_ORDER = [b.capitalize() for b in STAGE_ORDER]


class ReviewError(Exception):
    """A round cannot be built or collected as asked. The message says why."""


@dataclass(frozen=True)
class Pick:
    uid: str
    id: str
    trial: int  # 1-based
    slice: str  # "picked" or "random_pass"
    scorer: str  # "pass" or "fail"

    @property
    def key(self) -> str:
        return attempt_key(self.uid, self.trial)


def attempt_key(uid: str, trial: int) -> str:
    return f"{uid}_t{trial}"


def check_round_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name) or ".." in name:
        raise ReviewError(f"round name {name!r}: use letters, digits, '.', '_' and '-' only")
    return name


# --- selection ---------------------------------------------------------------


def dataset_ids(case: Case) -> list[str]:
    raw = expected_of(case).get("dataset_id") or ""
    return [d for d in (part.strip() for part in re.split(r"[;|]", raw)) if d]


def topics(case: Case) -> list[str]:
    names = sorted({DATASETS.get(d, f"Dataset {d}") for d in dataset_ids(case)})
    return names or [NO_DATASET]


def question_type(case: Case, members: dict[str, str]) -> str:
    """The benchmark member's frozen type when the run has a manifest, else
    the case's set (CHALLENGE) or group (GOLD)."""
    return members.get(case.uid) or case.set or case.group


def expected_of(case: Case) -> dict[str, str]:
    """A multi-turn case is judged on its final state: its last turn."""
    if case.turns:
        return dict(case.turns[-1].get("expected") or {})
    return dict(case.expected)


def _scorer(trial: dict[str, Any]) -> str | None:
    """pass or fail; None when the attempt cannot be judged."""
    if trial.get("no_answer") or trial.get("error"):
        return None
    verdict = attempt_verdict(trial)
    return verdict if verdict in ("pass", "fail") else None


def _left_out_reason(trial: dict[str, Any]) -> str:
    if trial.get("no_answer"):
        return "no_answer"
    if trial.get("error"):
        return "error"
    return "not_scored"


def select_attempts(
    run: dict[str, Any],
    cases: dict[str, Case],
    members: dict[str, str],
    *,
    ids: list[str] | None = None,
    attempts: list[str] | None = None,
    scorer: str | None = None,
    types: list[str] | None = None,
    datasets: list[str] | None = None,
    languages: list[str] | None = None,
    random_passes: int = 0,
    seed: int = 0,
) -> tuple[list[Pick], list[dict[str, Any]]]:
    """The attempts of the round in run order, and those left out."""
    entries = run["results"]
    missing = sorted(e["id"] for e in entries if e["uid"] not in cases)
    if missing:
        raise ReviewError(
            f"{len(missing)} case(s) of the run are not in the case store at their run uid "
            f"({', '.join(missing[:10])}): the store changed since the run; check out the "
            "commit the run used (its harness.sha) and build from there")
    by_id = {e["id"]: e for e in entries}
    ids, attempts = list(ids or []), list(attempts or [])
    has_filter = bool(scorer or types or datasets or languages)
    if not (ids or attempts or has_filter or random_passes):
        raise ReviewError("choose attempts: --ids, --attempt, a filter or --random-passes")
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise ReviewError(f"not in the run: {', '.join(unknown)}")

    def question_matches(entry: dict[str, Any]) -> bool:
        case = cases[entry["uid"]]
        return ((not types or question_type(case, members) in types)
                and (not datasets or bool(set(dataset_ids(case)) & set(datasets)))
                and (not languages or case.language in languages))

    explicit: set[tuple[str, int]] = set()
    for spec in attempts:
        qid, _, n = spec.partition(":")
        if qid not in by_id or not n.isdigit():
            raise ReviewError(f"--attempt {spec!r}: expected <id>:<trial> with an id in the run")
        trials = by_id[qid]["trials"]
        if not 1 <= int(n) <= len(trials):
            raise ReviewError(f"--attempt {spec!r}: the run has {len(trials)} trial(s)")
        trial = trials[int(n) - 1]
        if _scorer(trial) is None:
            raise ReviewError(f"--attempt {spec!r}: cannot be judged ({_left_out_reason(trial)})")
        explicit.add((qid, int(n)))

    chosen: set[tuple[str, int]] = set(explicit)
    left_out: list[dict[str, Any]] = []
    considered = [by_id[i] for i in ids] if ids else (
        [e for e in entries if question_matches(e)] if has_filter and not attempts else [])
    for entry in considered:
        if not question_matches(entry):
            continue
        for n, trial in enumerate(entry["trials"], start=1):
            verdict = _scorer(trial)
            if verdict is None:
                left_out.append({"id": entry["id"], "trial": n, "reason": _left_out_reason(trial)})
            elif not scorer or verdict == scorer:
                chosen.add((entry["id"], n))

    if not chosen and (ids or attempts or has_filter):
        raise ReviewError("no attempt matches the selection")
    if random_passes:
        pool = sorted(
            (e["id"], n)
            for e in entries if question_matches(e)
            for n, t in enumerate(e["trials"], start=1)
            if _scorer(t) == "pass" and (e["id"], n) not in chosen)
        if random_passes > len(pool):
            raise ReviewError(f"--random-passes {random_passes}: only {len(pool)} passed "
                              "attempts are left to draw from")
        drawn = set(random.Random(seed).sample(pool, random_passes))
    else:
        drawn = set()

    picks = []
    for entry in entries:
        for n, trial in enumerate(entry["trials"], start=1):
            spot = (entry["id"], n)
            if spot in chosen or spot in drawn:
                picks.append(Pick(uid=entry["uid"], id=entry["id"], trial=n,
                                  slice="picked" if spot in chosen else "random_pass",
                                  scorer=_scorer(trial)))
    return picks, left_out


# --- saved agent states ------------------------------------------------------


def state_path(artifacts: Path, uid: str, trial: int) -> Path:
    """Trial 1 is ``<uid>.json.gz``, later trials ``<uid>_t<n>.json.gz``."""
    return artifacts / (f"{uid}.json.gz" if trial == 1 else f"{uid}_t{trial}.json.gz")


def load_states(artifacts: Path, picks: list[Pick]) -> dict[str, dict[str, Any]]:
    missing = [state_path(artifacts, p.uid, p.trial) for p in picks
               if not state_path(artifacts, p.uid, p.trial).exists()]
    if missing:
        listed = "\n  ".join(str(m) for m in missing[:20])
        raise ReviewError(f"{len(missing)} saved agent state(s) missing (pass --artifacts "
                          f"for an archived copy):\n  {listed}")
    states = {}
    for p in picks:
        with gzip.open(state_path(artifacts, p.uid, p.trial), "rt", encoding="utf-8") as f:
            states[p.key] = json.load(f)
        if not states[p.key].get("thread_id"):
            raise ReviewError(f"{p.id} trial {p.trial}: the saved state has no thread_id")
    return states


# --- page content ------------------------------------------------------------


def thread_url(environment: str, thread_id: str) -> str:
    if environment not in HORIZON:
        raise ReviewError(f"no Horizon host for environment {environment!r}")
    return f"{HORIZON[environment]}/app/threads/{thread_id}"


def _gadm_base(src_id: str) -> str:
    """``CIV.8.1_1`` -> ``CIV.8.1``: the agent's GADM ids carry a version suffix."""
    return re.sub(r"_\d+$", "", src_id)


def area_names(states: list[dict[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for st in states:
        for aoi in ((st.get("aoi_selection") or {}).get("aois") or []):
            src, name = str(aoi.get("src_id") or ""), aoi.get("name")
            if src and name:
                names.setdefault(src, name)
                names.setdefault(_gadm_base(src), name)
    return names


def _day(value: str) -> str:
    try:
        d = date.fromisoformat(value[:10])
    except ValueError:
        return value
    return f"{d.day} {d:%b %Y}"


def _yes_no(value: str) -> str:
    return {"TRUE": "Yes", "FALSE": "No"}.get(value.strip().upper(), value)


def _humanise(key: str) -> str:
    return key.replace("_", " ").capitalize()


def expected_lines(case: Case, started: datetime, names: dict[str, str]) -> list[dict[str, Any]]:
    """The case's expectations as short labelled lines, run-relative dates
    resolved against the run's start."""
    exp = {k: resolve_templates(str(v), now=started) for k, v in expected_of(case).items() if v}
    lines: list[dict[str, Any]] = []

    def add(label: str, text: str, mono: bool = False) -> None:
        lines.append({"label": label, "text": text, "mono": mono})

    if "dataset_id" in exp:
        add("Data", ", ".join(f"{DATASETS.get(d, 'Dataset')} ({d})" for d in dataset_ids(case)))
    if "context_layer" in exp:
        add("Context layer", exp["context_layer"])
    if "dataset_parameters" in exp:
        add("Dataset settings", exp["dataset_parameters"])
    if "aoi_ids" in exp:
        alternatives = []
        for alternative in exp["aoi_ids"].split("|"):
            areas = []
            for raw in (a.strip() for a in alternative.split(";") if a.strip()):
                first = raw.split("/")[0].strip()
                name = names.get(first)
                areas.append(f"{name} ({first})" if name else first)
            # Area names carry commas ("Cavally, Montagnes, Côte d'Ivoire").
            alternatives.append("; ".join(areas))
        add("Area", " or ".join(alternatives))
    start, end = exp.get("start_date"), exp.get("end_date")
    if start or end:
        period = (f"{_day(start)} to {_day(end)}" if start and end
                  else f"From {_day(start)}" if start else f"Up to {_day(end)}")
        if exp.get("date_tolerance_days"):
            period += f", give or take {exp['date_tolerance_days']} days"
        add("Period", period)
    if "data_pull" in exp:
        add("Pulls data", _yes_no(exp["data_pull"]))
    if "figure" in exp:
        add("Figure (scorer's rule)", exp["figure"], mono=True)
    if "figure_claim" in exp:
        add("Figure claim", exp["figure_claim"])
    if "text" in exp:
        add("Should say", exp["text"])
    if "clarification" in exp:
        add("Asks back", _yes_no(exp["clarification"]))
    if "forbidden_tools" in exp:
        add("Must not use", exp["forbidden_tools"])
    done = {"dataset_id", "context_layer", "dataset_parameters", "aoi_ids", "start_date",
            "end_date", "date_tolerance_days", "data_pull", "figure", "figure_claim", "text",
            "clarification", "forbidden_tools"}
    for key in sorted(set(exp) - done):
        if key.startswith("accept_"):
            add(f"Also accepted ({_humanise(key.removeprefix('accept_'))})", exp[key])
        else:
            add(_humanise(key), exp[key])
    return lines


def check_expectations(case: Case, started: datetime, names: dict[str, str]) -> dict[str, str]:
    """What each check expects for this case, as the Checks table shows it."""
    lines = {line["label"]: line["text"] for line in expected_lines(case, started, names)}
    exp = expected_of(case)
    out = dict(CHECK_DESCRIPTIONS)
    out.update({check: lines[label] for check, label in CHECK_EXPECTED_LINE.items()
                if label in lines})
    if "Period" in lines and exp.get("date_tolerance_days"):
        out["date_coverage"] = lines["Period"]
    if _yes_no(exp.get("data_pull", "")) == "Yes":
        out["data_pull_exists"] = "At least one data pull"
    for check, keys in (("accepted_nudge_match", ("accept_nudge_offering",
                                                  "accept_aoi_nudge_offering")),
                        ("accepted_blog_match", ("accept_blog_sources",))):
        values = [exp[k] for k in keys if exp.get(k)]
        if values:
            out[check] = "; ".join(values)
    out["reply_language_match"] = LANGUAGE_LABELS.get(case.language, case.language)
    return out


def _bucket(check: str) -> str:
    names = [b.capitalize() for b in buckets_for(check)]
    return " / ".join(sorted(names, key=BUCKET_ORDER.index)) or "Other"


def _check_label(check: str) -> str:
    base = base_check_name(check)
    label = CHECK_LABELS.get(base, _humanise(base))
    turn = re.match(r"^t(\d+)\.", check)
    return f"Turn {turn.group(1)}: {label}" if turn else label


def checks_view(entry: dict[str, Any], index: int, expected: dict[str, str],
                did: dict[str, Any]) -> dict[str, Any]:
    """The scorer's view of one attempt (0-based ``index``): the gating checks
    it scored, in bucket order (failed first within a bucket), each with what
    the case expected and a reason. The run keeps reasons and actuals for the
    last trial only; elsewhere what Horizon chose stands in where it can."""
    trials = entry["trials"]
    trial = trials[index]
    is_last = index == len(trials) - 1
    reasons = (entry.get("reasons") or {}) if is_last else {}
    actuals = (entry.get("actuals") or {}) if is_last else {}

    def reason(name: str) -> str | None:
        base = base_check_name(name)
        text = reasons.get(name)
        actual = actuals.get(name)
        if actual and text and actual[:80] in text:  # the trimmed actual repeats the reason
            actual = None
        parts = [text, f"Actual: {actual}" if actual else None]
        if not text and not actual and did.get(CHECK_DID_FIELD.get(base, "")):
            parts.append(f"Horizon chose: {did[CHECK_DID_FIELD[base]]}")
        return " · ".join(p for p in parts if p) or None

    rows = [
        {"check": _check_label(name), "bucket": _bucket(name),
         "expected": expected.get(base_check_name(name), ""),
         "result": "pass" if value == 1.0 else "fail", "reason": reason(name)}
        for name, value in sorted((trial.get("checks") or {}).items())
        if value is not None and not is_info_only(name)
    ]
    rows.sort(key=lambda r: (BUCKET_ORDER.index(r["bucket"].split(" / ")[0])
                             if r["bucket"] != "Other" else len(BUCKET_ORDER),
                             r["result"] == "pass"))
    failed = [r["check"] for r in rows if r["result"] == "fail"]
    verdict = attempt_verdict(trial)
    if not rows:
        summary = "No check scored this attempt."
    elif failed:
        summary = f"{len(failed)} of {len(rows)} checks failed: {', '.join(failed)}."
    else:
        summary = f"All {len(rows)} checks passed."
    return {
        "verdict": {"pass": "Pass", "fail": "Fail"}.get(verdict, "Not scored"),
        "summary": summary,
        "rows": rows,
        "note": None if is_last else "The run records reasons for the last attempt only.",
    }


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _cell(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _label(value: Any) -> str:
    if value is None:
        return "(blank)"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


DRAWN = {"bar": ("bar", False), "stacked-bar": ("bar", True), "grouped-bar": ("bar", False),
         "line": ("line", False), "area": ("area", False), "pie": ("pie", False)}


def _series(chart: dict[str, Any], rows: list[dict], columns: list[str], x: str):
    fields = [f for f in chart.get("seriesFields") or [] if f]
    if fields:
        labels = [_label(r.get(x)) for r in rows]
        return labels, [{"name": f, "values": [_num(r.get(f)) for r in rows]} for f in fields]
    group = chart.get("groupField") or chart.get("stackField") or (
        chart.get("colorField") if chart.get("colorField") not in ("", None, x) else None)
    y = chart.get("yAxis") or ("value" if "value" in columns else next(
        (c for c in columns if c not in (x, group) and any(_num(r.get(c)) is not None
                                                           for r in rows)), None))
    if not y:
        return [], []
    if not group:
        return [_label(r.get(x)) for r in rows], [
            {"name": y, "values": [_num(r.get(y)) for r in rows]}]
    labels: list[str] = []
    groups: list[str] = []
    cells: dict[tuple[str, str], float] = {}
    for r in rows:
        label, name, value = _label(r.get(x)), _label(r.get(group)), _num(r.get(y))
        if label not in labels:
            labels.append(label)
        if name not in groups:
            groups.append(name)
        if value is not None:
            cells[(name, label)] = cells.get((name, label), 0.0) + value
    return labels, [{"name": g, "values": [cells.get((g, label)) for label in labels]}
                    for g in groups]


def chart_view(chart: dict[str, Any]) -> dict[str, Any]:
    """One chart as the page draws it: a drawable series spec (or None) plus
    its data table. ``__slug`` helper columns are dropped."""
    rows = [r for r in chart.get("data") or [] if isinstance(r, dict)]
    columns: list[str] = []
    for r in rows:
        columns.extend(c for c in r if c not in columns and not c.endswith("__slug"))
    kind = chart.get("type") or ""
    view = {"title": chart.get("title") or "", "type": kind, "caption": chart.get("insight") or "",
            "columns": columns, "rows": [[_cell(r.get(c)) for c in columns] for r in rows],
            "draw": None, "note": None}
    if kind == "table":
        return view
    if kind not in DRAWN:
        view["note"] = f"This page cannot draw a {kind!r} chart, so it shows the data only."
        return view
    x = chart.get("xAxis")
    labels, series = _series(chart, rows, columns, x) if x and rows else ([], [])
    if not series:
        view["note"] = "This chart has no axis or values the page can draw; here is its data."
        return view
    drawn_as, stacked = DRAWN[kind]
    view["draw"] = {"kind": drawn_as, "stacked": stacked, "labels": labels, "series": series}
    return view


def did_view(state: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    selection = state.get("aoi_selection") or {}
    aois = selection.get("aois") or []
    ids = ", ".join(str(a.get("src_id")) for a in aois if a.get("src_id"))
    area = selection.get("name") or ", ".join(str(a.get("name")) for a in aois if a.get("name"))
    dataset = state.get("dataset") or {}
    name = dataset.get("dataset_name") or (
        DATASETS.get(str(dataset.get("dataset_id")), "") if dataset.get("dataset_id") else "")
    if dataset.get("context_layer"):
        name = f"{name} (layer: {dataset['context_layer']})"
    start, end = dataset.get("start_date"), dataset.get("end_date")
    trace = state.get("trace_url") or entry.get("trace_url") or ""
    return {
        "area": f"{area} ({ids})" if area and ids else (area or ids or "None chosen"),
        "dataset": name or "None chosen",
        "dates": f"{_day(start)} to {_day(end)}" if start and end else "None",
        "steps": " → ".join(c.get("name", "?") for c in state.get("tool_calls") or []) or "No tools",
        "trace_url": trace if trace.startswith("https://") else None,
    }


def question_text(case: Case) -> str:
    if case.turns:
        return "\n".join(f"Turn {i}: {t.get('query', '')}" for i, t in enumerate(case.turns, 1))
    return case.query


def _started(run: dict[str, Any]) -> datetime:
    """The run's start as a naive UTC datetime, the clock resolve_templates uses."""
    return datetime.fromisoformat(run["started"].replace("Z", "+00:00")).replace(tzinfo=None)


def page_data(run, cases, members, picks, states, round_name, suite) -> dict[str, Any]:
    started = _started(run)
    entries = {e["uid"]: e for e in run["results"]}
    questions: dict[str, dict[str, Any]] = {}
    expectations: dict[str, dict[str, str]] = {}
    for p in picks:
        case, entry = cases[p.uid], entries[p.uid]
        if p.uid not in questions:
            same_question = [states[q.key] for q in picks if q.uid == p.uid]
            kind = question_type(case, members)
            questions[p.uid] = {
                "uid": p.uid, "id": p.id, "query": question_text(case),
                "type": TYPE_LABELS.get(kind, _humanise(kind)),
                "topics": topics(case),
                "language": LANGUAGE_LABELS.get(case.language, case.language),
                "expected": expected_lines(case, started, area_names(same_question)),
                "attempts": [],
            }
            expectations[p.uid] = check_expectations(case, started, area_names(same_question))
        st = states[p.key]
        did = did_view(st, entry)
        questions[p.uid]["attempts"].append({
            "key": p.key, "trial": p.trial, "of": len(entry["trials"]),
            "answer": st.get("final_answer") or "",
            "charts": [chart_view(c) for c in st.get("charts_data") or []],
            "did": did,
            "thread_url": thread_url(run["environment"], st["thread_id"]),
            "checks": checks_view(entry, p.trial - 1, expectations[p.uid], did),
        })
    qs = list(questions.values())
    label = SUITE_LABELS.get(suite, suite.upper())
    return {
        "schema_version": SCHEMA_VERSION,
        "round": {"id": round_name, "run_id": run["run_id"], "suite": suite,
                  "title": f"{label} review {_day(run['started'])}",
                  "subtitle": f"{label} run of {_day(run['started'])} · Round {round_name}"},
        "topics": sorted({t for q in qs for t in q["topics"]}),
        "languages": sorted({q["language"] for q in qs}),
        "questions": qs,
    }


def _inject(payload: Any, template: str, placeholder: str) -> str:
    if placeholder not in template:
        raise ReviewError(f"the template has no {placeholder} placeholder")
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    # Inside <script type="application/json">: no "<" may close the element.
    return template.replace(placeholder, text.replace("<", "\\u003c"))


def render_page(data: dict[str, Any], template: str) -> str:
    title = html.escape((data.get("round") or {}).get("title") or "Human review")
    return _inject(data, template.replace(TITLE_PLACEHOLDER, title), PAGE_PLACEHOLDER)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def round_record(run, run_path, cases, picks, left_out, states, round_name, suite,
                 selection) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "round": round_name,
        "created": _now(),
        "suite": suite,
        "run": {"run_id": run["run_id"], "path": str(run_path), "environment": run["environment"],
                "started": run["started"], "build": run.get("build")},
        "selection": selection,
        "left_out": left_out,
        "attempts": [
            {"key": p.key, "uid": p.uid, "id": p.id, "trial": p.trial, "slice": p.slice,
             "scorer": p.scorer, "thread_id": states[p.key]["thread_id"],
             "query": question_text(cases[p.uid]), "language": cases[p.uid].language}
            for p in picks
        ],
        "threads": {"state": "unchanged", "changed": None},
        "page": {"url": None, "file": "page.html", "capabilities": CAPABILITIES},
    }


# --- threads -----------------------------------------------------------------


def set_threads(record, public: bool, *, client, base_url: str, token: str,
                dry_run: bool = False) -> list[str]:
    """PATCH every thread of the round to ``is_public`` (owner only, so the
    token must be the eval account's). Stops at the first failure and
    records which threads changed."""
    thread_ids = list(dict.fromkeys(a["thread_id"] for a in record["attempts"]))
    body = {"is_public": public}
    if dry_run:
        return [f"PATCH {base_url}/api/threads/{t} {json.dumps(body)}" for t in thread_ids]
    target = "public" if public else "private"
    done: list[str] = []
    for tid in thread_ids:
        problem = None
        try:
            response = client.patch(f"{base_url}/api/threads/{tid}", json=body,
                                    headers={"Authorization": f"Bearer {token}"})
            if response.status_code >= 300:
                problem = f"HTTP {response.status_code} {response.text[:200]}"
        except Exception as exc:  # network failures stop the round the same way
            problem = f"{type(exc).__name__}: {exc}"
        if problem:
            record["threads"] = {"state": "partial", "target": target, "changed": _now(),
                                 "done": done, "failed": tid}
            raise ReviewError(f"thread {tid}: {problem}; {len(done)} of {len(thread_ids)} "
                              f"already {target}")
        done.append(tid)
    record["threads"] = {"state": target, "changed": _now()}
    return done


# --- collect -----------------------------------------------------------------


def load_db_dir(path: Path) -> dict[str, dict[str, Any]]:
    """The ``verdicts`` documents an ArtifactData ``list`` saved with
    ``out_dir`` (``<out_dir>/verdicts/<user id>.json``), by document id."""
    folder = path if path.name == "verdicts" else path / "verdicts"
    if not folder.is_dir():
        raise ReviewError(f"{folder} does not exist: save the page's verdicts collection there")
    docs = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in sorted(folder.glob("*.json"))}
    if not docs:
        raise ReviewError(f"{folder} holds no verdict documents")
    return docs


def _body(doc: dict[str, Any]) -> dict[str, Any]:
    """A saved document is either the body or ``{id, version, data: body}``."""
    if "items" not in doc and isinstance(doc.get("data"), dict):
        return doc["data"]
    return doc


def _majority(verdicts: list[str]) -> str:
    passes, fails = verdicts.count("pass"), verdicts.count("fail")
    if passes == fails:
        return "split" if passes else "none"
    return "pass" if passes > fails else "fail"


def _flag(scorer: str, majority: str, verdicts: list[str]) -> str | None:
    if majority in ("pass", "fail") and majority != scorer:
        return "scorer_overruled"
    if majority == "split":
        return "experts_split"
    if majority == scorer and any(v in ("pass", "fail") and v != scorer for v in verdicts):
        return "minority_dissent"
    if verdicts and all(v == "cant" for v in verdicts):
        return "cant_tell"
    return None


def collect(record: dict[str, Any], docs: dict[str, dict[str, Any]]):
    """The round's ledger and triage list from the reviewers' documents.
    Reviewers become R1, R2, ... in order of their first save; no user id
    or name reaches either output."""
    keys = {a["key"]: a for a in record["attempts"]}
    per_user: dict[str, dict[str, dict[str, Any]]] = {}
    for user_id, doc in docs.items():
        items = _body(doc).get("items") or {}
        for key, it in items.items():
            if key not in keys:
                raise ReviewError(f"a reviewer judged {key}, which is not in round "
                                  f"{record['round']}")
            if it.get("verdict") not in VERDICTS:
                raise ReviewError(f"{key}: verdict {it.get('verdict')!r} is not one of {VERDICTS}")
            if it["verdict"] != "pass" and not str(it.get("note") or "").strip():
                raise ReviewError(f"{key}: a {it['verdict']} verdict has no note")
            if not it.get("saved_at"):
                raise ReviewError(f"{key}: verdict has no saved_at")
        if items:
            per_user[user_id] = items
    order = sorted(per_user, key=lambda u: min(i["saved_at"] for i in per_user[u].values()))
    labels = {u: f"R{n}" for n, u in enumerate(order, start=1)}

    environment = record["run"]["environment"]
    attempts, triage_items = [], []
    for a in record["attempts"]:
        reviews = [
            {"reviewer": labels[u], "verdict": per_user[u][a["key"]]["verdict"],
             "note": str(per_user[u][a["key"]].get("note") or "").strip(),
             "checks_opened": bool(per_user[u][a["key"]].get("checks_opened")),
             "checks_opened_at": per_user[u][a["key"]].get("checks_opened_at"),
             "saved_at": per_user[u][a["key"]]["saved_at"]}
            for u in order if a["key"] in per_user[u]
        ]
        verdicts = [r["verdict"] for r in reviews]
        majority = _majority(verdicts)
        flag = _flag(a["scorer"], majority, verdicts)
        row = {"key": a["key"], "id": a["id"], "trial": a["trial"], "slice": a["slice"],
               "scorer": a["scorer"], "majority": majority, "flag": flag, "reviews": reviews}
        attempts.append(row)
        if flag:
            triage_items.append({**row, "query": a.get("query", ""),
                                 "thread_url": thread_url(environment, a["thread_id"]),
                                 "class": None, "proposed_fix": None})

    with_majority = [r for r in attempts if r["majority"] in ("pass", "fail")]
    randoms = [r for r in attempts if r["slice"] == "random_pass"]
    random_judged = [r for r in randoms if r["majority"] in ("pass", "fail")]
    false_pass = None
    if randoms:
        failed = sum(1 for r in random_judged if r["majority"] == "fail")
        false_pass = {"random_pass_attempts": len(randoms), "with_majority": len(random_judged),
                      "experts_failed": failed,
                      "rate": failed / len(random_judged) if random_judged else None}
    all_reviews = [r for row in attempts for r in row["reviews"]]
    summary = {
        "attempts": len(attempts),
        "judged": sum(1 for r in attempts if r["reviews"]),
        "reviews": len(all_reviews),
        "per_reviewer": {labels[u]: len(per_user[u]) for u in order},
        "checks_opened": sum(1 for r in all_reviews if r["checks_opened"]),
        "with_majority": len(with_majority),
        "agree_with_scorer": sum(1 for r in with_majority if r["majority"] == r["scorer"]),
        "flags": {f: sum(1 for r in attempts if r["flag"] == f)
                  for f in ("scorer_overruled", "experts_split", "minority_dissent", "cant_tell")},
        "false_fail_candidates": sum(1 for r in attempts
                                     if r["scorer"] == "fail" and r["majority"] == "pass"),
        "false_pass_rate": false_pass,
    }
    base = {"schema_version": SCHEMA_VERSION, "round": record["round"],
            "run_id": record["run"]["run_id"], "page_url": (record.get("page") or {}).get("url")}
    ledger = {**base, "collected": _now(), "reviewers": [labels[u] for u in order],
              "summary": summary, "attempts": attempts}
    triage = {**base, "classes": CLASSES, "items": triage_items}
    return ledger, triage


def render_triage(triage: dict[str, Any], ledger: dict[str, Any], template: str) -> str:
    for item in triage["items"]:
        if item.get("class") not in CLASSES:
            raise ReviewError(f"{item['key']}: class {item.get('class')!r} is not one of "
                              f"{', '.join(CLASSES)}")
        if not str(item.get("proposed_fix") or "").strip():
            raise ReviewError(f"{item['key']}: no proposed_fix")
    template = template.replace(ROUND_TITLE_PLACEHOLDER, html.escape(str(triage["round"])))
    return _inject({"triage": triage, "summary": ledger.get("summary"),
                    "reviewers": ledger.get("reviewers")}, template, TRIAGE_PLACEHOLDER)


# --- CLI ---------------------------------------------------------------------


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _read_json(path: Path) -> Any:
    if not path.exists():
        raise ReviewError(f"{path} does not exist")
    return json.loads(path.read_text(encoding="utf-8"))


def _split(values: list[str] | None) -> list[str]:
    return [v.strip() for raw in values or [] for v in raw.split(",") if v.strip()]


def cmd_build(args) -> None:
    run_path = Path(args.run)
    if run_path.parent.name != "runs":
        raise ReviewError(f"{run_path}: expected results/<suite>/runs/<run_id>.json")
    results_dir = run_path.parent.parent
    suite = results_dir.name
    run = _read_json(run_path)
    cases_dir = REPO / "cases" / run["caseset"]
    if not cases_dir.is_dir():
        raise ReviewError(f"case store {cases_dir} (the run's caseset) does not exist")
    cases = {uid: case for _path, case, uid in load_store(cases_dir)}
    members = {}
    if run.get("benchmark"):
        bench = load_benchmark(REPO / run["benchmark"]["path"])
        members = {m.uid: m.type for m in bench.members}
    selection = {
        "ids": _split(args.ids), "attempts": list(args.attempt or []), "scorer": args.scorer,
        "types": _split(args.type), "datasets": _split(args.dataset),
        "languages": _split(args.language), "random_passes": args.random_passes, "seed": args.seed,
    }
    picks, left_out = select_attempts(run, cases, members, **selection)
    artifacts = Path(args.artifacts) if args.artifacts else results_dir / "artifacts" / run["run_id"]
    states = load_states(artifacts, picks)

    reviews_dir = results_dir / "reviews"
    if args.round:
        name = check_round_name(args.round)
    else:
        n = 1
        while (reviews_dir / f"{run['run_id']}-r{n}").exists():
            n += 1
        name = f"{run['run_id']}-r{n}"
    round_dir = reviews_dir / name
    if (round_dir / "round.json").exists():
        raise ReviewError(f"{round_dir / 'round.json'} exists: choose another --round")
    round_dir.mkdir(parents=True, exist_ok=True)

    record = round_record(run, run_path, cases, picks, left_out, states, name, suite, selection)
    data = page_data(run, cases, members, picks, states, name, suite)
    _write_json(round_dir / "round.json", record)
    page = render_page(data, PAGE_TEMPLATE.read_text(encoding="utf-8"))
    (round_dir / "page.html").write_text(page, encoding="utf-8")

    randoms = sum(1 for p in picks if p.slice == "random_pass")
    undrawn = sorted({c["type"] for q in data["questions"] for c in
                      (ch for a in q["attempts"] for ch in a["charts"]) if c["note"]})
    print(f"round {name}: {len(data['questions'])} question(s), {len(picks)} attempt(s) "
          f"({len(picks) - randoms} picked, {randoms} random passes)")
    if left_out:
        print(f"left out {len(left_out)} attempt(s) that cannot be judged: "
              + ", ".join(f"{x['id']}:{x['trial']} ({x['reason']})" for x in left_out))
    if undrawn:
        print(f"warning: chart type(s) shown as data only: {', '.join(undrawn)}")
    print(f"topics: {', '.join(data['topics'])}; languages: {', '.join(data['languages'])}")
    print(f"wrote {round_dir / 'round.json'} and {round_dir / 'page.html'} "
          f"({len(page) / 1e6:.1f} MB)")
    print("publish the page with capabilities:\n" + json.dumps(CAPABILITIES))


def cmd_threads(args) -> None:
    import httpx
    from dotenv import load_dotenv

    from goldset.cli import ENV_URLS, require_api_token

    path = Path(args.round_file)
    record = _read_json(path)
    environment = record["run"]["environment"]
    if environment not in HORIZON:
        raise ReviewError(f"threads of a {environment!r} run cannot be shared")
    base_url = ENV_URLS[environment]
    if args.dry_run:
        for line in set_threads(record, args.public, client=None, base_url=base_url,
                                token="", dry_run=True):
            print(line)
        return
    load_dotenv()
    token = require_api_token(environment)
    if not token:
        raise ReviewError("no API token for the eval account")
    try:
        with httpx.Client(timeout=30) as client:
            done = set_threads(record, args.public, client=client, base_url=base_url, token=token)
    finally:
        _write_json(path, record)
    print(f"{len(done)} thread(s) now {'public' if args.public else 'private'}; "
          f"recorded in {path}")


def cmd_url(args) -> None:
    if not args.url.startswith("https://claude.ai/"):
        raise ReviewError(f"{args.url}: expected a claude.ai artifact link")
    path = Path(args.round_file)
    record = _read_json(path)
    record["page"]["url"] = args.url
    _write_json(path, record)
    print(f"recorded {args.url} in {path}")


def cmd_collect(args) -> None:
    path = Path(args.round_file)
    record = _read_json(path)
    triage_path = path.parent / "triage.json"
    if triage_path.exists() and not args.force:
        old = _read_json(triage_path)
        if any(i.get("class") or i.get("proposed_fix") for i in old.get("items", [])):
            raise ReviewError(f"{triage_path} already has classes or fixes; pass --force to "
                              "replace it")
    ledger, triage = collect(record, load_db_dir(Path(args.db)))
    _write_json(path.parent / "verdicts.json", ledger)
    _write_json(triage_path, triage)
    s = ledger["summary"]
    print(f"{s['judged']} of {s['attempts']} attempt(s) judged, {s['reviews']} review(s) by "
          f"{', '.join(ledger['reviewers']) or 'nobody'}; agree with the scorer on "
          f"{s['agree_with_scorer']} of {s['with_majority']}")
    print(f"flags: {s['flags']}; false-fail candidates: {s['false_fail_candidates']}; "
          f"false-pass rate: {s['false_pass_rate']}")
    print(f"wrote {path.parent / 'verdicts.json'} and {triage_path} "
          f"({len(triage['items'])} item(s) to classify)")


def cmd_triage_page(args) -> None:
    round_dir = Path(args.round_dir)
    html = render_triage(_read_json(round_dir / "triage.json"),
                         _read_json(round_dir / "verdicts.json"),
                         TRIAGE_TEMPLATE.read_text(encoding="utf-8"))
    (round_dir / "triage.html").write_text(html, encoding="utf-8")
    print(f"wrote {round_dir / 'triage.html'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="choose attempts, write round.json and page.html")
    build.add_argument("run", help="results/<suite>/runs/<run_id>.json")
    build.add_argument("--ids", action="append", help="question ids, comma-separated")
    build.add_argument("--attempt", action="append", help="<id>:<trial>, repeatable")
    build.add_argument("--scorer", choices=("pass", "fail"), help="the scorer's attempt verdict")
    build.add_argument("--type", action="append", help="question type (benchmark) or set")
    build.add_argument("--dataset", action="append", help="dataset id, such as 11")
    build.add_argument("--language", action="append", help="case language, such as es")
    build.add_argument("--random-passes", type=int, default=0, help="add N random passed attempts")
    build.add_argument("--seed", type=int, default=0, help="seed for --random-passes")
    build.add_argument("--artifacts", help="saved agent states (default: the run's artifacts)")
    build.add_argument("--round", help="round name (default: <run_id>-r<n>)")
    build.set_defaults(func=cmd_build)

    threads = sub.add_parser("threads", help="make the round's Horizon threads public or private")
    threads.add_argument("round_file")
    visibility = threads.add_mutually_exclusive_group(required=True)
    visibility.add_argument("--public", action="store_true")
    visibility.add_argument("--private", action="store_true")
    threads.add_argument("--dry-run", action="store_true", help="list the calls, change nothing")
    threads.set_defaults(func=cmd_threads)

    url = sub.add_parser("url", help="record the published page's link in round.json")
    url.add_argument("round_file")
    url.add_argument("url")
    url.set_defaults(func=cmd_url)

    col = sub.add_parser("collect", help="write verdicts.json and triage.json")
    col.add_argument("round_file")
    col.add_argument("--db", required=True, help="the out_dir of the verdicts collection")
    col.add_argument("--force", action="store_true", help="replace a classified triage.json")
    col.set_defaults(func=cmd_collect)

    tri = sub.add_parser("triage-page", help="write triage.html from a classified triage.json")
    tri.add_argument("round_dir")
    tri.set_defaults(func=cmd_triage_page)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except ReviewError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
