"""Citations (SCH-05): works written in the formats reference managers read (BibTeX, RIS, CSL-JSON) and in one style a
person reads (APA 7). Pure functions of ``Work``: nothing is looked up, and nothing is guessed.

Each format gives some characters a meaning, and a title or a name can hold any of them: every writer escapes its own,
or has a place where they cannot be read as its own. A name is written in parts ("Family, Given") only where the work
names them apart; a name that came as one string is written as that string, in the way each format keeps a string
whole.

What each writer follows (each page read on 2026-12-25):

- BibTeX: https://www.bibtex.org/Format/ (the entry types and their fields, a name as ``von Last, Jr, First``,
  ``and others``, a second pair of braces around a name that is no person's, pages with a double dash) and
  https://www.bibtex.org/SpecialSymbols/ (the characters to escape, braces that balance even when escaped, a DOI
  and an address written as they are, and what a group that starts with a backslash does to capitals).
- RIS: https://en.wikipedia.org/wiki/RIS_(file_format) (``TY`` first, ``ER`` last, one tag a line, lines ended by a
  carriage return and a line feed) and the format's specification of 2001 as the Internet Archive keeps it,
  http://www.refman.com/support/risformat_tags_02.asp (a name as ``Lastname, Firstname, Suffix`` of at most 255
  characters) and risformat_tags_03.asp (a date as ``YYYY/MM/DD/other``, whose slashes are not optional).
- CSL-JSON: https://resource.citationstyles.org/schema/v1.0/input/json/csl-data.json, the schema of the input of
  citation processors.
- APA 7: the pages of the Purdue Online Writing Lab on the seventh edition's reference list,
  https://owl.purdue.edu/owl/research_and_citation/apa_style/apa_formatting_and_style_guide/ (authors, articles in
  periodicals, books, electronic sources). The manual's own site refuses programs.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from enum import StrEnum

from app.kernel.errors import InvalidRequestError
from app.modules.scholar.domain.doi import doi_address
from app.modules.scholar.domain.works import Author, Work, WorkType

MAX_CITED_WORKS = 50
# The most characters one answer holds: several times what fifty works with every author they can name come to. An
# escape is many times as long as the character it stands for, so a text made only of such characters grows past it.
MAX_CITATIONS_LENGTH = 1_000_000


class CitationStyle(StrEnum):
    BIBTEX = "bibtex"
    RIS = "ris"
    CSL_JSON = "csl-json"
    APA = "apa"


# What a file of each style is served and saved as.
MEDIA_TYPES = {
    CitationStyle.BIBTEX: "application/x-bibtex",
    CitationStyle.RIS: "application/x-research-info-systems",
    CitationStyle.CSL_JSON: "application/vnd.citationstyles.csl+json",
    CitationStyle.APA: "text/plain",
}


def citations(works: Sequence[Work], style: CitationStyle) -> str:
    """``works`` cited in ``style``, in the order given: one text, ready to save as a file or to paste.

    Raises ``InvalidRequestError`` for no work, more than ``MAX_CITED_WORKS``, a style that is none of the four, or
    works whose citations come to more than ``MAX_CITATIONS_LENGTH`` characters: the writing stops there.
    """
    if not 1 <= len(works) <= MAX_CITED_WORKS:
        raise InvalidRequestError(f"Give 1 to {MAX_CITED_WORKS} works to cite.")
    try:
        write = _WRITERS[CitationStyle(style)]
    except ValueError:
        raise InvalidRequestError("A citation style is bibtex, ris, csl-json or apa.") from None
    pieces: list[str] = []
    length = 0
    for piece in write(works):
        length += len(piece)
        if length > MAX_CITATIONS_LENGTH:
            raise InvalidRequestError("These works are too long to cite at once: cite fewer of them.")
        pieces.append(piece)
    return "".join(pieces)


# -- Keys ----------------------------------------------------------------------------------------------------------

_MAX_KEY_PART = 30
# How much of a name or a word is read for a key: decomposing it is the costly step, and a key needs little of it.
_KEY_READ = 120
# Letters of the Latin script that are no letter with an accent, so that decomposing them leaves them as they are.
_KEY_LETTERS = str.maketrans(
    {
        "\u00df": "ss",
        "\u00e6": "ae",
        "\u0153": "oe",
        "\u00f8": "o",
        "\u0111": "d",
        "\u00f0": "d",
        "\u00fe": "th",
        "\u0142": "l",
        "\u0131": "i",
    }
)
_NOT_KEY = re.compile(r"[^a-z0-9]++")


def _ascii(text: str) -> str:
    """The ASCII letters and digits of ``text``, in lower case, a letter with an accent as the letter under it."""
    lowered = text[:_KEY_READ].lower().translate(_KEY_LETTERS)
    return _NOT_KEY.sub("", unicodedata.normalize("NFKD", lowered))[:_MAX_KEY_PART]


def _key(work: Work) -> str:
    """The first author's family name, the year and the first word of the title, as BibTeX keys usually are. For a
    name that came as one string its last word stands in for the family name: a key is a label, and no reader takes
    it for more."""
    name = ""
    if work.authors:
        first = work.authors[0]
        name = _ascii(first.family) or next((word for word in map(_ascii, reversed(first.name.split())) if word), "")
    word = next((word for word in map(_ascii, work.title.split()) if word), "")
    return f"{name or 'anon'}{work.year or 'nd'}{word}"


def citation_keys(works: Sequence[Work]) -> tuple[str, ...]:
    """A key for each of ``works``, in ASCII, and unique among them: the second work that would get a key gets it
    with ``-2`` after it, the third with ``-3``."""
    taken: set[str] = set()
    keys: list[str] = []
    for work in works:
        base = key = _key(work)
        number = 1
        while key in taken:
            number += 1
            key = f"{base}-{number}"
        taken.add(key)
        keys.append(key)
    return tuple(keys)


def _pages(work: Work) -> tuple[str, str]:
    """The first and the last page of ``work``; the last is empty for one page or an article's number."""
    first, dash, last = work.pages.partition("-")
    return (first, last) if dash and first and last and "-" not in last else (work.pages, "")


