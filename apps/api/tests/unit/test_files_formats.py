"""Text extraction of the formats that are not Office or PDF (FILE-10, T-31): the labelled parts of each, what is
refused, and the bounds that a hostile file meets."""

from __future__ import annotations

import pytest

from app.modules.files.adapters.extraction import common, extract
from app.modules.files.domain import EPUB, Extraction, FileCode
from tests.files_documents import (
    ADOBE_OBFUSCATION,
    AES_ENCRYPTION,
    IDPF_OBFUSCATION,
    archive,
    container_xml,
    encryption_xml,
    epub,
    package_xml,
    packaged,
    xhtml,
)
from tests.unit.test_files_extraction import ready, refused

# -- EPUB ------------------------------------------------------------------------------------------------------------


def read_book(data: bytes) -> Extraction:
    return extract(data, EPUB)


def chapter(body: str) -> str:
    return xhtml(body)


def test_an_epub_gives_one_part_per_chapter_in_the_order_of_its_spine() -> None:
    data = epub(
        [
            ("second.xhtml", chapter("<h1>The road</h1><p>They walked.</p>")),
            ("first.xhtml", chapter("<h2>A <em>quiet</em> start</h2><p>Nothing yet.</p>")),
            ("third.xhtml", chapter("<p>No heading here.</p>")),
        ],
        spine=["c2", "c1", "c3"],
    )
    result = read_book(data)
    assert result.detected_type == EPUB
    assert [label for label, _ in result.parts] == ["A quiet start", "The road", "Chapter 3"]
    assert dict(result.parts)["The road"] == "The road\nThey walked."


def test_a_chapter_is_read_as_an_html_file_is() -> None:
    body = (
        "<h1>T</h1><style>p {color: red}</style><script>hidden()</script><table><tr><td>a</td><td>b</td></tr></table>"
    )
    assert ready(read_book(epub([("c.xhtml", chapter(body))]))) == {"T": "T\na\tb"}


def test_chapters_are_numbered_as_they_give_text() -> None:
    cover = chapter('<p><img src="cover.png" alt="The cover"/></p>')
    data = epub([("cover.xhtml", cover), ("one.xhtml", chapter("<p>one</p>")), ("two.xhtml", chapter("<p>two</p>"))])
    assert [label for label, _ in read_book(data).parts] == ["Chapter 1", "Chapter 2"]


def test_a_heading_that_says_nothing_leaves_the_chapter_its_number() -> None:
    data = epub([("a.xhtml", chapter("<h1> </h1><p>one</p>")), ("b.xhtml", chapter("<h1>\u00ad</h1><p>two</p>"))])
    assert [label for label, _ in read_book(data).parts] == ["Chapter 1", "Chapter 2"]


def test_a_part_of_a_book_that_the_spine_marks_as_auxiliary_is_read_too() -> None:
    data = epub(
        [("a.xhtml", chapter("<p>main</p>")), ("notes.xhtml", chapter("<p>a note</p>"))],
        spine=["c1", "<itemref idref='c2' linear='no'/>"],
    )
    assert [text for _, text in read_book(data).parts] == ["main", "a note"]


def test_a_picture_in_the_spine_is_skipped_and_a_fallback_is_followed() -> None:
    svg = "<svg xmlns='http://www.w3.org/2000/svg'><text>drawn words</text></svg>"
    package = package_xml(
        [
            ("svg", "page.svg", "image/svg+xml"),
            ("odd", "page.xyz", "application/x-made-up"),
            ("plain", "page.xhtml", "application/xhtml+xml"),
        ],
        ["svg", "odd", "plain"],
    ).replace('<item id="odd"', '<item fallback="plain" id="odd"')
    data = epub(
        [], extra={"OEBPS/content.opf": package, "OEBPS/page.svg": svg, "OEBPS/page.xhtml": chapter("<p>x</p>")}
    )
    # The fallback of the odd item is the last item of the spine, so that document is read once.
    assert [text for _, text in read_book(data).parts] == ["x"]


def test_a_fallback_chain_that_goes_round_ends() -> None:
    package = package_xml([("a", "a.bin", "x/y"), ("b", "b.bin", "x/y")], ["a"])
    package = package.replace('<item id="a"', '<item fallback="b" id="a"').replace(
        '<item id="b"', '<item fallback="a" id="b"'
    )
    data = epub([("c.xhtml", chapter("<p>text</p>"))], extra={"OEBPS/content.opf": package})
    refused(read_book(data), FileCode.NO_TEXT)


