"""Scholarly works (SCH-02, SCH-04): what a search may ask for, and what of an index's answer is kept.

What an index returns is text from strangers: publishers, repositories, and whoever filled in a record. A work is kept
with its title, names, venue and abstract as plain text of bounded length, its addresses in the one form the kernel
gives an address, its DOI in its one form, and a bounded number of its authors. Once made, a work is all of that:
``Work`` refuses to be anything else (``WorkPartError``), and what makes one of a record (``Work.from_index``,
``Work.from_caller``, ``Author.from_index``, ``Author.from_caller``) raises nothing, whatever it is given: a part
that does not fit is left out.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import islice

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import InvalidRequestError
from app.kernel.text import one_line, shows_something, visible
from app.kernel.web_address import web_address
from app.modules.scholar.domain.doi import doi_address, doi_or_none, is_doi
from app.modules.scholar.domain.text import as_text, plain_text, settled

# Anyone signed in may search: a search reads nothing of a tenant, and its cost is bounded by limits.
SCHOLAR_RUN = Permission("scholar:run", personal=True, org_roles=ALL_ROLES)

MAX_QUERY_LENGTH = 400
# What may be sent as a query before it is normalized: far more than one can hold, and little enough that normalizing
# it costs nothing.
MAX_RAW_QUERY_LENGTH = 4_000
DEFAULT_RESULTS = 10
MAX_RESULTS = 25
# The years a search may ask for and a work may have: no index dates a work before the first, and none is dated
# after the second for a lifetime.
MIN_YEAR = 1000
MAX_YEAR = 2100
MAX_AUTHORS = 50
MAX_ID_LENGTH = 200
MAX_TITLE_LENGTH = 500
MAX_NAME_LENGTH = 200
MAX_SUFFIX_LENGTH = 30
MAX_VENUE_LENGTH = 300
MAX_PUBLISHER_LENGTH = 200
MAX_ABSTRACT_LENGTH = 3_000
# A volume, an issue, or the pages of a work.
MAX_DETAIL_LENGTH = 50
# More than any work counts, and what a number in JSON holds exactly.
MAX_COUNT = 2**53


class WorkPartError(ValueError):
    """A part of a work, or of an author, that is not what ``Work`` and ``Author`` hold.

    ``part`` names it in a word of this module (``title``, ``doi``, ``author.name``), and the message is a rule of
    this module: neither holds the text that was refused, so both can be logged.
    """

    def __init__(self, part: str, rule: str) -> None:
        super().__init__(rule)
        self.part = part


class WorkSort(StrEnum):
    """The order of a search's works. Each index has its own words for these, and one of them has none."""

    RELEVANCE = "relevance"
    NEWEST = "newest"
    MOST_CITED = "most_cited"


class WorkType(StrEnum):
    """What kind of work it is. Each index has kinds of its own; what fits none of these is ``other``."""

    ARTICLE = "article"
    PREPRINT = "preprint"
    BOOK = "book"
    CHAPTER = "chapter"
    DATASET = "dataset"
    THESIS = "thesis"
    OTHER = "other"


def normalize_query(text: str) -> str:
    """``text`` as it is searched: without the characters that hide or reorder text (``kernel.text.visible``),
    composed (NFC), each run of whitespace one space. "" where nothing of it can be seen (``shows_something``)."""
    query = " ".join(unicodedata.normalize("NFC", visible(text)).split())
    return query if shows_something(query) else ""


@dataclass(frozen=True, slots=True)
class WorkSearch:
    """What to search for. Once made it is valid: the query is normalized and counted, the years are in order.

    Its repr leaves out the query, which says what a person is interested in (SCH-06).
    """

    query: str = field(repr=False)
    count: int = DEFAULT_RESULTS
    year_from: int | None = None
    year_to: int | None = None
    # Only works that can be read for free, at an address the index names.
    open_access: bool = False
    sort: WorkSort = WorkSort.RELEVANCE
    # Whether the mock may repeat the query in the works it makes up: the page's route says yes. Off otherwise, since a
    # caller whose results a model reads must not get back a text the model wrote (AST-05).
    echo_query: bool = False

    def __post_init__(self) -> None:
        query = normalize_query(self.query) if len(self.query) <= MAX_RAW_QUERY_LENGTH else ""
        if not 1 <= len(query) <= MAX_QUERY_LENGTH:
            raise InvalidRequestError(f"A query has 1 to {MAX_QUERY_LENGTH} characters.")
        if type(self.count) is not int or not 1 <= self.count <= MAX_RESULTS:
            raise InvalidRequestError(f"Ask for 1 to {MAX_RESULTS} works.")
        for year in (self.year_from, self.year_to):
            if year is not None and (type(year) is not int or not MIN_YEAR <= year <= MAX_YEAR):
                raise InvalidRequestError(f"A year is a number from {MIN_YEAR} to {MAX_YEAR}.")
        if self.year_from is not None and self.year_to is not None and self.year_from > self.year_to:
            raise InvalidRequestError("The first year of a search is not after its last year.")
        try:
            sort = WorkSort(self.sort)
        except ValueError:
            raise InvalidRequestError("The order of a search is relevance, newest or most_cited.") from None
        object.__setattr__(self, "query", query)
        object.__setattr__(self, "sort", sort)


