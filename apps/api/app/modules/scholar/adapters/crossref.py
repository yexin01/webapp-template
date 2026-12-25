"""Crossref's REST API.

Facts this relies on, read on 2026-12-25 at https://www.crossref.org/documentation/retrieve-metadata/rest-api/, its
pages ``access-and-authentication``, ``rest-api-filters`` and ``tips-for-using-the-crossref-rest-api``,
https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/, the Swagger document those name as the
reference, https://api.crossref.org/swagger-docs (version 4.11.3), the older description at
https://github.com/CrossRef/rest-api-doc and Crossref's support at https://community.crossref.org/t/2587:

``GET https://api.crossref.org/works`` with ``query``, ``rows`` (at most 1,000), ``select`` (the document lists the
fields that can be asked for, and every one asked for here is among them) and ``filter`` (joined by commas:
``from-pub-date`` and ``until-pub-date``, "on or after" and "on or before the given date", and ``has-license:true``).

A query matches a work that holds any one of its words (the support's answer), and the works come in order of
relevance. A ``sort`` replaces that order (the older description: "If the API call includes a query, then the sort
order will be by the relevance score", and "Sort sets the field by which results will be sorted"), and the most cited
of all that any word matched are works on anything. So no ``sort`` is sent: for the newest or the most cited, the
hundred most relevant works are asked for and put in that order here.

``GET /works/{doi}`` is one work, where the Swagger document's example writes the DOI's slash as ``%2F``, or a 404;
"some records redirect and will return a 301 response", which is a DOI that became another's alias. That redirect is
not followed (it would send the key wherever it points), so such a DOI is answered as one that Crossref has no work
for.

No key is needed. A contact address in the ``User-Agent`` header (``mailto:``) moves the caller to the "polite" pool,
and a Metadata Plus key goes in ``crossref-api-key: Bearer <key>``. At once, Crossref takes one request from a caller
it does not know, three from one that names an address and any number with a key (``max_concurrent``). Past its
limits it answers 429, and 403 to a caller it blocked.

A work: ``DOI``, ``title`` and ``subtitle`` (lists), ``author[]`` (``given``, ``family``, ``suffix``, or ``name`` for
an organization, ``ORCID``), ``issued`` (``{"date-parts": [[year, month, day]]}``, of which the year alone is
required), ``container-title`` (a list), ``type``, ``abstract`` (JATS as text), ``URL``, ``is-referenced-by-count``,
``page``, ``article-number``, ``volume``, ``issue``, ``publisher``, ``updated-by[]`` (the notices about it: one of
``type`` ``retraction``, ``withdrawal`` or ``removal`` says that the work was taken back; the types are listed at
https://www.crossref.org/documentation/crossmark/participating-in-crossmark/) and ``license[]`` (``URL``,
``content-version``, ``delay-in-days``). Many abstracts begin with a heading, ``<jats:title>Abstract</jats:title>``,
which is left out.

Not said there, and chosen (``docs/limitations.md``): the members of a list's ``message`` (``items``, from the
older description at https://github.com/CrossRef/rest-api-doc, which calls itself out of date); the ids of the types,
which only the API lists (those below that the pages do not show are from that older description, and an id that is
not below is ``other``); and which works can be read for free, for which Crossref has no field. Here a work is free
to read when its record carries a Creative Commons licence for the published version from the day of publication, and
its address is then the DOI's.
"""

from __future__ import annotations

import re
from typing import Any

from app.kernel.web_address import web_address
from app.modules.scholar.adapters.http import HttpScholarIndex, a_list, a_word, an_object
from app.modules.scholar.domain import (
    Author,
    Byline,
    Work,
    WorkSearch,
    WorkSort,
    WorkType,
    doi_address,
    doi_or_none,
    partial_date,
    sorted_works,
)

BASE_URL = "https://api.crossref.org"

# The tool that calls, as Crossref asks a client to name itself, and where an operator's address goes.
_AGENT = "scholar-pack/1.0"
# What is read of a work, and so what is asked for: a record carries the work's whole list of references.
_FIELDS = (
    "DOI,title,subtitle,author,issued,container-title,type,abstract,URL,is-referenced-by-count,page,article-number,"
    "volume,issue,publisher,updated-by,license"
)
# Of how many of the most relevant works an order is made here: the newest or the most cited of fewer would miss too
# many. More than any search asks for, three times over (``_ROWS_PER_FREE_WORK``).
_ORDERED_HERE = 100
_TYPES = {
    "journal-article": WorkType.ARTICLE,
    "proceedings-article": WorkType.ARTICLE,
    "posted-content": WorkType.PREPRINT,
    "book": WorkType.BOOK,
    "monograph": WorkType.BOOK,
    "edited-book": WorkType.BOOK,
    "reference-book": WorkType.BOOK,
    "book-chapter": WorkType.CHAPTER,
    "book-section": WorkType.CHAPTER,
    "book-part": WorkType.CHAPTER,
    "reference-entry": WorkType.CHAPTER,
    "dataset": WorkType.DATASET,
    "dissertation": WorkType.THESIS,
}
# Crossref's filter keeps the works with any licence. Fewer of them are free to read by the rule below, so more are
# asked for than are wanted.
_ROWS_PER_FREE_WORK = 3
# The types of a notice by which a work was taken back. A partial retraction, a correction or a concern leaves it.
_TAKEN_BACK = frozenset({"retraction", "withdrawal", "removal"})
# How many of a record's licences are read. Records carry a few (one for each version and its use), each one's
# address is read, and a list has no end of its own: past these, a work is not said to be free to read.
_MOST_LICENCES = 50
# The heading many publishers put before an abstract, which says nothing once the abstract is shown as one.
_HEADING = re.compile(r"\s*+<(?:jats:)?+title>\s*+abstract\s*+</(?:jats:)?+title>", re.IGNORECASE)


