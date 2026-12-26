"""OpenAlex.

Facts this relies on, read on 2026-12-25 at https://help.openalex.org/ (the pages ``api/authentication``,
``api/errors``, ``api/searching``, ``api/filtering``, ``api/sorting``, ``api/selecting-fields``,
``api/get-single-entities``, ``data/works/attributes``, ``data/work-types``, ``data/works/dates``,
``data/works/open-access``, ``data/works/pulled``, ``data/authorships`` and ``data/locations``), and the fields its
server gives and takes in ``select`` (https://github.com/ourresearch/openalex-elastic-api, ``works/schemas.py``):

``GET https://api.openalex.org/works`` with ``search`` (at most 1,500 characters; ``AND``, ``OR`` and ``NOT`` in
capitals, quotation marks, ``*``, ``?`` and ``~`` are its operators, and the query is sent as it was typed),
``per_page`` (1 to 100), ``select`` (fields of the work's root only), ``sort`` (``publication_date:desc``,
``cited_by_count:desc``; relevance without it) and ``filter`` (joined by commas:
``from_publication_date:YYYY-MM-DD``, ``to_publication_date:YYYY-MM-DD``, ``open_access.is_oa:true``). The answer is
``{"meta": ..., "results": [...]}``;
``meta.timed_out`` marks a search that stopped early. A search leaves out pulled works (``is_pulled``: retracted,
withdrawn or removed) unless asked otherwise, which this adapter does not ask; a retract-and-replace, retracted and not
pulled, is found. ``GET /works/doi:<DOI>`` is one work, pulled or not, or a 404; a work that was merged into another is
followed by OpenAlex itself.

A key is optional: ``Authorization: Bearer <key>``. Without one a network's callers share ten cents a day, about a
hundred searches; a free key has a dollar a day. A contact address is not sent: since February 2026 it raises no
limit, and without a key it ties the caller to a budget shared by everyone who sends that address.

An error is ``{"error", "message"}`` under its status. A 429 names its ``reason``: ``daily_budget`` (the day is spent:
``Retry-After`` and ``X-RateLimit-Reset`` give the seconds), ``requests_per_second``, ``broad_boolean_query``,
``wide_or_filter``, ``semantic_search`` and ``first_dollar`` (wait ``Retry-After``); one without a reason carries
``Retry-After`` alone. A 504 names ``api_slow`` or ``query_timeout``. 401 is a key that is wrong, 403 one that is not
activated.

A work: ``id``, ``doi`` (its resolver's address), ``display_name``, ``type``, ``publication_date`` (always a full
date) with ``publication_date_precision`` (``day``, ``month``, ``year`` or null), ``publication_year``, ``biblio``,
``abstract_inverted_index`` (no abstract as text), ``authorships[]`` (the first hundred in a list, where
``is_authors_truncated`` says that there are more; all of them on one work), ``primary_location``, ``open_access``
(``is_oa``, ``oa_url``), ``cited_by_count``, ``is_retracted`` and ``is_pulled``.

Not said there, and chosen (``docs/limitations.md``): how a DOI's characters are written in the path (every byte but a
letter, a digit, ``-._~`` and ``/`` as an escape), and what an inverted index never holds (``domain.text``).
"""

from __future__ import annotations

from typing import Any

from app.kernel.errors import DependencyUnavailableError, DomainError, InvalidRequestError
from app.kernel.infrastructure.provider_http import whole_seconds
from app.modules.scholar.adapters.http import (
    REFUSED_QUERY,
    UNAVAILABLE,
    HttpScholarIndex,
    Refusal,
    a_word,
    an_object,
    used_up,
)
from app.modules.scholar.domain import (
    MAX_ABSTRACT_LENGTH,
    Author,
    Byline,
    Work,
    WorkSearch,
    WorkSort,
    WorkType,
    abstract_from_index,
)

BASE_URL = "https://api.openalex.org"

# What is read of a work, and so what is asked for: a record has a hundred fields more.
_FIELDS = (
    "id,doi,display_name,type,publication_date,publication_date_precision,publication_year,biblio,"
    "abstract_inverted_index,authorships,primary_location,open_access,cited_by_count,is_retracted,is_pulled"
)
# A list says whether it cut a work's authors; one work is given with all of them, and without the field.
_LIST_FIELDS = f"{_FIELDS},is_authors_truncated"
_SORT = {WorkSort.NEWEST: "publication_date:desc", WorkSort.MOST_CITED: "cited_by_count:desc"}
_TYPES = {
    "article": WorkType.ARTICLE,
    "review": WorkType.ARTICLE,
    "letter": WorkType.ARTICLE,
    "editorial": WorkType.ARTICLE,
    "book-review": WorkType.ARTICLE,
    "data-paper": WorkType.ARTICLE,
    "software-paper": WorkType.ARTICLE,
    "conference-paper": WorkType.ARTICLE,
    "preprint": WorkType.PREPRINT,
    "book": WorkType.BOOK,
    "book-chapter": WorkType.CHAPTER,
    "reference-entry": WorkType.CHAPTER,
    "dataset": WorkType.DATASET,
    "dissertation": WorkType.THESIS,
}
# How much of ``publication_date`` the work's record vouches for. Without a word about it, the year.
_PRECISION = {"day": 10, "month": 7}
# The marks of a work that was taken back: ``is_retracted``, and ``is_pulled``, which is also true of one that was
# withdrawn or removed. A retract-and-replace is retracted and not pulled.
_TAKEN_BACK = ("is_retracted", "is_pulled")
# A wait that OpenAlex asks for and that is longer than this is no pace to keep: an allowance is spent.
_LONGEST_PACE_SECONDS = 60


