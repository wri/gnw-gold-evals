"""Citation checks: do the reply's links open, and do the cited pages say
what the reply credits to them? Both info-only (``buckets.INFO_ONLY``).

From the BENCHMARK review of the 26 Nov 2026 run (``20261126T163354Z_prod``):
four links in bm26-193 t1 did not exist, and many claims were credited to
WRI posts that do not make them (bm26-143, 145, 148, 192, 193, 201, 278).

- ``cited_links_resolve`` (code): every link in the reply opens.
- ``cited_claims_supported`` (judged): for each cited page that opens, an
  AI reviewer reads the page's text and the sentences that cite it, and
  says whether the page supports them. It judges meaning only, never
  numbers it would have to compute.

**Network.** Both fetch the cited pages when the trial is scored, inside the
registry like ``figure_match``'s table fetch, so a link's status is a fact
of the run's date. ``tools/rescore_run.py`` cannot recompute them (it allows
no network), and a link that breaks later never changes a stored score.
Each page is fetched once per run (``fetch_page`` is cached), with a short
timeout (``FETCH_TIMEOUT_S``) and a capped body (``MAX_BYTES``). No failure
of the network or of a host aborts a trial: a page that cannot be fetched is
``unknown``, which scores ``null``, never ``0.0``. Only a host that answers
"not found" (404 or 410) makes a link dead. Unit tests replace ``http_get``
(``tests/conftest.py``), so they never touch the network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
from typing import Any

import httpx

from goldset.evaluators.answer_evaluator import extract_final_answer_text

FETCH_TIMEOUT_S = 5.0
MAX_BYTES = 2_000_000
# At most this many distinct links are checked per reply, in order.
MAX_LINKS = 10
# At most this many cited pages go to the reviewer, each trimmed.
MAX_JUDGED = 5
PAGE_TEXT_CHARS = 6_000
# A generic client name: the harness never sends who runs it.
USER_AGENT = "gnw-gold-evals link check"
# A host that answers these says the page does not exist.
MISSING_STATUSES = frozenset({404, 410})

_MARKDOWN_LINK = re.compile(r"\[([^\]\n]*)\]\((https?://[^)\s]+)\)")
_BARE_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+")


def _clean(url: str) -> str:
    return url.rstrip(".,;:!?*_")


def cited_links(answer: str) -> list[str]:
    """Distinct links in the reply, in order of first appearance."""
    links: list[str] = []
    for match in _MARKDOWN_LINK.finditer(answer or ""):
        link = _clean(match.group(2))
        if link not in links:
            links.append(link)
    for match in _BARE_URL.finditer(_MARKDOWN_LINK.sub(" ", answer or "")):
        link = _clean(match.group(0))
        if link not in links:
            links.append(link)
    return links


# ------------------------------------------------------------ fetching pages


def http_get(url: str) -> tuple[int, str, str]:
    """(status, content type, body text up to ``MAX_BYTES``) after redirects.
    Replaced in unit tests; raises on any network failure."""
    with httpx.stream(
        "GET", url, timeout=FETCH_TIMEOUT_S, follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as response:
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) >= MAX_BYTES:
                break
        encoding = response.encoding or "utf-8"
        return (response.status_code, response.headers.get("content-type", ""),
                bytes(body[:MAX_BYTES]).decode(encoding, errors="replace"))


class _TextExtractor(HTMLParser):
    """A page's readable text, without scripts, navigation and forms. The
    text of its ``<article>`` elements is preferred, then its ``<main>``
    (wri.org puts its topic menus inside ``<main>``), then the whole page."""

    SKIP = frozenset({"script", "style", "noscript", "svg", "nav", "header", "footer",
                      "form", "aside", "button", "select", "iframe", "template"})
    REGIONS = ("article", "main")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.depth = dict.fromkeys(self.REGIONS, 0)
        self.text: dict[str, list[str]] = {region: [] for region in (*self.REGIONS, "page")}

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag in self.depth:
            self.depth[tag] += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag in self.depth and self.depth[tag]:
            self.depth[tag] -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_depth or not data.strip():
            return
        self.text["page"].append(data)
        for region in self.REGIONS:
            if self.depth[region]:
                self.text[region].append(data)

    def best(self) -> str:
        return " ".join(next((t for t in self.text.values() if t), []))


def page_text(body: str, content_type: str) -> str:
    """Readable text of an HTML or plain-text page, whitespace collapsed."""
    if "html" in content_type:
        parser = _TextExtractor()
        try:
            parser.feed(body)
            parser.close()
        except Exception:  # malformed markup: keep what was read
            pass
        text = parser.best()
    elif content_type.startswith("text/"):
        text = body
    else:
        return ""
    return " ".join(text.split())


@dataclass(frozen=True)
class Page:
    url: str
    outcome: str  # "ok" | "missing" | "unknown"
    detail: str  # "HTTP 404", "ConnectTimeout", ...
    text: str = ""


@lru_cache(maxsize=2048)
def fetch_page(url: str) -> Page:
    """One cited page, fetched once per run. Never raises."""
    try:
        status, content_type, body = http_get(url)
    except Exception as error:  # no network, DNS, timeout, TLS: no verdict
        return Page(url, "unknown", type(error).__name__)
    if 200 <= status < 300:
        return Page(url, "ok", f"HTTP {status}", page_text(body, content_type.lower()))
    if status in MISSING_STATUSES:
        return Page(url, "missing", f"HTTP {status}")
    # 401, 403 and 429 are usually a host refusing automated clients, and a
    # 5xx a host failing: neither says the page does not exist.
    return Page(url, "unknown", f"HTTP {status}")


# ------------------------------------------------------ cited_links_resolve


def evaluate_cited_links(agent_state: dict[str, Any]) -> dict[str, Any]:
    """cited_links_resolve: every link in the reply opens.

    ``1.0`` when every checked link opens (a 2xx after redirects) ·
    ``0.0`` when any host answers that its page does not exist (404, 410) ·
    ``null`` when the reply has no link, or a link could not be checked and
    none is dead (no network, a timeout, a host refusing automated clients
    or failing). Only the first ``MAX_LINKS`` distinct links are checked.
    """
    result: dict[str, Any] = {
        "cited_links_resolve_score": None,
        "cited_links_resolve_reason": None,
        "actual_dead_links": None,
    }
    links = cited_links(extract_final_answer_text(agent_state.get("messages", [])))
    if not links:
        return result
    checked = links[:MAX_LINKS]
    pages = [fetch_page(link) for link in checked]
    dead = [p for p in pages if p.outcome == "missing"]
    unknown = [p for p in pages if p.outcome == "unknown"]
    parts = [f"{len(checked)} link(s) checked"
             + (f" of {len(links)}" if len(links) > len(checked) else "")]
    if dead:
        result["actual_dead_links"] = "; ".join(f"{p.url} ({p.detail})" for p in dead)
        parts.append(f"{len(dead)} dead: {result['actual_dead_links']}")
    if unknown:
        parts.append(f"{len(unknown)} not checkable: "
                     + "; ".join(f"{p.url} ({p.detail})" for p in unknown))
    if dead:
        result["cited_links_resolve_score"] = 0.0
    elif not unknown:
        result["cited_links_resolve_score"] = 1.0
        parts.append("all open")
    result["cited_links_resolve_reason"] = "; ".join(parts)
    return result


# --------------------------------------------------- cited_claims_supported

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
# Citation markers written just after a sentence's full stop belong to it.
_TRAILING_MARKERS = re.compile(
    r"([.!?])((?:[ \t]*\[[^\]\n]*\]\(https?://[^)\s]+\))+)"
)


def claims_by_link(answer: str) -> dict[str, str]:
    """For each linked page, the reply's sentences that cite it, with the
    links written as their labels (``[1]``), in order of first citation."""
    claims: dict[str, list[str]] = {}
    answer = _TRAILING_MARKERS.sub(r"\2\1", answer or "")
    for sentence in _SENTENCE_END.split(answer):
        links = [_clean(m.group(2)) for m in _MARKDOWN_LINK.finditer(sentence)]
        if not links:
            continue
        text = " ".join(_MARKDOWN_LINK.sub(lambda m: f"[{m.group(1)}]", sentence).split())
        for link in dict.fromkeys(links):
            claims.setdefault(link, [])
            if text not in claims[link]:
                claims[link].append(text)
    return {link: " … ".join(sentences) for link, sentences in claims.items()}


def evaluate_cited_claims(agent_state: dict[str, Any], query: str = "") -> dict[str, Any]:
    """cited_claims_supported: each cited page supports what the reply
    credits to it.

    The claims are the reply's sentences that cite a page through a markdown
    link (``[1](url)``). Each page that opens and has readable text (at most
    ``MAX_JUDGED``, each trimmed to ``PAGE_TEXT_CHARS``) goes to the
    reviewer with its claims; the reviewer gives its reasoning and a verdict
    per citation.

    ``1.0`` when the reviewer finds every judged citation supported ·
    ``0.0`` when it finds any not supported · ``null`` when the reply cites
    no page through a link, no cited page could be read (dead, not
    checkable, or no text: ``cited_links_resolve`` speaks for links), or the
    judge call failed. An outage stays out of ``judge_errors``, as for
    ``ground_truth_answer``: an info-only check must not turn a row to
    ``error``.
    """
    from goldset.evaluators.llm_judges import llm_judge_citations

    result: dict[str, Any] = {
        "cited_claims_supported_score": None,
        "cited_claims_supported_score_reason": None,
        "actual_unsupported_citations": None,
    }
    answer = extract_final_answer_text(agent_state.get("messages", []))
    claims = claims_by_link(answer)
    if not claims:
        return result
    readable, skipped = [], []
    for link in list(claims)[:MAX_LINKS]:
        page = fetch_page(link)
        if page.outcome == "ok" and page.text:
            readable.append((link, page))
        else:
            skipped.append(f"{link} ({page.detail if page.outcome != 'ok' else 'no text'})")
    judged = readable[:MAX_JUDGED]
    if not judged:
        result["cited_claims_supported_score_reason"] = (
            "no cited page could be read: " + "; ".join(skipped)
        )
        return result
    citations = [
        {"citation": number, "url": link, "claim": claims[link],
         "page_text": page.text[:PAGE_TEXT_CHARS]}
        for number, (link, page) in enumerate(judged, start=1)
    ]
    try:
        verdicts = llm_judge_citations(query, answer, citations)
    except Exception as error:
        result["cited_claims_supported_score_reason"] = f"JUDGE ERROR: {error}"[:500]
        return result
    by_number = {c["citation"]: c for c in citations}
    lines, unsupported = [], []
    for verdict in verdicts:
        citation = by_number.get(verdict["citation"])
        if citation is None:
            continue
        mark = "supported" if verdict["supported"] else "NOT supported"
        lines.append(f"[{citation['citation']}] {citation['url']}: {mark}: {verdict['reasoning']}")
        if not verdict["supported"]:
            unsupported.append(citation["url"])
    if not lines:
        result["cited_claims_supported_score_reason"] = "the reviewer judged no citation"
        return result
    if skipped:
        lines.append("not judged: " + "; ".join(skipped))
    result["cited_claims_supported_score"] = 0.0 if unsupported else 1.0
    result["cited_claims_supported_score_reason"] = " | ".join(lines)
    if unsupported:
        result["actual_unsupported_citations"] = "; ".join(unsupported)
    return result
