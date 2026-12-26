"""Citations (SCH-05): works written as BibTeX, RIS, CSL-JSON and APA 7.

Each format gives some characters a meaning, and a title or a name can hold any of them. The examples are written by
hand from each format's own description, which the test names; the rest reads every file back the way its format's
readers do, with any text in every field. Every name of a person here is made up.
"""

from __future__ import annotations

import contextlib
import json
import random
import re
import time
from collections.abc import Callable

import pytest

from app.kernel.errors import InvalidRequestError
from app.modules.scholar.domain import (
    MAX_AUTHORS,
    MAX_CITATIONS_LENGTH,
    MAX_CITED_WORKS,
    MAX_DETAIL_LENGTH,
    MAX_NAME_LENGTH,
    MAX_PUBLISHER_LENGTH,
    MAX_SUFFIX_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_VENUE_LENGTH,
    MEDIA_TYPES,
    Author,
    Byline,
    CitationStyle,
    Work,
    WorkType,
    as_text,
    citation_keys,
    citations,
)

EN_DASH = "\u2013"
# Names in scripts other than the Latin one, each of them the words for "made up" or "author" and nobody's name:
# a family name and a given name in Cyrillic, the same in Chinese characters, and one name in Arabic.
CYRILLIC_FAMILY, CYRILLIC_GIVEN = "\u0412\u044b\u0434\u0443\u043c\u043a\u0438\u043d", "\u042f\u043d\u0430"
HAN_FAMILY, HAN_GIVEN = "\u865a\u6784", "\u4f5c\u8005"
ARABIC_NAME = "\u0645\u0624\u0644\u0641 \u062e\u064a\u0627\u0644\u064a"


def person(family: str, given: str = "", suffix: str = "") -> Author:
    """An author whose index names the parts of the name apart."""
    built = Author.from_index(family=family, given=given, suffix=suffix, text=as_text)
    assert built is not None
    return built


def named(name: str) -> Author:
    """An author whose name came as one string: a person of an index that does not divide names, or an organization."""
    built = Author.from_index(name=name, text=as_text)
    assert built is not None
    return built


def work(*authors: Author, left_out: int = 0, last: Author | None = None, **fields: object) -> Work:
    """A work as an adapter makes it, its texts taken as they are (no markup is looked for in them)."""
    byline = Byline(authors=authors, left_out=left_out, last=last)
    built = Work.from_index(**{"id": "W1", "byline": byline, "text": as_text, **fields})  # type: ignore[arg-type]
    assert built is not None, "the work was dropped"
    return built


def example(**fields: object) -> Work:
    """An article with everything a citation can say: two people, one of them with a particle, and an organization."""
    return work(
        person("Quillfeather", "Ada"),
        person("van der Tindle", "Bram"),
        named("Society for Imaginary Research"),
        **{
            "doi": "10.5555/jir.2021.003",
            "title": "A Theory of Imaginary Numbers",
            "published": "2021-03-09",
            "venue": "Journal of Invented Results",
            "type": WorkType.ARTICLE,
            "volume": "12",
            "issue": "3",
            "pages": "379-423",
            "publisher": "Imaginary Press",
            "abstract": "An abstract that no citation repeats.",
            "cited_by": 7,
            "retracted": True,
            **fields,
        },
    )


def numbered(count: int) -> list[Author]:
    return [person(f"Quill{number}", "Ada") for number in range(1, count + 1)]


# Text that means something to one format or another, or to all of them.
HOSTILE = [
    "{",
    "}",
    "}{",
    "{{{",
    "}}}",
    "\\",
    "\\{",
    "a\\",
    "\\\\",
    "100% of $5 & #1 a_b x^2 ~ <i> |",
    "\\textbf{bold} \\end{document}",
    "{\\'e}",
    "} @article{evil, title = {x",
    "\"quoted\" and 'single'",
    "a, b and c",
    "and",
    "AND others",
    "@comment{",
    "ER  - ",
    "TY  - JOUR",
    "a  - b",
    '"}], "injected": [{"',
    "</script><script>alert(1)</script>",
    "\u2028line\u2029",
    "caf\u00e9 \u6f22\u5b57 \U0001f600",
    "=",
    "#",
    "%",
]


def hostile_work(text: str) -> Work:
    """A work with ``text`` wherever a work holds text."""
    return work(
        person(text, text, text[:MAX_SUFFIX_LENGTH]),
        named(text),
        person(text),
        title=text,
        venue=text,
        volume=text,
        issue=text,
        pages=text,
        publisher=text,
        year=2020,
        type=WorkType.CHAPTER,
        url='https://example.com/a{b}c\\d"e',
    )


class TestKeys:
    """The plan: "keys ASCII and unique within one answer (first author's family name, year, first word of the
    title)"."""

    def test_a_key_is_the_family_name_the_year_and_the_first_word_of_the_title(self) -> None:
        assert citation_keys([example()]) == ("quillfeather2021a",)
        assert citation_keys([work(person("Marrowby", "Cleo"), title="Invented Results", year=1999)]) == (
            "marrowby1999invented",
        )

    @pytest.mark.parametrize(
        ("family", "key"),
        [
            ("\u00c7a\u011flar", "caglar"),
            ("\u00d8ster", "oster"),
            ("Stra\u00dfe", "strasse"),
            ("\u0141ukasz", "lukasz"),
            ("\u00de\u00f3r", "thor"),
            ("\u00c6sir", "aesir"),
            ("D'Arcy-Smythe", "darcysmythe"),
            ("van der Tindle", "vandertindle"),
            ("O\u2019Quill", "oquill"),
        ],
    )
    def test_a_letter_with_an_accent_is_the_letter_under_it(self, family: str, key: str) -> None:
        assert citation_keys([work(person(family, "Ada"), year=2020, title="Title")]) == (f"{key}2020title",)

    def test_a_name_that_came_as_one_string_gives_its_last_word(self) -> None:
        assert citation_keys([work(named("Tindlewick Marrowby"), year=2020, title="On Keys")]) == ("marrowby2020on",)
        assert citation_keys([work(named("Society for Imaginary Research"), year=2020)]) == ("research2020",)

    def test_what_is_missing_has_a_word_of_its_own(self) -> None:
        """The brief's cases "no author" and "no year"."""
        assert citation_keys([work(title="Untitled Thoughts")]) == ("anonnduntitled",)
        assert citation_keys([work(person("Quillfeather", "Ada"))]) == ("quillfeathernd",)
        assert citation_keys([work()]) == ("anonnd",)

    def test_other_scripts_leave_only_what_is_ascii(self) -> None:
        """The brief's case "non-Latin scripts": a key is ASCII whatever the name is."""
        works = [
            work(person(HAN_FAMILY, HAN_GIVEN), year=2020, title="\u865a\u6784\u7684\u6807\u9898"),
            work(person(CYRILLIC_FAMILY, CYRILLIC_GIVEN), year=2021, title="Notes"),
            work(named(ARABIC_NAME), title="\u0661\u0662 12 Trials"),
        ]
        assert citation_keys(works) == ("anon2020", "anon2021notes", "anonnd12")

    def test_the_first_word_with_a_letter_or_a_digit_is_the_title_s(self) -> None:
        assert citation_keys([work(title="\u2014 \u201cQuoted\u201d Title", year=2020)]) == ("anon2020quoted",)

    def test_a_part_of_a_key_is_bounded(self) -> None:
        key = citation_keys([work(person("Q" * MAX_NAME_LENGTH, "Ada"), year=2020, title="W" * MAX_TITLE_LENGTH)])[0]
        assert key == "q" * 30 + "2020" + "w" * 30

    def test_two_works_with_the_same_key_get_two_keys(self) -> None:
        """The brief's case "two works same key"."""
        other = work(person("Marrowby", "Cleo"), year=2020, title="Other")
        keys = citation_keys([example(), other, example(id="W2"), example(id="W3")])
        assert keys == ("quillfeather2021a", "marrowby2020other", "quillfeather2021a-2", "quillfeather2021a-3")

    @pytest.mark.parametrize("text", HOSTILE)
    def test_a_key_is_ascii_whatever_the_work_holds(self, text: str) -> None:
        keys = citation_keys([hostile_work(text), hostile_work(text)])
        assert len(set(keys)) == 2
        for key in keys:
            assert re.fullmatch(r"[a-z0-9]+(?:-[0-9]+)?", key)


