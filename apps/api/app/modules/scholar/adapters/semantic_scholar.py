"""Semantic Scholar's Academic Graph API.

Facts this relies on, read on 2026-12-25 at https://api.semanticscholar.org/graph/v1/swagger.json (the document that
https://api.semanticscholar.org/api-docs/ shows), https://www.semanticscholar.org/product/api and
https://www.semanticscholar.org/product/api/tutorial:

``GET https://api.semanticscholar.org/graph/v1/paper/search`` with ``query`` ("No special query syntax is supported.
Hyphenated query terms yield no matches (replace it with space to find matches)"), ``fields`` (joined by commas),
``limit`` (at most 100), ``year`` (``2019``, ``2016-2020``, ``2010-`` or ``-2015``, inclusive) and ``openAccessPdf``
(only papers with a public PDF; it "does not accept any values"). No parameter orders what is found: for the newest
or the most cited, the hundred most relevant are asked for and put in that order here. The answer is
``{"total", "offset", "next", "data": [...]}``. ``GET /paper/DOI:<DOI>`` is one paper, or a 404.

A key is optional: ``x-api-key: <key>``. Without one, every caller shares one allowance, which is "further throttled
during periods of heavy use"; with one, a request a second. 400 is a request it does not take, 401 and 403 a key it
refuses, 429 its rate limit, which gives no time to wait.

A paper: ``paperId``, ``externalIds.DOI`` (capitals as they were registered), ``url`` (its page at Semantic Scholar),
``title``, ``abstract`` (often missing), ``venue``, ``year``, ``publicationDate`` (``YYYY-MM-DD``),
``citationCount``, ``openAccessPdf.url``, ``publicationTypes`` (a list, written ``JournalArticle`` in one place of the
document and ``Journal Article`` in another: both are read), ``journal`` (``name``, ``volume``, ``pages``) and
``authors[].name``. Nothing says whether a paper was retracted, or that it is a preprint or a thesis.

Not said there, and chosen (``docs/limitations.md``): how a DOI's characters are written in the path (every byte but a
letter, a digit, ``-._~`` and ``/`` as an escape).
"""

from __future__ import annotations

from typing import Any

from app.modules.scholar.adapters.http import HttpScholarIndex, a_list, a_word, an_object
from app.modules.scholar.domain import Author, Byline, Work, WorkSearch, WorkSort, WorkType, sorted_works

BASE_URL = "https://api.semanticscholar.org/graph/v1"

_FIELDS = (
    "paperId,externalIds,url,title,abstract,venue,year,publicationDate,citationCount,openAccessPdf,publicationTypes,"
    "journal,authors"
)
# The most one answer holds: what is put in an order of this adapter's is taken from that many.
_MOST = 100
_HYPHENS = str.maketrans("-\u2010\u2011", "   ")
_TYPES = {
    "journalarticle": WorkType.ARTICLE,
    "review": WorkType.ARTICLE,
    "casereport": WorkType.ARTICLE,
    "clinicaltrial": WorkType.ARTICLE,
    "metaanalysis": WorkType.ARTICLE,
    "study": WorkType.ARTICLE,
    "editorial": WorkType.ARTICLE,
    "lettersandcomments": WorkType.ARTICLE,
    "conference": WorkType.ARTICLE,
    "book": WorkType.BOOK,
    "booksection": WorkType.CHAPTER,
    "dataset": WorkType.DATASET,
}


def _years(search: WorkSearch) -> str:
    """The years of a search as Semantic Scholar writes them: ``2019``, ``2016-2020``, ``2010-`` or ``-2015``."""
    first = "" if search.year_from is None else str(search.year_from)
    last = "" if search.year_to is None else str(search.year_to)
    if not first and not last:
        return ""
    return first if first == last else f"{first}-{last}"


def _type(kinds: object) -> WorkType:
    """The kind of the first of a paper's types that is one of the seven."""
    for kind in a_list(kinds):
        found = _TYPES.get(a_word(kind).replace(" ", "").lower())
        if found is not None:
            return found
    return WorkType.OTHER


def _author(entry: object) -> Author | None:
    return Author.from_index(name=an_object(entry).get("name"))


def _work(paper: dict[str, Any]) -> Work | None:
    journal = an_object(paper.get("journal"))
    return Work.from_index(
        id=paper.get("paperId"),
        doi=an_object(paper.get("externalIds")).get("DOI"),
        title=paper.get("title"),
        byline=Byline.of(paper.get("authors"), _author),
        year=paper.get("year"),
        published=paper.get("publicationDate"),
        venue=a_word(paper.get("venue")) or journal.get("name"),
        type=_type(paper.get("publicationTypes")),
        abstract=paper.get("abstract"),
        url=paper.get("url"),
        open_access_url=an_object(paper.get("openAccessPdf")).get("url"),
        cited_by=paper.get("citationCount"),
        volume=journal.get("volume"),
        pages=journal.get("pages"),
    )


class SemanticScholarIndex(HttpScholarIndex):
    name = "semantic_scholar"

    def __init__(
        self,
        *,
        api_key: str = "",
        contact_email: str = "",  # not sent: Semantic Scholar asks for none
        timeout_seconds: float,
        base_url: str = BASE_URL,
        **calls: Any,
    ) -> None:
        headers = {"x-api-key": api_key} if api_key else {}
        super().__init__(base_url=base_url, headers=headers, timeout_seconds=timeout_seconds, **calls)

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        words = " ".join(search.query.translate(_HYPHENS).split())
        if not words:  # a query of hyphens: nothing to look for
            return ()
        # An order is made here, of as many papers as one call returns: otherwise only the wanted ones are asked for.
        limit = _MOST if search.sort is not WorkSort.RELEVANCE else search.count
        params = {"query": words, "fields": _FIELDS, "limit": str(limit)}
        if years := _years(search):
            params["year"] = years
        if search.open_access:
            params["openAccessPdf"] = ""
        found = self._fetch("/paper/search", params) or {}
        papers, total = found.get("data"), found.get("total")
        if papers is None and type(total) is int and total == 0:  # nothing was found
            return ()
        return sorted_works(self._works(papers, _work, most=limit), search.sort)

    def lookup(self, doi: str) -> Work | None:
        paper = self._fetch(f"/paper/DOI:{self._doi(doi, slashes=True)}", {"fields": _FIELDS}, lookup=True)
        return None if paper is None else self._work(paper, _work)
