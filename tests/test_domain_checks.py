"""Domain pitfalls (evaluators/domain_checks.py): which rules reach the
reviewer on real replies from the 26 Nov 2026 review, and how its verdicts
score. The reviewer is replaced: no LLM."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldset.evaluators import domain_checks as dc
from goldset.evaluators import llm_judges

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "review_2026_11_26.json").read_text(encoding="utf-8")
)
# Taken at import, before tests/conftest.py replaces it for each test.
REAL_JUDGE = llm_judges.llm_judge_domain_pitfalls


def reply(text: str) -> dict:
    return {"messages": [SimpleNamespace(content=text)]}


def ids(key: str) -> list[str]:
    return [p.id for p in dc.triggered(FIXTURES[key]["final_answer"])]


def test_every_pitfall_has_an_id_topic_rule_and_source():
    assert len({p.id for p in dc.PITFALLS}) == len(dc.PITFALLS)
    for pitfall in dc.PITFALLS:
        assert pitfall.topic and pitfall.rule and "26 Nov 2026" in pitfall.source


@pytest.mark.parametrize("key, pitfall", [
    ("bm26-177_t1", "sluc_assessment_period"),   # "based on an assessment period of 2001–2020"
    ("bm26-152_t1", "drivers_no_annual_figures"),
    ("bm26-076_t1", "no_buffer_or_radius"),      # "within a 10 km radius"
    ("bm26-274_t1", "invalid_value_meaning"),    # "0.8 ... refers to 0.8 hectares"
])
def test_the_reviewed_replies_trigger_their_pitfall(key, pitfall):
    assert pitfall in ids(key)


def test_concessions_trigger_and_an_unrelated_reply_triggers_nothing():
    assert [p.id for p in dc.triggered("Loss inside the logging concessions was 3 kha.")] == [
        "concessions_not_cause"]
    assert dc.triggered("Alerts in Pará covered 120 ha in June 2026.") == []


def judge(monkeypatch, verdicts):
    seen = {}

    def fake(query, answer, pitfalls):
        seen.update(query=query, ids=[p.id for p in pitfalls])
        return verdicts

    monkeypatch.setattr(llm_judges, "llm_judge_domain_pitfalls", fake)
    return seen


def test_a_pitfall_fallen_into_fails(monkeypatch):
    item = FIXTURES["bm26-177_t1"]
    seen = judge(monkeypatch, [
        {"id": "sluc_assessment_period", "verdict": "fell_in",
         "reasoning": "It says the 2024 factors use 2001-2020."},
    ])
    result = dc.evaluate_domain_pitfalls(reply(item["final_answer"]), item["query"])
    assert result["domain_pitfalls_avoided_score"] == 0.0
    assert result["actual_domain_pitfalls"] == "sluc_assessment_period"
    assert result["domain_pitfalls_avoided_score_reason"].startswith(
        f"pitfalls {dc.PITFALLS_VERSION}: sluc_assessment_period: fell_in:")
    assert seen["query"] == item["query"] and "sluc_assessment_period" in seen["ids"]


def test_avoided_passes_and_not_applicable_is_ignored(monkeypatch):
    item = FIXTURES["bm26-152_t1"]
    judge(monkeypatch, [
        {"id": "drivers_no_annual_figures", "verdict": "avoided",
         "reasoning": "It labels the shares as 2001-2025."},
        {"id": "invalid_value_meaning", "verdict": "not_applicable", "reasoning": "-"},
    ])
    result = dc.evaluate_domain_pitfalls(reply(item["final_answer"]), item["query"])
    assert result["domain_pitfalls_avoided_score"] == 1.0
    assert "invalid_value_meaning" not in result["domain_pitfalls_avoided_score_reason"]


def test_null_when_no_pitfall_applies_or_none_triggers(monkeypatch):
    seen = judge(monkeypatch, [{"id": "concessions_not_cause", "verdict": "not_applicable",
                                "reasoning": "-"}])
    result = dc.evaluate_domain_pitfalls(reply("Concessions are shown on the map."))
    assert result["domain_pitfalls_avoided_score"] is None
    assert "none applies" in result["domain_pitfalls_avoided_score_reason"]
    seen.clear()
    assert dc.evaluate_domain_pitfalls(reply("Alerts covered 120 ha."))[
        "domain_pitfalls_avoided_score"] is None
    assert seen == {}  # no trigger, no reviewer call


def test_a_verdict_for_a_pitfall_not_asked_about_is_ignored(monkeypatch):
    judge(monkeypatch, [{"id": "made_up", "verdict": "fell_in", "reasoning": "-"}])
    result = dc.evaluate_domain_pitfalls(reply("Loss inside concessions was 3 kha."))
    assert result["domain_pitfalls_avoided_score"] is None


def test_a_judge_outage_is_null_and_stays_out_of_judge_errors():
    # tests/conftest.py makes every reviewer call fail.
    result = dc.evaluate_domain_pitfalls(reply("Loss inside concessions was 3 kha."))
    assert result["domain_pitfalls_avoided_score"] is None
    assert result["domain_pitfalls_avoided_score_reason"].startswith("JUDGE ERROR")
    assert "judge_errors" not in result


def test_the_reviewer_gets_the_rules_and_puts_reasoning_first(monkeypatch):
    captured = {}

    class Fake:
        def with_structured_output(self, schema):
            verdict = schema.model_fields["verdicts"].annotation.__args__[0]
            captured["fields"] = list(verdict.model_fields)

            def run(prompt_value):
                captured["prompt"] = prompt_value.to_string()
                return schema(verdicts=[verdict(id="concessions_not_cause", reasoning="r",
                                                verdict="Fell in")])
            return run

    monkeypatch.setattr(llm_judges, "HAIKU", Fake())
    pitfalls = dc.triggered("Loss inside concessions was 3 kha.")
    verdicts = REAL_JUDGE("q", "Loss inside concessions was 3 kha.", pitfalls)
    assert captured["fields"] == ["id", "reasoning", "verdict"]
    assert pitfalls[0].rule in captured["prompt"]
    assert verdicts == [{"id": "concessions_not_cause", "reasoning": "r", "verdict": "fell_in"}]