# -- BibTeX ----------------------------------------------------------------------------------------------------------

_TEX_COMMANDS = {
    "\\textbackslash{}": "\\",
    "\\textbraceleft{}": "{",
    "\\textbraceright{}": "}",
    "\\textasciicircum{}": "^",
    "\\textasciitilde{}": "~",
    "\\textless{}": "<",
    "\\textgreater{}": ">",
    "\\textbar{}": "|",
    "\\&": "&",
    "\\%": "%",
    "\\$": "$",
    "\\#": "#",
    "\\_": "_",
}
_TEX_COMMAND = re.compile("|".join(map(re.escape, _TEX_COMMANDS)))
# The characters https://www.bibtex.org/SpecialSymbols/ says to escape.
_TEX_SPECIAL = set("#$%&_{}~^\\<>|")


def bibtex_entries(text: str) -> list[tuple[str, str, dict[str, str]]]:
    """The entries of a BibTeX file as (type, key, fields), read the way BibTeX reads it: a field's value ends at the
    brace that closes its first one, and every brace counts, whatever stands before it. Fails on text outside an
    entry and on a field named twice."""
    entries = []
    position = 0
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        assert text[position] == "@", f"text outside an entry: {text[position : position + 40]!r}"
        opened = text.index("{", position)
        comma = text.index(",", opened)
        kind, key = text[position + 1 : opened], text[opened + 1 : comma]
        position = comma + 1
        fields: dict[str, str] = {}
        while True:
            while text[position].isspace():
                position += 1
            if text[position] == "}":
                position += 1
                break
            equals = text.index("=", position)
            name = text[position:equals].strip()
            start = text.index("{", equals)
            assert not text[equals + 1 : start].strip()
            depth, end = 1, start + 1
            while depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            assert name not in fields
            fields[name] = text[start + 1 : end - 1]
            position = end
            while text[position].isspace():
                position += 1
            if text[position] == ",":
                position += 1
        entries.append((kind, key, fields))
    return entries


def bibtex_fields(*works: Work) -> dict[str, str]:
    """The fields of the one entry of ``works``' first."""
    (_, _, fields), *_ = bibtex_entries(citations(works, CitationStyle.BIBTEX))
    return fields


def untex(value: str) -> str:
    """The text that the escaped ``value`` prints, with nothing left in it that TeX gives a meaning to."""
    assert not _TEX_SPECIAL & set(_TEX_COMMAND.sub("", value)), value
    return _TEX_COMMAND.sub(lambda command: _TEX_COMMANDS[command[0]], value)


def unbraced(value: str) -> str:
    """The text inside the braces that keep a title or a name whole."""
    assert value.startswith("{")
    assert value.endswith("}")
    return value[1:-1].removeprefix("{}")


def _depth(text: str) -> int:
    return text.count("{") - text.count("}")


