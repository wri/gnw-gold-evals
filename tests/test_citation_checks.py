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
