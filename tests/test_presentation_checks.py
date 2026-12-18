"""Presentation checks (evaluators/presentation_checks.py): info-only issues
from the BENCHMARK review of the 26 Nov 2026 run, on real replies."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldset.evaluators import presentation_checks as pc

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "review_2026_11_26.json").read_text(encoding="utf-8")
)


def attempt(key: str) -> dict:
    """The agent state of one real attempt, as the evaluators read it."""
    item = FIXTURES[key]
    state = {k: v for k, v in item.items() if k not in ("case", "uid", "query", "final_answer")}
    state["messages"] = [SimpleNamespace(content=item.get("final_answer", ""))]
    return state


def reply(text: str, **extra) -> dict:
    return {"messages": [SimpleNamespace(content=text)], **extra}


# ------------------------------------------------------------- style words


def test_style_words_flags_significant_and_slightly_in_real_replies():
    # bm26-193 t1 and bm26-223 t2: reviewers flagged both words.
    result = pc.evaluate_style_words(attempt("bm26-193_t1"))
    assert result["style_words_absent_score"] == 0.0
    assert "significant (1)" in result["actual_style_words"]
    result = pc.evaluate_style_words(attempt("bm26-223_t2"))
    assert "slightly (1)" in result["actual_style_words"]


def test_style_words_passes_a_plain_reply_and_skips_fixed_terms():
    assert pc.evaluate_style_words(reply(
        "Loss fell from 12 ha in 2020 to 9 ha in 2024."
    ))["style_words_absent_score"] == 1.0
    # A dataset of named sites, a quoted definition and an ENSO class.
    fixed = reply("Loss in Key Biodiversity Areas, on land that substantially "
                  "resembles an ecosystem without major human impacts, after a "
                  "strong El Niño.")
    assert pc.evaluate_style_words(fixed)["style_words_absent_score"] == 1.0


def test_style_words_ignores_urls_and_code():
    text = "See [the post](https://www.wri.org/insights/key-findings) and `major`."
    assert pc.evaluate_style_words(reply(text))["style_words_absent_score"] == 1.0


def test_style_words_is_null_for_a_reply_in_another_language():
    spanish = ("Según los datos, la pérdida de cobertura arbórea en el "
               "departamento fue de 1.200 hectáreas, y la mayor parte se "
               "concentra en la provincia de Coronel Portillo en el año.")
    result = pc.evaluate_style_words(reply(spanish))
    assert result["style_words_absent_score"] is None
    assert "reads as es" in result["style_words_absent_reason"]


def test_every_style_word_names_its_source():
    assert all(word.source for word in pc.STYLE_WORDS)
    assert {"significant", "slightly"} <= {word.word for word in pc.STYLE_WORDS}


# ----------------------------------------------------------- internal text


def test_internal_text_flags_the_dataset_pickers_score():
    # bm26-147 t1: the frontend shows dataset.reason as an assistant message.
    result = pc.evaluate_internal_text(attempt("bm26-147_t1"))
    assert result["internal_text_absent_score"] == 0.0
    assert result["actual_internal_text"].startswith("decision_model in the dataset note")


@pytest.mark.parametrize("text", [
    "I called pull_data for Brazil.",
    "The chart reads chart_data.csv.",
    "The area's src_id is BRA.14_1.",
])
def test_internal_text_flags_tool_files_and_state_fields(text):
    assert pc.evaluate_internal_text(reply(text))["internal_text_absent_score"] == 0.0


def test_internal_text_passes_a_clean_reply_and_reason():
    state = reply("Loss was 12 ha in 2024.",
                  dataset={"reason": "Tree cover loss answers questions about loss."})
    assert pc.evaluate_internal_text(state)["internal_text_absent_score"] == 1.0


def test_text_checks_are_null_with_nothing_to_read():
    for check in (pc.evaluate_style_words, pc.evaluate_internal_text, pc.evaluate_stray_dollar):
        result = check({"messages": [], "dataset": {"reason": " "}})
        assert next(v for k, v in result.items() if k.endswith("_score")) is None


# ------------------------------------------------------------ stray dollar


def test_stray_dollar_flags_unrendered_math():
    # bm26-133 t3: "2.56 Gt of $CO_2$ equivalent emissions".
    result = pc.evaluate_stray_dollar(attempt("bm26-133_t3"))
    assert result["stray_dollar_absent_score"] == 0.0
    assert result["actual_stray_dollars"].startswith("2 stray $")


def test_stray_dollar_passes_real_money():
    # bm26-192 t2: "Gabon received a $17 million payment from Norway".
    assert pc.evaluate_stray_dollar(attempt("bm26-192_t2"))["stray_dollar_absent_score"] == 1.0
    money = reply("Costs ran from $ 5 to US$3.2 billion, or R$40 per tonne.")
    assert pc.evaluate_stray_dollar(money)["stray_dollar_absent_score"] == 1.0


def test_stray_dollar_leaves_code_out():
    assert pc.evaluate_stray_dollar(reply("Run `echo $HOME` first."))[
        "stray_dollar_absent_score"] == 1.0


# -------------------------------------------------------- chart categories


def test_chart_categories_flags_the_padded_pie_of_bm26_184_t3():
    result = pc.evaluate_chart_categories(attempt("bm26-184_t3"))
    assert result["chart_categories_named_score"] == 0.0
    reason = result["chart_categories_named_reason"]
    assert "chart 1 (pie): xAxis 'gas_type' has no name in 3/6 records" in reason
    assert "wedge value 'gas_emissions' is empty in 3/6 records" in reason


def test_chart_categories_catches_what_chart_integrity_does_not_look_at():
    from goldset.evaluators.analysis_checks import evaluate_chart_integrity

    state = {"charts_data": [
        {"type": "pie", "xAxis": "driver", "yAxis": "area_ha",
         "data": [{"driver": "Wildfire", "area_ha": 3.0}, {"driver": " ", "area_ha": 1.0},
                  {"area_ha": 2.0}]},
        {"type": "stacked-bar", "xAxis": "year", "yAxis": "area_ha", "colorField": "confidence",
         "data": [{"year": 2024, "area_ha": 1.0, "confidence": ""}]},
    ]}
    assert evaluate_chart_integrity(state)["chart_integrity_score"] == 1.0
    result = pc.evaluate_chart_categories(state)
    assert result["chart_categories_named_score"] == 0.0
    assert "xAxis 'driver' has no name in 2/3 records" in result["chart_categories_named_reason"]
    assert "colorField 'confidence' has no name in 1/1" in result["chart_categories_named_reason"]


def test_chart_categories_skips_tables_and_is_null_without_charts():
    table = {"charts_data": [{"type": "table", "xAxis": "x", "data": [{"x": None}]}]}
    assert pc.evaluate_chart_categories(table)["chart_categories_named_score"] == 1.0
    assert pc.evaluate_chart_categories({"charts_data": []})["chart_categories_named_score"] is None
