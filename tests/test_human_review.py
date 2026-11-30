"""tools/human_review.py: build and collect a human review round."""

import gzip
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import human_review as hr  # noqa: E402

from goldset.store import Case  # noqa: E402

PASS = {"aoi_id_match": 1.0, "dataset_id_match": 1.0, "reply_language_match": None}
FAIL = {"aoi_id_match": 0.0, "dataset_id_match": 1.0}
STARTED = "2026-11-26T16:33:54Z"


def mkcase(cid, query="Q?", set_="comparison", language="en", **expected):
    return Case(id=cid, status="ready", group="g", set=set_, query=query, language=language,
                expected=expected or {"aoi_ids": "CIV.8.1;CIV.8.2", "dataset_id": "11"})


def entry(c, trials, reasons=None, actuals=None):
    out = {"uid": c.uid, "id": c.id, "checks": {}, "trace_url": f"https://t/{c.id}",
           "trials": [t if "checks" in t else {"checks": t} for t in trials]}
    if reasons:
        out["reasons"] = reasons
    if actuals:
        out["actuals"] = actuals
    return out


def run_for(*entries, environment="prod"):
    return {"run_id": "20261126T163354Z_prod", "started": STARTED, "environment": environment,
            "build": "prod 2026-11-26", "num_trials": 3, "caseset": "challenge",
            "results": list(entries)}


def state(thread_id, answer="An answer.", charts=None, aois=None, tools=("pick_aoi", "pull_data")):
    return {"thread_id": thread_id, "trace_url": f"https://lf/{thread_id}", "final_answer": answer,
            "charts_data": charts or [], "tool_calls": [{"name": t} for t in tools],
            "aoi_selection": {"name": "Cavally and Guémon",
                              "aois": aois or [{"src_id": "CIV.8.1_1", "name": "Cavally"},
                                               {"src_id": "CIV.8.2_1", "name": "Guémon"}]},
            "dataset": {"dataset_id": 11, "dataset_name": "Integrated alerts",
                        "start_date": "2026-11-01", "end_date": "2026-11-26"}}


def write_states(art, c, n=3, **kw):
    art.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        name = f"{c.uid}.json.gz" if i == 1 else f"{c.uid}_t{i}.json.gz"
        with gzip.open(art / name, "wt") as f:
            json.dump(state(f"thread-{c.id}-{i}", **kw), f)


@pytest.fixture
def world():
    a = mkcase("ch-comp-1", "Compare alerts in Cavally and Guémon.")
    b = mkcase("ch-quant-2", "Loss in Pará?", set_="quantification", dataset_id="4",
               aoi_ids="BRA.14")
    c = mkcase("ch-quant-2-es", "¿Pérdida en Pará?", set_="quantification", language="es",
               dataset_id="4", aoi_ids="BRA.14")
    run = run_for(
        entry(a, [PASS, FAIL, {"checks": {}, "no_answer": "no reply in 240 s"}]),
        entry(b, [PASS, PASS, PASS]),
        entry(c, [FAIL, {"checks": {}, "error": "judge failed"}, PASS]),
    )
    return {"a": a, "b": b, "c": c, "run": run, "cases": {x.uid: x for x in (a, b, c)}}


def select(world, **kw):
    return hr.select_attempts(world["run"], world["cases"], {}, **kw)


# --- selection -------------------------------------------------------------


def test_ids_pick_every_judgeable_attempt_and_report_the_rest(world):
    picks, left_out = select(world, ids=["ch-comp-1"])
    assert [(p.id, p.trial, p.slice, p.scorer) for p in picks] == [
        ("ch-comp-1", 1, "picked", "pass"), ("ch-comp-1", 2, "picked", "fail")]
    assert left_out == [{"id": "ch-comp-1", "trial": 3, "reason": "no_answer"}]


def test_explicit_attempts(world):
    picks, _ = select(world, attempts=["ch-quant-2:2"])
    assert [(p.id, p.trial) for p in picks] == [("ch-quant-2", 2)]


@pytest.mark.parametrize("bad", ["ch-quant-2:4", "ch-quant-2:0", "nope:1", "ch-quant-2"])
def test_bad_explicit_attempt_stops(world, bad):
    with pytest.raises(hr.ReviewError):
        select(world, attempts=[bad])