class TestBibtex:
    def test_an_example_written_by_hand(self) -> None:
        """From https://www.bibtex.org/Format/ (read 2026-12-25): an ``@article`` has author, title, journal and
        year, and may have volume, number and pages; names are ``Last, First`` joined by ``and``, a particle in small
        letters stands before the last name, and "a corporate author needs a second pair of braces"; pages are
        "written with a double dash"; a value is in braces; ``doi`` is a field many styles print."""
        assert citations([example()], CitationStyle.BIBTEX) == (
            "@article{quillfeather2021a,\n"
            "  author = {Quillfeather, Ada and van der Tindle, Bram and {Society for Imaginary Research}},\n"
            "  title = {{A Theory of Imaginary Numbers}},\n"
            "  journal = {Journal of Invented Results},\n"
            "  year = {2021},\n"
            "  volume = {12},\n"
            "  number = {3},\n"
            "  pages = {379--423},\n"
            "  publisher = {Imaginary Press},\n"
            "  doi = {10.5555/jir.2021.003}\n"
            "}\n"
        )

    def test_the_example_reads_back_as_one_entry(self) -> None:
        assert bibtex_entries(citations([example()], CitationStyle.BIBTEX)) == [
            (
                "article",
                "quillfeather2021a",
                {
                    "author": "Quillfeather, Ada and van der Tindle, Bram and {Society for Imaginary Research}",
                    "title": "{A Theory of Imaginary Numbers}",
                    "journal": "Journal of Invented Results",
                    "year": "2021",
                    "volume": "12",
                    "number": "3",
                    "pages": "379--423",
                    "publisher": "Imaginary Press",
                    "doi": "10.5555/jir.2021.003",
                },
            )
        ]

    @pytest.mark.parametrize(
        ("kind", "entry", "venue"),
        [
            (WorkType.ARTICLE, "article", "journal"),
            (WorkType.BOOK, "book", None),
            (WorkType.CHAPTER, "incollection", "booktitle"),
            (WorkType.PREPRINT, "misc", "howpublished"),
            (WorkType.DATASET, "misc", "howpublished"),
            (WorkType.THESIS, "misc", "howpublished"),
            (WorkType.OTHER, "misc", "howpublished"),
        ],
    )
    def test_each_kind_of_work_has_its_entry_type(self, kind: WorkType, entry: str, venue: str | None) -> None:
        """The plan: "@article, @book, @incollection, @misc for the rest". The venue is the journal of an article,
        the book of a chapter, and how anything else was published; a book has none."""
        ((written, _, fields),) = bibtex_entries(citations([example(type=kind)], CitationStyle.BIBTEX))
        assert written == entry
        venues = {name for name in ("journal", "booktitle", "howpublished") if name in fields}
        assert venues == ({venue} if venue else set())
        assert fields["publisher"] == "Imaginary Press"

    @pytest.mark.parametrize(
        ("author", "written"),
        [
            (person("Quillfeather", "Ada"), "Quillfeather, Ada"),
            (person("Quillfeather", "Ada Mae"), "Quillfeather, Ada Mae"),
            (person("van der Tindle", "Bram"), "van der Tindle, Bram"),
            (person("de la Marrow", "In\u00e9s"), "de la Marrow, In\u00e9s"),
            (person("Quillfeather", "Ada", "Jr."), "Quillfeather, Jr., Ada"),
            (person("Quillfeather", "Ada", "III"), "Quillfeather, III, Ada"),
            (person("Quillfeather"), "{Quillfeather}"),
            (named("Zorbleth"), "{Zorbleth}"),
            (named("Tindlewick Marrowby"), "{Tindlewick Marrowby}"),
            (named("Marrowby, Tindlewick"), "{Marrowby, Tindlewick}"),
            (
                named("Society for Tests and Trials, Committee on Names"),
                "{Society for Tests and Trials, Committee on Names}",
            ),
            (person("Tindle and Marrow", "Ada"), "{Tindle and Marrow}, Ada"),
            (person("Tindle, Marrow", "Ada"), "{Tindle, Marrow}, Ada"),
            (person("Quillfeather", "And"), "Quillfeather, {And}"),
            (person("Quillfeather", "Ada", "Jr., Esq."), "Quillfeather, {Jr., Esq.}, Ada"),
            (person("Sandy", "Brand"), "Sandy, Brand"),
            (person(CYRILLIC_FAMILY, CYRILLIC_GIVEN), f"{CYRILLIC_FAMILY}, {CYRILLIC_GIVEN}"),
            (person(HAN_FAMILY, HAN_GIVEN), f"{HAN_FAMILY}, {HAN_GIVEN}"),
            (named(ARABIC_NAME), f"{{{ARABIC_NAME}}}"),
            (person("O'Quill & Sons", "A_da"), "O'Quill \\& Sons, A\\_da"),
            (named("_Underscore Collective"), "{{}\\_Underscore Collective}"),
        ],
    )
    def test_a_name_is_written_in_parts_only_where_the_work_names_them_apart(
        self, author: Author, written: str
    ) -> None:
        """The plan: "author as Family, Given and ... where both are known, else the name in braces". The brief's
        cases: particles, suffixes, a single name, an organization, non-Latin scripts. A part that holds a comma or
        the word "and" is in braces, where BibTeX reads neither."""
        assert bibtex_fields(work(author))["author"] == written

    def test_names_are_joined_by_and(self) -> None:
        fields = bibtex_fields(work(person("Quillfeather", "Ada"), named("Zorbleth"), person("Marrowby", "Cleo")))
        assert fields["author"] == "Quillfeather, Ada and {Zorbleth} and Marrowby, Cleo"

    def test_authors_that_are_left_out_are_others(self) -> None:
        """A work can name more authors than are kept: ``and others`` is BibTeX's own word for them."""
        fields = bibtex_fields(work(*numbered(MAX_AUTHORS), left_out=120, last=person("Lastly", "Zed")))
        assert fields["author"].startswith("Quill1, Ada and Quill2, Ada and ")
        assert fields["author"].endswith(" and Quill50, Ada and others")
        assert "Lastly" not in fields["author"]
        assert "others" not in bibtex_fields(work(*numbered(MAX_AUTHORS)))["author"]

    def test_a_work_without_an_author_has_no_author_field(self) -> None:
        """The brief's case "no author"."""
        assert "author" not in bibtex_fields(work(title="Untitled", year=2020))

    def test_every_character_that_tex_gives_a_meaning_to_is_escaped(self) -> None:
        """The plan: "every character BibTeX gives a meaning to escaped". The commands are those of
        https://www.bibtex.org/SpecialSymbols/ (read 2026-12-25); a brace is written as a command with a balanced
        pair, since "in a .bib file, braces must be balanced even when escaped"."""
        fields = bibtex_fields(work(title="100% of $5 & #1 a_b x^2 ~n <i> a|b \\cmd {x}", year=2020))
        assert fields["title"] == (
            "{100\\% of \\$5 \\& \\#1 a\\_b x\\textasciicircum{}2 \\textasciitilde{}n \\textless{}i\\textgreater{} "
            "a\\textbar{}b \\textbackslash{}cmd \\textbraceleft{}x\\textbraceright{}}"
        )

    def test_the_capitals_of_a_title_are_kept(self) -> None:
        """A second pair of braces: "text inside an extra pair of braces is left exactly as written"."""
        assert bibtex_fields(work(title="DNA in Europe", year=2020))["title"] == "{DNA in Europe}"

    def test_a_title_that_starts_with_an_escape_keeps_its_capitals_too(self) -> None:
        """ "BibTeX lowercases the text inside a group that starts with a backslash": an empty group stands first."""
        assert bibtex_fields(work(title="#MeToo in Science", year=2020))["title"] == "{{}\\#MeToo in Science}"
        assert bibtex_fields(work(named("&Co Research")))["author"] == "{{}\\&Co Research}"

    @pytest.mark.parametrize("text", HOSTILE)
    def test_any_text_in_every_field_is_one_entry_that_reads_back(self, text: str) -> None:
        """SCH-05: a title cannot end its entry, start another, or add a field, and what it prints is its text."""
        cited = hostile_work(text)
        ((kind, key, fields),) = bibtex_entries(citations([cited], CitationStyle.BIBTEX))
        assert kind == "incollection"
        assert re.fullmatch(r"[a-z0-9]+", key)
        assert set(fields) == {"author", "title", "booktitle", "year", "volume", "number", "pages", "publisher", "url"}
        assert untex(unbraced(fields["title"])) == cited.title
        for name in ("booktitle", "volume", "number", "publisher"):
            assert untex(fields[name]) == cited.title
        assert fields["year"] == "2020"
        assert not set(fields["url"]) & set("{}\\")

    @pytest.mark.parametrize("text", HOSTILE)
    def test_any_text_in_a_name_is_still_three_names(self, text: str) -> None:
        """A name that holds "and" or a comma is not read as two names or as other parts."""
        author = bibtex_fields(hostile_work(text))["author"]
        depth = 0
        names: list[str] = [""]
        for word in re.split(r"(\s+)", author):
            if not depth and word.lower() == "and" and names[-1].endswith(" "):
                names.append("")
                continue
            depth += word.count("{") - word.count("}")
            names[-1] += word
        assert len(names) == 3
        parted, whole, single = (name.strip() for name in names)
        for name in (whole, single):
            assert untex(unbraced(name)) == as_text(text, MAX_NAME_LENGTH)
        commas = [index for index, character in enumerate(parted) if character == "," and not _depth(parted[:index])]
        assert len(commas) == 2  # family, suffix, given

    def test_a_doi_is_written_as_it_is(self) -> None:
        """ "URLs are the exception: in url fields ... write them exactly as they are" (the same page): styles print
        a DOI with a command that reads it character by character."""
        assert bibtex_fields(work(doi="10.5555/a_b%c#d&e~f^g"))["doi"] == "10.5555/a_b%c#d&e~f^g"
        assert "url" not in bibtex_fields(work(doi="10.5555/a_b"))

    @pytest.mark.parametrize("doi", ["10.5555/a{b", "10.5555/a}b", "10.5555/a\\b", "10.5555/}{"])
    def test_a_doi_that_would_unbalance_the_file_is_given_as_its_address(self, doi: str) -> None:
        fields = bibtex_fields(work(doi=doi))
        assert "doi" not in fields
        assert fields["url"].startswith("https://doi.org/10.5555/")
        assert not set(fields["url"]) & set("{}\\")

    @pytest.mark.parametrize(
        ("doi", "address"),
        [
            ("10.5555/^^5cinput^^7bx^^7d", "https://doi.org/10.5555/%5E%5E5cinput%5E%5E7bx%5E%5E7d"),
            ("10.5555/^^^^005c", "https://doi.org/10.5555/%5E%5E%5E%5E005c"),
            ("10.5555/a^^m", "https://doi.org/10.5555/a%5E%5Em"),
            ("10.5555/^^", "https://doi.org/10.5555/%5E%5E"),
            ("10.5555/a^^^b", "https://doi.org/10.5555/a%5E%5E%5Eb"),
        ],
    )
    def test_a_doi_that_spells_a_character_for_tex_is_given_as_its_address(self, doi: str, address: str) -> None:
        """The review of 49df13c5, finding 3. To TeX, ``^^5c`` is a backslash and ``^^7b`` a brace wherever ``^`` has
        its usual category (and ``^^^^005c`` to XeTeX and LuaTeX), so two carets are the third way to write what a
        DOI's field cannot hold. In the address a caret is an escape."""
        fields = bibtex_fields(work(doi=doi))
        assert "doi" not in fields
        assert fields["url"] == address
        assert "^" not in citations([work(doi=doi)], CitationStyle.BIBTEX)

    @pytest.mark.parametrize("doi", ["10.5555/a^b", "10.5555/^", "10.5555/a^b^c", "10.5555/x^"])
    def test_one_caret_in_a_doi_stays(self, doi: str) -> None:
        """One caret alone spells nothing."""
        fields = bibtex_fields(work(doi=doi))
        assert fields["doi"] == doi
        assert "url" not in fields

    def test_what_stays_as_it_is_in_a_doi_is_what_reference_managers_write_there(self) -> None:
        """The decision of the review: ``%``, ``#``, ``_``, ``&``, ``$`` and ``~`` are written as they are, as the
        reference managers write a DOI and as the styles that link it expect; escaped, they would be printed and
        linked with their backslashes."""
        assert bibtex_fields(work(doi="10.5555/a%b#c_d&e$f~g"))["doi"] == "10.5555/a%b#c_d&e$f~g"

    def test_no_entry_holds_what_tex_reads_before_any_command(self) -> None:
        """The review of 49df13c5, finding 3, for works with any text in every field, their DOI and their address
        included: no entry holds two carets in a row, a brace without its partner, or a backslash that is not one
        of the commands this writer puts there."""
        drawn = random.Random(20261225)
        units = (
            *"^^^{}\\%#_&$~<>|\"abcXYZ019 .,;:()[]/+-=@!?'",
            "^^5c",
            "^^7b",
            "^^7d",
            "^^M",
            "^^^^005c",
            "\\input{",
            "}{",
            "{\\'e}",
            " and ",
            "\u00e9",
            "\u5b57",
        )

        def drawn_text(most: int) -> str:
            return "".join(drawn.choice(units) for _ in range(drawn.randint(0, most)))

        with_doi = with_address = 0
        for _ in range(400):
            authors = (
                Author.from_index(family=drawn_text(8), given=drawn_text(8), suffix=drawn_text(4), text=as_text),
                Author.from_index(name=drawn_text(12), text=as_text),
            )
            cited = work(
                *(author for author in authors if author is not None),
                doi=drawn.choice((None, "10.5555/" + (drawn_text(12).replace(" ", "") or "x"))),
                url=drawn.choice((None, "https://example.com/" + drawn_text(12))),
                title=drawn_text(30),
                venue=drawn_text(20),
                volume=drawn_text(6),
                issue=drawn_text(6),
                pages=drawn_text(6),
                publisher=drawn_text(12),
                year=drawn.choice((None, 2020)),
                type=drawn.choice(tuple(WorkType)),
            )
            written = citations([cited], CitationStyle.BIBTEX)
            ((_, _, fields),) = bibtex_entries(written)  # the entry reads back as one: its braces balance
            assert "^^" not in written, repr(written)
            assert "\\" not in _TEX_COMMAND.sub("", written), repr(written)
            depth = 0
            for character in written:
                depth += {"{": 1, "}": -1}.get(character, 0)
                assert depth >= 0, repr(written)
            assert depth == 0
            if cited.doi and "doi" in fields:
                assert fields["doi"] == cited.doi
                with_doi += 1
            if cited.doi and "doi" not in fields:
                assert fields["url"] == cited.url
                with_address += 1
        assert with_doi > 20  # the draw makes both: a DOI that is written as it is, and one given as its address
        assert with_address > 20

    def test_the_address_is_given_only_without_a_doi(self) -> None:
        assert (
            bibtex_fields(work(url="https://example.com/paper?id=1&x=%7B"))["url"]
            == "https://example.com/paper?id=1&x=%7B"
        )

    @pytest.mark.parametrize(
        ("pages", "written"),
        [
            ("379-423", "379--423"),
            ("379\u2013423", "379--423"),
            ("379 - 423", "379--423"),
            ("e12-e19", "e12--e19"),
            ("17", "17"),
            ("e0123456", "e0123456"),
            ("S1-S2-S3", "S1-S2-S3"),
            ("12, 14-16", "12, 14--16"),
        ],
    )
    def test_a_range_of_pages_has_a_double_dash(self, pages: str, written: str) -> None:
        """The brief's case "page ranges". One page, or an article's number, is written as it is."""
        assert bibtex_fields(work(pages=pages))["pages"] == written

    def test_the_first_and_the_last_page_given_apart_are_one_range(self) -> None:
        assert bibtex_fields(work(pages="379", last_page="423"))["pages"] == "379--423"
        assert bibtex_fields(work(pages="379", last_page="379"))["pages"] == "379"

    def test_a_work_that_says_nothing_is_still_an_entry(self) -> None:
        assert citations([work()], CitationStyle.BIBTEX) == "@misc{anonnd,\n}\n"
        assert bibtex_entries("@misc{anonnd,\n}\n") == [("misc", "anonnd", {})]

    def test_a_title_without_a_year_has_no_year_field(self) -> None:
        """The brief's case "no year"."""
        fields = bibtex_fields(work(person("Quillfeather", "Ada"), title="Undated"))
        assert set(fields) == {"author", "title"}

    def test_entries_are_set_apart_by_an_empty_line_and_the_file_ends_with_a_line_end(self) -> None:
        text = citations([example(), example(id="W2"), work(title="Third", year=2020)], CitationStyle.BIBTEX)
        assert [key for _, key, _ in bibtex_entries(text)] == [
            "quillfeather2021a",
            "quillfeather2021a-2",
            "anon2020third",
        ]
        assert text.count("\n}\n\n@") == 2
        assert text.endswith("\n}\n")
        assert not text.endswith("\n\n")

    def test_letters_of_other_scripts_are_written_as_they_are(self) -> None:
        fields = bibtex_fields(
            work(person(HAN_FAMILY, HAN_GIVEN), title="\u865a\u6784\u7684\u6807\u9898 caf\u00e9", year=2020)
        )
        assert fields["title"] == "{\u865a\u6784\u7684\u6807\u9898 caf\u00e9}"


