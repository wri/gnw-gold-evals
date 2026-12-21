"""Unit tests never touch the network or an LLM.

The review-round checks fetch cited pages and call an AI reviewer on any
reply that has links or touches a known pitfall, so any test that runs the
registry on such a reply would reach out. Here both are switched off for
every test: the fetch raises (the page is "unknown", so the checks score
null) and the new judges raise (an outage, also null). A test that checks
them replaces these with its own fakes.
"""

from __future__ import annotations

import pytest


class NoNetworkInUnitTests(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _no_network_or_llm_for_review_checks(monkeypatch):
    from goldset.evaluators import citation_checks, llm_judges

    def no_network(url):
        raise NoNetworkInUnitTests(url)

    def no_llm(*args, **kwargs):
        raise NoNetworkInUnitTests("no LLM judge in unit tests")

    citation_checks.fetch_page.cache_clear()
    monkeypatch.setattr(citation_checks, "http_get", no_network)
    monkeypatch.setattr(llm_judges, "llm_judge_citations", no_llm)
    monkeypatch.setattr(llm_judges, "llm_judge_domain_pitfalls", no_llm)
    monkeypatch.setattr(llm_judges, "llm_judge_search_citations", no_llm)
    yield
    citation_checks.fetch_page.cache_clear()