def test_explicit_attempt_without_a_reply_stops(world):
    with pytest.raises(hr.ReviewError, match="no_answer"):
        select(world, attempts=["ch-comp-1:3"])


def test_unknown_id_stops(world):
    with pytest.raises(hr.ReviewError, match="nope"):
        select(world, ids=["nope"])


def test_filters_alone_pick_matching_attempts(world):
    picks, left_out = select(world, scorer="fail")
    assert [(p.id, p.trial) for p in picks] == [("ch-comp-1", 2), ("ch-quant-2-es", 1)]
    assert {(x["id"], x["reason"]) for x in left_out} == {
        ("ch-comp-1", "no_answer"), ("ch-quant-2-es", "error")}


def test_filters_narrow_ids(world):
    picks, _ = select(world, ids=["ch-comp-1", "ch-quant-2"], scorer="fail")
    assert [(p.id, p.trial) for p in picks] == [("ch-comp-1", 2)]


def test_type_dataset_and_language_filters(world):
    assert {p.id for p in select(world, types=["quantification"])[0]} == {"ch-quant-2", "ch-quant-2-es"}
    assert {p.id for p in select(world, datasets=["11"])[0]} == {"ch-comp-1"}
    assert {p.id for p in select(world, languages=["es"])[0]} == {"ch-quant-2-es"}


def test_benchmark_member_type_wins_over_the_case_set(world):
    members = {world["a"].uid: "monitoring"}
    picks, _ = hr.select_attempts(world["run"], world["cases"], members, types=["monitoring"])
    assert {p.id for p in picks} == {"ch-comp-1"}


def test_nothing_chosen_stops(world):
    with pytest.raises(hr.ReviewError, match="choose"):
        select(world)


def test_empty_selection_stops(world):
    with pytest.raises(hr.ReviewError, match="no attempt"):
        select(world, ids=["ch-quant-2"], scorer="fail")


def test_random_passes_are_seeded_disjoint_and_passes_only(world):
    first, _ = select(world, ids=["ch-comp-1"], random_passes=3, seed=7)
    again, _ = select(world, ids=["ch-comp-1"], random_passes=3, seed=7)
    assert first == again
    randoms = [p for p in first if p.slice == "random_pass"]
    assert len(randoms) == 3
    assert all(p.scorer == "pass" for p in randoms)
    picked = {(p.id, p.trial) for p in first if p.slice == "picked"}
    assert not picked & {(p.id, p.trial) for p in randoms}


def test_random_passes_alone(world):
    picks, _ = select(world, random_passes=2, seed=1)
    assert len(picks) == 2 and {p.slice for p in picks} == {"random_pass"}


def test_too_many_random_passes_stops(world):
    with pytest.raises(hr.ReviewError, match="only"):
        select(world, random_passes=50, seed=1)


def test_run_case_missing_from_store_stops(world):
    cases = {k: v for k, v in world["cases"].items() if v.id != "ch-quant-2"}
    with pytest.raises(hr.ReviewError, match="ch-quant-2"):
        hr.select_attempts(world["run"], cases, {}, ids=["ch-comp-1"])


# --- page data ---------------------------------------------------------------


def test_missing_states_stop_the_build_and_list_them(world, tmp_path):
    picks, _ = select(world, ids=["ch-comp-1"])
    with pytest.raises(hr.ReviewError) as err:
        hr.load_states(tmp_path / "art", picks)
    assert f"{world['a'].uid}.json.gz" in str(err.value)
    assert f"{world['a'].uid}_t2.json.gz" in str(err.value)


