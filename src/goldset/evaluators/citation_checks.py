"""Citation checks: do the reply's links open, do the cited pages say what
the reply credits to them, and did the blog search say it? All info-only
(``buckets.INFO_ONLY``).

From the BENCHMARK review of the 26 Nov 2026 run (``20261126T163354Z_prod``):
four links in bm26-193 t1 did not exist, and many claims were credited to
WRI posts that do not make them (bm26-143, 145, 148, 192, 193, 201, 278).

- ``cited_links_resolve`` (code): every link in the reply opens.
- ``cited_claims_supported`` (judged): for each cited page that opens, an
  AI reviewer reads the page's text and the sentences that cite it, and
  says whether the page supports them. It judges meaning only, never
  numbers it would have to compute.
- ``cited_claims_in_search_result`` (judged, no network): for each cited
  article, an AI reviewer reads what the blog search (``search_blogs``)
  returned to the agent and says whether it states the claim for that
  article. Read beside ``cited_claims_supported``, it tells whether a wrong
  attribution came from the search step or from the final reply.

**Network.** The first two fetch the cited pages when the trial is scored,
inside the registry like ``figure_match``'s table fetch, so a link's status
is a fact of the run's date. ``tools/rescore_run.py`` cannot recompute them
(it allows no network), and a link that breaks later never changes a stored
score.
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
from urllib.parse import urlsplit

import httpx

from goldset.evaluators.accepted_blog import SEARCH_BLOGS
from goldset.evaluators.answer_evaluator import extract_final_answer_text
from goldset.evaluators.tool_checks import _field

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


# -------------------------------------------- cited_claims_in_search_result

# Each stored search output goes to the reviewer trimmed to this; the link
# lookup reads the whole text.
SEARCH_TEXT_CHARS = 12_000
# The reviewer's verdicts, as written in the reason. Only "found" means the
# claim came from the search; the rest mean the final reply introduced it.
SEARCH_VERDICTS = {
    "found": "in the search result for this article",
    "other_article": "in the search result, but credited there to another article "
                     "or to none: the reply moved it",
    "not_found": "not in the search result: the reply added it",
}
NOT_RETURNED = "the search never returned this link: the reply added it"
# The same, in short, for ``actual_claims_not_in_search``.
_SHORT = {
    "other_article": "credited to another article in the search result",
    "not_found": "not in the search result",
    "not_returned": "link not returned by the search",
}
# Markers in a search output: "[2](url)", bare "[1, 2]" pointing to a
# numbered link list, and a line that is only markers (that list).
_MARKER_LINK = re.compile(r"\[(\d+)\]\((https?://[^)\s]+)\)")
_BARE_MARKER = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\](?!\()")
_MARKER_ONLY_LINE = re.compile(r"^\s*(?:\[\d+\]\(https?://[^)\s]+\)[\s,;]*)+$", re.M)


def link_key(url: str) -> str:
    """A link as a comparable key: host without ``www.`` and path without a
    trailing slash, in lower case; scheme, query and anchor dropped."""
    parts = urlsplit(_clean(url))
    return parts.netloc.lower().removeprefix("www.") + parts.path.rstrip("/").lower()


def _content_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in content
        )
    return "" if content is None else str(content)


def tool_outputs(agent_state: dict[str, Any]) -> list[tuple[str, str]]:
    """(tool name, output text) of every tool result in the state, in order.

    A result is matched to its call by ``tool_call_id``, as the run
    artifacts do. A multi-turn state holds every turn's results, so a later
    turn's reply is read against the searches of the whole conversation: all
    of them were in front of the agent."""
    messages = agent_state.get("messages") or []
    names = {
        str(_field(call, "id")): str(_field(call, "name") or "")
        for message in messages
        for call in _field(message, "tool_calls") or []
    }
    out = []
    for message in messages:
        call_id = _field(message, "tool_call_id")
        if call_id is not None:
            name = names.get(str(call_id)) or str(_field(message, "name") or "")
            out.append((name, _content_text(_field(message, "content"))))
    return out


def sources_named(text: str) -> str:
    """The search output with every numbered marker written as the link it
    points to (``[source: URL]``), and a numbered link list at its end dropped.

    The reviewer then matches a claim to an article by its link, never by a
    number: the reply numbers its citations its own way, and a reviewer
    shown both sets of numbers matched them up (bm26-278 t1, 18 Dec 2026).
    A number with no link stays as ``[source N: no link given]``."""
    links = {m.group(1): _clean(m.group(2)) for m in _MARKER_LINK.finditer(text)}

    def bare(match: re.Match[str]) -> str:
        return "[" + "; ".join(
            f"source: {links[n]}" if n in links else f"source {n}: no link given"
            for n in re.split(r"\s*,\s*", match.group(1))
        ) + "]"

    text = _MARKER_ONLY_LINE.sub("", text)
    text = _MARKER_LINK.sub(lambda m: f"[source: {_clean(m.group(2))}]", text)
    return _BARE_MARKER.sub(bare, text).strip()


def evaluate_cited_claims_in_search(
    agent_state: dict[str, Any], query: str = ""
) -> dict[str, Any]:
    """cited_claims_in_search_result: the blog search the agent ran states
    what the reply credits to each cited article.

    The stored ``search_blogs`` output is not article text: it is a summary
    written by the blog-search subagent, whose numbered markers point to
    article links (``[2](url)`` in the text, or ``[1, 2]`` with a numbered
    link list at the end). For each article the reply cites through a
    markdown link (``claims_by_link``, at most ``MAX_LINKS``):

    - a link the search output names goes to the reviewer with its claims,
      which says ``found``, ``other_article`` (the search credits the claim
      to another article or to none) or ``not_found``. The reviewer reads
      the search output with each marker written as its link
      (``sources_named``), so it matches by article, never by number;
    - a link no search output names, nor any other tool's output, is a
      finding in code: the reply cites a link the search never returned
      (bm26-193 t1: its search output had markers but no links at all);
    - a link that another tool returned (a dataset's own reference page in
      ``pick_dataset``'s output, say) is not a search citation: left out.

    ``1.0`` when the reviewer finds every judged claim in the search output
    for its article and no link is unreturned · ``0.0`` when any claim is
    ``other_article`` or ``not_found``, or any link was never returned (even
    if the judge call failed: that finding is made in code) · ``null`` when
    the reply cites no page through a markdown link, the state holds no
    blog-search output (there is nothing to compare with), every cited link
    came from another tool, or the judge call failed or judged no citation
    with no unreturned link. A judge outage stays out of ``judge_errors``, as
    for ``ground_truth_answer``. No network: it reads the agent's state only.
    """
    from goldset.evaluators.llm_judges import llm_judge_search_citations

    result: dict[str, Any] = {
        "cited_claims_in_search_result_score": None,
        "cited_claims_in_search_result_score_reason": None,
        "actual_claims_not_in_search": None,
    }
    answer = extract_final_answer_text(agent_state.get("messages", []))
    claims = claims_by_link(answer)
    if not claims:
        return result
    outputs = tool_outputs(agent_state)
    searches = [text for name, text in outputs if name == SEARCH_BLOGS and text.strip()]
    if not searches:
        result["cited_claims_in_search_result_score_reason"] = (
            f"no stored {SEARCH_BLOGS} output to compare the reply's citations with"
        )
        return result
    returned = {link_key(url) for text in searches for url in _BARE_URL.findall(text)}
    other_tools = {
        link_key(url): name
        for name, text in outputs if name != SEARCH_BLOGS
        for url in _BARE_URL.findall(text)
    }
    to_judge, not_returned, left_out = [], [], []
    for number, link in enumerate(list(claims)[:MAX_LINKS], start=1):
        key = link_key(link)
        if key in returned:
            to_judge.append({"citation": number, "url": link, "claim": claims[link]})
        elif key in other_tools:
            left_out.append(f"[{number}] {link} (from {other_tools[key]})")
        else:
            not_returned.append((number, link))
    if not to_judge and not not_returned:
        result["cited_claims_in_search_result_score_reason"] = (
            "every cited link came from another tool, not the blog search: "
            + "; ".join(left_out)
        )
        return result

    # Per citation number: (url, verdict, reasoning); "not_returned" is code's.
    findings: dict[int, tuple[str, str, str]] = {
        number: (link, "not_returned", "") for number, link in not_returned
    }
    judge_error = None
    if to_judge:
        try:
            verdicts = llm_judge_search_citations(
                query, answer,
                [sources_named(text)[:SEARCH_TEXT_CHARS] for text in searches], to_judge
            )
        except Exception as error:
            verdicts, judge_error = [], f"JUDGE ERROR: {error}"
        by_number = {c["citation"]: c for c in to_judge}
        for verdict in verdicts:
            citation = by_number.get(verdict["citation"])
            if citation is not None and citation["citation"] not in findings:
                findings[citation["citation"]] = (
                    citation["url"], verdict["verdict"], verdict["reasoning"])
    if not findings:
        result["cited_claims_in_search_result_score_reason"] = (
            judge_error or "the reviewer judged no citation")[:500]
        return result

    ordered = sorted(findings.items())
    from_search = [f"[{n}]" for n, (_u, verdict, _r) in ordered if verdict == "found"]
    from_reply = [f"[{n}]" for n, (_u, verdict, _r) in ordered if verdict != "found"]
    summary = " · ".join(
        f"{label}: {', '.join(numbers)}"
        for label, numbers in (("as the search gave them", from_search),
                               ("added by the reply", from_reply)) if numbers
    )
    parts = [summary] + [
        f"[{n}] {url}: {NOT_RETURNED}" if verdict == "not_returned"
        else f"[{n}] {url}: {SEARCH_VERDICTS[verdict]}: {reasoning}"
        for n, (url, verdict, reasoning) in ordered
    ]
    if judge_error:
        parts.append(f"not judged: {judge_error}")
    if left_out:
        parts.append("left out, from another tool: " + "; ".join(left_out))
    result["cited_claims_in_search_result_score"] = 0.0 if from_reply else 1.0
    result["cited_claims_in_search_result_score_reason"] = " | ".join(parts)
    if from_reply:
        result["actual_claims_not_in_search"] = "; ".join(
            f"{url} ({_SHORT[verdict]})" for _n, (url, verdict, _r) in ordered
            if verdict != "found"
        )
    return result
