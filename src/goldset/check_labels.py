"""Plain-language names for every check, for pages and sheets that people read.

Copied from the scorecards page in project-zeno-next
(``src/features/ai-accuracy-scorecards/model/checks.ts``, ``label``, ``scoredBy``
and ``what``), plus the checks that page does not list (marked below). When a
check is added or renamed, update both. ``tests/test_check_labels.py`` fails
when a check in ``buckets`` has no entry here.
"""

from __future__ import annotations

from typing import Literal, NamedTuple


class CheckLabel(NamedTuple):
    label: str
    scored_by: Literal["code", "ai"]
    what: str


CHECK_LABELS: dict[str, CheckLabel] = {
    "clarification_requested": CheckLabel(
        "Asked back when it should",
        "ai",
        "Whether Horizon asks a clarifying question when a request is "
        "ambiguous, and answers without asking back when it is not. An answer "
        "that ends with an offer to go further does not count as asking back.",
    ),
    "forbidden_tools_absent": CheckLabel(
        "Did only what was asked (no analysis on a show-on-map request)",
        "code",
        "Whether Horizon stayed within the request. Asked to show a dataset on "
        "the map, it should show it, not go on to fetch data and analyse it.",
    ),
    "scope_match": CheckLabel(
        "Did the right kind of work",
        "code",
        "Whether Horizon took the expected route: analyse, suggest datasets, "
        "ask a clarifying question, or decline. Decided from what Horizon did, "
        "not from how it worded the reply.",
    ),
    "suggested_datasets_match": CheckLabel(
        "Suggested suitable datasets",
        "code",
        "When asked which data to use, at least one of Horizon's suggestions is "
        "suitable and none falls outside the suitable set.",
    ),
    "nudge_match": CheckLabel(
        "Offered the right options to choose from",
        "code",
        "When Horizon asks the user to choose, for example between two places "
        "with the same name, it offers the right kind of choice and the "
        "expected options.",
    ),
    "accepted_nudge_match": CheckLabel(
        "Offered the right choice where asking is a fair answer",
        "code",
        "On some questions, asking the user to choose is as good as answering, "
        "for example between the datasets that could answer it. Horizon then "
        "passes by fetching the right data, or by offering every option in one "
        "of the accepted sets (where either of two datasets can answer alone, "
        "offering either one is enough); other options may be offered as well. "
        "When it asks, the checks that need fetched data are skipped.",
    ),
    "dashboard_created": CheckLabel(
        "Created a dashboard only when asked",
        "code",
        "Whether Horizon created a dashboard when asked for one, and none when "
        "it was not. A dashboard nobody asked for fails.",
    ),
    "aoi_id_match": CheckLabel(
        "Picked the right place",
        "code",
        "Whether the place Horizon chose is exactly the place in the question. "
        "When a question names several places, it must pick all of them and no "
        "others. Where a name fairly fits more than one set of places, any of "
        "those sets counts.",
    ),
    "dataset_id_match": CheckLabel(
        "Picked the right dataset",
        "code",
        "Whether Horizon chose the right dataset. Where more than one dataset "
        "can answer, any of them counts; where no dataset fits, choosing none "
        "is right. Where the question accepts a choice, offering the user "
        "datasets to choose from also passes, as long as the right one is among "
        'the options (see "Offered the right choice where asking is a fair '
        'answer").',
    ),
    "dataset_parameter_match": CheckLabel(
        "Applied the right settings (such as canopy threshold)",
        "code",
        "Whether the dataset settings that decide which number is calculated, "
        "such as a canopy cover threshold, match the question.",
    ),
    "context_layer_match": CheckLabel(
        "Applied the right forest filter",
        "code",
        "Whether Horizon narrowed the data with the right filter, such as "
        "primary forest or a land-cover class, or with none when none was asked "
        "for.",
    ),
    "date_extraction": CheckLabel(
        "Fetched data covering the time window asked for",
        "code",
        "Whether the data Horizon asked its tools for covers the dates the "
        "question names. Fetching a wider window and narrowing it down "
        "afterwards is fine. For recent-alert questions (“in the last month”), "
        "a few days short count.",
    ),
    "data_pull_exists": CheckLabel(
        "Fetched the data",
        "code",
        "Whether Horizon actually fetched data from the analysis service, "
        "rather than stopping first, for example to ask permission.",
    ),
    "answered_without_data": CheckLabel(
        "Did not answer without data",
        "code",
        "Catches a confident, detailed answer given with no data fetched and no "
        "dataset chosen. A short refusal does not count against it.",
    ),
    "pull_source_match": CheckLabel(
        "Pulled from the right source",
        "code",
        "Whether the data Horizon fetched came from the right dataset, not just "
        "the dataset it said it chose.",
    ),
    "state_delta": CheckLabel(
        "Kept track of the conversation",
        "code",
        "In a conversation, whether what should change between turns does (such "
        "as the place, once the user clarifies it) and what should stay does.",
    ),
    "chart_integrity": CheckLabel(
        "Chart has no missing values",
        "code",
        "Whether every value the chart plots is present. Gaps usually mean two "
        "sets of figures were joined wrongly, and the reply then quotes the "
        "wrong figure.",
    ),
    "figure_match": CheckLabel(
        "Reply gives the right figure from the data",
        "code",
        "Whether the figure the question asks for, recalculated from the data "
        "Horizon itself fetched, appears in the reply. Stated rounding, other "
        "units and fair alternative calculations count. Whether the data itself "
        "is right is checked separately for each dataset.",
    ),
    "answer_period_match": CheckLabel(
        "Answered for the period asked",
        "ai",
        "Whether the figures the reply gives as its answer cover exactly the "
        "period the question asks about, not a wider or narrower one. Clearly "
        "labelled figures for other periods are fine as context.",
    ),
    "charts_answer": CheckLabel(
        "Chart shows the expected figure",
        "code",
        "Whether the chart's own data contains the expected figure, within 2%.",
    ),
    "agent_answer": CheckLabel(
        "Reply gives the expected answer",
        "ai",
        "Whether the written reply gives the expected answer. An AI reviewer "
        "finds the figure in the reply and code checks it is within 2%; years "
        "and yes-or-no answers must match exactly.",
    ),
    "expected_text_match": CheckLabel(
        "Reply says what it must",
        "ai",
        "Whether the reply includes something the question requires, such as a "
        "caveat, a definition, or declining for the right reason. Wording can "
        "differ if the meaning is the same.",
    ),
    "web_fallback": CheckLabel(
        "Did not use web sources in place of the data",
        "code",
        "Catches a reply that cites outside websites instead of fetching "
        "Horizon's data. Once data was fetched, a cited article beside the "
        "figures is fine, as are links to Global Nature Watch, Global Forest "
        "Watch and articles the question accepts.",
    ),
    "accepted_blog_match": CheckLabel(
        "Cited an accepted article when answering from one",
        "code",
        "Some questions are fairly answered by a named WRI or Land & Carbon Lab "
        "article. If Horizon answers from its article search instead of "
        "fetching data, the reply must link at least one of those articles, and "
        "the checks that need fetched data are skipped. Fetching the right data "
        "still passes.",
    ),
    "figure_claim_match": CheckLabel(
        "Drew the conclusion the data supports",
        "ai",
        "Whether the reply states the conclusion the fetched data supports, "
        "such as which place had more loss, whether a year was a record, or "
        "whether forests are a net sink. Code works out the conclusion from the "
        "data; the AI reviewer only checks the reply says it.",
    ),
    "chart_well_formed": CheckLabel(
        "Chart is well-formed",
        "code",
        "Whether each chart has data, and every field it plots exists in that "
        "data, so it can be drawn.",
    ),
    "chart_produced": CheckLabel(
        "Included a chart",
        "code",
        "Whether an answer that needs a chart has one.",
    ),
    "chart_type_match": CheckLabel(
        "Used the right kind of chart",
        "code",
        "Whether the chart is the kind the question calls for: bar, line or pie.",
    ),
    "dashboard_aoi_match": CheckLabel(
        "Dashboard covers the right place",
        "code",
        "Whether a new dashboard covers exactly one place, the place in the question.",
    ),
    "dashboard_widgets_match": CheckLabel(
        "Dashboard has the right parts",
        "code",
        "Whether the dashboard has the expected mix of charts, maps and text.",
    ),
    "dashboard_widgets_valid": CheckLabel(
        "Dashboard parts have content",
        "code",
        "Whether each part of a dashboard has its content (an insight, a map "
        "layer or text), not an empty box.",
    ),
    "date_coverage": CheckLabel(
        "Data covers the requested window",
        "code",
        "Whether the data Horizon fetched covers the period asked for.",
    ),
    "answer_traceability": CheckLabel(
        "Figures in the reply match the chart",
        "code",
        "Whether the main figure in the reply can be found in the chart shown "
        "beside it.",
    ),
    "class_value_match": CheckLabel(
        "Figures for each class match",
        "code",
        "Whether the figure for each class, such as each land-cover type, "
        "matches the expected value, so a wrong part cannot hide under a right "
        "total.",
    ),
    "charts_answer_judge": CheckLabel(
        "AI review of the chart",
        "ai",
        "An AI reviewer's view of whether the charts are a suitable, complete "
        "way to answer.",
    ),
    # Not on the scorecards page.
    "ground_truth_match": CheckLabel(
        "Found the figure the analytics service gives",
        "code",
        "Whether the data Horizon fetched holds the figure that the analytics "
        "service returns for the question, within 2%. It checks that Horizon "
        "asked for the right data and read the right number, not the data "
        "itself.",
    ),
    "ground_truth_answer": CheckLabel(
        "Reply gives the figure the analytics service gives",
        "ai",
        "Whether the figure the reply states matches the one the analytics "
        "service returns, within 2%. The AI reviewer only finds the figure in "
        "the reply; code compares the numbers.",
    ),
    "chart_route_match": CheckLabel(
        "Drew the chart the expected way",
        "code",
        "Whether the chart came from the expected route: a curated chart where "
        "one fits the data, or a chart drawn with code (CodeAct) where none "
        "does.",
    ),
    "chart_data_match": CheckLabel(
        "Chart values match the data",
        "code",
        "Whether the values in a chart drawn with code, recalculated from the "
        "data Horizon itself fetched, are right.",
    ),
    "reply_language_match": CheckLabel(
        "Replied in the question's language",
        "code",
        "Whether the reply is in the language of the question, from a count of "
        "common short words. A right answer in another language does not "
        "mislead, so it never decides a verdict.",
    ),
}