def _date(record: dict[str, Any]) -> str | None:
    date = record.get("publication_date")
    if not isinstance(date, str):
        return None
    return date[: _PRECISION.get(a_word(record.get("publication_date_precision")), 4)]


def _taken_back(record: dict[str, Any]) -> bool | None:
    """Whether OpenAlex marks the work as retracted, withdrawn or removed; ``None`` where it does not say."""
    marks = [record.get(name) for name in _TAKEN_BACK]
    if any(mark is True for mark in marks):
        return True
    return False if all(mark is False for mark in marks) else None


def _author(entry: object) -> Author | None:
    authorship = an_object(entry)
    author = an_object(authorship.get("author"))
    name = a_word(author.get("display_name")) or authorship.get("raw_author_name")
    return Author.from_index(name=name, orcid=author.get("orcid"))


def _work(record: dict[str, Any]) -> Work | None:
    location = an_object(record.get("primary_location"))
    source = an_object(location.get("source"))
    access = an_object(record.get("open_access"))
    biblio = an_object(record.get("biblio"))
    # Of a list that was cut, the last author is not the work's last, and how many it has is not said.
    complete = record.get("is_authors_truncated") is not True
    return Work.from_index(
        id=record.get("id"),
        doi=record.get("doi"),
        title=record.get("display_name"),
        byline=Byline.of(record.get("authorships"), _author, complete=complete),
        year=record.get("publication_year"),
        published=_date(record),
        venue=source.get("display_name"),
        type=_TYPES.get(a_word(record.get("type")), WorkType.OTHER),
        abstract=abstract_from_index(record.get("abstract_inverted_index"), MAX_ABSTRACT_LENGTH),
        url=location.get("landing_page_url"),
        open_access_url=access.get("oa_url") if access.get("is_oa") is True else None,
        cited_by=record.get("cited_by_count"),
        retracted=_taken_back(record),
        volume=biblio.get("volume"),
        issue=biblio.get("issue"),
        pages=biblio.get("first_page"),
        last_page=biblio.get("last_page"),
        publisher=source.get("host_organization_name"),
    )


class OpenAlexIndex(HttpScholarIndex):
    name = "openalex"
    reasons = frozenset(
        {"requests_per_second", "broad_boolean_query", "wide_or_filter", "semantic_search", "first_dollar"}
        | {"daily_budget", "api_slow", "query_timeout"}
    )

    def __init__(
        self,
        *,
        api_key: str = "",
        contact_email: str = "",  # not sent: the module's docstring says why
        timeout_seconds: float,
        base_url: str = BASE_URL,
        **calls: Any,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        super().__init__(base_url=base_url, headers=headers, timeout_seconds=timeout_seconds, **calls)

    def final_error(self, refusal: Refusal) -> DomainError | None:
        reason = refusal.word("reason", self.reasons)
        if refusal.status == 429:
            wait = self.wait_hint(refusal)
            if reason == "daily_budget":
                return used_up(wait or whole_seconds(refusal.headers.get("x-ratelimit-reset", "")))
            if wait is not None and wait > _LONGEST_PACE_SECONDS:
                return used_up(wait)
        if refusal.status == 504 and reason == "query_timeout" and not refusal.lookup:
            return InvalidRequestError(REFUSED_QUERY)
        return None

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        params = {"search": search.query, "per_page": str(search.count), "select": _LIST_FIELDS}
        filters = [
            f"from_publication_date:{search.year_from:04d}-01-01" if search.year_from is not None else "",
            f"to_publication_date:{search.year_to:04d}-12-31" if search.year_to is not None else "",
            "open_access.is_oa:true" if search.open_access else "",
        ]
        if any(filters):
            params["filter"] = ",".join(part for part in filters if part)
        if search.sort in _SORT:
            params["sort"] = _SORT[search.sort]
        found = self._fetch("/works", params) or {}
        works = self._works(found.get("results"), _work, most=search.count)
        if not works and an_object(found.get("meta")).get("timed_out") is True:
            # A search that stopped before it found anything is not one that found nothing.
            self._failed(reason="timed_out", status=200)
            raise DependencyUnavailableError(UNAVAILABLE)
        return works

    def lookup(self, doi: str) -> Work | None:
        record = self._fetch(f"/works/doi:{self._doi(doi, slashes=True)}", {"select": _FIELDS}, lookup=True)
        return None if record is None else self._work(record, _work)