# -- RIS -------------------------------------------------------------------------------------------------------------

_RIS_TAGS = {"TY", "AU", "PY", "DA", "TI", "T2", "VL", "IS", "SP", "EP", "PB", "DO", "UR", "ER"}


def ris_records(text: str) -> list[list[tuple[str, str]]]:
    """The records of an RIS file as lists of (tag, value), read the way the format says: every line ends with a
    carriage return and a line feed and is a tag, two spaces, a hyphen, a space and a value; a record goes from
    ``TY`` to ``ER``; nothing stands between two records."""
    assert text.endswith("\r\n")
    records: list[list[tuple[str, str]]] = []
    record: list[tuple[str, str]] | None = None
    for line in text.removesuffix("\r\n").split("\r\n"):
        assert not set(line) & set("\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"), repr(line)
        tagged = re.fullmatch(r"([A-Z][A-Z0-9])  - (.*)", line)
        assert tagged, repr(line)
        tag, value = tagged.groups()
        assert tag in _RIS_TAGS
        if record is None:
            assert tag == "TY", repr(line)
            record = []
        else:
            assert tag != "TY", repr(line)
        record.append((tag, value))
        if tag == "ER":
            assert value == ""
            records.append(record)
            record = None
    assert record is None
    return records


def ris_values(cited: Work, tag: str) -> list[str]:
    (record,) = ris_records(citations([cited], CitationStyle.RIS))
    return [value for name, value in record if name == tag]


