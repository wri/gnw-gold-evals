"""Write a workbook of the questions one BENCHMARK run did not get right every
time, for people to read and filter in a spreadsheet.

    uv run python tools/failures_sheet.py results/benchmark/runs/<run_id>.json \\
        --out <path>.xlsx [--vs <run_id>|none] [--notes <notes>.yaml] \\
        [--artifacts DIR]

Four sheets: ``Read me`` (the run, its headline, how a question is scored),
``Questions`` (one row per question not right on every attempt: verdict, the
checks that failed on each attempt, what the question expects),
``Attempts`` (one row per attempt of those questions: Horizon's whole reply,
what it did, and every check's result) and ``Checks`` (what each check tests
and how often it failed in the sheet). The ``failures-sheet`` skill imports
the workbook into a claude.ai Sheet.

Inputs. The run's page (``results/benchmark/pages/<run_id>.json``, written by
``benchmark_page.py``) gives the questions and verdicts; the run file gives
each attempt's checks and the last attempt's reasons; the saved agent states
(``<artifacts>/<run_id>/<uid>.json.gz``, ``_t2``, ``_t3``) give the replies.
The agent states are gitignored, so run this on the machine that ran the run,
or pass ``--artifacts`` (the folder that holds one ``<run_id>/`` folder per
run; default ``results/benchmark/artifacts`` beside the run). A missing state
for an attempt that got a reply stops the tool: a sheet without the replies
would look complete and not be.

Comparison. ``--vs`` names an earlier run to compare each question with
(``Since <date>`` and ``<date> attempts right``). By default it is the newest
canonical run of the same benchmark version in ``results/index.json`` that
started before this one; ``--vs none`` leaves the columns out. Both runs must
share environment, ff and trial count, and the earlier run's page must exist.

Notes. ``--notes`` takes a YAML file that adds one column, for example the
tickets from a review::

    title: Review (27 Nov)        # the column's heading (default "Notes")
    about: AJ read the failures and filed tickets under PZB-1586.  # Read me line
    questions:
      ch-aoi-026: "PZB-1767: the case accepts one of two right records"
      ch-causal-026:
        - "PZB-1768: erratum"
        - "PZB-1770: chart_integrity fails a good answer"

Every id must be a question in the sheet. Nothing is written to the repo: the
workbook goes to ``--out``.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import Workbook  # noqa: E402
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

from goldset.benchmark import STAGE_ORDER  # noqa: E402
from goldset.buckets import base_check_name, buckets_for, is_info_only  # noqa: E402
from goldset.check_labels import CHECK_LABELS  # noqa: E402

CELL_MAX = 32000  # a cell holds 32,767 characters; leave room for the cut note
WRONG = "Wrong on most attempts"
RIGHT_MOST = "Right on most, not every time"
NO_REPLY = "No reply"
NOT_SCORED = "Not scored"
EMPTY_REPLY = "(no reply text: the tools ran, but Horizon wrote nothing)"


class SheetError(Exception):
    pass


# --- small helpers -----------------------------------------------------------


def clean(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    s = ILLEGAL_CHARACTERS_RE.sub("", value)
    if len(s) > CELL_MAX:
        s = s[:CELL_MAX] + f"\n[cut at {CELL_MAX:,} characters]"
    return s


def label(check: str) -> str:
    entry = CHECK_LABELS.get(base_check_name(check))
    return entry.label if entry else check


def stage(check: str) -> str:
    names = sorted(buckets_for(check), key=STAGE_ORDER.index)
    return " / ".join(n.capitalize() for n in names) or "Other"


def stage_rank(check: str) -> int:
    names = buckets_for(check)
    return min(STAGE_ORDER.index(n) for n in names) if names else len(STAGE_ORDER)


def marks(per_trial: list[bool | None]) -> str:
    return "".join("–" if v is None else ("✓" if v else "✗") for v in per_trial)


def day(iso: str) -> datetime:
    return datetime.strptime(iso[:10], "%Y-%m-%d")


def short_date(iso: str) -> str:
    d = day(iso)
    return f"{d.day} {d:%b}"


def long_date(iso: str) -> str:
    d = day(iso)
    return f"{d.day} {d:%B %Y}"


def pct(x: float) -> str:
    return f"{x:.1%}"


# --- inputs ------------------------------------------------------------------


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# The manifest (for errata), the run index and the dataset names come from this
# checkout, which is current; the run itself may sit in an older results branch.
TOOL_REPO = Path(__file__).resolve().parents[1]


def dataset_names(repo: Path) -> dict[str, str]:
    path = repo / "cases" / "zeno_catalog.json"
    return {str(d["dataset_id"]): d["dataset_name"] for d in read_json(path)["datasets"]}


def default_vs(repo: Path, version: str, run_id: str) -> str | None:
    """The newest canonical run of the version that started before this one.
    A run_id starts with its UTC start time, so ids sort by start."""
    index = read_json(repo / "results" / "index.json")
    entry = index.get("benchmarks", {}).get(version) or {}
    earlier = [r for r in entry.get("canonical_runs", []) if r[:15] < run_id[:15]]
    return max(earlier) if earlier else None


def check_comparable(page: dict, vs_page: dict) -> None:
    for field in ("environment", "ff", "num_trials"):
        a, b = page["run"].get(field), vs_page["run"].get(field)
        if a != b:
            raise SheetError(f"--vs {vs_page['run']['run_id']} has {field}={b!r}, this run "
                             f"{a!r}: compare only runs with the same environment, ff and "
                             "trial count, or pass --vs none")


def load_notes(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("questions"), dict):
        raise SheetError(f"{path}: expected a mapping with a 'questions' mapping of id to text")
    unknown = set(data) - {"title", "about", "questions"}
    if unknown:
        raise SheetError(f"{path}: unknown keys {sorted(unknown)}")
    questions = {}
    for qid, value in data["questions"].items():
        lines = [value] if isinstance(value, str) else value
        if not isinstance(lines, list) or not lines or not all(isinstance(x, str) for x in lines):
            raise SheetError(f"{path}: {qid} must be a string or a list of strings")
        questions[str(qid)] = lines
    title = str(data.get("title") or "Notes")
    if title in Q_WIDTHS or title.startswith("Since ") or title.endswith(" attempts right"):
        raise SheetError(f"{path}: title {title!r} is the name of another column")
    return {"title": title, "about": data.get("about"), "questions": questions}


def state_path(artifacts: Path, run_id: str, uid: str, trial: int) -> Path:
    name = f"{uid}.json.gz" if trial == 1 else f"{uid}_t{trial}.json.gz"
    return artifacts / run_id / name


# --- rows --------------------------------------------------------------------


def fmt_expected(e: dict[str, Any], datasets: dict[str, str]) -> dict[str, str | None]:
    def ds(value: str) -> str:
        return " | ".join(
            ";".join(f"{x} {datasets.get(x, '')}".strip() for x in alt.split(";"))
            for alt in value.split("|")
        )

    place = e.get("aoi_ids")
    if e.get("accept_aoi_nudge_offering"):
        place = f"{place or ''} (or offers {e['accept_aoi_nudge_offering']})".strip()
    dataset = ds(e["dataset_id"]) if e.get("dataset_id") else None
    if dataset and e.get("context_layer"):
        dataset += f"; filter: {e['context_layer']}"
    if dataset and e.get("dataset_parameters"):
        dataset += f"; settings: {e['dataset_parameters']}"
    if e.get("accept_nudge_offering"):
        dataset = f"{dataset or ''} (or offers {ds(e['accept_nudge_offering'])})".strip()
    dates = None
    if e.get("start_date") or e.get("end_date"):
        dates = f"{e.get('start_date', '?')} to {e.get('end_date', '?')}"
        if e.get("date_tolerance_days"):
            dates += f" (±{e['date_tolerance_days']} days)"
    shown = {"aoi_ids", "accept_aoi_nudge_offering", "dataset_id", "context_layer",
             "dataset_parameters", "accept_nudge_offering", "start_date", "end_date",
             "date_tolerance_days", "text", "figure", "figure_claim"}
    other = "\n".join(f"{k}: {v}" for k, v in e.items() if k not in shown)
    return {"place": place, "dataset": dataset, "dates": dates, "text": e.get("text"),
            "figure": e.get("figure"), "claim": e.get("figure_claim"), "other": other or None}


def since(prev_q: dict | None, q: dict) -> tuple[str, str | None]:
    """How the question did on the comparison run, by majority verdict."""
    if prev_q is None:
        return "Not in that run", None
    prev_right = sum(bool(x) for x in prev_q["trials_right"])
    was_ok, now_ok = prev_q["verdict"] == "pass", q["verdict"] == "pass"
    if was_ok and not now_ok:
        text = "Newly wrong"
    elif not was_ok and not now_ok:
        text = "Still wrong"
    elif not was_ok:
        text = "Now right on most"
    elif all(prev_q["trials_right"]):
        text = "Was right every time"
    else:
        text = "Same: right on most"
    return text, f"{prev_right} of {len(prev_q['trials_right'])}"


def attempt_outcome(q: dict, trial: dict, i: int) -> str:
    err = q["attempt_errors"][i] if i < len(q.get("attempt_errors") or []) else None
    if trial.get("no_answer") or (err and err.get("kind") == "no_answer"):
        return NO_REPLY
    if err:
        return NOT_SCORED
    return "Yes" if q["trials_right"][i] else "No"


def build_rows(page: dict, runs: dict[str, dict], artifacts: Path, datasets: dict[str, str],
               vs_page: dict | None, notes: dict | None) -> dict[str, Any]:
    type_labels = {t["key"]: t["label"] for t in page.get("types", [])}
    uc_labels = {u["key"]: u["label"] for u in page.get("use_cases", [])}
    prev = {q["uid"]: q for q in vs_page["questions"]} if vs_page else None
    vs_day = short_date(vs_page["run"]["started"]) if vs_page else None
    combined = bool(page["run"].get("sources"))

    qs = [q for q in page["questions"] if not all(q["trials_right"])]
    qs.sort(key=lambda q: (q["verdict"] == "pass", sum(bool(x) for x in q["trials_right"]), q["id"]))
    if notes:
        unknown = sorted(set(notes["questions"]) - {q["id"] for q in qs})
        if unknown:
            raise SheetError(f"notes name questions that are not in the sheet: {unknown}")

    missing = []
    for q in qs:
        for i, t in enumerate(runs[q["run_id"]][q["uid"]]["trials"]):
            if attempt_outcome(q, t, i) not in (NO_REPLY, NOT_SCORED):
                p = state_path(artifacts, q["run_id"], q["uid"], i + 1)
                if not p.exists():
                    missing.append(p)
    if missing:
        raise SheetError(f"{len(missing)} saved agent state(s) missing, first {missing[0]}: run "
                         "this on the machine that ran the run, or pass --artifacts")

    q_rows, a_rows, empty_replies = [], [], []
    all_checks: set[str] = set()
    tally: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for q in qs:
        r = runs[q["run_id"]][q["uid"]]
        trials = r["trials"]
        exp = fmt_expected(q.get("expected") or {}, datasets)
        per_check: dict[str, list[bool | None]] = collections.defaultdict(lambda: [None] * len(trials))
        for i, t in enumerate(trials):
            for c, v in (t.get("checks") or {}).items():
                if v is None:
                    continue
                per_check[c][i] = v == 1.0
                all_checks.add(c)
                tally[c][1] += 1
                tally[c][0] += v == 0.0
        failing = sorted(
            ((c, per) for c, per in per_check.items()
             if not is_info_only(c) and any(v is False for v in per)),
            key=lambda x: (-sum(v is False for v in x[1]), stage_rank(x[0]), x[0]),
        )
        verdict = WRONG if q["verdict"] != "pass" else RIGHT_MOST
        n_right = sum(bool(x) for x in q["trials_right"])
        first = (q.get("primary_failure") or "").capitalize() or (stage(failing[0][0]) if failing else None)
        row = {
            "ID": q["id"],
            "Verdict": verdict,
            "Attempts right": f"{n_right} of {len(trials)}",
            "Question": q["query"],
            "Checks that failed (attempts 1, 2, 3)":
                "\n".join(f"{label(c)} {marks(per)}" for c, per in failing) or None,
            "First step that failed": first,
        }
        if prev is not None:
            text, prev_right = since(prev.get(q["uid"]), q)
            row[f"Since {vs_day}"] = text
            row[f"{vs_day} attempts right"] = prev_right
        if notes:
            row[notes["title"]] = "\n".join(notes["questions"].get(q["id"], [])) or None
        row.update({
            "Reply must say": exp["text"],
            "Expected place": exp["place"],
            "Expected dataset": exp["dataset"],
            "Expected dates": exp["dates"],
            "Expected figure": exp["figure"],
            "Expected conclusion": exp["claim"],
            "Other expectations": exp["other"],
            "Type": type_labels.get(q["type"], q["type"].capitalize()),
            "Use cases": "; ".join(f"{u} {uc_labels.get(u, '')}".strip() for u in q.get("use_cases") or []) or None,
            "Place type": q.get("place"),
            "Benchmark ID": q.get("benchmark_id"),
        })
        if combined:
            row["Source run"] = q["run_id"]
        q_rows.append(row)

        for i, t in enumerate(trials):
            n = i + 1
            outcome = attempt_outcome(q, t, i)
            p = state_path(artifacts, q["run_id"], q["uid"], n)
            state = json.loads(gzip.open(p).read()) if p.exists() else {}
            att = ((q.get("attempts") or [])[i:i + 1] or [None])[0] or {}
            fails = sorted((c for c, v in (t.get("checks") or {}).items()
                            if v == 0.0 and not is_info_only(c)), key=lambda c: (stage_rank(c), c))
            reply = state.get("final_answer")
            if not reply:
                if outcome == NO_REPLY:
                    reply = "(no reply)"
                elif outcome == NOT_SCORED:
                    reply = "(not scored: the harness could not score this attempt)"
                else:
                    reply = EMPTY_REPLY
                    empty_replies.append(f"{q['id']} attempt {n}")
            reasons = None
            if n == len(trials):
                parts = [f"{label(k)}: {v}" for k, v in (r.get("reasons") or {}).items()]
                parts += [f"{label(k)} (what Horizon did): {v}" for k, v in (r.get("actuals") or {}).items()]
                reasons = "\n".join(parts) or None
            nudge = state.get("nudge") or {}
            if nudge.get("options"):
                kind = {"dataset_choice": "Datasets", "clarify_aoi": "Places"}.get(
                    nudge.get("type"), nudge.get("type") or "Options")
                offered = f"{kind}: " + "; ".join(str(o) for o in nudge["options"])
            else:
                offered = str(att["nudge"]) if att.get("nudge") else None
            picked = (state.get("aoi_selection") or {}).get("aois") or []
            places = ("; ".join(f"{a.get('name')} ({a.get('src_id')})" for a in picked if a.get("src_id"))
                      or "; ".join(att.get("aoi_ids") or []))
            dates = att.get("dates")
            if isinstance(dates, dict):
                dates = " to ".join(str(x) for x in dates.values())
            elif isinstance(dates, list):
                dates = " to ".join(str(x) for x in dates)
            ds = att.get("dataset_id")
            a_rows.append({
                "ID": q["id"],
                "Attempt": n,
                "Question": q["query"],
                "Attempt right": outcome,
                "Verdict": verdict,
                "Failing checks": "\n".join(label(c) for c in fails) or (NO_REPLY if outcome == NO_REPLY else None),
                "Response": reply,
                "AI reviewer reasons": reasons if n == len(trials) else "Stored for the last attempt only",
                "Tools called": " → ".join(att.get("tools") or []) or None,
                "Places picked": places or None,
                "Dataset picked": f"{ds} {datasets.get(str(ds), '')}".strip() if ds is not None else None,
                "Filter": att.get("context_layer"),
                "Dates pulled": dates,
                "Options offered": offered,
                "Charts": att.get("charts"),
                "Time (s)": t.get("latency_s"),
                "Trace": state.get("trace_url") or (q.get("trace_url") if n == 1 else None),
                "_checks": {c: (None if v is None else ("Pass" if v == 1.0 else "Fail"))
                            for c, v in (t.get("checks") or {}).items()},
            })

    check_cols = sorted(all_checks, key=lambda c: (is_info_only(c), stage_rank(c), label(c)))
    c_rows = []
    for c in check_cols:
        entry = CHECK_LABELS.get(base_check_name(c))
        c_rows.append({
            "Check": label(c),
            "Key": c,
            "Step": stage(c),
            "Counts toward the verdict": "No (info only)" if is_info_only(c) else "Yes",
            "Scored by": ("AI reviewer" if entry.scored_by == "ai" else "Code") if entry else None,
            "What it checks": entry.what if entry else None,
            "Failed attempts (in this sheet)": tally[c][0],
            "Attempts it applied to (in this sheet)": tally[c][1],
        })
    c_rows.sort(key=lambda r: (r["Counts toward the verdict"] != "Yes", -r["Failed attempts (in this sheet)"]))
    return {"questions": q_rows, "attempts": a_rows, "checks": c_rows, "check_cols": check_cols,
            "empty_replies": empty_replies, "qs": qs}


# --- Read me -----------------------------------------------------------------


def readme_lines(page: dict, run: dict, manifest: dict, rows: dict, vs_page: dict | None,
                 notes: dict | None) -> list[tuple[str, str | None]]:
    s = page["summary"]
    qs = rows["qs"]
    n_wrong = sum(q["verdict"] != "pass" for q in qs)
    version = run["benchmark"]["version"]
    started = run["started"]
    every = round(s["every_time"] * s["scored"])
    profile = f"profile {run['ff']}" if run.get("ff") else "default profile"
    lines: list[tuple[str, str | None]] = [
        (f"BENCHMARK {version}, {short_date(started)} {day(started):%Y} run "
         f"({run['environment']}): questions not right every time", "title"),
        ("", None),
        ("What this is", "h"),
        (f"Every BENCHMARK question that Horizon did not get right on all "
         f"{run['num_trials']} attempts: {len(qs)} of {s['scored']}.", None),
        (f"{n_wrong} are wrong on most attempts (they count as wrong in the headline). "
         f"{len(qs) - n_wrong} are right on most attempts but not every time.", None),
        ("", None),
        ("Run", "h"),
        (f"Run {run['run_id']}: BENCHMARK {version} ({s['scored']} questions scored), "
         f"{run['environment']}, build {run.get('build') or 'not recorded'}, {profile}, "
         f"{run['num_trials']} attempts each, started {long_date(started)}.", None),
    ]
    if run.get("methodology_note"):
        lines.append((f"Note on the run: {run['methodology_note']}", None))
    for src in page["run"].get("sources") or []:
        lines.append((f"Combined page: {src.get('questions')} questions from run {src.get('run_id')}.", None))
    lines.append((f"Right on most attempts: {s['passed']} of {s['scored']} ({pct(s['majority'])}). "
                  f"Right every time: {every} of {s['scored']} ({pct(s['every_time'])}). "
                  f"Right at least once: {pct(s['any_time'])}.", None))
    if vs_page:
        v = vs_page["summary"]
        lines.append((f"Run {vs_page['run']['run_id']} ({long_date(vs_page['run']['started'])}) "
                      f"for comparison: {pct(v['majority'])} on most, {pct(v['every_time'])} "
                      f"every time, {pct(v['any_time'])} at least once.", None))
    lines += [
        ("", None),
        ("How a question is scored", "h"),
        ("1. Each attempt is scored by checks. A check passes, fails or does not apply (blank).", None),
        ("2. An attempt is right when every check that applies to it passes. Checks marked "
         "'info only' never count.", None),
        ("3. An attempt with no reply (the stream went silent, ran out of time or dropped) is wrong.", None),
        ("4. A question is right when most of its attempts are right.", None),
        ("5. Accuracy lens: a question is scored only on the 1 to 3 things that could mislead "
         "the user, not on tone or completeness.", None),
        ("", None),
        ("Sheets", "h"),
    ]
    extra = []
    if vs_page:
        extra.append(f"how it did on {short_date(vs_page['run']['started'])}")
    if notes:
        extra.append(f"the '{notes['title']}' column")
    with_extra = (", " + ", ".join(extra)) if extra else ""
    lines += [
        (f"Questions: one row per question, with its verdict, the checks that failed on each "
         f"attempt (✓ pass, ✗ fail, – does not apply){with_extra} and what the question "
         "expects.", None),
        ("Attempts: one row per attempt, with Horizon's full reply, the failing checks and "
         "every check's result in the columns on the right.", None),
        ("Checks: what each check tests, who scores it (code or AI reviewer), and how often "
         "it failed in these attempts.", None),
        ("", None),
        ("Things to know", "h"),
    ]
    if vs_page:
        col = f"Since {short_date(vs_page['run']['started'])}"
        c = collections.Counter(r[col] for r in rows["questions"])
        phrases = {"Newly wrong": "newly wrong", "Still wrong": "still wrong",
                   "Now right on most": "now right on most (wrong on most before)",
                   "Same: right on most": "right on most both times",
                   "Was right every time": "right every time before",
                   "Not in that run": "not in that run"}
        parts = [f"{c[k]} {v}" for k, v in phrases.items() if c[k]]
        lines.append((f"{col} (by majority verdict): " + ", ".join(parts) + ".", None))
    if notes and notes.get("about"):
        lines.append((f"{notes['title']}: {notes['about']}", None))
    voided = {e["uid"]: e for e in manifest.get("errata") or []}
    for q in rows["qs"]:
        e = voided.get(q["uid"])
        if e:
            lines.append((f"Voided since this run: {q['id']} (erratum of {e.get('date')}). "
                          f"{e.get('reason')}", None))
    if rows["empty_replies"]:
        lines.append(("Attempts that ran the tools but wrote no reply text: "
                      + ", ".join(rows["empty_replies"]) + ".", None))
    lines += [
        ("AI reviewer reasons: the run files keep the reviewer's reasons for the last attempt "
         "only, so earlier attempts have none.", None),
        ("Dates such as {run-90d} to {run} are rolling windows, counted back from the day of "
         "the run.", None),
        ("Trace links open the attempt in Langfuse.", None),
    ]
    return lines


# --- workbook ----------------------------------------------------------------

HDR_FONT = Font(bold=True, color="FFFFFF")
HDR_FILL = PatternFill("solid", fgColor="1F3A4D")
INFO_FILL = PatternFill("solid", fgColor="5B6B76")
FAIL_FILL = PatternFill("solid", fgColor="F8D2CF")
PASS_FILL = PatternFill("solid", fgColor="D5EDD9")
MOST_FILL = PatternFill("solid", fgColor="FBEBC5")
WRAP_TOP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")

Q_WIDTHS = {"ID": 15, "Verdict": 16, "Attempts right": 10, "Question": 50,
            "Checks that failed (attempts 1, 2, 3)": 42, "First step that failed": 12,
            "Reply must say": 50, "Expected place": 22, "Expected dataset": 26,
            "Expected dates": 22, "Expected figure": 34, "Expected conclusion": 30,
            "Other expectations": 26, "Type": 14, "Use cases": 30, "Place type": 18,
            "Benchmark ID": 11, "Source run": 22}
Q_NOWRAP = {"ID", "Attempts right", "Benchmark ID", "Source run", "Type"}
A_WIDTHS = {"ID": 15, "Attempt": 8, "Attempt right": 9, "Verdict": 16, "Failing checks": 30,
            "Question": 40, "Response": 90, "AI reviewer reasons": 50, "Tools called": 30,
            "Places picked": 18, "Dataset picked": 20, "Filter": 14, "Dates pulled": 22,
            "Options offered": 30, "Charts": 7, "Time (s)": 8, "Trace": 30}
A_WRAP = {"Verdict", "Failing checks", "Question", "Response", "AI reviewer reasons",
          "Tools called", "Options offered", "Places picked"}
C_WIDTHS = {"Check": 34, "Key": 24, "Step": 14, "Counts toward the verdict": 12, "Scored by": 12,
            "What it checks": 80, "Failed attempts (in this sheet)": 12,
            "Attempts it applied to (in this sheet)": 12}


def _table(ws, rows: list[dict], widths: dict[str, int], wrap: set[str],
           links: set[str] = frozenset()) -> list[str]:
    cols = [k for k in rows[0] if not k.startswith("_")]
    for j, k in enumerate(cols, start=1):
        c = ws.cell(row=1, column=j, value=k)
        c.font, c.fill, c.alignment = HDR_FONT, HDR_FILL, WRAP_TOP
        ws.column_dimensions[get_column_letter(j)].width = widths.get(k, 16)
    for i, row in enumerate(rows, start=2):
        for j, k in enumerate(cols, start=1):
            c = ws.cell(row=i, column=j, value=clean(row[k]))
            c.alignment = WRAP_TOP if k in wrap else TOP
            if k in links and row[k]:
                c.hyperlink = row[k]
                c.font = Font(color="1F5FA8", underline="single")
    return cols


def write_workbook(path: Path, lines: list[tuple[str, str | None]], rows: dict) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Read me"
    for i, (text, kind) in enumerate(lines, start=1):
        c = ws.cell(row=i, column=1, value=clean(text) or None)
        c.alignment = WRAP_TOP
        if kind == "title":
            c.font = Font(bold=True, size=14)
        elif kind == "h":
            c.font = Font(bold=True)
    ws.column_dimensions["A"].width = 120

    ws = wb.create_sheet("Questions")
    q_rows = rows["questions"]
    if q_rows:
        # The comparison and notes columns are named per run; size them here.
        compare = {k for k in q_rows[0] if k.endswith(" attempts right")}
        widths = {k: Q_WIDTHS.get(k, 10 if k in compare else 14 if k.startswith("Since ") else 44)
                  for k in q_rows[0]}
        cols = _table(ws, q_rows, widths, set(q_rows[0]) - Q_NOWRAP - compare)
        for i, row in enumerate(q_rows, start=2):
            ws.cell(row=i, column=cols.index("Verdict") + 1).fill = (
                FAIL_FILL if row["Verdict"] == WRONG else MOST_FILL)
            ws.row_dimensions[i].height = 90
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions

    ws = wb.create_sheet("Attempts")
    a_rows = rows["attempts"]
    if a_rows:
        cols = _table(ws, a_rows, A_WIDTHS, A_WRAP, links={"Trace"})
        base = len(cols)
        for j, c in enumerate(rows["check_cols"], start=base + 1):
            h = ws.cell(row=1, column=j, value=label(c) + (" (info only)" if is_info_only(c) else ""))
            h.font, h.alignment = HDR_FONT, WRAP_TOP
            h.fill = INFO_FILL if is_info_only(c) else HDR_FILL
            ws.column_dimensions[get_column_letter(j)].width = 14
        for i, row in enumerate(a_rows, start=2):
            ws.cell(row=i, column=cols.index("Attempt right") + 1).fill = (
                PASS_FILL if row["Attempt right"] == "Yes" else FAIL_FILL)
            for j, c in enumerate(rows["check_cols"], start=base + 1):
                v = row["_checks"].get(c)
                cell = ws.cell(row=i, column=j, value=v)
                cell.alignment = TOP
                if v == "Fail":
                    cell.fill = FAIL_FILL
                elif v == "Pass":
                    cell.fill = PASS_FILL
            ws.row_dimensions[i].height = 120
        ws.row_dimensions[1].height = 60
        ws.freeze_panes = "D2"
        ws.auto_filter.ref = ws.dimensions

    ws = wb.create_sheet("Checks")
    if rows["checks"]:
        _table(ws, rows["checks"], C_WIDTHS,
               {"Check", "What it checks", "Counts toward the verdict",
                "Failed attempts (in this sheet)", "Attempts it applied to (in this sheet)"})
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions
    wb.save(path)


# --- main --------------------------------------------------------------------


def build(run_path: Path, out: Path, vs: str | None = None, notes_path: Path | None = None,
          artifacts: Path | None = None, repo: Path = TOOL_REPO) -> dict[str, Any]:
    if not run_path.exists():
        raise SheetError(f"{run_path} not found")
    results = run_path.resolve().parents[1]
    run = read_json(run_path)
    if not run.get("benchmark"):
        raise SheetError(f"{run['run_id']} is not a BENCHMARK run (no 'benchmark' header)")
    page_path = results / "pages" / f"{run['run_id']}.json"
    if not page_path.exists():
        raise SheetError(f"{page_path} not found: write it first with tools/benchmark_page.py")
    page = read_json(page_path)

    runs = {}
    for rid in {q["run_id"] for q in page["questions"]}:
        p = results / "runs" / f"{rid}.json"
        if not p.exists():
            raise SheetError(f"{p} not found (the page takes questions from it)")
        runs[rid] = {x["uid"]: x for x in read_json(p)["results"]}

    version = run["benchmark"]["version"]
    if vs is None:
        vs = default_vs(repo, version, run["run_id"])
        if vs is None:
            print(f"no earlier canonical run of {version} in results/index.json: no comparison",
                  file=sys.stderr)
    elif vs == "none":
        vs = None
    vs_page = None
    if vs:
        found = [d / "pages" / f"{vs}.json" for d in (results, repo / "results" / results.name)]
        found = [f for f in found if f.exists()]
        if not found:
            raise SheetError(f"no page for {vs} beside the run or in this checkout: "
                             "pass another --vs, or --vs none")
        vs_page = read_json(found[0])
        check_comparable(page, vs_page)

    notes = load_notes(notes_path) if notes_path else None
    manifest = read_json(repo / run["benchmark"]["path"])
    rows = build_rows(page, runs, artifacts or results / "artifacts", dataset_names(repo),
                      vs_page, notes)
    lines = readme_lines(page, run, manifest, rows, vs_page, notes)
    write_workbook(out, lines, rows)
    n_wrong = sum(q["verdict"] != "pass" for q in rows["qs"])
    cells = sum(len(r) for r in rows["questions"]) + sum(
        len(r) - 1 + len(rows["check_cols"]) for r in rows["attempts"])
    return {"out": str(out), "run_id": run["run_id"], "vs": vs, "questions": len(rows["qs"]),
            "wrong_on_most": n_wrong, "attempts": len(rows["attempts"]),
            "empty_replies": rows["empty_replies"], "cells": cells,
            "majority": page["summary"]["majority"], "every_time": page["summary"]["every_time"],
            "any_time": page["summary"]["any_time"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="results/benchmark/runs/<run_id>.json")
    parser.add_argument("--out", type=Path, required=True, help="the .xlsx file to write")
    parser.add_argument("--vs", help="earlier run_id to compare with, or 'none' "
                        "(default: the newest earlier canonical run of the same version)")
    parser.add_argument("--notes", type=Path, help="YAML file that adds one notes column")
    parser.add_argument("--artifacts", type=Path,
                        help="folder holding one <run_id>/ folder of saved agent states per run")
    args = parser.parse_args(argv)
    try:
        summary = build(args.run, args.out, args.vs, args.notes, args.artifacts)
    except SheetError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