def test_expected_lines_resolve_dates_and_name_areas():
    c = mkcase("x", aoi_ids="CIV.8.1;CIV.8.2|CIV.8", dataset_id="11", start_date="{month_start}",
               end_date="{run}", date_tolerance_days="3", data_pull="TRUE",
               figure="sum(area_ha) where alert_date in {month_start}..{run}",
               text="Names the region with most alerts.")
    names = {"CIV.8.1": "Cavally", "CIV.8.2": "Guémon"}
    lines = {line["label"]: line for line in hr.expected_lines(c, datetime(2026, 11, 26), names)}
    assert lines["Data"]["text"] == "Disturbance alerts (11)"
    assert lines["Area"]["text"] == "Cavally (CIV.8.1); Guémon (CIV.8.2) or CIV.8"
    assert lines["Period"]["text"] == "1 Nov 2026 to 26 Nov 2026, give or take 3 days"
    assert lines["Pulls data"]["text"] == "Yes"
    assert lines["Figure (scorer's rule)"]["text"] == (
        "sum(area_ha) where alert_date in 2026-11-01..2026-11-26")
    assert lines["Figure (scorer's rule)"]["mono"] is True
    assert lines["Should say"]["text"] == "Names the region with most alerts."
    assert "date_tolerance_days" not in lines


def test_area_names_strip_gadm_suffixes():
    names = hr.area_names([state("t"), {"aoi_selection": None}])
    assert names["CIV.8.1"] == "Cavally" and names["CIV.8.1_1"] == "Cavally"


DID = {"area": "Cavally (CIV.8.1_1)", "dataset": "Integrated alerts",
       "dates": "1 Nov 2026 to 26 Nov 2026", "steps": "pick_aoi → pull_data", "trace_url": None}


def test_checks_view_rows_carry_bucket_expected_and_reason(world):
    e = entry(world["a"], [FAIL, PASS, PASS], reasons={"aoi_id_match": "last reason"},
              actuals={"aoi_id_match": "BRA.1"})
    expected = {"aoi_id_match": "Cavally (CIV.8.1)", "dataset_id_match": "Disturbance alerts (11)"}
    first = hr.checks_view(e, 0, expected, DID)
    assert first["verdict"] == "Fail"
    assert first["rows"][0] == {"check": "Area", "bucket": "Retrieval",
                                "expected": "Cavally (CIV.8.1)", "result": "fail",
                                "reason": "Horizon chose: Cavally (CIV.8.1_1)"}
    assert first["rows"][1]["reason"] == "Horizon chose: Integrated alerts"
    assert "last attempt" in first["note"]
    last = hr.checks_view(e, 2, expected, DID)
    assert last["verdict"] == "Pass"
    assert last["rows"][0]["reason"] == "last reason · Actual: BRA.1"
    assert last["summary"] == "All 2 checks passed."
    assert last["note"] is None
    assert first["summary"] == "1 of 2 checks failed: Area."


def test_checks_view_orders_rows_by_bucket(world):
    e = entry(world["a"], [{"reply_language_match": 1.0, "chart_integrity": 1.0,
                            "figure_match": 0.0, "aoi_id_match": 1.0}])
    rows = hr.checks_view(e, 0, {}, DID)["rows"]
    assert [r["bucket"] for r in rows] == sorted(
        (r["bucket"] for r in rows), key=lambda b: hr.BUCKET_ORDER.index(b.split(" / ")[0]))
    assert rows[0]["check"] == "Area"


def test_checks_view_leaves_out_info_only_and_unscored_checks(world):
    e = entry(world["a"], [{"aoi_id_match": 1.0, "web_fallback": None, "agent_answer": None}])
    assert [r["check"] for r in hr.checks_view(e, 0, {}, DID)["rows"]] == ["Area"]


def test_checks_view_drops_an_actual_that_repeats_the_reason(world):
    reason = "figure = 44.92: not in the reply, closest 11.90 ha (19.0%); more text"
    e = entry(world["a"], [FAIL], reasons={"aoi_id_match": reason},
              actuals={"aoi_id_match": reason[:40]})
    assert hr.checks_view(e, 0, {}, DID)["rows"][0]["reason"] == reason


def test_check_expectations_map_checks_to_case_values():
    c = mkcase("x", aoi_ids="CIV.8.1", dataset_id="11", start_date="{month_start}",
               end_date="{run}", figure="sum(area_ha)", language="es")
    exp = hr.check_expectations(c, datetime(2026, 11, 26), {"CIV.8.1": "Cavally"})
    assert exp["aoi_id_match"] == "Cavally (CIV.8.1)"
    assert exp["dataset_id_match"] == "Disturbance alerts (11)"
    assert exp["date_coverage"] == "1 Nov 2026 to 26 Nov 2026"
    assert exp["figure_match"] == "sum(area_ha)"
    assert exp["reply_language_match"] == "Spanish"
    assert exp["chart_integrity"]  # a fixed description for checks with no case value