def test_the_same_document_named_twice_is_read_once() -> None:
    data = epub(
        [("a.xhtml", chapter("<p>once</p>"))],
        manifest=[("again", "a.xhtml", "application/xhtml+xml"), ("dotted", "x/../a.xhtml", "application/xhtml+xml")],
        spine=["c1", "c1", "again", "dotted"],
    )
    assert [text for _, text in read_book(data).parts] == ["once"]


def test_a_document_in_a_folder_is_found_by_its_address() -> None:
    data = epub(
        [],
        manifest=[
            ("a", "Text/one%20chapter.xhtml#top", "application/xhtml+xml"),
            ("b", "../META/b.xhtml", "application/xhtml+xml"),
        ],
        spine=["a", "b"],
        extra={"OEBPS/Text/one chapter.xhtml": chapter("<p>spaced</p>"), "META/b.xhtml": chapter("<p>up and over</p>")},
    )
    assert [text for _, text in read_book(data).parts] == ["spaced", "up and over"]


@pytest.mark.parametrize(
    "href",
    [
        "missing.xhtml",
        "../../etc/passwd",
        "%2e%2e/%2e%2e/etc/passwd",
        "/etc/passwd",
        "file:///etc/passwd",
        "http://x/a",
        "",
    ],
)
def test_a_spine_that_names_a_file_the_book_does_not_hold_is_damaged(href: str) -> None:
    data = epub(
        [("a.xhtml", chapter("<p>read</p>"))],
        manifest=[("bad", href, "application/xhtml+xml")],
        spine=["c1", "bad"],
        extra={"etc/passwd": "root:x"},
    )
    refused(read_book(data), FileCode.DAMAGED)


def test_a_spine_that_names_no_item_is_damaged() -> None:
    refused(read_book(epub([("a.xhtml", chapter("<p>a</p>"))], spine=["c1", "nothing"])), FileCode.DAMAGED)


@pytest.mark.parametrize("chapters", [2_001, 10_000])
def test_a_book_of_more_chapters_than_any_has_is_too_large(chapters: int) -> None:
    documents = [("c.xhtml", chapter("<p>x</p>"))]
    refused(read_book(epub(documents, spine=["c1"] * chapters)), FileCode.TOO_LARGE)
    assert ready(read_book(epub(documents, spine=["c1"] * 2_000)))


def test_the_total_that_chapters_inflate_to_has_a_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "MAX_DECOMPRESSED_BYTES", 2_000_000)
    documents = [(f"{n}.xhtml", chapter("<p>" + "a" * 900_000 + "</p>")) for n in range(3)]
    refused(read_book(epub(documents)), FileCode.TOO_LARGE)


@pytest.mark.parametrize(
    ("entries", "code"),
    [
        ([(AES_ENCRYPTION, "OEBPS/a.xhtml")], FileCode.ENCRYPTED),
        ([(AES_ENCRYPTION, "OEBPS/content.opf")], FileCode.ENCRYPTED),
        ([(IDPF_OBFUSCATION, "OEBPS/a.xhtml")], FileCode.ENCRYPTED),  # a font's obfuscation on a chapter
        ([(AES_ENCRYPTION, "OEBPS/pictures/map.png")], FileCode.ENCRYPTED),
        ([(AES_ENCRYPTION, "OEBPS/fonts/serif.ttf"), (AES_ENCRYPTION, "OEBPS/a.xhtml")], FileCode.ENCRYPTED),
        ([(AES_ENCRYPTION, "nothing/of/the/book")], FileCode.ENCRYPTED),
        ([(IDPF_OBFUSCATION, "OEBPS/fonts/serif.ttf"), (ADOBE_OBFUSCATION, "OEBPS/fonts/mono.otf")], None),
        ([(AES_ENCRYPTION, "OEBPS/fonts/serif.woff2")], None),  # named by what a font is named
        ([(IDPF_OBFUSCATION, "OEBPS/obfuscated")], None),  # the manifest says that it is a font
        ([(ADOBE_OBFUSCATION, "OEBPS/data/f1.dat")], None),  # obfuscated as only fonts are
        ([], None),
    ],
)
def test_a_book_that_encrypts_anything_but_its_fonts_is_encrypted(
    entries: list[tuple[str, str]], code: FileCode | None
) -> None:
    data = epub(
        [("a.xhtml", chapter("<p>words</p>"))],
        manifest=[("f", "obfuscated", "application/vnd.ms-opentype")],
        extra={"META-INF/encryption.xml": encryption_xml(entries)},
    )
    result = read_book(data)
    if code is None:
        assert ready(result) == {"Chapter 1": "words"}
    else:
        refused(result, code)


