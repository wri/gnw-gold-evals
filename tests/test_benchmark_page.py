"""tools/benchmark_page.py: the page data behind the FE accuracy-benchmarks page."""

import gzip
import itertools
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import benchmark_page as bp  # noqa: E402
import challenge_rollup as cr  # noqa: E402

from goldset.benchmark import QUERY_TYPES, SCHEMA_VERSION, from_dict  # noqa: E402
from goldset.buckets import row_verdict  # noqa: E402
from goldset.store import Case  # noqa: E402

PASS = {"aoi_id_match": 1.0, "dataset_id_match": 1.0}
FAIL_RETRIEVAL = {"aoi_id_match": 0.0, "dataset_id_match": 1.0}
ENGLISH_PAGE = Path(__file__).parent / "fixtures" / "benchmark_page_english.json"


def case(cid, query, **notes):
    return Case(id=cid, status="ready", group="g", set="monitoring", query=query,
                expected={"aoi_ids": "BRA.14", "dataset_id": "11"}, notes=notes)


def entry(c, trials):
    final = {k: (1.0 if sum(t[k] == 1.0 for t in trials) >= 2 else 0.0) for k in trials[0]}
    return {"uid": c.uid, "id": c.id, "checks": final,
            "trials": [{"checks": t} for t in trials], "trace_url": f"https://t/{c.id}"}


def setup(tmp_path):
    a = case("ch-mon-001", "Alerts in Pará?", aoi_type="Subnational",
             expectations="draft 2026-10-23: needs review")
    b = case("ch-mon-002", "Alerts in Acre?")
    bench = from_dict({
        "schema_version": SCHEMA_VERSION, "version": "t", "status": "draft", "frozen": None,
        "source": {"cases_dir": "cases/challenge"}, "sampling": {"excluded": [{"id": "x"}]},
        "types": [{**t, "measured": t["key"] == "monitoring"} for t in QUERY_TYPES],
        "members": [
            {"uid": a.uid, "id": a.id, "type": "monitoring", "set": "monitoring", "cohort": "g",
             "difficulty": "", "stages": ["retrieval"], "use_cases": ["UC1", "UC3"], "synthetic": True},
            {"uid": b.uid, "id": b.id, "type": "monitoring", "set": "monitoring", "cohort": "g",
             "difficulty": "", "stages": ["retrieval"], "use_cases": ["UC1"]},
        ],
        "errata": [],
    })
    run = {"run_id": "r", "started": "2026-10-23T09:00:00Z", "environment": "prod", "ff": None,
           "num_trials": 3, "harness": {"sha": "abc"},
           "benchmark": {"path": "benchmarks/t.json", "manifest_sha": "f" * 16},
           "results": [entry(a, [PASS, PASS, FAIL_RETRIEVAL]),
                       entry(b, [FAIL_RETRIEVAL, FAIL_RETRIEVAL, PASS])]}
    art = tmp_path / "artifacts"
    art.mkdir()
    with gzip.open(art / f"{a.uid}.json.gz", "wt") as f:
        json.dump({"tool_calls": [{"name": "pick_aoi"}, {"name": "pull_data"}],
                   "aoi_selection": {"aois": [{"src_id": "BRA.14_1"}]},
                   "dataset": {"dataset_id": 11, "start_date": "2026-09-23", "end_date": "2026-10-23"},
                   "final_answer": "**Yes**, 120 ha of alerts."}, f)
    return run, bench, {a.uid: a, b.uid: b}, art


