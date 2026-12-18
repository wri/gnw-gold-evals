"""Presentation checks: problems a reader sees that do not, on their own,
make an answer wrong. All code, all info-only (``buckets.INFO_ONLY``), so
they are reported as issues beside the verdict and never change it.

They come from the BENCHMARK review of the 26 Nov 2026 run
(``20261126T163354Z_prod``), where WRI experts flagged these problems on
answers they otherwise passed:

- ``style_words_absent``: words the agent's wording guide rules out
  ("significant", "slightly"; bm26-125, 193, 201, 250).
- ``internal_text_absent``: harness-internal text shown to the user ("Best
  match for the request among the 11 datasets, with probability 0.58";
  bm26-147, 274).
- ``stray_dollar_absent``: ``$`` signs that are not money, such as the
  unrendered math in "2.56 Gt of $CO_2$" (bm26-133).
- ``chart_categories_named``: chart categories drawn with no name or no
  value, which show as blank or "null" legend entries and wedges (bm26-184,
  188, 190, 228, 250).

The three text checks read what the user sees as Horizon's words: the final
reply, and the selected dataset's ``reason``, which the frontend shows as an
assistant message of its own (project-zeno-next
``app/store/chat-tools/pickDataset.ts``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from goldset.evaluators.answer_evaluator import extract_final_answer_text
from goldset.evaluators.reply_language import detect_language

# ---------------------------------------------------------------- the texts


def visible_texts(agent_state: dict[str, Any]) -> list[tuple[str, str]]:
    """(where, text) for each text the user reads as Horizon's words."""
    texts = []
    reply = extract_final_answer_text(agent_state.get("messages", []))
    if reply.strip():
        texts.append(("reply", reply))
    dataset = agent_state.get("dataset")
    reason = dataset.get("reason") if isinstance(dataset, dict) else None
    if isinstance(reason, str) and reason.strip():
        texts.append(("dataset note", reason))
    return texts