def _named(work: Work) -> tuple[Author, ...]:
    """The authors a citation can name: those the work holds, and its last where it leaves some out."""
    return (*work.authors, work.last_author) if work.last_author else work.authors


# -- BibTeX --------------------------------------------------------------------------------------------------------

_BIBTEX_TYPES = {WorkType.ARTICLE: "article", WorkType.BOOK: "book", WorkType.CHAPTER: "incollection"}
# Where the venue of a work goes; a book has none.
_BIBTEX_VENUE = {"article": "journal", "incollection": "booktitle", "misc": "howpublished"}
# The characters TeX gives a meaning to, each as the command that prints it. A brace is written as a command, not as
# "\{": BibTeX counts every brace, whatever stands before it, and one without its partner would end the entry early.
_TEX = str.maketrans(
    {
        "\\": r"\textbackslash{}",
        "{": r"\textbraceleft{}",
        "}": r"\textbraceright{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "^": r"\textasciicircum{}",
        "~": r"\textasciitilde{}",
        "<": r"\textless{}",
        ">": r"\textgreater{}",
        "|": r"\textbar{}",
    }
)
# The word that separates two names of a list, in any case, with space on both sides.
_AND = re.compile(r"(?:^|\s)and(?:\s|$)", re.IGNORECASE)
# What cannot stand in a field that is written as it is, since BibTeX or TeX reads it before any command does: a
# brace, which BibTeX counts; a backslash; and two carets, which TeX reads as the character they spell wherever "^" has
# its usual category ("^^5c" is a backslash, "^^7b" a brace, and so is "^^^^005c" to XeTeX and LuaTeX).
_NOT_AS_IT_IS = re.compile(r"[{}\\]|\^\^")


def _tex(text: str) -> str:
    return text.translate(_TEX)