# -- Dates ---------------------------------------------------------------------------------------------------------

_DATE = re.compile(r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?+)?+")
_MAX_DATE_LENGTH = 10


def partial_date(year: object, month: object = None, day: object = None) -> str | None:
    """The date made of the parts an index names, as far as they are a date: ``2021``, ``2021-03`` or ``2021-03-09``.

    Many works are dated by their year alone, or by a month. A part that is no number of the calendar ends the date
    before it, and a year outside ``MIN_YEAR`` to ``MAX_YEAR`` is no date: a date is never guessed.
    """
    if type(year) is not int or not MIN_YEAR <= year <= MAX_YEAR:
        return None
    if type(month) is not int or not 1 <= month <= 12:
        return f"{year:04d}"
    if type(day) is not int or not 1 <= day <= 31:
        return f"{year:04d}-{month:02d}"
    try:
        datetime.date(year, month, day)
    except ValueError:  # the 30th of February
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"


def read_date(value: object) -> str | None:
    """The date written as ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``, as far as it is one, or ``None``."""
    if not isinstance(value, str) or len(value) > _MAX_DATE_LENGTH:
        return None
    written = _DATE.fullmatch(value)
    if written is None:
        return None
    year, month, day = (int(part) if part else None for part in written.groups())
    return partial_date(year, month, day)


# -- Authors -------------------------------------------------------------------------------------------------------

_ORCID = re.compile(r"(?:https?://orcid\.org/)?+([0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx])")
_MAX_RAW_ORCID_LENGTH = 64


def read_orcid(value: object) -> str | None:
    """The ORCID iD an index names, as its sixteen characters in groups of four, or ``None`` when its last character,
    a check of the others (ISO 7064, 11-2), does not fit."""
    if not isinstance(value, str) or len(value) > _MAX_RAW_ORCID_LENGTH:
        return None
    written = _ORCID.fullmatch(value.strip())
    if written is None:
        return None
    orcid = written[1].upper()
    total = 0
    for digit in orcid.replace("-", "")[:-1]:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    return orcid if orcid[-1] == ("X" if check == 10 else str(check)) else None


type _Text = Callable[[object, int], str]


@dataclass(frozen=True, slots=True)
class Author:
    """Somebody, or some organization, that a work names as its author.

    ``family`` and ``given`` are set only where the index names them apart. A name that came as one string stays one,
    ``name`` alone: no rule says where the name of a person of any country divides, or that it is a person's.
    """

    name: str
    family: str = ""
    given: str = ""
    suffix: str = ""
    orcid: str | None = None

    def __post_init__(self) -> None:
        parts = (
            ("name", self.name, MAX_NAME_LENGTH),
            ("family", self.family, MAX_NAME_LENGTH),
            ("given", self.given, MAX_NAME_LENGTH),
            ("suffix", self.suffix, MAX_SUFFIX_LENGTH),
        )
        for part, value, limit in parts:
            if not isinstance(value, str) or one_line(value, limit) != value:
                raise WorkPartError(f"author.{part}", f"an author's {part} is one line of at most {limit} characters")
        if not self.name or ((self.given or self.suffix) and not self.family):
            rule = "an author has a name, and a given name or a suffix only beside a family name"
            raise WorkPartError("author.parts", rule)
        if self.orcid is not None and read_orcid(self.orcid) != self.orcid:
            rule = "an author's ORCID iD is sixteen characters in groups of four, with its check"
            raise WorkPartError("author.orcid", rule)

    @classmethod
    def from_index(
        cls,
        *,
        name: object = None,
        family: object = None,
        given: object = None,
        suffix: object = None,
        orcid: object = None,
        text: _Text = plain_text,
    ) -> Author | None:
        """The author made of what an index sent, cleaned, or ``None`` when it sent no name. Raises nothing."""
        family_name = text(family, MAX_NAME_LENGTH)
        if not family_name:
            whole = text(name, MAX_NAME_LENGTH) or text(given, MAX_NAME_LENGTH)
            return cls(name=whole, orcid=read_orcid(orcid)) if whole else None
        given_name, name_suffix = text(given, MAX_NAME_LENGTH), text(suffix, MAX_SUFFIX_LENGTH)
        whole = settled(" ".join(part for part in (given_name, family_name, name_suffix) if part), MAX_NAME_LENGTH)
        if not whole:
            return None
        return cls(name=whole, family=family_name, given=given_name, suffix=name_suffix, orcid=read_orcid(orcid))

    @classmethod
    def from_caller(
        cls,
        *,
        name: object = None,
        family: object = None,
        given: object = None,
        suffix: object = None,
        orcid: object = None,
    ) -> Author | None:
        """The author a caller repeats from an earlier answer: text that is bounded again, and no markup."""
        return cls.from_index(name=name, family=family, given=given, suffix=suffix, orcid=orcid, text=as_text)


