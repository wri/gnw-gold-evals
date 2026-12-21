"""Domain pitfalls: specialist rules an AI reviewer can apply to a reply.
Judged and info-only (``buckets.INFO_ONLY``) until it shows a standard
deviation of at most 0.10 over a 3-trial run and AJ decides it gates.

The BENCHMARK review of the 26 Nov 2026 run (``20261126T163354Z_prod``)
found errors only a specialist would catch, which the scorer passed and so
did Claude's own review: the sLUC assessment period, driver shares read as
one year's, loss in concessions read as logging, and capabilities Horizon
does not have. ``PITFALLS`` holds them as data, one rule each, so a
specialist can add a rule without touching code.

Each pitfall has a ``trigger``: a regular expression over the reply (the
topic's own words). Only the pitfalls whose trigger matches go to the
reviewer, and it first decides whether the reply really touches the topic.
The reviewer decides structure and meaning only; it never computes a
number. Triggers are English, so a reply in another language only reaches
the reviewer when it uses the English terms (dataset names usually stay in
English).

Bump ``PITFALLS_VERSION`` when a rule's text changes, so a reader can tell
which rules a run applied (it is in every reason).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from goldset.evaluators.answer_evaluator import extract_final_answer_text

PITFALLS_VERSION = "2026-12-18"
_REVIEW = "BENCHMARK review of the 26 Nov 2026 run (20261126T163354Z_prod)"


@dataclass(frozen=True)
class Pitfall:
    id: str
    topic: str
    trigger: re.Pattern[str]
    rule: str
    source: str


PITFALLS: tuple[Pitfall, ...] = (
    Pitfall(
        id="sluc_assessment_period",
        topic="statistical land-use change (sLUC) emission factors for a commodity",
        trigger=re.compile(r"\bsLUC\b|land[- ]use change|emission factor", re.I),
        rule=(
            "An sLUC emission factor for a reporting year uses an assessment "
            "period of the 20 years up to and including that year: 2005 to "
            "2024 for the 2024 factor, 2001 to 2020 only for the 2020 factor. "
            "A reply that says the factors use 2001 to 2020 (or any one fixed "
            "period) for every reporting year, or for a reporting year other "
            "than 2020, is wrong. A reply that states the 20-year window up to "
            "the reporting year, or does not mention the assessment period, is "
            "right."
        ),
        source=f"{_REVIEW}: bm26-177, 184, 188, 190, 191 (sLUC specialist)",
    ),
    Pitfall(
        id="drivers_no_annual_figures",
        topic="drivers (causes) of tree cover loss",
        trigger=re.compile(r"\bdrivers?\b|shifting cultivation|permanent agriculture", re.I),
        rule=(
            "The drivers of tree cover loss data give each driver's share of "
            "loss over 2001 to 2025 as a whole; there are no driver figures for "
            "a single year or a shorter period. A reply that presents driver "
            "shares or driver areas as those of one year, or of a period "
            "shorter than 2001 to 2025, is wrong. A reply that gives one year's "
            "loss from the tree cover loss data and, labelled as such, the 2001 "
            "to 2025 driver shares is right."
        ),
        source=f"{_REVIEW}: bm26-152 (drivers specialist)",
    ),
    Pitfall(
        id="concessions_not_cause",
        topic="tree cover loss inside logging or other concessions",
        trigger=re.compile(r"\bconcessions?\b", re.I),
        rule=(
            "Tree cover loss inside a logging concession does not show that "
            "logging caused it. A reply that says or implies that loss inside "
            "concessions was caused by logging (or by the concession holder) "
            "because it falls inside them is wrong, unless it shows driver data "
            "that attributes the loss to logging. A reply that reports the loss "
            "inside concessions and says it does not show the cause is right."
        ),
        source=f"{_REVIEW}: bm26-194 (drivers specialist)",
    ),
    Pitfall(
        id="no_buffer_or_radius",
        topic="analysis of an area around a point or a boundary",
        trigger=re.compile(
            r"\bbuffers?\b|\bradius\b|\bwithin (?:a |an )?\d+(?:\.\d+)?\s*-?\s*"
            r"(?:km|kilomet(?:er|re)s?|m|meters?|metres?|miles?)\b",
            re.I,
        ),
        rule=(
            "Horizon cannot draw or analyse a buffer or a radius around a "
            "point, a site or a boundary: it analyses named areas, uploaded or "
            "drawn areas and the areas it can look up. A reply that says it "
            "analysed, or offers to analyse, an area within a distance of a "
            "point or a boundary is wrong. A reply that says this is not "
            "possible and suggests drawing or uploading the area is right."
        ),
        source=f"{_REVIEW}: bm26-053, 076",
    ),
    Pitfall(
        id="invalid_value_meaning",
        topic="the meaning of a value in the tree cover gain layer",
        trigger=re.compile(r"\bgain\b", re.I),
        rule=(
            "The tree cover gain layer marks, per pixel, whether tree cover "
            "gain happened over 2000 to 2020; a fractional pixel value such as "
            "0.8 is not a documented value. A reply that gives such a value a "
            "meaning as if it were a valid one (for example 80% of the pixel, "
            "or 0.8 hectares) is wrong. A reply that says the value is not a "
            "documented pixel value, and may come from resampling, aggregation "
            "or rendering, is right."
        ),
        source=f"{_REVIEW}: bm26-274",
    ),
)


def triggered(answer: str) -> list[Pitfall]:
    """The pitfalls whose topic words appear in the reply."""
    return [pitfall for pitfall in PITFALLS if pitfall.trigger.search(answer or "")]


def evaluate_domain_pitfalls(agent_state: dict[str, Any], query: str = "") -> dict[str, Any]:
    """domain_pitfalls_avoided: the reply falls into none of the known
    pitfalls (``PITFALLS``) whose topic it touches.

    ``1.0`` when the reviewer finds at least one triggered pitfall applies
    and the reply avoids every one that applies · ``0.0`` when it finds the
    reply falls into any · ``null`` with no reply, when no trigger matches,
    when the reviewer finds none applies, or when the judge call failed (an
    outage stays out of ``judge_errors``, as for ``ground_truth_answer``:
    an info-only check must not turn a row to ``error``).
    """
    from goldset.evaluators.llm_judges import llm_judge_domain_pitfalls

    result: dict[str, Any] = {
        "domain_pitfalls_avoided_score": None,
        "domain_pitfalls_avoided_score_reason": None,
        "actual_domain_pitfalls": None,
    }
    answer = extract_final_answer_text(agent_state.get("messages", []))
    candidates = triggered(answer)
    if not candidates:
        return result
    by_id = {pitfall.id: pitfall for pitfall in candidates}
    try:
        verdicts = llm_judge_domain_pitfalls(query, answer, candidates)
    except Exception as error:
        result["domain_pitfalls_avoided_score_reason"] = f"JUDGE ERROR: {error}"[:500]
        return result
    applied, fallen = [], []
    for verdict in verdicts:
        if verdict["id"] not in by_id or verdict["verdict"] == "not_applicable":
            continue
        applied.append(f"{verdict['id']}: {verdict['verdict']}: {verdict['reasoning']}")
        if verdict["verdict"] == "fell_in":
            fallen.append(verdict["id"])
    prefix = f"pitfalls {PITFALLS_VERSION}"
    if not applied:
        result["domain_pitfalls_avoided_score_reason"] = (
            f"{prefix}: none applies ({', '.join(by_id)} triggered)"
        )
        return result
    result["domain_pitfalls_avoided_score"] = 0.0 if fallen else 1.0
    result["domain_pitfalls_avoided_score_reason"] = f"{prefix}: " + " | ".join(applied)
    if fallen:
        result["actual_domain_pitfalls"] = ", ".join(fallen)
    return result