def test_page_summary_tiers_and_failure_modes(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    s = page["summary"]
    assert (s["scored"], s["passed"]) == (2, 1)
    assert (s["every_time"], s["majority"], s["any_time"]) == (0.0, 0.5, 1.0)
    assert s["failure_modes"] == {"retrieval": 1}
    assert s["consistency"] == {"complete": 1, "clean": 0}
    assert page["benchmark"]["excluded"] == 1


def test_page_groups_by_use_case_with_composition(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    uc = {g["key"]: g for g in bp.build_page(run, bench, cases, art)["use_cases"]}
    assert set(uc) == {"UC1", "UC3"}
    assert uc["UC1"]["scored"] == 2 and uc["UC3"]["passed"] == 1
    assert [tuple(d) for d in uc["UC1"]["composition"]["datasets"]] == [("Disturbance alerts", 2)]
    assert ("Sub-national area", 2) in [tuple(p) for p in uc["UC1"]["composition"]["places"]]


def test_page_questions_carry_attempts_and_failed_checks(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    qs = {q["id"]: q for q in bp.build_page(run, bench, cases, art)["questions"]}
    a, b = qs["ch-mon-001"], qs["ch-mon-002"]
    assert a["trials_right"] == [True, True, False] and a["drafted"] is True
    assert a["attempts"][0]["aoi_ids"] == ["BRA.14_1"]
    assert a["attempts"][0]["answer_excerpt"] == "Yes, 120 ha of alerts."
    assert a["attempts"][1] is None                      # no artifact for trial 2
    assert b["verdict"] == "fail" and b["primary_failure"] == "retrieval"
    [failed] = b["failed_checks"]
    assert failed["check"] == "aoi_id_match" and failed["per_trial"] == [False, False, True]
    # A run written before trials kept their own reasons has none per trial.
    assert "per_trial_reason" not in failed and "per_trial_actual" not in failed


def test_review_round_issues_sit_beside_the_verdict(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    a = run["results"][0]
    for trial, value in zip(a["trials"], (0.0, 1.0, None)):
        trial["checks"] = {**trial["checks"], "stray_dollar_absent": value}  # trials share dicts
        trial["reasons"] = {"stray_dollar_absent": "2 stray $"} if value == 0.0 else {}
    a["checks"]["stray_dollar_absent"] = 0.0
    q = {q["id"]: q for q in bp.build_page(run, bench, cases, art)["questions"]}["ch-mon-001"]
    assert q["issues"] == [{
        "check": "stray_dollar_absent", "per_trial": [False, True, None], "reason": None,
        "per_trial_reason": ["2 stray $", None, None], "per_trial_actual": [None, None, None],
    }]
    # Info-only: the verdict, the trials and the failed checks are as before.
    assert q["trials_right"] == [True, True, False] and q["verdict"] == "pass"
    assert [f["check"] for f in q["failed_checks"]] == ["aoi_id_match"]


def test_failed_checks_carry_each_trials_reason_when_the_run_keeps_them():
    trials = [
        {"checks": {"aoi_id_match": 0.0}, "reasons": {},
         "actuals": {"aoi_id_match": "['BRA.13_1']"}},
        {"checks": {"aoi_id_match": 0.0}, "reasons": {"aoi_id_match": "no area"}},
        {"checks": {"aoi_id_match": 1.0}, "reasons": {}},
    ]
    entry = {"checks": {"aoi_id_match": 0.0}, "trials": trials}
    [failed] = bp.failed_checks(entry)
    assert failed["per_trial_reason"] == [None, "no area", None]
    assert failed["per_trial_actual"] == ["['BRA.13_1']", None, None]


# --- failure modes by accuracy standard --------------------------------------

TEXT_PASS = {"aoi_id_match": 1.0, "expected_text_match": 1.0, "agent_answer": 1.0}
TEXT_FAIL_EXPLANATION = {"aoi_id_match": 1.0, "expected_text_match": 0.0, "agent_answer": 1.0}
TEXT_FAIL_RETRIEVAL = {"aoi_id_match": 0.0, "expected_text_match": 1.0, "agent_answer": 1.0}
TEXT_FAIL_SHARED = {"aoi_id_match": 1.0, "expected_text_match": 1.0, "agent_answer": 0.0}


def by_standard(*entries):
    return bp.group_stats(list(entries))["failure_modes_by_standard"]


def test_verdict_pass_with_one_wrong_trial_counts_under_every_time_only():
    c = case("ch-mon-010", "q10")
    modes = by_standard(entry(c, [TEXT_PASS, TEXT_PASS, TEXT_FAIL_RETRIEVAL]))
    assert modes == {"every_time": {"retrieval": 1}, "majority": {}, "any_time": {}}


def test_verdict_fail_keeps_its_primary_failure_under_every_standard():
    # Explanation fails on two trials, retrieval on the other, so no trial is
    # right and the verdict fails at explanation.
    c = case("ch-mon-011", "q11")
    e = entry(c, [TEXT_FAIL_EXPLANATION, TEXT_FAIL_EXPLANATION, TEXT_FAIL_RETRIEVAL])
    assert row_verdict(e) == "fail"
    assert by_standard(e) == {s: {"explanation": 1} for s in ("every_time", "majority", "any_time")}


def test_only_a_shared_check_failing_is_unattributed():
    c = case("ch-mon-012", "q12")
    modes = by_standard(entry(c, [TEXT_FAIL_SHARED, TEXT_FAIL_SHARED, TEXT_PASS]))
    assert modes == {s: {"unattributed": 1} for s in ("every_time", "majority")} | {"any_time": {}}
    passing = by_standard(entry(c, [TEXT_PASS, TEXT_PASS, TEXT_FAIL_SHARED]))
    assert passing["every_time"] == {"unattributed": 1} and passing["majority"] == {}


def mixed_entries():
    trials = [TEXT_PASS, TEXT_FAIL_EXPLANATION, TEXT_FAIL_RETRIEVAL, TEXT_FAIL_SHARED]
    out = []
    for i, combo in enumerate(itertools.product(trials, repeat=3)):
        out.append(entry(case(f"ch-mon-{100 + i}", f"q{i}"), list(combo)))
    # One errored row, which must stay out of every count.
    out.append({**entry(case("ch-mon-999", "err"), [TEXT_PASS] * 3), "error": "ReadTimeout"})
    return out


def test_majority_standard_equals_failure_modes():
    stats = bp.group_stats(mixed_entries())
    assert stats["failure_modes_by_standard"]["majority"] == stats["failure_modes"]


def test_each_standard_counts_every_wrong_scored_question_once():
    entries = mixed_entries()
    stats = bp.group_stats(entries)
    scored = [e for e in entries if row_verdict(e) in ("pass", "fail")]
    accurate = {
        "every_time": sum(all(bp.trial_ok(t) for t in e["trials"]) for e in scored),
        "majority": stats["passed"],
        "any_time": sum(any(bp.trial_ok(t) for t in e["trials"]) for e in scored),
    }
    for standard, counts in stats["failure_modes_by_standard"].items():
        assert sum(counts.values()) == stats["scored"] - accurate[standard], standard
        assert all(counts.values()), "zero counts are left out"


def test_every_time_is_at_least_majority_at_every_stage():
    modes = bp.group_stats(mixed_entries())["failure_modes_by_standard"]
    for stage in bp.ATTRIBUTION:
        assert modes["every_time"].get(stage, 0) >= modes["majority"].get(stage, 0), stage


def test_page_groups_carry_failure_modes_by_standard(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    assert page["schema_version"] == 1
    assert page["summary"]["failure_modes_by_standard"] == {
        "every_time": {"retrieval": 2}, "majority": {"retrieval": 1}, "any_time": {}}
    assert all("failure_modes_by_standard" in g for g in page["types"] if g["measured"])
    assert all("failure_modes_by_standard" in g for g in page["use_cases"])


def test_english_page_is_byte_identical_to_the_pinned_page(tmp_path):
    """The FE parses the page strictly, so a manifest with no member in
    another language must write exactly what it wrote before the languages
    block existed. The fixture was written by the tool as it was then."""
    run, bench, cases, art = setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    assert "languages" not in page
    assert bp.render(page) == ENGLISH_PAGE.read_text(encoding="utf-8")


def rerun_setup(tmp_path):
    """The base run measured both members; member b was then revised (new
    uid) and rerun alone."""
    run, bench, cases, art = setup(tmp_path)
    a, b_old = (cases[e["uid"]] for e in run["results"])
    b_new = Case(id=b_old.id, status="ready", group="g", set="monitoring", query=b_old.query,
                 expected={"aoi_ids": "BRA.14|BRA.15", "dataset_id": "11"})
    raw = {**bench.raw, "members": [bench.raw["members"][0],
                                    {**bench.raw["members"][1], "uid": b_new.uid}]}
    new_bench = from_dict(raw)
    base = {**run, "run_id": "base", "started": "2026-10-23T09:00:00Z"}
    rerun = {**run, "run_id": "rerun", "started": "2026-10-24T09:00:00Z",
             "results": [entry(b_new, [PASS, PASS, PASS])]}
    rerun_art = tmp_path / "rerun-artifacts"
    rerun_art.mkdir()
    return base, art, rerun, rerun_art, new_bench, {a.uid: a, b_new.uid: b_new}


def test_combined_page_takes_unmeasured_members_from_the_base(tmp_path):
    base, base_art, rerun, rerun_art, bench, cases = rerun_setup(tmp_path)
    page = bp.build_page(rerun, bench, cases, rerun_art, [(base, base_art)])
    qs = {q["id"]: q for q in page["questions"]}
    assert qs["ch-mon-001"]["run_id"] == "base"
    assert qs["ch-mon-001"]["attempts"][0]["aoi_ids"] == ["BRA.14_1"]  # base artifacts
    assert qs["ch-mon-002"]["run_id"] == "rerun"
    assert qs["ch-mon-002"]["trials_right"] == [True, True, True]
    assert page["run"]["run_id"] == "rerun"
    assert page["run"]["sources"] == [
        {"run_id": "base", "started": "2026-10-23T09:00:00Z", "questions": 1},
        {"run_id": "rerun", "started": "2026-10-24T09:00:00Z", "questions": 1},
    ]
    assert page["summary"]["scored"] == 2 and page["summary"]["passed"] == 2


def test_single_run_page_has_no_sources(tmp_path):
    run, bench, cases, art = setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    assert "sources" not in page["run"]
    assert {q["run_id"] for q in page["questions"]} == {"r"}


def test_combined_page_refuses_an_uncovered_member(tmp_path):
    base, base_art, rerun, rerun_art, bench, cases = rerun_setup(tmp_path)
    rerun["results"] = []
    with pytest.raises(SystemExit, match="1 active member"):
        bp.build_page(rerun, bench, cases, rerun_art, [(base, base_art)])


@pytest.mark.parametrize(("field", "value", "message"), [
    ("ff", "experimental", "cannot be combined"),
    ("num_trials", 1, "cannot be combined"),
    ("environment", "staging", "cannot be combined"),
    ("started", "2026-10-25T00:00:00Z", "must be older"),
])
def test_base_must_match_the_rerun(field, value, message):
    rerun = {"run_id": "rerun", "started": "2026-10-24T09:00:00Z", "environment": "prod",
             "ff": None, "num_trials": 3, "benchmark": {}}
    base = {**rerun, "run_id": "base", "started": "2026-10-23T09:00:00Z", field: value}
    with pytest.raises(SystemExit, match=message):
        bp.check_base(base, rerun)


def test_combined_page_chains_bases_newest_wins(tmp_path):
    """A second rerun on top of the first: each member comes from the newest
    run that measured it, and sources list the runs oldest first."""
    base, base_art, rerun, rerun_art, bench, cases = rerun_setup(tmp_path)
    b_uid = rerun["results"][0]["uid"]
    b_case = cases[b_uid]
    second = {**rerun, "run_id": "second", "started": "2026-10-25T09:00:00Z",
              "results": [entry(b_case, [FAIL_RETRIEVAL, FAIL_RETRIEVAL, PASS])]}
    second_art = tmp_path / "second-artifacts"
    second_art.mkdir()
    # Bases given newest first still apply oldest first.
    page = bp.build_page(second, bench, cases, second_art,
                         [(rerun, rerun_art), (base, base_art)])
    qs = {q["id"]: q for q in page["questions"]}
    assert qs["ch-mon-001"]["run_id"] == "base"
    assert qs["ch-mon-002"]["run_id"] == "second"
    assert qs["ch-mon-002"]["verdict"] == "fail"
    assert [s["run_id"] for s in page["run"]["sources"]] == ["base", "rerun", "second"]
    assert [s["questions"] for s in page["run"]["sources"]] == [1, 0, 1]


# --- the languages block (a companion manifest) -------------------------------

WRONG_LANGUAGE = {**PASS, "reply_language_match": 0.0}
RIGHT_LANGUAGE = {**PASS, "reply_language_match": 1.0}
UNDECIDED_LANGUAGE = {**PASS, "reply_language_match": None}


def member(c, **extra):
    return {"uid": c.uid, "id": c.id, "type": "monitoring", "set": "monitoring",
            "cohort": "g", "difficulty": "", "stages": ["retrieval"], **extra}


def mixed_entry(c, trials):
    """``entry`` for trials that did not all score the same checks."""
    names = {k for t in trials for k in t}
    final = {}
    for k in sorted(names):
        values = [t.get(k) for t in trials if t.get(k) is not None]
        right = sum(v == 1.0 for v in values) * 2 > len(values)
        final[k] = (1.0 if right else 0.0) if values else None
    return {"uid": c.uid, "id": c.id, "checks": final,
            "trials": [{"checks": t} for t in trials],
            "trace_url": f"https://t/{c.id}"}


def languages_setup(tmp_path):
    """A companion with three Spanish questions and one Indonesian. The twin
    of es-1 is in the English version (a base run), the twin of es-2 is a
    member of the companion, and the twin of es-3 was measured nowhere."""
    run, bench, _cases, art = setup(tmp_path)
    twin_1 = case("ch-mon-101", "Alerts in Loreto?")
    twin_2 = case("ch-mon-102", "Alerts in Ucayali?")
    twin_3 = case("ch-mon-103", "Alerts in Cusco?")
    twin_4 = case("ch-mon-104", "Alerts in Riau?")
    es_1 = case("ch-mon-201", "¿Alertas en Loreto?")
    es_2 = case("ch-mon-202", "¿Alertas en Ucayali?")
    es_3 = case("ch-mon-203", "¿Alertas en Cusco?")
    id_1 = case("ch-mon-301", "Peringatan di Riau?")
    companion = from_dict({
        **bench.raw, "version": "t-languages", "pairs_with": "t",
        "members": [
            member(es_1, language="es", twin_uid=twin_1.uid),
            member(es_2, language="es", twin_uid=twin_2.uid),
            member(es_3, language="es", twin_uid=twin_3.uid),
            member(id_1, language="id", twin_uid=twin_4.uid),
            member(twin_2),
        ]})
    base = {**run, "run_id": "base", "started": "2026-10-23T09:00:00Z",
            "results": [mixed_entry(twin_1, [PASS, PASS, PASS]),
                        mixed_entry(twin_4, [PASS, PASS, FAIL_RETRIEVAL])]}
    wrong, right, undecided = WRONG_LANGUAGE, RIGHT_LANGUAGE, UNDECIDED_LANGUAGE
    companion_run = {
        **run, "run_id": "languages", "started": "2026-11-18T09:00:00Z",
        "results": [
            # Right every time in English, on one attempt of three in Spanish.
            mixed_entry(es_1, [FAIL_RETRIEVAL, FAIL_RETRIEVAL, wrong]),
            mixed_entry(es_2, [right, right, wrong]),
            mixed_entry(es_3, [right] * 3),
            mixed_entry(id_1, [right, right, undecided]),
            mixed_entry(twin_2, [right] * 3),
        ]}
    cases = {c.uid: c for c in (es_1, es_2, es_3, id_1, twin_2)}
    companion_art = tmp_path / "companion-artifacts"
    companion_art.mkdir()
    return companion_run, companion, cases, companion_art, [(base, art)]


def languages(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art, bases)
    return {block["key"]: block for block in page["languages"]}


def test_languages_block_lists_each_language_of_the_manifest(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art, bases)
    assert [block["key"] for block in page["languages"]] == ["es", "id"]
    assert list(page)[-1] == "languages"


def test_language_blocks_follow_the_order_of_the_case_languages(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    # The members' languages in reverse of the harness order.
    codes = iter(["fr", "pt", "id", "es"])
    members = [{**m, "language": next(codes)} if m.get("language") else m
               for m in bench.raw["members"]]
    page = bp.build_page(run, from_dict({**bench.raw, "members": members}),
                         cases, art, bases)
    assert [block["key"] for block in page["languages"]] == ["es", "id", "pt", "fr"]


def test_a_twin_measured_nowhere_is_unpaired_and_never_a_fail(tmp_path):
    es = languages(tmp_path)["es"]
    assert (es["pairs"], es["unpaired"], es["unscored"]) == (2, 1, 0)
    # es-3 passed, but without its twin it is in no paired figure.
    assert es["native"]["majority"]["n"] == es["english"]["majority"]["n"] == 2


def test_twin_results_come_from_the_base_run_and_from_the_companion(tmp_path):
    es = languages(tmp_path)["es"]
    assert es["english"]["majority"]["passed"] == 2  # one from each source
    assert es["english"]["every_time"]["passed"] == 2
    assert es["native"]["majority"]["passed"] == 1
    assert es["native"]["every_time"]["passed"] == 1


def test_rates_carry_the_wilson_interval(tmp_path):
    majority = languages(tmp_path)["es"]["native"]["majority"]
    low, high = cr.wilson(1, 2)
    assert majority == {
        "n": 2, "passed": 1, "rate": 0.5, "ci_low": low, "ci_high": high}


def test_gap_is_native_minus_english_on_the_majority_rate(tmp_path):
    blocks = languages(tmp_path)
    difference, low, high = cr.paired_difference(0, 1, 2)
    assert blocks["es"]["gap"] == {
        "native_only": 0, "english_only": 1,
        "difference": -0.5, "ci_low": low, "ci_high": high}
    assert difference == -0.5 and low < -0.5 < high
    # Both sides of the Indonesian pair pass: no discordant pair, a real width.
    gap = blocks["id"]["gap"]
    assert gap["difference"] == 0.0 and gap["ci_low"] < 0.0 < gap["ci_high"]


def test_reply_language_rate_leaves_undecided_attempts_out(tmp_path):
    blocks = languages(tmp_path)
    # es-1: two attempts lack the check, one is wrong; es-2: right, right, wrong.
    assert blocks["es"]["reply_language"]["native"] == {
        "matched": 2, "scored": 4, "undecided": 2, "rate": 0.5}
    assert blocks["id"]["reply_language"]["native"] == {
        "matched": 2, "scored": 2, "undecided": 1, "rate": 1.0}
    # The base run predates the check: nothing scored, no rate.
    assert blocks["id"]["reply_language"]["english"] == {
        "matched": 0, "scored": 0, "undecided": 3, "rate": None}


def test_native_failures_are_counted_by_the_page_stage_attribution(tmp_path):
    es = languages(tmp_path)["es"]
    assert es["failure_modes"] == {"retrieval": 1}
    assert es["failure_modes_by_standard"]["every_time"] == {"retrieval": 1}
    assert sum(es["failure_modes"].values()) == (
        es["pairs"] - es["native"]["majority"]["passed"])


def test_a_wrong_reply_language_fails_no_question(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art, bases)
    es_2 = next(q for q in page["questions"] if q["id"] == "ch-mon-202")
    assert es_2["trials_right"] == [True, True, True] and es_2["failed_checks"] == []


def test_an_errored_side_leaves_the_pair_unscored(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    run["results"][1]["error"] = "ReadTimeout"
    page = bp.build_page(run, bench, cases, art, bases)
    es = next(block for block in page["languages"] if block["key"] == "es")
    assert (es["pairs"], es["unpaired"], es["unscored"]) == (1, 1, 1)


def test_companion_without_its_base_reports_every_base_twin_unpaired(tmp_path):
    run, bench, cases, art, _bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    blocks = {block["key"]: block for block in page["languages"]}
    assert (blocks["es"]["pairs"], blocks["es"]["unpaired"]) == (1, 2)
    assert blocks["id"]["pairs"] == 0 and blocks["id"]["unpaired"] == 1
    assert blocks["id"]["native"]["majority"]["rate"] is None
    assert blocks["id"]["gap"]["difference"] is None


def test_companion_headline_covers_only_members_without_a_language(tmp_path):
    """The summary of a companion page counts the English twin it holds and
    no question in another language; those live in the languages block."""
    run, bench, cases, art, bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art, bases)
    assert page["summary"]["scored"] == 1
    assert sum(t.get("scored", 0) for t in page["types"]) == 1
    assert len(page["questions"]) == 5


def erratum(uid):
    return {"uid": uid, "date": "2026-11-19", "reason": "wrong expectation"}


def test_a_twin_voided_in_the_paired_version_is_not_paired(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    twin_1 = bench.raw["members"][0]["twin_uid"]
    paired = from_dict({**bench.raw, "version": "t", "pairs_with": "",
                        "members": [], "errata": [erratum(twin_1)]})
    page = bp.build_page(run, bench, cases, art, bases, paired)
    es = next(block for block in page["languages"] if block["key"] == "es")
    assert (es["pairs"], es["unpaired"]) == (1, 2)
    # The same twin, voided in the companion itself.
    voided = from_dict({**bench.raw, "errata": [erratum(twin_1)]})
    page = bp.build_page(run, voided, cases, art, bases)
    es = next(block for block in page["languages"] if block["key"] == "es")
    assert (es["pairs"], es["unpaired"]) == (1, 2)


def test_each_language_records_where_its_twins_ran(tmp_path, capsys):
    blocks = languages(tmp_path)
    # es-1's twin ran in the base (26 days earlier), es-2's in the companion.
    assert blocks["es"]["twin_runs"] == ["base", "languages"]
    assert blocks["es"]["max_days_apart"] == 26
    assert blocks["id"]["twin_runs"] == ["base"]
    assert "up to 26 days" in capsys.readouterr().err


def test_twins_from_the_same_day_raise_no_warning(tmp_path, capsys):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    run["started"] = "2026-10-23T18:00:00Z"
    page = bp.build_page(run, bench, cases, art, bases)
    es = next(block for block in page["languages"] if block["key"] == "es")
    assert es["max_days_apart"] == 0
    assert capsys.readouterr().err == ""


def test_no_pairs_means_no_days_apart(tmp_path):
    run, bench, cases, art, _bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art)
    blocks = {block["key"]: block for block in page["languages"]}
    assert blocks["id"]["max_days_apart"] is None and blocks["id"]["twin_runs"] == []


def test_sources_count_the_twins_drawn_from_each_run(tmp_path):
    run, bench, cases, art, bases = languages_setup(tmp_path)
    page = bp.build_page(run, bench, cases, art, bases)
    sources = {s["run_id"]: s for s in page["run"]["sources"]}
    # The base holds twins only: no question of the page, two twins drawn.
    assert sources["base"]["questions"] == 0 and sources["base"]["twins_drawn"] == 2
    assert sources["languages"]["twins_drawn"] == 1


# --- the paired interval -------------------------------------------------------

def test_paired_difference_with_no_discordant_pair_keeps_a_width():
    difference, low, high = cr.paired_difference(0, 0, 48)
    assert difference == 0.0
    assert low == pytest.approx(-1.96 / 50) and high == pytest.approx(1.96 / 50)


def test_paired_difference_matches_the_agresti_min_formula():
    # 40 pairs: 3 right in the first only, 9 in the second only.
    difference, low, high = cr.paired_difference(3, 9, 40)
    assert difference == pytest.approx(-0.15)
    centre = (3.5 - 9.5) / 42
    half = 1.96 * ((3.5 + 9.5) - (3.5 - 9.5) ** 2 / 42) ** 0.5 / 42
    assert (low, high) == pytest.approx((centre - half, centre + half))


def test_paired_difference_stays_in_range_and_handles_no_pairs():
    assert cr.paired_difference(0, 0, 0) == (None, -1.0, 1.0)
    difference, low, high = cr.paired_difference(3, 0, 3)
    assert difference == 1.0 and high == 1.0 and low > 0
    with pytest.raises(ValueError, match="do not fit"):
        cr.paired_difference(3, 2, 4)