@dataclass(frozen=True, slots=True)
class Byline:
    """The authors of a work, bounded (SCH-04): the first ``MAX_AUTHORS``, how many more it has, and the last of
    those where the index names it. A citation style that names the first authors and the last needs that one."""

    authors: tuple[Author, ...] = ()
    left_out: int = 0
    last: Author | None = None

    @classmethod
    def of(
        cls,
        records: object,
        read: Callable[[object], Author | None],
        *,
        total: object = None,
        complete: bool = True,
    ) -> Byline:
        """The byline of the authors an index lists, each read by ``read``. Only those that are kept are read: a work
        can have thousands.

        ``total`` is how many the index says the work has, where it says so, and ``complete`` whether ``records``
        ends with the work's last author (an index may list only the first of them). What is no list names nobody.
        """
        if not isinstance(records, list | tuple):
            return cls()
        named = len(records)
        count = total if type(total) is int and named <= total <= MAX_COUNT else named
        left_out = count - min(named, MAX_AUTHORS)
        authors = tuple(author for author in map(read, records[:MAX_AUTHORS]) if author is not None)
        last = read(records[-1]) if named > MAX_AUTHORS and complete and count == named else None
        return cls(authors=authors, left_out=left_out, last=last)


# -- Works ---------------------------------------------------------------------------------------------------------

# What separates the first page of a range from its last: a hyphen, one of the dashes or a minus, with or without
# spaces around it.
_PAGE_RANGE = re.compile(r"\s*+[-\u2010-\u2015\u2212]\s*+")


def page_range(first: str, last: str = "") -> str:
    """The pages of a work in one spelling: ``379-423`` for a range, whatever dash and spaces the index wrote and
    whether it gave the two apart, and anything else (one page, an article's number) as it is."""
    if last and last != first:
        first = f"{first}-{last}" if first else last
    ends = _PAGE_RANGE.split(first)
    return "-".join(ends) if len(ends) == 2 and all(ends) else first