def _whole(text: str) -> str:
    """``text``, escaped, in the braces that keep it as it is: BibTeX reads no name, no "and" and no capital to
    lower inside them. A group that starts with a backslash is the exception, in which BibTeX lowers the letters:
    an empty group stands before it."""
    escaped = _tex(text)
    return f"{{{{}}{escaped}}}" if escaped.startswith("\\") else f"{{{escaped}}}"


def _bibtex_part(part: str) -> str:
    """A part of a name, in braces where BibTeX would read a comma or an "and" in it as its own."""
    return _whole(part) if "," in part or _AND.search(part) else _tex(part)


def _bibtex_name(author: Author) -> str:
    """``von Last, First`` or ``von Last, Jr, First`` where the parts are known, and the name in braces, which
    BibTeX then takes whole, where they are not."""
    if not (author.family and author.given):
        return _whole(author.name)
    parts = (author.family, author.suffix, author.given) if author.suffix else (author.family, author.given)
    return ", ".join(map(_bibtex_part, parts))


def _bibtex_entry(key: str, work: Work) -> str:
    kind = _BIBTEX_TYPES.get(work.type, "misc")
    names = " and ".join(map(_bibtex_name, work.authors))
    first, last = _pages(work)
    # A DOI goes into the file as it is: "%", "#", "_", "&", "$", "~" and a single "^" are written unescaped, which
    # is how reference managers write a DOI and what the styles that print and link it expect (they read it
    # character by character; escaped, it would be printed and linked with its backslashes). A DOI with what
    # cannot stand there (``_NOT_AS_IT_IS``) is given as its address instead, where those are escapes.
    plain_doi = work.doi if work.doi and not _NOT_AS_IT_IS.search(work.doi) else None
    fields = (
        ("author", f"{names} and others" if names and work.authors_left_out else names),
        # The second pair of braces keeps the capitals of the title as they are: a style would lower them.
        ("title", _whole(work.title) if work.title else ""),
        (_BIBTEX_VENUE.get(kind, ""), _tex(work.venue)),
        ("year", str(work.year) if work.year else ""),
        ("volume", _tex(work.volume)),
        ("number", _tex(work.issue)),
        ("pages", f"{_tex(first)}--{_tex(last)}" if last else _tex(first)),
        ("publisher", _tex(work.publisher)),
        ("doi", plain_doi or ""),
        ("url", "" if plain_doi else (work.url or "")),
    )
    lines = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields if name and value)
    return f"@{kind}{{{key},\n{lines}\n}}" if lines else f"@{kind}{{{key},\n}}"


def _bibtex(works: Sequence[Work]) -> Iterator[str]:
    """One entry for each work, an empty line between two."""
    for number, (key, work) in enumerate(zip(citation_keys(works), works, strict=True)):
        yield ("\n" if number else "") + _bibtex_entry(key, work) + "\n"


# -- RIS -----------------------------------------------------------------------------------------------------------

_RIS_TYPES = {
    WorkType.ARTICLE: "JOUR",
    WorkType.BOOK: "BOOK",
    WorkType.CHAPTER: "CHAP",
    WorkType.DATASET: "DATA",
    WorkType.THESIS: "THES",
}
_RIS_NAME_LENGTH = 255


def _ris_name(author: Author) -> str:
    """``Last, First, Suffix`` where the parts are known, and the name as it is where they are not. RIS has no way
    to escape a comma, so one inside a part, which would move what follows it to the next part, becomes a space."""
    if not (author.family and author.given):
        return author.name[:_RIS_NAME_LENGTH]
    parts = (author.family, author.given, author.suffix) if author.suffix else (author.family, author.given)
    return ", ".join(" ".join(part.replace(",", " ").split()) for part in parts)[:_RIS_NAME_LENGTH]


def _ris_date(published: str | None) -> str:
    """``YYYY/MM/DD/`` or ``YYYY/MM//`` for a date with its month at least: every slash is written, and a part that
    is not known is empty. The year alone is said by ``PY``."""
    parts = (published or "").split("-")
    return "/".join([*parts, ""][:3]) + "/" if len(parts) > 1 else ""


