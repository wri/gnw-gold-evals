"""Citation checks (evaluators/citation_checks.py), with the HTTP layer and
the reviewer replaced: no network, no LLM.

The fixture is bm26-193 t1 of BENCHMARK run 20261126T163354Z_prod: its four
wri.org links do not exist (all four answered 404 when checked on
2026-12-18).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldset.evaluators import citation_checks as cc
from goldset.evaluators import llm_judges

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "review_2026_11_26.json").read_text(encoding="utf-8")
)
BM26_193_T1 = FIXTURES["bm26-193_t1"]
DEAD = [
    "https://www.wri.org/insights/colombia-cop28-climate-action-portfolio",
    "https://www.wri.org/insights/forest-pulse-2023-deforestation-data-trends",
    "https://www.wri.org/insights/community-based-monitoring-forests-redd",
    "https://www.wri.org/insights/indigenous-peoples-and-local-communities-hold-key-saving-world-forests",
]
# Taken at import, before tests/conftest.py replaces it for each test.
REAL_JUDGE = llm_judges.llm_judge_citations
ARTICLE = ("<html><body><nav>Topics Donate</nav><main><div>Filter by topic</div>"
           "<article><h1>Forest fires</h1><p>Fires now burn twice as much tree cover "
           "as 20 years ago.</p></article></main></body></html>")


def reply(text: str) -> dict:
    return {"messages": [SimpleNamespace(content=text)]}


@pytest.fixture
def web(monkeypatch):
    """Serve fixed responses by URL; anything else is a timeout."""
    pages: dict[str, tuple[int, str, str]] = {}
    calls: list[str] = []

    def http_get(url):
        calls.append(url)
        if url not in pages:
            raise TimeoutError(url)
        return pages[url]

    monkeypatch.setattr(cc, "http_get", http_get)
    return SimpleNamespace(pages=pages, calls=calls)


def test_cited_links_in_order_without_duplicates():
    links = cc.cited_links(BM26_193_T1["final_answer"])
    assert links == DEAD
    bare = "See https://example.org/a, and [x](https://example.org/b). Also https://example.org/a."
    assert cc.cited_links(bare) == ["https://example.org/b", "https://example.org/a"]


def test_the_four_dead_links_of_bm26_193_t1_fail(web):
    for url in DEAD:
        web.pages[url] = (404, "text/html", "<html>Page not found</html>")
    result = cc.evaluate_cited_links(reply(BM26_193_T1["final_answer"]))
    assert result["cited_links_resolve_score"] == 0.0
    assert result["cited_links_resolve_reason"].startswith("4 link(s) checked; 4 dead:")
    assert result["actual_dead_links"].count("(HTTP 404)") == 4
    # Each page is fetched once, however often it is cited.
    assert web.calls == DEAD


def test_links_that_open_pass(web):
    web.pages["https://www.wri.org/insights/a"] = (200, "text/html", ARTICLE)
    result = cc.evaluate_cited_links(reply("Fires grew [1](https://www.wri.org/insights/a)."))
    assert result["cited_links_resolve_score"] == 1.0


@pytest.mark.parametrize("outcome", [
    (403, "text/html", "blocked"),     # a host refusing automated clients
    (429, "text/html", "slow down"),
    (503, "text/html", "down"),
    None,                              # no network: http_get raises
])
def test_a_link_that_cannot_be_checked_scores_null_not_fail(web, outcome):
    if outcome:
        web.pages["https://example.org/x"] = outcome
    result = cc.evaluate_cited_links(reply("See [1](https://example.org/x)."))
    assert result["cited_links_resolve_score"] is None
    assert "1 not checkable" in result["cited_links_resolve_reason"]


def test_one_dead_link_fails_even_beside_an_uncheckable_one(web):
    web.pages["https://example.org/gone"] = (410, "text/html", "")
    result = cc.evaluate_cited_links(
        reply("[1](https://example.org/gone) and [2](https://example.org/blocked)"))
    assert result["cited_links_resolve_score"] == 0.0


def test_no_links_is_null_and_fetches_nothing(web):
    assert cc.evaluate_cited_links(reply("Loss was 12 ha."))["cited_links_resolve_score"] is None
    assert web.calls == []


def test_unit_tests_never_reach_the_network():
    """tests/conftest.py replaces http_get for every test."""
    page = cc.fetch_page("https://www.wri.org/insights/global-trends-forest-fires")
    assert page.outcome == "unknown" and page.detail == "NoNetworkInUnitTests"


def test_page_text_prefers_the_article():
    assert cc.page_text(ARTICLE, "text/html; charset=utf-8") == (
        "Forest fires Fires now burn twice as much tree cover as 20 years ago.")
    assert cc.page_text("%PDF-1.7", "application/pdf") == ""


def test_claims_by_link_takes_the_citing_sentences():
    claims = cc.claims_by_link(BM26_193_T1["final_answer"])
    assert list(claims) == DEAD
    first = claims[DEAD[0]]
    assert first.startswith("The recent decline in primary forest loss in Colombia")
    assert "[1]" in first and "https://" not in first
    # A marker written after the full stop belongs to that sentence.
    late = cc.claims_by_link("Fires doubled. [1](https://e.org/a) Loss fell.")
    assert late == {"https://e.org/a": "Fires doubled [1]."}


# ------------------------------------------------- cited_claims_supported


def judge(monkeypatch, verdicts):
    seen = {}

    def fake(query, answer, citations):
        seen.update(query=query, citations=citations)
        return verdicts(citations)

    monkeypatch.setattr(llm_judges, "llm_judge_citations", fake)
    return seen


def test_claims_on_readable_pages_go_to_the_reviewer(web, monkeypatch):
    web.pages["https://www.wri.org/insights/a"] = (200, "text/html", ARTICLE)
    web.pages["https://www.wri.org/insights/b"] = (200, "text/html", ARTICLE)
    seen = judge(monkeypatch, lambda cs: [
        {"citation": 1, "reasoning": "The page says fires doubled.", "supported": True},
        {"citation": 2, "reasoning": "The page says nothing on cattle.", "supported": False},
    ])
    text = ("Fires doubled [1](https://www.wri.org/insights/a). "
            "Cattle are the primary vector [2](https://www.wri.org/insights/b).")
    result = cc.evaluate_cited_claims(reply(text), "Why?")
    assert result["cited_claims_supported_score"] == 0.0
    assert result["actual_unsupported_citations"] == "https://www.wri.org/insights/b"
    assert "NOT supported: The page says nothing on cattle." in (
        result["cited_claims_supported_score_reason"])
    assert seen["query"] == "Why?"
    assert seen["citations"][1]["claim"] == "Cattle are the primary vector [2]."
    assert seen["citations"][0]["page_text"].startswith("Forest fires")


def test_all_supported_passes(web, monkeypatch):
    web.pages["https://www.wri.org/insights/a"] = (200, "text/html", ARTICLE)
    judge(monkeypatch, lambda cs: [{"citation": 1, "reasoning": "r", "supported": True}])
    result = cc.evaluate_cited_claims(reply("Fires doubled [1](https://www.wri.org/insights/a)."))
    assert result["cited_claims_supported_score"] == 1.0


def test_dead_pages_are_not_judged_so_bm26_193_t1_scores_null(web, monkeypatch):
    for url in DEAD:
        web.pages[url] = (404, "text/html", "")
    seen = judge(monkeypatch, lambda cs: [])
    result = cc.evaluate_cited_claims(reply(BM26_193_T1["final_answer"]), BM26_193_T1["query"])
    assert result["cited_claims_supported_score"] is None
    assert result["cited_claims_supported_score_reason"].startswith("no cited page could be read")
    assert seen == {}


def test_a_judge_outage_is_null_and_stays_out_of_judge_errors(web):
    # tests/conftest.py makes every reviewer call fail.
    web.pages["https://www.wri.org/insights/a"] = (200, "text/html", ARTICLE)
    result = cc.evaluate_cited_claims(reply("Fires doubled [1](https://www.wri.org/insights/a)."))
    assert result["cited_claims_supported_score"] is None
    assert result["cited_claims_supported_score_reason"].startswith("JUDGE ERROR")
    assert "judge_errors" not in result


def test_a_reply_without_markdown_citations_is_null(web, monkeypatch):
    seen = judge(monkeypatch, lambda cs: [])
    result = cc.evaluate_cited_claims(reply("See https://www.wri.org/insights/a for more."))
    assert result["cited_claims_supported_score"] is None and seen == {}


def test_the_reviewer_prompt_puts_reasoning_before_the_verdict(monkeypatch):
    captured = {}

    class Fake:
        def with_structured_output(self, schema):
            captured["schema"] = schema
            verdict = schema.model_fields["verdicts"].annotation.__args__[0]
            captured["fields"] = list(verdict.model_fields)
            return lambda _prompt_value: schema(verdicts=[])

    monkeypatch.setattr(llm_judges, "HAIKU", Fake())
    REAL_JUDGE("q", "a", [
        {"citation": 1, "url": "u", "claim": "c", "page_text": "t {braces} kept"}])
    assert captured["fields"] == ["citation", "reasoning", "supported"]


# ------------------------------------------ cited_claims_in_search_result

# Taken at import, before tests/conftest.py replaces it for each test.
REAL_SEARCH_JUDGE = llm_judges.llm_judge_search_citations
BM26_278_T1 = FIXTURES["bm26-278_t1"]  # every claim is in the search output
BM26_145_T1 = FIXTURES["bm26-145_t1"]  # bare [1, 2] markers and a link list


def searched(answer: str, *outputs: str, other: tuple[str, str] | None = None) -> dict:
    """A state whose agent ran search_blogs (and optionally another tool)
    once per output, then replied ``answer``."""
    calls = [{"name": "search_blogs", "args": {}, "id": f"s{i}"} for i in range(len(outputs))]
    results = [SimpleNamespace(content=text, tool_call_id=f"s{i}")
               for i, text in enumerate(outputs)]
    if other:
        calls.append({"name": other[0], "args": {}, "id": "o"})
        results.append(SimpleNamespace(content=other[1], tool_call_id="o"))
    return {"messages": [SimpleNamespace(content="", tool_calls=calls), *results,
                         SimpleNamespace(content=answer)]}


def search_judge(monkeypatch, verdict="found", per=None):
    seen: dict = {}

    def fake(query, answer, searches, citations):
        seen.update(query=query, searches=searches, citations=citations)
        return [{"citation": c["citation"], "reasoning": f"why {c['citation']}",
                 "verdict": (per or {}).get(c["citation"], verdict)} for c in citations]

    monkeypatch.setattr(llm_judges, "llm_judge_search_citations", fake)
    return seen


def test_sources_named_writes_each_marker_as_its_link():
    [output] = BM26_145_T1["search_blogs"]
    named = cc.sources_named(output)
    brazil = "https://www.wri.org/insights/brazils-proposed-environmental-laws-would-weaken-indigenous-rights-forfeit-billions"
    assert f"increased by 29% in 2016 [source: {brazil}]" in named
    # The numbered link list at the end is folded into the markers.
    assert not any(line.startswith("[") for line in named.splitlines())
    assert "[1, 2]" not in named and "[3]" not in named
    inline = cc.sources_named("Fires doubled [2](https://e.org/a). Loss fell [1, 3].")
    assert inline == ("Fires doubled [source: https://e.org/a]. Loss fell "
                      "[source 1: no link given; source 3: no link given].")


def test_bm26_193_t1_cites_four_links_its_search_never_returned(monkeypatch):
    seen = search_judge(monkeypatch)
    state = searched(BM26_193_T1["final_answer"], *BM26_193_T1["search_blogs"])
    result = cc.evaluate_cited_claims_in_search(state, BM26_193_T1["query"])
    assert result["cited_claims_in_search_result_score"] == 0.0
    reason = result["cited_claims_in_search_result_score_reason"]
    assert reason.startswith("added by the reply: [1], [2], [3], [4]")
    assert reason.count("the search never returned this link: the reply added it") == 4
    assert result["actual_claims_not_in_search"].count("(link not returned by the search)") == 4
    assert seen == {}  # a finding made in code: no reviewer call


def test_claims_the_search_gave_pass_so_a_wrong_one_came_from_the_search(monkeypatch):
    seen = search_judge(monkeypatch)
    state = searched(BM26_278_T1["final_answer"], *BM26_278_T1["search_blogs"])
    result = cc.evaluate_cited_claims_in_search(state, BM26_278_T1["query"])
    assert result["cited_claims_in_search_result_score"] == 1.0
    assert result["actual_claims_not_in_search"] is None
    reason = result["cited_claims_in_search_result_score_reason"]
    assert reason.startswith("as the search gave them: [1], [2], [3] | [1] ")
    assert "in the search result for this article: why 1" in reason
    # The reviewer reads the search output with links, not numbers.
    [text] = seen["searches"]
    assert "[source: https://www.wri.org/insights/forests-benefit-cities]" in text
    assert "](https://" not in text
    assert seen["query"] == BM26_278_T1["query"]
    assert [c["citation"] for c in seen["citations"]] == [1, 2, 3]
    assert seen["citations"][0]["claim"].endswith("of zoonotic diseases [1].")


def test_a_claim_credited_to_another_article_fails_as_the_replys(monkeypatch):
    search_judge(monkeypatch, per={1: "other_article"})
    state = searched(BM26_145_T1["final_answer"], *BM26_145_T1["search_blogs"])
    result = cc.evaluate_cited_claims_in_search(state, BM26_145_T1["query"])
    assert result["cited_claims_in_search_result_score"] == 0.0
    reason = result["cited_claims_in_search_result_score_reason"]
    assert reason.startswith("as the search gave them: [2] · added by the reply: [1]")
    assert "credited there to another article or to none: the reply moved it" in reason
    assert result["actual_claims_not_in_search"] == (
        "https://www.wri.org/insights/brazils-proposed-environmental-laws-would-weaken-"
        "indigenous-rights-forfeit-billions (credited to another article in the search result)"
    )


def test_a_claim_not_in_the_search_fails_as_the_replys(monkeypatch):
    search_judge(monkeypatch, verdict="not_found")
    result = cc.evaluate_cited_claims_in_search(
        searched("Cattle drive it [1](https://e.org/a).", "Fires grew [1](https://e.org/a)."))
    assert result["cited_claims_in_search_result_score"] == 0.0
    assert "not in the search result: the reply added it" in (
        result["cited_claims_in_search_result_score_reason"])


def test_null_without_citations_or_without_a_search(monkeypatch):
    seen = search_judge(monkeypatch)
    plain = cc.evaluate_cited_claims_in_search(searched("Loss was 12 ha.", "Fires [1](https://e.org/a)."))
    assert plain["cited_claims_in_search_result_score"] is None
    assert plain["cited_claims_in_search_result_score_reason"] is None
    unsearched = cc.evaluate_cited_claims_in_search(reply("Fires grew [1](https://e.org/a)."))
    assert unsearched["cited_claims_in_search_result_score"] is None
    assert unsearched["cited_claims_in_search_result_score_reason"] == (
        "no stored search_blogs output to compare the reply's citations with")
    assert seen == {}


def test_a_link_another_tool_returned_is_left_out(monkeypatch):
    seen = search_judge(monkeypatch)
    dataset_page = "https://www.globalforestwatch.org/blog/data/20-years-global-tree-cover-loss-data-trends/"
    only_dataset = cc.evaluate_cited_claims_in_search(searched(
        f"Loss is not deforestation [1]({dataset_page}).", "Fires [1](https://e.org/a).",
        other=("pick_dataset", f"Tree cover loss. See {dataset_page}")))
    assert only_dataset["cited_claims_in_search_result_score"] is None
    assert only_dataset["cited_claims_in_search_result_score_reason"].startswith(
        "every cited link came from another tool")
    assert seen == {}
    mixed = cc.evaluate_cited_claims_in_search(searched(
        f"Fires grew [1](https://e.org/a). Loss is not deforestation [2]({dataset_page}).",
        "Fires grew [1](https://e.org/a).",
        other=("pick_dataset", f"See {dataset_page}")))
    assert mixed["cited_claims_in_search_result_score"] == 1.0
    assert [c["url"] for c in seen["citations"]] == ["https://e.org/a"]
    assert mixed["cited_claims_in_search_result_score_reason"].endswith(
        f"left out, from another tool: [2] {dataset_page} (from pick_dataset)")


def test_links_match_without_scheme_www_or_trailing_slash(monkeypatch):
    search_judge(monkeypatch)
    result = cc.evaluate_cited_claims_in_search(searched(
        "Fires grew [1](http://wri.org/insights/a/).", "Fires grew [1](https://www.wri.org/insights/a)."))
    assert result["cited_claims_in_search_result_score"] == 1.0


def test_an_earlier_turns_search_counts_for_a_later_reply(monkeypatch):
    """A conversation's state holds every turn's tool results."""
    search_judge(monkeypatch)
    state = searched("Fires grew [1](https://e.org/a).", "Fires grew [1](https://e.org/a).")
    turn_two = {"messages": [*state["messages"][:-1], SimpleNamespace(content="Earlier reply."),
                             SimpleNamespace(content="Fires grew, as said [1](https://e.org/a).")]}
    result = cc.evaluate_cited_claims_in_search(turn_two)
    assert result["cited_claims_in_search_result_score"] == 1.0


def test_tool_outputs_reads_dict_messages_and_content_blocks():
    state = {"messages": [
        {"tool_calls": [{"name": "search_blogs", "id": "x"}], "content": ""},
        {"tool_call_id": "x", "content": [{"type": "text", "text": "Fires grew."}]},
        {"tool_call_id": "y", "name": "pull_data", "content": "rows"},
    ]}
    assert cc.tool_outputs(state) == [("search_blogs", "Fires grew."), ("pull_data", "rows")]


def test_a_search_judge_outage_is_null_unless_code_found_an_unreturned_link():
    # tests/conftest.py makes every reviewer call fail.
    alone = cc.evaluate_cited_claims_in_search(
        searched("Fires grew [1](https://e.org/a).", "Fires grew [1](https://e.org/a)."))
    assert alone["cited_claims_in_search_result_score"] is None
    assert alone["cited_claims_in_search_result_score_reason"].startswith("JUDGE ERROR")
    assert "judge_errors" not in alone
    with_finding = cc.evaluate_cited_claims_in_search(searched(
        "Fires grew [1](https://e.org/a). Cattle too [2](https://e.org/made-up).",
        "Fires grew [1](https://e.org/a)."))
    assert with_finding["cited_claims_in_search_result_score"] == 0.0
    reason = with_finding["cited_claims_in_search_result_score_reason"]
    assert "[2] https://e.org/made-up: the search never returned this link" in reason
    assert "not judged: JUDGE ERROR" in reason


def test_the_search_reviewer_lists_points_before_its_verdict(monkeypatch):
    captured = {}

    class Fake:
        def with_structured_output(self, schema):
            verdict = schema.model_fields["verdicts"].annotation.__args__[0]
            captured["fields"] = list(verdict.model_fields)
            return lambda prompt_value: (captured.update(text=prompt_value.to_string())
                                         or schema(verdicts=[{"citation": 1, "reasoning": "r",
                                                              "verdict": "Other article"}]))

    monkeypatch.setattr(llm_judges, "HAIKU", Fake())
    out = REAL_SEARCH_JUDGE("q", "a", ["Fires {braces} [source: https://e.org/a]"],
                            [{"citation": 1, "url": "https://e.org/a", "claim": "c"}])
    assert captured["fields"] == ["citation", "reasoning", "verdict"]
    assert "Fires {braces} [source: https://e.org/a]" in captured["text"]
    assert out == [{"citation": 1, "reasoning": "r", "verdict": "other_article"}]


def test_an_unknown_search_verdict_is_a_judge_error(monkeypatch):
    class Fake:
        def with_structured_output(self, schema):
            return lambda _: schema(verdicts=[{"citation": 1, "reasoning": "r", "verdict": "maybe"}])

    monkeypatch.setattr(llm_judges, "HAIKU", Fake())
    with pytest.raises(ValueError, match="search citation verdict"):
        REAL_SEARCH_JUDGE("q", "a", ["s"], [{"citation": 1, "url": "u", "claim": "c"}])