def test_wide_chart_becomes_series():
    view = hr.chart_view({"type": "stacked-bar", "title": "T", "insight": "cap", "xAxis": "year",
                          "seriesFields": ["a", "b"],
                          "data": [{"year": 2021.0, "a": 1, "b": 2, "a__slug": "x"},
                                   {"year": 2022.0, "a": 3, "b": None}]})
    assert view["draw"] == {"kind": "bar", "stacked": True, "labels": ["2021", "2022"],
                            "series": [{"name": "a", "values": [1.0, 3.0]},
                                       {"name": "b", "values": [2.0, None]}]}
    assert view["columns"] == ["year", "a", "b"]
    assert view["rows"] == [[2021.0, 1, 2], [2022.0, 3, None]]
    assert view["caption"] == "cap"


def test_long_chart_is_pivoted_by_group():
    view = hr.chart_view({"type": "bar", "xAxis": "year", "yAxis": "area_ha", "colorField": "region",
                          "groupField": "region",
                          "data": [{"year": 2021, "region": "A", "area_ha": 1},
                                   {"year": 2021, "region": "B", "area_ha": 2},
                                   {"year": 2022, "region": "A", "area_ha": 3}]})
    assert view["draw"]["labels"] == ["2021", "2022"]
    assert view["draw"]["series"] == [{"name": "A", "values": [1.0, 3.0]},
                                      {"name": "B", "values": [2.0, None]}]


def test_single_series_and_colour_field_on_the_axis():
    view = hr.chart_view({"type": "bar", "xAxis": "m", "yAxis": "v", "colorField": "m",
                          "data": [{"m": "A", "v": 5}, {"m": "B", "v": 6}]})
    assert view["draw"]["series"] == [{"name": "v", "values": [5.0, 6.0]}]


def test_pie_without_y_axis_uses_value():
    view = hr.chart_view({"type": "pie", "xAxis": "name",
                          "data": [{"name": "High", "value": 3}, {"name": "Low", "value": 1}]})
    assert view["draw"]["kind"] == "pie"
    assert view["draw"]["series"] == [{"name": "value", "values": [3.0, 1.0]}]


def test_table_and_unknown_types_show_data_only():
    assert hr.chart_view({"type": "table", "xAxis": "a", "data": [{"a": 1}]})["draw"] is None
    view = hr.chart_view({"type": "ranked-bar", "xAxis": "a", "data": [{"a": 1}]})
    assert view["draw"] is None and "ranked-bar" in view["note"]


def test_thread_urls_per_environment():
    assert hr.thread_url("prod", "abc") == "https://horizon.globalnaturewatch.org/app/threads/abc"
    assert hr.thread_url("staging", "abc").startswith("https://staging.globalnaturewatch.org/")
    with pytest.raises(hr.ReviewError):
        hr.thread_url("local", "abc")


def test_page_data_groups_attempts_by_question_and_hides_the_slice(world, tmp_path):
    art = tmp_path / "art"
    for c in (world["a"], world["b"]):
        write_states(art, c, charts=[{"type": "bar", "xAxis": "m", "yAxis": "v",
                                      "data": [{"m": "A", "v": 1}]}])
    picks, _ = select(world, ids=["ch-comp-1"], random_passes=1, seed=3)
    states = hr.load_states(art, picks)
    data = hr.page_data(world["run"], world["cases"], {}, picks, states, "r1", "benchmark")
    assert data["round"]["subtitle"] == "BENCHMARK run of 26 Nov 2026 · Round r1"
    first = data["questions"][0]
    assert first["id"] == "ch-comp-1" and first["topics"] == ["Disturbance alerts"]
    assert first["language"] == "English"
    assert [a["trial"] for a in first["attempts"]] == [1, 2]
    attempt = first["attempts"][0]
    assert attempt["key"] == f"{world['a'].uid}_t1"
    assert attempt["thread_url"].endswith("/thread-ch-comp-1-1")
    assert attempt["did"]["steps"] == "pick_aoi → pull_data"
    assert attempt["charts"][0]["draw"]["kind"] == "bar"
    assert attempt["checks"]["rows"][0]["expected"] == "Cavally (CIV.8.1); Guémon (CIV.8.2)"
    assert attempt["checks"]["rows"][0]["bucket"] == "Retrieval"
    assert "random" not in json.dumps(data)
    assert data["topics"] == sorted({t for q in data["questions"] for t in q["topics"]})