class TestRis:
    def test_an_example_written_by_hand(self) -> None:
        """From https://en.wikipedia.org/wiki/RIS_(file_format) (read 2026-12-25): a tag is "two letters, two spaces
        and a hyphen", "the lines must end with the ASCII carriage return and line feed characters", ``TY`` "must
        appear first" and ``ER`` last, a name is "last name, first name ... and suffix"; its example of an article
        has AU, PY, TI, T2, SP, EP and VL. From the specification of 2001 (risformat_tags_03.asp, as the Internet
        Archive keeps it, read the same day): a date is ``YYYY/MM/DD/other info``, and "the slashes are not"
        optional."""
        assert citations([example()], CitationStyle.RIS) == (
            "TY  - JOUR\r\n"
            "AU  - Quillfeather, Ada\r\n"
            "AU  - van der Tindle, Bram\r\n"
            "AU  - Society for Imaginary Research\r\n"
            "PY  - 2021\r\n"
            "DA  - 2021/03/09/\r\n"
            "TI  - A Theory of Imaginary Numbers\r\n"
            "T2  - Journal of Invented Results\r\n"
            "VL  - 12\r\n"
            "IS  - 3\r\n"
            "SP  - 379\r\n"
            "EP  - 423\r\n"
            "PB  - Imaginary Press\r\n"
            "DO  - 10.5555/jir.2021.003\r\n"
            "ER  - \r\n"
        )

    @pytest.mark.parametrize(
        ("kind", "written"),
        [
            (WorkType.ARTICLE, "JOUR"),
            (WorkType.BOOK, "BOOK"),
            (WorkType.CHAPTER, "CHAP"),
            (WorkType.DATASET, "DATA"),
            (WorkType.THESIS, "THES"),
            (WorkType.PREPRINT, "GEN"),
            (WorkType.OTHER, "GEN"),
        ],
    )
    def test_each_kind_of_work_has_its_type(self, kind: WorkType, written: str) -> None:
        """The types of the same page's table; what has none of its own is generic."""
        assert ris_values(example(type=kind), "TY") == [written]

    def test_a_book_has_no_secondary_title(self) -> None:
        """The same page: for a whole book the title is ``TI`` alone."""
        assert ris_values(example(type=WorkType.BOOK), "T2") == []
        assert ris_values(example(type=WorkType.CHAPTER), "T2") == ["Journal of Invented Results"]

    @pytest.mark.parametrize(
        ("author", "written"),
        [
            (person("Quillfeather", "Ada"), "Quillfeather, Ada"),
            (person("van der Tindle", "Bram"), "van der Tindle, Bram"),
            (person("de la Marrow", "In\u00e9s"), "de la Marrow, In\u00e9s"),
            (person("Quillfeather", "Ada", "Jr."), "Quillfeather, Ada, Jr."),
            (person("Quillfeather"), "Quillfeather"),
            (named("Zorbleth"), "Zorbleth"),
            (named("Tindlewick Marrowby"), "Tindlewick Marrowby"),
            (named("Society for Imaginary Research"), "Society for Imaginary Research"),
            (person("Tindle, Marrow", "Ada, Mae", "Jr., Esq."), "Tindle Marrow, Ada Mae, Jr. Esq."),
            (person(CYRILLIC_FAMILY, CYRILLIC_GIVEN), f"{CYRILLIC_FAMILY}, {CYRILLIC_GIVEN}"),
            (person(HAN_FAMILY, HAN_GIVEN), f"{HAN_FAMILY}, {HAN_GIVEN}"),
            (named(ARABIC_NAME), ARABIC_NAME),
        ],
    )
    def test_a_name_is_last_first_suffix_where_the_work_names_them_apart(self, author: Author, written: str) -> None:
        """The specification of 2001 (risformat_tags_02.asp): "Lastname, Firstname, Suffix". The format cannot
        escape a comma, so one inside a part, which would move the rest to the next part, becomes a space."""
        assert ris_values(work(author), "AU") == [written]

    def test_a_name_is_at_most_255_characters(self) -> None:
        """The same page: an author field "can contain up to 255 characters"."""
        (name,) = ris_values(work(person("Q" * MAX_NAME_LENGTH, "A" * MAX_NAME_LENGTH)), "AU")
        assert name == ("Q" * MAX_NAME_LENGTH + ", " + "A" * MAX_NAME_LENGTH)[:255]

    def test_the_last_author_follows_the_first_fifty(self) -> None:
        """RIS has no word for authors that are left out: the last, where the work names it, is one more author."""
        cited = work(*numbered(MAX_AUTHORS), left_out=120, last=person("Lastly", "Zed"))
        names = ris_values(cited, "AU")
        assert len(names) == MAX_AUTHORS + 1
        assert names[-2:] == ["Quill50, Ada", "Lastly, Zed"]
        assert len(ris_values(work(*numbered(MAX_AUTHORS), left_out=120), "AU")) == MAX_AUTHORS

    @pytest.mark.parametrize(
        ("published", "year", "date"),
        [
            ("2021-03-09", ["2021"], ["2021/03/09/"]),
            ("2021-03", ["2021"], ["2021/03//"]),
            ("2021", ["2021"], []),
            (None, [], []),
        ],
    )
    def test_a_date_has_every_slash_and_the_year_alone_is_the_year(
        self, published: str | None, year: list[str], date: list[str]
    ) -> None:
        """The brief's case "no year": no ``PY`` and no ``DA``."""
        cited = work(title="Dated", published=published)
        assert ris_values(cited, "PY") == year
        assert ris_values(cited, "DA") == date

    @pytest.mark.parametrize(
        ("pages", "first", "last"),
        [
            ("379-423", ["379"], ["423"]),
            ("e12-e19", ["e12"], ["e19"]),
            ("17", ["17"], []),
            ("S1-S2-S3", ["S1-S2-S3"], []),
            ("", [], []),
        ],
    )
    def test_pages_are_a_start_and_an_end(self, pages: str, first: list[str], last: list[str]) -> None:
        cited = work(title="Paged", pages=pages)
        assert ris_values(cited, "SP") == first
        assert ris_values(cited, "EP") == last

    def test_the_address_is_given_only_without_a_doi(self) -> None:
        assert ris_values(example(), "UR") == []
        cited = work(title="Linked", url="https://example.com/paper")
        assert ris_values(cited, "UR") == ["https://example.com/paper"]
        assert ris_values(cited, "DO") == []

    def test_a_work_that_says_nothing_is_still_a_record(self) -> None:
        assert citations([work()], CitationStyle.RIS) == "TY  - GEN\r\nER  - \r\n"

    def test_records_follow_each_other_with_nothing_between(self) -> None:
        """ "A record ends with an "end record" tag ``ER  -`` with no additional blank lines between records." """
        text = citations([example(), work(title="Second", year=2020)], CitationStyle.RIS)
        first, second = ris_records(text)
        assert first[0] == ("TY", "JOUR")
        assert second == [("TY", "GEN"), ("PY", "2020"), ("TI", "Second"), ("ER", "")]
        assert "\r\n\r\n" not in text

    @pytest.mark.parametrize("text", HOSTILE)
    def test_any_text_in_every_field_is_one_record_that_reads_back(self, text: str) -> None:
        """SCH-05: a title cannot end its record or start a tag of its own: a value is one line."""
        cited = hostile_work(text)
        (record,) = ris_records(citations([cited], CitationStyle.RIS))
        tags = [tag for tag, _ in record if tag != "EP"]  # a text with a dash in it reads as a range of pages
        assert tags == ["TY", "AU", "AU", "AU", "PY", "TI", "T2", "VL", "IS", "SP", "PB", "UR", "ER"]
        values = dict(record)
        assert values["TI"] == cited.title
        assert values["T2"] == cited.venue
        assert values["PB"] == cited.publisher


# -- CSL-JSON --------------------------------------------------------------------------------------------------------

# From https://resource.citationstyles.org/schema/v1.0/input/json/csl-data.json (read 2026-12-25): the properties an
# item may have that a work fills, the properties of a name, and the types. The schema allows no other property.
_CSL_FIELDS = {
    "id",
    "type",
    "title",
    "author",
    "issued",
    "container-title",
    "volume",
    "issue",
    "page",
    "publisher",
    "DOI",
    "URL",
}
_CSL_NAME_FIELDS = {"family", "given", "suffix", "literal"}
_CSL_TYPES = {"article", "article-journal", "book", "chapter", "dataset", "document", "thesis"}


def csl_items(*works: Work) -> list[dict[str, object]]:
    items = json.loads(citations(works, CitationStyle.CSL_JSON))
    assert isinstance(items, list)
    return items