@dataclass(frozen=True, slots=True)
class Work:
    """One scholarly work, in the shape every index's answer is brought to. An adapter makes it with ``from_index``,
    which cleans what the index sent; ``from_caller`` takes back a work that an earlier answer gave.

    ``authors`` holds at most ``MAX_AUTHORS``, ``authors_left_out`` says how many more the work has, and
    ``last_author`` is the last of those where the index names it. ``published`` is ``YYYY``, ``YYYY-MM`` or
    ``YYYY-MM-DD``, as exact as the index is, and ``year`` its year. ``retracted`` is ``True`` where the index marks
    the work as retracted, withdrawn or removed, and ``None`` where it does not say. ``url`` is where the work is: its
    DOI's address when it has one. ``open_access_url`` is where it can be read for free, when the index names such a
    place.
    """

    id: str
    doi: str | None = None
    title: str = ""
    authors: tuple[Author, ...] = ()
    authors_left_out: int = 0
    last_author: Author | None = None
    year: int | None = None
    published: str | None = None
    venue: str = ""
    type: WorkType = WorkType.OTHER
    abstract: str = ""
    url: str | None = None
    open_access_url: str | None = None
    cited_by: int | None = None
    retracted: bool | None = None
    volume: str = ""
    issue: str = ""
    pages: str = ""
    publisher: str = ""

    def __post_init__(self) -> None:
        lines = (
            ("id", self.id, MAX_ID_LENGTH),
            ("title", self.title, MAX_TITLE_LENGTH),
            ("venue", self.venue, MAX_VENUE_LENGTH),
            ("abstract", self.abstract, MAX_ABSTRACT_LENGTH),
            ("volume", self.volume, MAX_DETAIL_LENGTH),
            ("issue", self.issue, MAX_DETAIL_LENGTH),
            ("pages", self.pages, MAX_DETAIL_LENGTH),
            ("publisher", self.publisher, MAX_PUBLISHER_LENGTH),
        )
        for part, value, limit in lines:
            if not isinstance(value, str) or one_line(value, limit) != value:
                raise WorkPartError(part, f"a work's {part} is one line of at most {limit} characters")
        if not self.id:
            raise WorkPartError("id", "a work has an id")
        if self.doi is not None and not (isinstance(self.doi, str) and is_doi(self.doi)):
            raise WorkPartError("doi", "a work's DOI is in its one form")
        for part, address in (("url", self.url), ("open_access_url", self.open_access_url)):
            if address is not None and not (isinstance(address, str) and web_address(address) == address):
                rule = "a work's address is http(s) with a host and no credentials, in its one form"
                raise WorkPartError(part, rule)
        if (
            not isinstance(self.authors, tuple)
            or len(self.authors) > MAX_AUTHORS
            or not all(isinstance(author, Author) for author in self.authors)
            or _count(self.authors_left_out) is None
        ):
            rule = f"a work names at most {MAX_AUTHORS} authors, and says how many it leaves out"
            raise WorkPartError("authors", rule)
        if self.last_author is not None and not (isinstance(self.last_author, Author) and self.authors_left_out):
            rule = "a work names its last author apart only when it leaves authors out"
            raise WorkPartError("last_author", rule)
        if (self.published is None) != (self.year is None) or (
            self.published is not None
            and (read_date(self.published) != self.published or int(self.published[:4]) != self.year)
        ):
            raise WorkPartError(
                "published", "a work's date is YYYY, YYYY-MM or YYYY-MM-DD, and its year is that date's"
            )
        if self.cited_by is not None and _count(self.cited_by) is None:
            raise WorkPartError("cited_by", "a work is cited zero times or more")
        if self.retracted is not None and not isinstance(self.retracted, bool):
            raise WorkPartError("retracted", "a work is retracted, is not, or its index does not say")
        if not isinstance(self.type, WorkType):
            raise WorkPartError("type", "a work's type is one of the seven kinds")

    @classmethod
    def from_index(
        cls,
        *,
        id: object,
        doi: object = None,
        title: object = None,
        byline: Byline | None = None,
        year: object = None,
        published: object = None,
        venue: object = None,
        type: WorkType = WorkType.OTHER,
        abstract: object = None,
        url: object = None,
        open_access_url: object = None,
        cited_by: object = None,
        retracted: object = None,
        volume: object = None,
        issue: object = None,
        pages: object = None,
        last_page: object = None,
        publisher: object = None,
        text: _Text = plain_text,
    ) -> Work | None:
        """The work made of what an index sent, cleaned, or ``None`` when it has no id to tell it from another.

        What does not fit is left out, not guessed at: an address that cannot be shown, a DOI that is none, a date
        that is no date, a count below zero, a kind that is none of the seven, authors that are none. Raises
        nothing, whatever it is given: one record of a stranger must not fail the search it came in.
        """
        identity = as_text(id, MAX_ID_LENGTH)
        if not identity:
            return None
        listed = byline.authors if isinstance(byline, Byline) and isinstance(byline.authors, tuple) else ()
        left_out = (_count(byline.left_out) or 0) if isinstance(byline, Byline) else 0
        last = byline.last if isinstance(byline, Byline) and left_out and isinstance(byline.last, Author) else None
        name = doi_or_none(doi)
        date = read_date(published) or partial_date(year)
        return cls(
            id=identity,
            doi=name,
            title=text(title, MAX_TITLE_LENGTH),
            authors=tuple(author for author in listed[:MAX_AUTHORS] if isinstance(author, Author)),
            authors_left_out=left_out,
            last_author=last,
            year=int(date[:4]) if date else None,
            published=date,
            venue=text(venue, MAX_VENUE_LENGTH),
            type=type if isinstance(type, WorkType) else WorkType.OTHER,
            abstract=text(abstract, MAX_ABSTRACT_LENGTH),
            url=doi_address(name) if name else _address(url),
            open_access_url=_address(open_access_url),
            cited_by=_count(cited_by),
            retracted=retracted if isinstance(retracted, bool) else None,
            volume=_detail(volume, text),
            issue=_detail(issue, text),
            pages=settled(page_range(_detail(pages, text), _detail(last_page, text)), MAX_DETAIL_LENGTH),
            publisher=text(publisher, MAX_PUBLISHER_LENGTH),
        )

    @classmethod
    def from_caller(
        cls,
        *,
        id: object,
        doi: object = None,
        title: object = None,
        authors: Iterable[Author | None] = (),
        authors_left_out: object = 0,
        last_author: Author | None = None,
        year: object = None,
        published: object = None,
        venue: object = None,
        type: WorkType = WorkType.OTHER,
        abstract: object = None,
        url: object = None,
        open_access_url: object = None,
        cited_by: object = None,
        retracted: object = None,
        volume: object = None,
        issue: object = None,
        pages: object = None,
        publisher: object = None,
    ) -> Work | None:
        """A work a caller repeats from an earlier answer, to have it cited: the same bounds again, since it comes
        from outside like any other input, but no markup is looked for in what is text already. Raises nothing."""
        listed = islice(authors, MAX_AUTHORS) if isinstance(authors, Iterable) else ()
        byline = Byline(
            authors=tuple(author for author in listed if isinstance(author, Author)),
            left_out=_count(authors_left_out) or 0,
            last=last_author,
        )
        return cls.from_index(
            id=id,
            doi=doi,
            title=title,
            byline=byline,
            year=year,
            published=published,
            venue=venue,
            type=type,
            abstract=abstract,
            url=url,
            open_access_url=open_access_url,
            cited_by=cited_by,
            retracted=retracted,
            volume=volume,
            issue=issue,
            pages=pages,
            publisher=publisher,
            text=as_text,
        )