def test_render_page_escapes_script_breakers():
    html = hr.render_page({"x": "</script><b>"}, "<script>__ROUND_DATA__</script>")
    assert "</script><b>" not in html and "\\u003c/script>" in html
    with pytest.raises(hr.ReviewError):
        hr.render_page({}, "<html></html>")


def test_round_record_carries_threads_and_slices_not_answers(world, tmp_path):
    art = tmp_path / "art"
    for c in (world["a"], world["b"]):
        write_states(art, c, answer="SECRET ANSWER")
    picks, left_out = select(world, ids=["ch-comp-1"], random_passes=1, seed=3)
    record = hr.round_record(world["run"], Path("results/benchmark/runs/x.json"), world["cases"],
                             picks, left_out, hr.load_states(art, picks), "r1", "benchmark",
                             {"ids": ["ch-comp-1"], "random_passes": 1, "seed": 3})
    assert record["threads"] == {"state": "unchanged", "changed": None}
    assert record["page"]["capabilities"]["db"]["rules"] == hr.DB_RULES
    keys = {a["key"]: a for a in record["attempts"]}
    assert keys[f"{world['a'].uid}_t1"]["thread_id"] == "thread-ch-comp-1-1"
    assert {a["slice"] for a in record["attempts"]} == {"picked", "random_pass"}
    assert "SECRET" not in json.dumps(record)


# --- threads -----------------------------------------------------------------


def _round_with_threads():
    return {"run": {"environment": "prod"}, "threads": {"state": "unchanged", "changed": None},
            "attempts": [{"key": "u_t1", "thread_id": "t-1"}, {"key": "u_t2", "thread_id": "t-2"},
                         {"key": "v_t1", "thread_id": "t-1"}]}


def test_threads_patch_each_thread_once():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.content),
                      request.headers["authorization"]))
        return httpx.Response(200, json={})

    record = _round_with_threads()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hr.set_threads(record, True, client=client, base_url="https://api.x", token="tok")
    assert calls == [("PATCH", "/api/threads/t-1", {"is_public": True}, "Bearer tok"),
                     ("PATCH", "/api/threads/t-2", {"is_public": True}, "Bearer tok")]
    assert record["threads"]["state"] == "public" and record["threads"]["changed"]


def test_threads_dry_run_makes_no_call():
    def handler(request):
        raise AssertionError("no call expected")

    record = _round_with_threads()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        planned = hr.set_threads(record, False, client=client, base_url="https://api.x",
                                 token="tok", dry_run=True)
    assert planned == ["PATCH https://api.x/api/threads/t-1 {\"is_public\": false}",
                       "PATCH https://api.x/api/threads/t-2 {\"is_public\": false}"]
    assert record["threads"]["state"] == "unchanged"


def test_thread_failure_stops_and_records_a_partial_state():
    def handler(request):
        if request.url.path.endswith("t-2"):
            return httpx.Response(404, json={"detail": "Thread not found"})
        return httpx.Response(200, json={})

    record = _round_with_threads()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(hr.ReviewError, match="t-2"):
            hr.set_threads(record, True, client=client, base_url="https://api.x", token="tok")
    assert record["threads"]["state"] == "partial"
    assert record["threads"]["done"] == ["t-1"]


# --- collect -----------------------------------------------------------------


def _round_for_collect():
    return {"round": "r1", "run": {"run_id": "run", "environment": "prod"},
            "page": {"url": "https://claude.ai/artifact/x"},
            "attempts": [
                {"key": "a_t1", "id": "q1", "trial": 1, "slice": "picked", "scorer": "fail",
                 "thread_id": "t1", "query": "Q1?"},
                {"key": "a_t2", "id": "q1", "trial": 2, "slice": "picked", "scorer": "pass",
                 "thread_id": "t2", "query": "Q1?"},
                {"key": "b_t1", "id": "q2", "trial": 1, "slice": "random_pass", "scorer": "pass",
                 "thread_id": "t3", "query": "Q2?"},
                {"key": "c_t1", "id": "q3", "trial": 1, "slice": "random_pass", "scorer": "pass",
                 "thread_id": "t4", "query": "Q3?"},
            ]}