def _ris_record(work: Work) -> list[tuple[str, str]]:
    first, last = _pages(work)
    return [
        ("TY", _RIS_TYPES.get(work.type, "GEN")),
        *(("AU", _ris_name(author)) for author in _named(work)),
        ("PY", f"{work.year:04d}" if work.year else ""),
        ("DA", _ris_date(work.published)),
        ("TI", work.title),
        ("T2", "" if work.type is WorkType.BOOK else work.venue),
        ("VL", work.volume),
        ("IS", work.issue),
        ("SP", first),
        ("EP", last),
        ("PB", work.publisher),
        ("DO", work.doi or ""),
        ("UR", "" if work.doi else (work.url or "")),
    ]


def _ris(works: Sequence[Work]) -> Iterator[str]:
    """Each line is a tag, two spaces, a hyphen, a space and a value, and ends with a carriage return and a line
    feed. A value is one line (``Work``), so nothing in it can begin a line of its own."""
    for work in works:
        record = (*_ris_record(work), ("ER", ""))
        yield "".join(f"{tag}  - {value}\r\n" for tag, value in record if value or tag == "ER")


# -- CSL-JSON ------------------------------------------------------------------------------------------------------

_CSL_TYPES = {
    WorkType.ARTICLE: "article-journal",
    WorkType.PREPRINT: "article",
    WorkType.BOOK: "book",
    WorkType.CHAPTER: "chapter",
    WorkType.DATASET: "dataset",
    WorkType.THESIS: "thesis",
    WorkType.OTHER: "document",
}


def _csl_name(author: Author) -> dict[str, str]:
    if not author.family:
        return {"literal": author.name}
    parts = {"family": author.family, "given": author.given, "suffix": author.suffix}
    return {name: value for name, value in parts.items() if value}


def _csl_item(key: str, work: Work) -> dict[str, object]:
    item: dict[str, object] = {
        "id": key,
        "type": _CSL_TYPES[work.type],
        "title": work.title,
        "author": [_csl_name(author) for author in _named(work)],
        "issued": {"date-parts": [[int(part) for part in work.published.split("-")]]} if work.published else None,
        "container-title": "" if work.type is WorkType.BOOK else work.venue,
        "volume": work.volume,
        "issue": work.issue,
        "page": work.pages,
        "publisher": work.publisher,
        "DOI": work.doi,
        "URL": None if work.doi else work.url,
    }
    return {name: value for name, value in item.items() if value}


def _csl_json(works: Sequence[Work]) -> Iterator[str]:
    """One array of items, written as ``json.dumps`` writes a list with an indent of two. The encoder escapes what
    JSON gives a meaning to, a line's end among it, so every line's end in an item is the encoder's own; the letters
    of other scripts stay as they are."""
    yield "[\n"
    for number, (key, work) in enumerate(zip(citation_keys(works), works, strict=True)):
        item = json.dumps(_csl_item(key, work), ensure_ascii=False, indent=2)
        yield (",\n  " if number else "  ") + item.replace("\n", "\n  ")
    yield "\n]\n"


# -- APA 7 ---------------------------------------------------------------------------------------------------------

_MAX_APA_AUTHORS = 20
_EN_DASH = "\u2013"
_NAME_BREAK = re.compile(r"[\s.]++")


def _initial(part: str) -> str:
    """The initial of a given name. A name in a script without capitals has no initial: it stays whole."""
    first = part[0]
    return part if first.upper() == first.lower() else f"{first.upper()}."