class TestCslJson:
    def test_an_example_written_by_hand(self) -> None:
        """From the schema named above: an item is an object with ``id`` and ``type`` required; ``author`` is an
        array of names with ``family`` and ``given``, or ``literal`` for a name that has no parts; ``issued`` is a
        date whose ``date-parts`` is an array of [year, month, day]; ``container-title``, ``volume``, ``issue``,
        ``page``, ``publisher`` and ``DOI`` are its names for the rest."""
        assert csl_items(example()) == [
            {
                "id": "quillfeather2021a",
                "type": "article-journal",
                "title": "A Theory of Imaginary Numbers",
                "author": [
                    {"family": "Quillfeather", "given": "Ada"},
                    {"family": "van der Tindle", "given": "Bram"},
                    {"literal": "Society for Imaginary Research"},
                ],
                "issued": {"date-parts": [[2021, 3, 9]]},
                "container-title": "Journal of Invented Results",
                "volume": "12",
                "issue": "3",
                "page": "379-423",
                "publisher": "Imaginary Press",
                "DOI": "10.5555/jir.2021.003",
            }
        ]

    def test_the_file_is_one_array_written_for_people_to_read(self) -> None:
        text = citations([example(), work(title="Second")], CitationStyle.CSL_JSON)
        assert text == json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n"
        assert text.startswith('[\n  {\n    "id": "quillfeather2021a",\n')
        assert [item["id"] for item in json.loads(text)] == ["quillfeather2021a", "anonndsecond"]

    @pytest.mark.parametrize(
        ("kind", "written"),
        [
            (WorkType.ARTICLE, "article-journal"),
            (WorkType.PREPRINT, "article"),
            (WorkType.BOOK, "book"),
            (WorkType.CHAPTER, "chapter"),
            (WorkType.DATASET, "dataset"),
            (WorkType.THESIS, "thesis"),
            (WorkType.OTHER, "document"),
        ],
    )
    def test_each_kind_of_work_has_a_type_of_the_schema(self, kind: WorkType, written: str) -> None:
        (item,) = csl_items(example(type=kind))
        assert item["type"] == written
        assert written in _CSL_TYPES
        assert ("container-title" in item) == (kind is not WorkType.BOOK)

    @pytest.mark.parametrize(
        ("author", "written"),
        [
            (person("Quillfeather", "Ada"), {"family": "Quillfeather", "given": "Ada"}),
            (person("van der Tindle", "Bram"), {"family": "van der Tindle", "given": "Bram"}),
            (person("Quillfeather", "Ada", "Jr."), {"family": "Quillfeather", "given": "Ada", "suffix": "Jr."}),
            (person("Quillfeather"), {"family": "Quillfeather"}),
            (named("Zorbleth"), {"literal": "Zorbleth"}),
            (named("Tindlewick Marrowby"), {"literal": "Tindlewick Marrowby"}),
            (named("Society for Imaginary Research"), {"literal": "Society for Imaginary Research"}),
            (person(HAN_FAMILY, HAN_GIVEN), {"family": HAN_FAMILY, "given": HAN_GIVEN}),
            (named(ARABIC_NAME), {"literal": ARABIC_NAME}),
        ],
    )
    def test_a_name_has_parts_only_where_the_work_names_them_apart(
        self, author: Author, written: dict[str, str]
    ) -> None:
        assert csl_items(work(author))[0]["author"] == [written]

    @pytest.mark.parametrize(
        ("published", "parts"),
        [("2021-03-09", [[2021, 3, 9]]), ("2021-03", [[2021, 3]]), ("2021", [[2021]])],
    )
    def test_a_date_is_as_exact_as_the_work_is(self, published: str, parts: list[list[int]]) -> None:
        assert csl_items(work(published=published))[0]["issued"] == {"date-parts": parts}

    def test_what_a_work_does_not_say_is_left_out(self) -> None:
        """The brief's cases "no author" and "no year"."""
        assert csl_items(work()) == [{"id": "anonnd", "type": "document"}]
        assert csl_items(work(title="Only a Title")) == [
            {"id": "anonndonly", "type": "document", "title": "Only a Title"}
        ]

    def test_the_last_author_follows_the_first_fifty(self) -> None:
        cited = work(*numbered(MAX_AUTHORS), left_out=120, last=person("Lastly", "Zed"))
        authors = csl_items(cited)[0]["author"]
        assert isinstance(authors, list)
        assert len(authors) == MAX_AUTHORS + 1
        assert authors[-1] == {"family": "Lastly", "given": "Zed"}

    def test_the_address_is_given_only_without_a_doi(self) -> None:
        assert "URL" not in csl_items(example())[0]
        assert csl_items(work(url="https://example.com/paper"))[0]["URL"] == "https://example.com/paper"

    def test_two_works_with_the_same_key_have_two_ids(self) -> None:
        assert [item["id"] for item in csl_items(example(), example(id="W2"))] == [
            "quillfeather2021a",
            "quillfeather2021a-2",
        ]

    def test_letters_of_other_scripts_are_written_as_they_are(self) -> None:
        text = citations([work(person(HAN_FAMILY, HAN_GIVEN), title="caf\u00e9 \U0001f600")], CitationStyle.CSL_JSON)
        assert HAN_FAMILY in text
        assert "caf\u00e9 \U0001f600" in text
        assert "\\u" not in text

    @pytest.mark.parametrize("text", HOSTILE)
    def test_any_text_in_every_field_is_one_item_of_the_schema_that_reads_back(self, text: str) -> None:
        """SCH-05: a quote or a backslash in a title is JSON's to escape, and the item has no property of the
        text's making."""
        cited = hostile_work(text)
        (item,) = csl_items(cited)
        assert set(item) <= _CSL_FIELDS
        assert set(item) == {
            "id",
            "type",
            "title",
            "author",
            "issued",
            "container-title",
            "volume",
            "issue",
            "page",
            "publisher",
            "URL",
        }
        assert item["type"] in _CSL_TYPES
        assert item["title"] == cited.title
        assert item["container-title"] == cited.venue
        assert item["page"] == cited.pages
        authors = item["author"]
        assert isinstance(authors, list)
        assert len(authors) == 3
        for name in authors:
            assert set(name) <= _CSL_NAME_FIELDS
        assert authors[1] == {"literal": as_text(text, MAX_NAME_LENGTH)}


# -- APA 7 -----------------------------------------------------------------------------------------------------------


def apa(*works: Work) -> str:
    return citations(works, CitationStyle.APA)