def _address(value: object) -> str | None:
    """``value`` as an address in the kernel's one form, or ``None``: also for one that the kernel, asked again,
    would write differently, which a work would refuse."""
    address = web_address(value) if isinstance(value, str) else None
    return address if address is not None and web_address(address) == address else None


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= MAX_COUNT else None


def _detail(value: object, text: _Text) -> str:
    """A volume, an issue or a page, which an index gives as text or as a number: one that counts something."""
    return text(str(value) if _count(value) is not None else value, MAX_DETAIL_LENGTH)


def sorted_works(works: Iterable[Work], sort: WorkSort) -> tuple[Work, ...]:
    """``works`` in the order ``sort`` names, for an index that has no such order of its own: the newest first, or
    the most cited first. A work without a date, or without a count, comes last; equal ones keep their order, which
    is the index's (its relevance)."""
    if sort is WorkSort.NEWEST:
        return tuple(sorted(works, key=lambda work: work.published or "", reverse=True))
    if sort is WorkSort.MOST_CITED:
        return tuple(sorted(works, key=lambda work: -1 if work.cited_by is None else work.cited_by, reverse=True))
    return tuple(works)


def filter_works(works: Iterable[Work], search: WorkSearch) -> tuple[Work, ...]:
    """The works ``search`` asks for among those an index returned: within its years, free to read where it asks for
    that (an index may lack a filter, or apply it loosely), each work once, and no more than ``count``.

    Two works are one when they have the same DOI or the same id; the first of them stays. With a year asked for, a
    work whose year is not known is left out: nothing says that it fits.
    """
    kept: list[Work] = []
    dois: set[str] = set()
    ids: set[str] = set()
    for work in works:
        if search.open_access and work.open_access_url is None:
            continue
        if (search.year_from is not None or search.year_to is not None) and not (
            work.year is not None
            and (search.year_from is None or work.year >= search.year_from)
            and (search.year_to is None or work.year <= search.year_to)
        ):
            continue
        if work.id in ids or (work.doi is not None and work.doi in dois):
            continue
        ids.add(work.id)
        if work.doi is not None:
            dois.add(work.doi)
        kept.append(work)
        if len(kept) == search.count:
            break
    return tuple(kept)