def _initials(given: str) -> str:
    """``Mary Ann`` as ``M. A.``, ``J.K.`` as ``J. K.``, and ``Jean-Paul`` or ``J.-P.`` as ``J.-P.``. A word in small
    letters after one with a capital is a particle (``Ludwig van``), and stays as it is written."""
    initials: list[str] = []
    capital = False  # whether a word before this one began with a capital
    for word in _NAME_BREAK.split(given):
        parts = [part for part in word.split("-") if part]
        if not parts:
            continue
        if capital and len(word) > 1 and word[0].islower():
            initials.append(word)
            continue
        capital = capital or word[0].isupper()
        text = "-".join(map(_initial, parts))
        if word.startswith("-") and initials:  # the second half of "J.-P."
            initials[-1] += f"-{text}"
        else:
            initials.append(text)
    return " ".join(initials)


def _apa_name(author: Author) -> str:
    """``Family, G. G.`` and ``Family, G. G., Jr.`` where the parts are known; the name as it is where they are not,
    as APA writes a group or somebody with a single name."""
    if not author.family:
        return author.name
    return ", ".join(part for part in (author.family, _initials(author.given), author.suffix) if part)


def _apa_authors(work: Work) -> str:
    """Up to twenty authors, the last after an ampersand. More than twenty: the first nineteen, an ellipsis and the
    last, without an ampersand; the same where the work leaves authors out, and nothing after the ellipsis where it
    does not name its last."""
    names = list(map(_apa_name, work.authors))
    if not names:
        return ""
    if len(names) + work.authors_left_out > _MAX_APA_AUTHORS or work.authors_left_out:
        last = work.last_author if work.authors_left_out else work.authors[-1]
        shown = ", ".join(names[: _MAX_APA_AUTHORS - 1])
        return f"{shown}, . . . {_apa_name(last)}" if last else f"{shown}, . . ."
    if len(names) < 3:
        # The comma before the ampersand follows an initial; two names written whole have none.
        inverted = names[0] != work.authors[0].name
        return (", & " if inverted else " & ").join(names)
    return f"{', '.join(names[:-1])}, & {names[-1]}"


def _closed(text: str) -> str:
    """``text`` as an element of a reference, which ends with a full stop: one is added unless it ends with one, or
    with a question or an exclamation mark."""
    return text if not text or text[-1] in ".?!" else f"{text}."


def _apa_source(work: Work) -> str:
    first, last = _pages(work)
    pages = f"{first}{_EN_DASH}{last}" if last else first
    if work.type is WorkType.ARTICLE:
        if not work.venue:
            return ""
        volume = f", {work.volume}" + (f"({work.issue})" if work.issue else "") if work.volume else ""
        return _closed(f"{work.venue}{volume}" + (f", {pages}" if pages else ""))
    if work.type is WorkType.CHAPTER:
        where = f" ({'pp.' if last else 'p.'} {pages})" if pages else ""
        book = f"In {work.venue}{where}." if work.venue else ""
        return " ".join(part for part in (book, _closed(work.publisher)) if part)
    if work.type is WorkType.BOOK:
        return _closed(work.publisher or work.venue)
    return _closed(work.venue or work.publisher)


def _apa_reference(work: Work) -> str:
    """Author. (Date). Title. Source. Address. Without an author the title stands first; without a year the date
    is ``(n.d.)``; the address, the DOI's where there is one, has no full stop after it."""
    authors = _closed(_apa_authors(work))
    date = f"({work.year})." if work.year else "(n.d.)."
    title = work.title or "[No title]"
    title = f"{title} [Data set]." if work.type is WorkType.DATASET else _closed(title)
    address = doi_address(work.doi) if work.doi else (work.url or "")
    lead = (authors, date, title) if authors else (title, date)
    return " ".join(part for part in (*lead, _apa_source(work), address) if part)


def _apa(works: Sequence[Work]) -> Iterator[str]:
    """One reference a line."""
    for number, work in enumerate(works):
        yield ("\n" if number else "") + _apa_reference(work)


_WRITERS: dict[CitationStyle, Callable[[Sequence[Work]], Iterator[str]]] = {
    CitationStyle.BIBTEX: _bibtex,
    CitationStyle.RIS: _ris,
    CitationStyle.CSL_JSON: _csl_json,
    CitationStyle.APA: _apa,
}