class TestApa:
    def test_an_example_written_by_hand(self) -> None:
        """From the Purdue Online Writing Lab's "Reference List: Articles in Periodicals" (read 2026-12-25), whose
        basic form is "Author, A. A., Author, B. B., & Author, C. C. (Year). Title of article. Title of Periodical,
        volume number(issue number), pages. https://doi.org/xx.xxx/yyyy" and whose example gives the pages with an
        en dash, and from its "Reference List: Author/Authors": a group is written as an author's name is."""
        assert apa(example()) == (
            "Quillfeather, A., van der Tindle, B., & Society for Imaginary Research. (2021). "
            "A Theory of Imaginary Numbers. Journal of Invented Results, 12(3), 379\u2013423. "
            "https://doi.org/10.5555/jir.2021.003"
        )

    def test_one_author(self) -> None:
        assert apa(work(person("Quillfeather", "Ada"), title="Alone", year=2020)) == "Quillfeather, A. (2020). Alone."

    def test_two_authors_have_an_ampersand_after_a_comma(self) -> None:
        """The same page's "Two Authors": "List by their last names and initials. Separate author names with a
        comma. Use the ampersand instead of 'and.'" """
        cited = work(person("Quillfeather", "Ada"), person("Marrowby", "Cleo"), title="Together", year=2020)
        assert apa(cited) == "Quillfeather, A., & Marrowby, C. (2020). Together."

    def test_three_to_twenty_authors_are_all_named(self) -> None:
        """ "Three to Twenty Authors": "commas separate author names, while the last author name is preceded again
        by ampersand"."""
        three = work(*numbered(3), title="Three", year=2020)
        assert apa(three) == "Quill1, A., Quill2, A., & Quill3, A. (2020). Three."
        twenty = apa(work(*numbered(20), title="Twenty", year=2020))
        assert twenty.startswith("Quill1, A., Quill2, A., ")
        assert twenty.endswith("Quill19, A., & Quill20, A. (2020). Twenty.")
        assert twenty.count("Quill") == 20
        assert ". . ." not in twenty

    def test_of_twenty_one_authors_the_first_nineteen_and_the_last_are_named(self) -> None:
        """The plan: "APA 7 up to 20 authors, then first 19, an ellipsis and the last". The page's "More Than Twenty
        Authors": "After the first 19 authors' names, use an ellipsis in place of the remaining author names. Then,
        end with the final author's name (do not place an ampersand before it). There should be no more than twenty
        names in the citation in total." Its example writes the ellipsis as three full stops with spaces."""
        written = apa(work(*numbered(21), title="Many", year=2020))
        first = ", ".join(f"Quill{number}, A." for number in range(1, 20))
        assert written == f"{first}, . . . Quill21, A. (2020). Many."
        assert "&" not in written
        assert written.count("Quill") == 20

    def test_of_more_authors_than_a_work_keeps_the_last_is_the_one_it_names(self) -> None:
        """A work with hundreds of authors keeps fifty of them and names the last apart."""
        cited = work(*numbered(MAX_AUTHORS), left_out=950, last=person("Lastly", "Zed"), title="Huge", year=2020)
        first = ", ".join(f"Quill{number}, A." for number in range(1, 20))
        assert apa(cited) == f"{first}, . . . Lastly, Z. (2020). Huge."

    def test_where_the_last_author_is_not_known_the_ellipsis_ends_the_names(self) -> None:
        """An index that lists only the first authors of a work does not say who the last is: nobody is put there."""
        cited = work(*numbered(MAX_AUTHORS), left_out=950, title="Huge", year=2020)
        first = ", ".join(f"Quill{number}, A." for number in range(1, 20))
        assert apa(cited) == f"{first}, . . . (2020). Huge."
        few = work(*numbered(3), left_out=2, title="Few", year=2020)
        assert apa(few) == "Quill1, A., Quill2, A., Quill3, A., . . . (2020). Few."

    @pytest.mark.parametrize(
        ("given", "written"),
        [
            ("Ada", "Quillfeather, A."),
            ("Mary Ann", "Quillfeather, M. A."),
            ("M. A.", "Quillfeather, M. A."),
            ("J.K.", "Quillfeather, J. K."),
            ("J K", "Quillfeather, J. K."),
            ("Jean-Paul", "Quillfeather, J.-P."),
            ("J.-P.", "Quillfeather, J.-P."),
            ("J. -P.", "Quillfeather, J.-P."),
            ("ada", "Quillfeather, A."),
            ("j. k.", "Quillfeather, J. K."),
            ("Ludwig van", "Quillfeather, L. van."),
            ("Mar\u00eda de las Mercedes", "Quillfeather, M. de las M."),
            ("Ada m", "Quillfeather, A. M."),
            ("\u00c9lodie", "Quillfeather, \u00c9."),
            (CYRILLIC_GIVEN, "Quillfeather, \u042f."),
            (HAN_GIVEN, f"Quillfeather, {HAN_GIVEN}."),
            ("-", "Quillfeather."),
            ("...", "Quillfeather."),
        ],
    )
    def test_given_names_become_initials(self, given: str, written: str) -> None:
        """ "Authors are named with their last name followed by their initials." A hyphen between two given names
        stays; a word in small letters after a name is a particle, and stays whole; a name in a script that has no
        capitals has no initial; a given name without a letter is none."""
        assert apa(work(person("Quillfeather", given), title="Named", year=2020)) == f"{written} (2020). Named."

    @pytest.mark.parametrize(
        ("author", "written"),
        [
            (person("van der Tindle", "Bram"), "van der Tindle, B."),
            (person("de la Marrow", "In\u00e9s"), "de la Marrow, I."),
            (person("Quillfeather", "Ada", "Jr."), "Quillfeather, A., Jr."),
            (person("Quillfeather", "Ada", "III"), "Quillfeather, A., III."),
            (person("Quillfeather"), "Quillfeather."),
            (named("Zorbleth"), "Zorbleth."),
            (named("Tindlewick Marrowby"), "Tindlewick Marrowby."),
            (named("Society for Imaginary Research"), "Society for Imaginary Research."),
            (named("Imaginary Research Inc."), "Imaginary Research Inc."),
            (person(CYRILLIC_FAMILY, CYRILLIC_GIVEN), f"{CYRILLIC_FAMILY}, \u042f."),
            (person(HAN_FAMILY, HAN_GIVEN), f"{HAN_FAMILY}, {HAN_GIVEN}."),
            (named(ARABIC_NAME), f"{ARABIC_NAME}."),
        ],
    )
    def test_a_name_is_inverted_only_where_the_work_names_its_parts(self, author: Author, written: str) -> None:
        """The brief's cases: particles, suffixes, a single name, an organization, non-Latin scripts. The page's
        "Group Author": "treat the publishing organization the same way you'd treat the author's name"."""
        assert apa(work(author, title="Named", year=2020)) == f"{written} (2020). Named."

    def test_two_names_written_whole_have_no_comma_before_the_ampersand(self) -> None:
        cited = work(
            named("Society for Imaginary Research"), named("Guild of Invented Results"), title="Joint", year=2020
        )
        assert apa(cited) == "Society for Imaginary Research & Guild of Invented Results. (2020). Joint."

    def test_without_an_author_the_title_stands_first(self) -> None:
        """The brief's case "no author". The page's "Unknown Author": the title moves to the author's place, before
        the date."""
        assert (
            apa(work(title="Nobody Wrote This", year=2020, venue="Invented Almanac"))
            == "Nobody Wrote This. (2020). Invented Almanac."
        )

    def test_without_a_year_the_date_is_n_d(self) -> None:
        """The plan: "(n.d.) without a year". The Lab's "Reference List: Electronic Sources": "If the date of
        publication is not listed, use the abbreviation (n.d.)." """
        assert apa(work(person("Quillfeather", "Ada"), title="Undated")) == "Quillfeather, A. (n.d.). Undated."
        assert apa(work(title="Neither")) == "Neither. (n.d.)."

    @pytest.mark.parametrize(
        ("title", "written"),
        [
            ("Is It So?", "Is It So?"),
            ("It Is So!", "It Is So!"),
            ("It is so.", "It is so."),
            ("It is so", "It is so."),
            ("Ends with a bracket (really?)", "Ends with a bracket (really?)."),
            ("", "[No title]."),
        ],
    )
    def test_a_title_ends_with_one_mark(self, title: str, written: str) -> None:
        """The brief's case "title ending in ?": no full stop follows a question or an exclamation mark."""
        assert apa(work(person("Quillfeather", "Ada"), title=title, year=2020)) == f"Quillfeather, A. (2020). {written}"

    def test_a_book_names_its_publisher(self) -> None:
        """The Lab's "Reference List: Books": "Author, A. A. (Year of publication). Title of work: Capital letter
        also for subtitle. Publisher Name. DOI (if available)"."""
        cited = work(
            person("Quillfeather", "Ada"),
            title="Imaginary Numbers: A Life",
            year=2008,
            type=WorkType.BOOK,
            publisher="Imaginary Press",
            doi="10.5555/book.1",
        )
        assert (
            apa(cited)
            == "Quillfeather, A. (2008). Imaginary Numbers: A Life. Imaginary Press. https://doi.org/10.5555/book.1"
        )

    def test_a_chapter_names_its_book_its_pages_and_its_publisher(self) -> None:
        """The same page's "Article or Chapter in an Edited Book": "Title of chapter. In ... Title of work ... (pp.
        pages of chapter). Publisher." A work names no editors."""
        cited = work(
            person("Marrowby", "Cleo"),
            title="Invention and Character",
            year=2019,
            type=WorkType.CHAPTER,
            venue="A Companion to Invented Results",
            pages="144-163",
            publisher="Imaginary Press",
        )
        assert (
            apa(cited)
            == "Marrowby, C. (2019). Invention and Character. In A Companion to Invented Results (pp. 144\u2013163). Imaginary Press."
        )
        one_page = work(title="Short", year=2019, type=WorkType.CHAPTER, venue="A Companion", pages="7")
        assert apa(one_page) == "Short. (2019). In A Companion (p. 7)."
        no_book = work(title="Loose", year=2019, type=WorkType.CHAPTER, publisher="Imaginary Press")
        assert apa(no_book) == "Loose. (2019). Imaginary Press."

    def test_a_data_set_says_that_it_is_one(self) -> None:
        """The Lab's "Reference List: Electronic Sources", "Data Sets": "Title of dataset ... [Data set]. Publisher.
        DOI or URL"."""
        cited = work(
            named("Guild of Invented Results"),
            title="Invented funding trends, 1994-present",
            year=2019,
            type=WorkType.DATASET,
            publisher="Archive of Imaginary Data",
            url="https://data.example/studies/37337",
        )
        assert (
            apa(cited)
            == "Guild of Invented Results. (2019). Invented funding trends, 1994-present [Data set]. Archive of Imaginary Data. https://data.example/studies/37337"
        )

    @pytest.mark.parametrize(
        ("fields", "source"),
        [
            ({"volume": "12", "issue": "3", "pages": "379-423"}, "Journal of Invented Results, 12(3), 379\u2013423."),
            ({"volume": "12", "pages": "379-423"}, "Journal of Invented Results, 12, 379\u2013423."),
            ({"volume": "12", "issue": "3"}, "Journal of Invented Results, 12(3)."),
            ({"issue": "3", "pages": "5"}, "Journal of Invented Results, 5."),
            ({"volume": "12", "issue": "3", "pages": "e0123456"}, "Journal of Invented Results, 12(3), e0123456."),
            ({}, "Journal of Invented Results."),
        ],
    )
    def test_an_article_names_its_journal_volume_issue_and_pages(self, fields: dict[str, str], source: str) -> None:
        """The brief's case "page ranges": a range has an en dash, one page or an article's number is as it is."""
        cited = work(title="Sourced", year=2020, type=WorkType.ARTICLE, venue="Journal of Invented Results", **fields)
        assert apa(cited) == f"Sourced. (2020). {source}"

    @pytest.mark.parametrize("kind", [WorkType.PREPRINT, WorkType.THESIS, WorkType.OTHER])
    def test_another_kind_of_work_names_where_it_was_published(self, kind: WorkType) -> None:
        cited = work(title="Elsewhere", year=2020, type=kind, venue="Invented Archive", publisher="Imaginary Press")
        assert apa(cited) == "Elsewhere. (2020). Invented Archive."
        assert (
            apa(work(title="Elsewhere", year=2020, type=kind, publisher="Imaginary Press"))
            == "Elsewhere. (2020). Imaginary Press."
        )

    def test_the_address_is_the_doi_s_and_has_no_full_stop(self) -> None:
        assert (
            apa(work(title="Found", year=2020, doi="10.5555/a<b>c"))
            == "Found. (2020). https://doi.org/10.5555/a%3Cb%3Ec"
        )
        assert (
            apa(work(title="Found", year=2020, url="https://example.com/paper"))
            == "Found. (2020). https://example.com/paper"
        )

    def test_each_reference_is_one_line(self) -> None:
        text = apa(example(), work(title="Second", year=2020), work(title="Third"))
        assert text.split("\n")[1:] == ["Second. (2020).", "Third. (n.d.)."]
        assert not text.endswith("\n")

    @pytest.mark.parametrize("text", HOSTILE)
    def test_any_text_in_every_field_is_one_line(self, text: str) -> None:
        references = apa(hostile_work(text), hostile_work(text)).split("\n")
        assert len(references) == 2
        assert references[0] == references[1]
        assert not set(references[0]) & set("\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


class TestCitations:
    def test_each_style_has_a_media_type(self) -> None:
        """The design: the answer is the text "and its media type"."""
        assert MEDIA_TYPES == {
            CitationStyle.BIBTEX: "application/x-bibtex",
            CitationStyle.RIS: "application/x-research-info-systems",
            CitationStyle.CSL_JSON: "application/vnd.citationstyles.csl+json",
            CitationStyle.APA: "text/plain",
        }
        assert {style.value for style in CitationStyle} == {"bibtex", "ris", "csl-json", "apa"}

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_one_to_fifty_works_are_cited(self, style: CitationStyle) -> None:
        """The design: ``works[]`` 1 to 50."""
        assert MAX_CITED_WORKS == 50
        assert citations([example()], style)
        assert citations([example(id=f"W{number}") for number in range(MAX_CITED_WORKS)], style)
        for works in ([], [example()] * (MAX_CITED_WORKS + 1)):
            with pytest.raises(InvalidRequestError) as refused:
                citations(works, style)
            assert refused.value.public_message == "Give 1 to 50 works to cite."

    def test_a_style_that_is_none_of_the_four_is_refused(self) -> None:
        with pytest.raises(InvalidRequestError) as refused:
            citations([example()], "chicago")  # type: ignore[arg-type]
        assert refused.value.public_message == "A citation style is bibtex, ris, csl-json or apa."
        assert citations([example()], "csl-json") == citations([example()], CitationStyle.CSL_JSON)  # type: ignore[arg-type]

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_the_works_keep_their_order(self, style: CitationStyle) -> None:
        works = [work(title=f"Title{number}", year=2000 + number) for number in (3, 1, 2)]
        text = citations(works, style)
        assert text.index("Title3") < text.index("Title1") < text.index("Title2")

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_no_citation_repeats_the_abstract_or_says_more_than_the_reference(self, style: CitationStyle) -> None:
        """A citation is a reference: the abstract, the count of citations and the mark of a retraction are the
        page's to show."""
        text = citations([example()], style)
        assert "abstract" not in text.lower()
        assert "retract" not in text.lower()

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_writing_is_a_function_of_the_works_alone(self, style: CitationStyle) -> None:
        works = [example(), hostile_work("{"), work()]
        assert citations(works, style) == citations(list(works), style)

    def test_works_whose_citations_grow_too_long_are_refused(self) -> None:
        """SCH-05: an escape is many times as long as its character. Fifty works of fifty authors with names made
        only of such characters would come to tens of millions of characters: the writing stops at the bound."""
        name = "^" * MAX_NAME_LENGTH
        works = [work(*[person(name, name)] * MAX_AUTHORS, title="^" * MAX_TITLE_LENGTH)] * MAX_CITED_WORKS
        with pytest.raises(InvalidRequestError) as refused:
            citations(works, CitationStyle.BIBTEX)
        assert refused.value.public_message == "These works are too long to cite at once: cite fewer of them."
        assert MAX_CITATIONS_LENGTH // 2 < len(citations(works[:2], CitationStyle.BIBTEX)) <= MAX_CITATIONS_LENGTH

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_fifty_works_with_every_author_they_can_name_are_cited(self, style: CitationStyle) -> None:
        """The bound is far above what works with long names and long titles come to."""
        authors = [person(f"Quillfeather-Marrowby{number}", "Tindlewick Bartholomew") for number in range(MAX_AUTHORS)]
        works = [
            example(
                id=f"W{number}",
                title="A Long Title of an Invented Work " * 6,
                byline=Byline(tuple(authors), 3, person("Lastly", "Zed")),
            )
            for number in range(MAX_CITED_WORKS)
        ]
        assert len(works[0].authors) == MAX_AUTHORS
        assert len(citations(works, style)) < MAX_CITATIONS_LENGTH // 2


# What repeated makes a hard input for a writer: characters with the longest escapes, what separates names and words,
# and letters whose folding to ASCII is the costly step of a key.
_HOSTILE_UNITS = {
    "a letter": "a",
    "an opening brace": "{",
    "a closing brace": "}",
    "a backslash": "\\",
    "a caret": "^",
    "an ampersand": "&",
    "a comma": ",",
    "a quote": '"',
    "a word": "a ",
    "the word and": "and ",
    "a hyphen": "-a",
    "an initial": "a.",
    "a dash": "-",
    "a combining mark": "a\u0301",
    "a sharp s": "\u00df",
    "a ligature": "\ufb03",
    "a letter of another script": "\u6f22",
}


def _text(unit: str, length: int) -> str:
    return (unit * (length // len(unit) + 1))[:length]


def _largest_works(unit: str) -> list[Work]:
    """Fifty works with every text as long as a work holds it, made of ``unit``, and every author a work keeps."""
    name = _text(unit, MAX_NAME_LENGTH)
    author = Author.from_caller(name=name, family=name, given=name, suffix=_text(unit, MAX_SUFFIX_LENGTH))
    assert author is not None
    cited = work(
        *[author] * MAX_AUTHORS,
        left_out=5_000,
        last=author,
        title=_text(unit, MAX_TITLE_LENGTH),
        venue=_text(unit, MAX_VENUE_LENGTH),
        publisher=_text(unit, MAX_PUBLISHER_LENGTH),
        volume=_text(unit, MAX_DETAIL_LENGTH),
        issue=_text(unit, MAX_DETAIL_LENGTH),
        pages=_text(unit, MAX_DETAIL_LENGTH),
        published="2021-03-09",
        type=WorkType.CHAPTER,
        url="https://example.com/" + "a" * 2_000,
    )
    return [cited] * MAX_CITED_WORKS


def _cpu_seconds(run: Callable[[], object]) -> float:
    """The CPU time this thread spends in ``run``, which the machine's other work does not add to."""
    started = time.thread_time()
    run()
    return time.thread_time() - started


@pytest.mark.parametrize("unit", _HOSTILE_UNITS.values(), ids=_HOSTILE_UNITS)
class TestTheLargestInputs:
    """The brief: a test of CPU time for "each citation writer on its largest input". No deadline is checked inside
    one call, so the work grows no faster than the works."""

    @pytest.mark.parametrize("style", list(CitationStyle))
    def test_writing_the_largest_works(self, unit: str, style: CitationStyle) -> None:
        works = _largest_works(unit)

        def write() -> None:
            with contextlib.suppress(InvalidRequestError):  # too long to cite at once: refused where the bound is
                assert len(citations(works, style)) <= MAX_CITATIONS_LENGTH

        assert _cpu_seconds(write) < 2.0

    def test_making_their_keys(self, unit: str) -> None:
        works = _largest_works(unit)
        assert _cpu_seconds(lambda: citation_keys(works)) < 0.5