def test_encrypted_data_that_names_no_file_is_encrypted() -> None:
    blank = encryption_xml([(AES_ENCRYPTION, "OEBPS/a.xhtml")]).replace(
        '<enc:CipherReference URI="OEBPS/a.xhtml"/>', ""
    )
    data = epub([("a.xhtml", chapter("<p>words</p>"))], extra={"META-INF/encryption.xml": blank})
    refused(read_book(data), FileCode.ENCRYPTED)


@pytest.mark.parametrize(
    "extra",
    [
        {"META-INF/container.xml": "<container>"},
        {"META-INF/container.xml": "<container xmlns='urn:oasis:names:tc:opendocument:xmlns:container'/>"},
        {"META-INF/container.xml": container_xml("OEBPS/other.opf")},
        {"OEBPS/content.opf": "<package/>"},
        {"OEBPS/content.opf": "not xml"},
        {"META-INF/encryption.xml": "<encryption"},
    ],
    ids=["broken container", "no rootfile", "rootfile missing", "no spine", "broken package", "broken encryption"],
)
def test_an_epub_whose_parts_are_broken_is_damaged(extra: dict[str, str | bytes]) -> None:
    refused(read_book(epub([("a.xhtml", chapter("<p>a</p>"))], extra=extra)), FileCode.DAMAGED)


def test_a_zip_that_says_it_is_an_epub_and_holds_none_is_damaged() -> None:
    refused(read_book(packaged("application/epub+zip", {"a.xhtml": chapter("<p>a</p>")})), FileCode.DAMAGED)


def test_a_document_type_in_the_package_is_refused() -> None:
    prologue = '<?xml version="1.0"?><!DOCTYPE container [<!ENTITY e "x">]>'
    data = epub([("a.xhtml", chapter("<p>a</p>"))], extra={"META-INF/container.xml": prologue + container_xml()})
    refused(read_book(data), FileCode.UNSAFE_XML)


def test_a_chapter_that_is_not_text_damages_the_book() -> None:
    data = epub([("a.xhtml", chapter("<p>a</p>")), ("b.xhtml", b"\x00\x01\x02" * 5_000)])
    refused(read_book(data), FileCode.DAMAGED)


def test_a_book_with_no_words_is_unsupported() -> None:
    refused(read_book(epub([("a.xhtml", chapter("<p> </p>"))])), FileCode.NO_TEXT)


def test_a_chapter_in_utf_16_is_read() -> None:
    body = '<?xml version="1.0" encoding="utf-16"?><html><body><h1>Été</h1><p>über</p></body></html>'
    assert ready(read_book(epub([("a.xhtml", body.encode("utf-16"))]))) == {"Été": "Été\nüber"}


def test_a_mimetype_that_ends_with_a_line_is_still_an_epub() -> None:
    data = epub([("a.xhtml", chapter("<p>a</p>"))], extra={"mimetype": "application/epub+zip\n"})
    assert read_book(data).detected_type == EPUB


def test_a_zip_with_an_epub_mimetype_and_office_parts_is_an_epub() -> None:
    data = epub([("a.xhtml", chapter("<p>book</p>"))], extra={"word/document.xml": "<w/>"})
    result = extract(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert (result.detected_type, result.parts) == (EPUB, (("Chapter 1", "book"),))


def test_a_zip_of_another_mimetype_is_read_as_the_office_document_it_holds() -> None:
    data = archive({"mimetype": "application/zip", "ppt/presentation.xml": "<p/>"})
    result = extract(data, "application/zip")
    assert result.detected_type == "application/vnd.openxmlformats-officedocument.presentationml.presentation"