def _first(value: object) -> str:
    """The first text of a list of texts, which is how Crossref gives a title."""
    return a_word(value[0]) if isinstance(value, list) and value else ""


def _title(item: dict[str, Any]) -> str:
    title, subtitle = _first(item.get("title")), _first(item.get("subtitle"))
    if not title or not subtitle or subtitle.casefold() in title.casefold():
        return title or subtitle
    return f"{title} {subtitle}" if title.rstrip().endswith((":", "?", "!")) else f"{title}: {subtitle}"


def _date(value: object) -> str | None:
    """The date of ``{"date-parts": [[year, month, day]]}``, as far as it is given."""
    dates = a_list(an_object(value).get("date-parts"))
    parts = a_list(dates[0]) if dates else []
    return partial_date(*parts[:3]) if parts else None


def _author(entry: object) -> Author | None:
    author = an_object(entry)
    return Author.from_index(
        name=author.get("name"),
        family=author.get("family"),
        given=author.get("given"),
        suffix=author.get("suffix"),
        orcid=author.get("ORCID"),
    )


def _abstract(value: object) -> object:
    if not isinstance(value, str):
        return None
    heading = _HEADING.match(value)
    return value[heading.end() :] if heading else value


def _creative_commons(value: object) -> bool:
    address = web_address(value) if isinstance(value, str) else None
    if address is None:
        return False
    host = address.split("/")[2].partition(":")[0]  # in the kernel's form: scheme://host[:port]/path
    return host == "creativecommons.org" or host.endswith(".creativecommons.org")


def _free_to_read(item: dict[str, Any]) -> bool:
    """Whether the published version ("vor", the version of record) is under a Creative Commons licence from the day
    it was published. A licence for the accepted manuscript, or one that starts later, does not say that the work
    can be read where its DOI leads. Of a record's licences the first fifty are read."""
    for licence in map(an_object, a_list(item.get("license"))[:_MOST_LICENCES]):
        delay = licence.get("delay-in-days")
        published = licence.get("content-version") == "vor"
        if published and type(delay) is int and delay == 0 and _creative_commons(licence.get("URL")):
            return True
    return False


def _work(item: dict[str, Any]) -> Work | None:
    doi = doi_or_none(item.get("DOI"))
    notices = map(an_object, a_list(item.get("updated-by")))
    return Work.from_index(
        id=item.get("DOI"),
        doi=doi,
        title=_title(item),
        byline=Byline.of(item.get("author"), _author),
        published=_date(item.get("issued")),
        venue=_first(item.get("container-title")),
        type=_TYPES.get(a_word(item.get("type")), WorkType.OTHER),
        abstract=_abstract(item.get("abstract")),
        url=item.get("URL"),
        open_access_url=doi_address(doi) if doi and _free_to_read(item) else None,
        cited_by=item.get("is-referenced-by-count"),
        retracted=any(a_word(notice.get("type")) in _TAKEN_BACK for notice in notices),
        volume=item.get("volume"),
        issue=item.get("issue"),
        pages=a_word(item.get("page")) or item.get("article-number"),
        publisher=item.get("publisher"),
    )


class CrossrefIndex(HttpScholarIndex):
    name = "crossref"
    no_such_work = frozenset({301, 404})

    def __init__(
        self,
        *,
        api_key: str = "",
        contact_email: str = "",
        timeout_seconds: float,
        base_url: str = BASE_URL,
        **calls: Any,
    ) -> None:
        headers = {"User-Agent": f"{_AGENT} (mailto:{contact_email})" if contact_email else _AGENT}
        if api_key:
            headers["crossref-api-key"] = f"Bearer {api_key}"
        self.max_concurrent = None if api_key else 3 if contact_email else 1
        super().__init__(base_url=base_url, headers=headers, timeout_seconds=timeout_seconds, **calls)

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        rows = search.count * _ROWS_PER_FREE_WORK if search.open_access else search.count
        if search.sort is not WorkSort.RELEVANCE:
            rows = _ORDERED_HERE
        params = {"query": search.query, "rows": str(rows), "select": _FIELDS}
        filters = [
            f"from-pub-date:{search.year_from:04d}-01-01" if search.year_from is not None else "",
            f"until-pub-date:{search.year_to:04d}-12-31" if search.year_to is not None else "",
            "has-license:true" if search.open_access else "",
        ]
        if any(filters):
            params["filter"] = ",".join(part for part in filters if part)
        found = self._fetch("/works", params) or {}
        return sorted_works(self._works(an_object(found.get("message")).get("items"), _work, most=rows), search.sort)

    def lookup(self, doi: str) -> Work | None:
        found = self._fetch(f"/works/{self._doi(doi, slashes=False)}", {}, lookup=True)
        if found is None:
            return None
        message = found.get("message")
        if not isinstance(message, dict):
            raise self._unexpected()
        return self._work(message, _work)