def item(verdict, saved, note="", opened=False):
    return {"verdict": verdict, "note": note, "checks_opened": opened, "saved_at": saved}


DOCS = {
    "u_second": {"round": "r1", "items": {
        "a_t1": item("pass", "2026-12-02T10:00:00Z"),
        "a_t2": item("fail", "2026-12-02T10:01:00Z", "wrong year"),
        "b_t1": item("fail", "2026-12-02T10:02:00Z", "misleading", opened=True)}},
    "u_first": {"round": "r1", "items": {
        "a_t1": item("pass", "2026-12-01T09:00:00Z"),
        "a_t2": item("pass", "2026-12-01T09:01:00Z"),
        "b_t1": item("fail", "2026-12-01T09:02:00Z", "wrong area"),
        "c_t1": item("pass", "2026-12-01T09:03:00Z")}},
    "u_idle": {"round": "r1", "items": {}},
}


def test_collect_labels_reviewers_by_first_save_and_drops_ids():
    ledger, triage = hr.collect(_round_for_collect(), DOCS)
    assert ledger["reviewers"] == ["R1", "R2"]
    text = json.dumps([ledger, triage])
    assert "u_first" not in text and "u_second" not in text
    by_key = {a["key"]: a for a in ledger["attempts"]}
    assert [r["reviewer"] for r in by_key["a_t1"]["reviews"]] == ["R1", "R2"]
    assert by_key["b_t1"]["reviews"][1]["checks_opened"] is True


def test_collect_majority_flags_and_rates():
    ledger, triage = hr.collect(_round_for_collect(), DOCS)
    by_key = {a["key"]: a for a in ledger["attempts"]}
    assert (by_key["a_t1"]["majority"], by_key["a_t1"]["flag"]) == ("pass", "scorer_overruled")
    assert (by_key["a_t2"]["majority"], by_key["a_t2"]["flag"]) == ("split", "experts_split")
    assert (by_key["b_t1"]["majority"], by_key["b_t1"]["flag"]) == ("fail", "scorer_overruled")
    assert (by_key["c_t1"]["majority"], by_key["c_t1"]["flag"]) == ("pass", None)
    summary = ledger["summary"]
    assert summary["false_pass_rate"] == {"random_pass_attempts": 2, "with_majority": 2,
                                          "experts_failed": 1, "rate": 0.5}
    assert summary["false_fail_candidates"] == 1
    assert [t["key"] for t in triage["items"]] == ["a_t1", "a_t2", "b_t1"]
    assert all(t["class"] is None and t["proposed_fix"] is None for t in triage["items"])
    assert triage["items"][0]["thread_url"] == "https://horizon.globalnaturewatch.org/app/threads/t1"


def test_collect_without_random_slice_has_no_false_pass_rate():
    record = _round_for_collect()
    record["attempts"] = record["attempts"][:2]
    docs = {"u": {"items": {"a_t1": item("pass", "2026-12-01T09:00:00Z")}}}
    ledger, _ = hr.collect(record, docs)
    assert ledger["summary"]["false_pass_rate"] is None


def test_collect_reads_documents_saved_with_metadata():
    docs = {"u": {"id": "u", "version": 3,
                  "data": {"items": {"a_t1": item("pass", "2026-12-01T09:00:00Z")}}}}
    ledger, _ = hr.collect(_round_for_collect(), docs)
    assert ledger["attempts"][0]["reviews"][0]["verdict"] == "pass"


@pytest.mark.parametrize("bad", [
    {"zz_t9": item("pass", "2026-12-01T09:00:00Z")},
    {"a_t1": item("maybe", "2026-12-01T09:00:00Z")},
    {"a_t1": item("fail", "2026-12-01T09:00:00Z", note="  ")},
])
def test_collect_stops_on_bad_verdicts(bad):
    with pytest.raises(hr.ReviewError):
        hr.collect(_round_for_collect(), {"u": {"items": bad}})