_FENCED_CODE = re.compile(r"```.*?(```|\Z)", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_URL = re.compile(r"(https?://|www\.)\S+")


def _prose(text: str) -> str:
    """The text without code and URLs, which are not wording."""
    for noise in (_FENCED_CODE, _INLINE_CODE, _URL):
        text = noise.sub(" ", text)
    return text


def _snippet(text: str, match: re.Match[str], width: int = 40) -> str:
    start, end = max(0, match.start() - width), min(len(text), match.end() + width)
    return " ".join(text[start:end].split())


# --------------------------------------------------------- style_words_absent


@dataclass(frozen=True)
class StyleWord:
    word: str
    forms: tuple[str, ...]
    source: str


_GUIDE = (
    "project-zeno src/agent/subagents/analyst/prompts.py WORDING_GUIDE, "
    "**Avoid:** (origin/main ac216169, 2026-12-18)"
)
_GUIDE_CAREFUL = (
    "project-zeno src/agent/subagents/analyst/prompts.py WORDING_GUIDE, "
    "**Use carefully:** significant (if not statistical)"
)
_REVIEW = "BENCHMARK review of the 26 Nov 2026 run (not in the agent's guide)"

# The agent's own wording guide is the source: its **Avoid:** list, word for
# word, with the adverbs the same advice covers. "significant" is on its
# "use carefully" list; Horizon runs no significance test, so it is flagged
# unless it says "statistically significant". "slightly" is not in the guide;
# the reviewers named it, so it is here with that source.
STYLE_WORDS: tuple[StyleWord, ...] = (
    *(
        StyleWord(word, forms, _GUIDE)
        for word, forms in (
            ("overwhelming", ("overwhelming", "overwhelmingly")),
            ("severe", ("severe", "severely")),
            ("exceptional", ("exceptional", "exceptionally")),
            ("critical", ("critical", "critically")),
            ("concerning", ("concerning",)),
            ("highly", ("highly",)),
            ("substantial", ("substantial", "substantially")),
            ("considerable", ("considerable", "considerably")),
            ("notable", ("notable", "notably")),
            ("remarkable", ("remarkable", "remarkably")),
            ("important", ("important", "importantly")),
            ("major", ("major",)),
            ("crucial", ("crucial", "crucially")),
            ("key", ("key",)),
            ("strong", ("strong", "strongly")),
            ("robust", ("robust",)),
            ("dramatic", ("dramatic", "dramatically")),
            ("meaningful", ("meaningful", "meaningfully")),
            ("alarming", ("alarming", "alarmingly")),
            ("worrying", ("worrying",)),
            ("problematic", ("problematic",)),
            ("challenging", ("challenging",)),
            ("unfavorable", ("unfavorable", "unfavourable")),
            ("promising", ("promising",)),
            ("encouraging", ("encouraging",)),
            ("favorable", ("favorable", "favourable")),
        )
    ),
    StyleWord("significant", ("significant", "significantly"), _GUIDE_CAREFUL),
    StyleWord("slightly", ("slightly",), _REVIEW),
)

# Proper names and fixed terms that contain a ruled-out word but are no
# wording choice of the agent's: a dataset of named sites, the statistical
# term, the natural lands definition Horizon quotes from its dataset text
# ("land that substantially resembles ... without major human impacts"),
# and the ENSO intensity class.
_STYLE_EXEMPT = re.compile(
    r"\bkey biodiversity areas?\b|\bstatistically significant(ly)?\b"
    r"|\bsubstantially resembl\w*|\bmajor human impacts?\b|\bstrong el ni[ñn]o\b",
    re.IGNORECASE,
)
_STYLE_RE = re.compile(
    r"\b(" + "|".join(sorted({f for w in STYLE_WORDS for f in w.forms}, key=len,
                             reverse=True)) + r")\b",
    re.IGNORECASE,
)
_FORM_TO_WORD = {form: w.word for w in STYLE_WORDS for form in w.forms}


def evaluate_style_words(agent_state: dict[str, Any]) -> dict[str, Any]:
    """style_words_absent: no word the agent's wording guide rules out.

    ``1.0`` when none appears · ``0.0`` when any does · ``null`` when there
    is nothing to read, or the reply reads as another language (the list is
    English; ``reply_language.detect_language``).
    """
    result: dict[str, Any] = {
        "style_words_absent_score": None,
        "style_words_absent_reason": None,
        "actual_style_words": None,
    }
    texts = visible_texts(agent_state)
    if not texts:
        return result
    reply = next((text for where, text in texts if where == "reply"), "")
    language = detect_language(reply)[0] if reply else None
    if language not in (None, "en"):
        result["style_words_absent_reason"] = (
            f"not scored: the reply reads as {language}; the word list is English"
        )
        return result
    found: dict[str, int] = {}
    examples: list[str] = []
    for where, text in texts:
        prose = _STYLE_EXEMPT.sub(" ", _prose(text))
        for match in _STYLE_RE.finditer(prose):
            word = _FORM_TO_WORD[match.group(1).lower()]
            found[word] = found.get(word, 0) + 1
            if len(examples) < 3:
                examples.append(f"{where}: \"{_snippet(prose, match)}\"")
    if not found:
        result["style_words_absent_score"] = 1.0
        return result
    words = ", ".join(f"{word} ({count})" for word, count in sorted(found.items()))
    result["style_words_absent_score"] = 0.0
    result["actual_style_words"] = words
    result["style_words_absent_reason"] = f"ruled-out words: {words}; " + "; ".join(examples)
    return result


# ------------------------------------------------------- internal_text_absent


@dataclass(frozen=True)
class InternalText:
    id: str
    pattern: re.Pattern[str]
    why: str


INTERNAL_TEXT: tuple[InternalText, ...] = (
    InternalText(
        "decision_model",
        re.compile(
            r"\bbest match for the request among the \d+ datasets\b"
            r"|\bwith probability [01](?:\.\d+)?\b",
            re.IGNORECASE,
        ),
        "the dataset picker's model score (bm26-147, 274; removed from the "
        "selection reason by project-zeno #946)",
    ),
    InternalText(
        "tool_name",
        re.compile(
            r"\b(?:pick_aoi|pick_dataset|pull_data|generate_insights|search_blogs"
            r"|read_skill|send_nudge|inspect_view_context|show_boundary_layer"
            r"|show_imagery|create_dashboard|add_map_widget|add_text_widget)\b"
        ),
        "an agent tool's name (the tools called in run 20261126T163354Z_prod)",
    ),
    InternalText(
        "pipeline_file",
        re.compile(r"\b(?:chart_data\.csv|insight\.json)\b"),
        "a file the analyst pipeline reads (project-zeno analyst prompts)",
    ),
    InternalText(
        "state_field",
        re.compile(
            r"\b(?:aoi_id|src_id|dataset_id|context_layer|aoi_selection"
            r"|charts_data|codeact_parts)\b"
        ),
        "a field name from the agent's state",
    ),
)


def evaluate_internal_text(agent_state: dict[str, Any]) -> dict[str, Any]:
    """internal_text_absent: no harness-internal text shown to the user.

    ``1.0`` when no ``INTERNAL_TEXT`` pattern matches · ``0.0`` when any
    does · ``null`` when there is nothing to read.
    """
    result: dict[str, Any] = {
        "internal_text_absent_score": None,
        "internal_text_absent_reason": None,
        "actual_internal_text": None,
    }
    texts = visible_texts(agent_state)
    if not texts:
        return result
    found = []
    for where, text in texts:
        prose = _URL.sub(" ", text)
        for item in INTERNAL_TEXT:
            match = item.pattern.search(prose)
            if match:
                found.append(f"{item.id} in the {where}: \"{_snippet(prose, match)}\"")
    result["internal_text_absent_score"] = 0.0 if found else 1.0
    if found:
        result["actual_internal_text"] = "; ".join(found)
        result["internal_text_absent_reason"] = result["actual_internal_text"]
    return result


# -------------------------------------------------------- stray_dollar_absent

# A "$" not directly before a number (one space allowed): "$17 million",
# "US$3.2 billion", "R$40" and an escaped "\$5" are money.
_STRAY_DOLLAR = re.compile(r"\$(?!\s?\d)")


def evaluate_stray_dollar(agent_state: dict[str, Any]) -> dict[str, Any]:
    """stray_dollar_absent: no ``$`` that is not an amount of money.

    The frontend does not render math, so ``$CO_2$`` shows its dollar
    signs. A ``$`` directly before a number (optionally after a currency
    prefix such as ``US``, or one space) is money and passes.

    ``1.0`` when every ``$`` is money · ``0.0`` when any is not · ``null``
    when there is nothing to read. Code is left out.
    """
    result: dict[str, Any] = {
        "stray_dollar_absent_score": None,
        "stray_dollar_absent_reason": None,
        "actual_stray_dollars": None,
    }
    texts = visible_texts(agent_state)
    if not texts:
        return result
    stray, examples = 0, []
    for where, text in texts:
        prose = _prose(text)
        for match in _STRAY_DOLLAR.finditer(prose):
            stray += 1
            if len(examples) < 3:
                examples.append(f"{where}: \"{_snippet(prose, match)}\"")
    result["stray_dollar_absent_score"] = 0.0 if stray else 1.0
    if stray:
        result["actual_stray_dollars"] = f"{stray} stray $: " + "; ".join(examples)
        result["stray_dollar_absent_reason"] = result["actual_stray_dollars"]
    return result


# ---------------------------------------------------- chart_categories_named

# Fields the frontend draws as a category: the x axis and the field that
# names each series or wedge colour.
_CATEGORY_FIELDS = ("xAxis", "colorField", "groupField", "stackField")


def _blank(record: dict[str, Any], field: str) -> bool:
    value = record.get(field)
    return value is None or (isinstance(value, str) and not value.strip())


def evaluate_chart_categories(agent_state: dict[str, Any]) -> dict[str, Any]:
    """chart_categories_named: every drawn category has a name, and every
    pie wedge a value.

    In each chart other than a table, a record whose category field
    (``xAxis``, ``colorField``, ``groupField``, ``stackField``) is null,
    empty, blank or missing is drawn as an unnamed category: the frontend's
    pie legend shows it as "null" (``String(value)`` in
    project-zeno-next ``app/utils/formatCharts.tsx``). In a pie, a record
    whose ``yAxis`` value is null or missing is a wedge with no value.

    It overlaps ``chart_integrity`` on purpose and reads differently:
    ``chart_integrity`` (gating) fails null axis values as a sign of
    mis-joined data; this check reports what the reader sees, and also
    catches empty strings, missing keys and blank series names, which
    ``chart_integrity`` does not look at. Tables are skipped, as there.

    ``1.0`` when no chart has a blank category · ``0.0`` when any has ·
    ``null`` when there are no charts.
    """
    result: dict[str, Any] = {
        "chart_categories_named_score": None,
        "chart_categories_named_reason": None,
    }
    charts = agent_state.get("charts_data") or []
    if not charts:
        return result
    problems = []
    for index, chart in enumerate(charts):
        if not isinstance(chart, dict) or chart.get("type") == "table":
            continue
        data = chart.get("data")
        records = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        if not records:
            continue
        label = f"chart {index} ({chart.get('type', '?')})"
        for axis in _CATEGORY_FIELDS:
            field = chart.get(axis)
            if not isinstance(field, str) or not field:
                continue
            blank = sum(1 for record in records if _blank(record, field))
            if blank:
                problems.append(
                    f"{label}: {axis} '{field}' has no name in {blank}/{len(records)} records"
                )
        value = chart.get("yAxis")
        if chart.get("type") == "pie" and isinstance(value, str) and value:
            empty = sum(1 for record in records if record.get(value) is None)
            if empty:
                problems.append(
                    f"{label}: wedge value '{value}' is empty in {empty}/{len(records)} records"
                )
    result["chart_categories_named_score"] = 0.0 if problems else 1.0
    if problems:
        result["chart_categories_named_reason"] = "; ".join(problems)
    return result