def test_load_db_dir_reads_saved_documents(tmp_path):
    folder = tmp_path / "verdicts"
    folder.mkdir()
    (folder / "u_1.json").write_text(json.dumps({"items": {}}))
    assert hr.load_db_dir(tmp_path) == {"u_1": {"items": {}}}
    with pytest.raises(hr.ReviewError):
        hr.load_db_dir(tmp_path / "missing")


# --- triage page -------------------------------------------------------------


def test_triage_page_needs_a_class_and_fix_for_every_item():
    triage = {"round": "r1", "items": [{"key": "a_t1", "class": None, "proposed_fix": None}]}
    with pytest.raises(hr.ReviewError, match="a_t1"):
        hr.render_triage(triage, {}, "<script>__TRIAGE_DATA__</script>")
    triage["items"][0].update({"class": "guess", "proposed_fix": "x"})
    with pytest.raises(hr.ReviewError, match="guess"):
        hr.render_triage(triage, {}, "<script>__TRIAGE_DATA__</script>")
    triage["items"][0]["class"] = "check_fault"
    html = hr.render_triage(triage, {"summary": {}}, "<script>__TRIAGE_DATA__</script>")
    assert "check_fault" in html


def test_templates_carry_their_placeholders():
    assert hr.PAGE_PLACEHOLDER in hr.PAGE_TEMPLATE.read_text(encoding="utf-8")
    assert hr.TRIAGE_PLACEHOLDER in hr.TRIAGE_TEMPLATE.read_text(encoding="utf-8")


def test_round_name_must_be_a_path_segment():
    with pytest.raises(hr.ReviewError):
        hr.check_round_name("../x")
    assert hr.check_round_name("bm26-nov26-r1") == "bm26-nov26-r1"


def test_page_title_is_filled_and_escaped():
    html = hr.render_page({"round": {"title": "BENCHMARK review <b>"}},
                          "<title>__PAGE_TITLE__</title><script>__ROUND_DATA__</script>")
    assert "<title>BENCHMARK review &lt;b&gt;</title>" in html


def test_a_selection_that_matches_nothing_stops_even_with_random_passes(world):
    with pytest.raises(hr.ReviewError, match="no attempt"):
        select(world, ids=["ch-comp-1"], types=["trend"], random_passes=1, seed=1)



# --- CLI ---------------------------------------------------------------------


def test_cli_url_threads_dry_run_collect_and_triage_page(tmp_path, capsys):
    round_dir = tmp_path / "results" / "benchmark" / "reviews" / "r1"
    round_dir.mkdir(parents=True)
    round_file = round_dir / "round.json"
    round_file.write_text(json.dumps(_round_for_collect()))

    assert hr.main(["url", str(round_file), "https://example.com/x"]) == 1
    assert hr.main(["url", str(round_file), "https://claude.ai/artifact/abc"]) == 0
    assert json.loads(round_file.read_text())["page"]["url"] == "https://claude.ai/artifact/abc"

    capsys.readouterr()
    assert hr.main(["threads", str(round_file), "--public", "--dry-run"]) == 0
    assert "PATCH https://api.globalnaturewatch.org/api/threads/t1" in capsys.readouterr().out

    db = tmp_path / "db" / "verdicts"
    db.mkdir(parents=True)
    for user_id, doc in DOCS.items():
        (db / f"{user_id}.json").write_text(json.dumps(doc))
    assert hr.main(["collect", str(round_file), "--db", str(tmp_path / "db")]) == 0
    triage = json.loads((round_dir / "triage.json").read_text())
    assert hr.main(["triage-page", str(round_dir)]) == 1  # not classified yet

    for item in triage["items"]:
        item.update({"class": "check_fault", "proposed_fix": "Fix the check."})
    (round_dir / "triage.json").write_text(json.dumps(triage))
    assert hr.main(["collect", str(round_file), "--db", str(tmp_path / "db")]) == 1  # keeps classes
    assert hr.main(["triage-page", str(round_dir)]) == 0
    page = (round_dir / "triage.html").read_text()
    assert "<title>Review triage r1</title>" in page and "__TRIAGE_DATA__" not in page
