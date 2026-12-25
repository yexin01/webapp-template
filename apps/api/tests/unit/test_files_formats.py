"""Text extraction of the formats that are not Office or PDF (FILE-10, FILE-11, T-31): the labelled parts of each,
what is refused, and the bounds that a hostile file meets."""

from __future__ import annotations

import pytest

from app.modules.files.adapters.extraction import common, extract
from app.modules.files.domain import EPUB, ODP, ODS, ODT, Extraction, FileCode
from tests.cpu_budget import within
from tests.files_documents import (
    ADOBE_OBFUSCATION,
    AES_ENCRYPTION,
    IDPF_OBFUSCATION,
    archive,
    container_xml,
    encryption_xml,
    epub,
    frame,
    odf,
    odf_cell,
    odf_content,
    odf_manifest,
    odf_row,
    odp,
    ods,
    odt,
    package_xml,
    packaged,
    text_p,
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


# -- OpenDocument ----------------------------------------------------------------------------------------------------


def test_an_opendocument_text_gives_a_part_per_heading_with_its_tables_notes_and_boxes() -> None:
    nested = f"<text:list><text:list-item>{text_p('inner')}</text:list-item></text:list>"
    body = (
        "<text:h text:outline-level='1'>One</text:h>"
        + text_p("first")
        + f"<text:list><text:list-item>{text_p('item')}{nested}</text:list-item>"
        + "<text:list-item><text:h text:outline-level='2'>Two</text:h></text:list-item></text:list>"
        + f"<table:table><table:table-header-rows><table:table-row><table:table-cell>{text_p('a')}</table:table-cell>"
        + f"<table:covered-table-cell/><table:table-cell>{text_p('b')}</table:table-cell></table:table-row>"
        + "</table:table-header-rows></table:table>"
        + "<text:p>with<text:note text:note-class='footnote'><text:note-citation>1</text:note-citation>"
        + f"<text:note-body>{text_p('a footnote')}</text:note-body></text:note> a note"
        + "<text:note text:note-class='endnote'><text:note-citation>2</text:note-citation>"
        + f"<text:note-body>{text_p('an endnote')}</text:note-body></text:note></text:p>"
        + f"<text:p>anchor{frame(text_p('boxed'))}</text:p>"
        + f"<draw:custom-shape>{text_p('a shape on the page')}</draw:custom-shape>"
    )
    result = extract(odt(body), "application/octet-stream")
    assert result.detected_type == ODT
    assert result.parts == (
        ("One", "One\nfirst\nitem\ninner"),
        ("Two", "Two\na\tb\nwith a note\nanchor\nboxed\na shape on the page"),
        ("Footnotes", "a footnote"),
        ("Endnotes", "an endnote"),
    )


def test_white_space_in_an_opendocument_paragraph_is_read_as_the_format_means_it() -> None:
    body = (
        "<text:p>  a <text:span> b </text:span>\n\t   c<text:s text:c='3'/>d<text:tab/>e<text:line-break/>f </text:p>"
    )
    assert ready(extract(odt(body), ODT)) == {"Document": "a b c   d\te\nf"}


def test_what_an_opendocument_text_holds_but_does_not_show_is_left_out() -> None:
    body = (
        f"<text:tracked-changes><text:changed-region><text:deletion>{text_p('deleted words')}</text:deletion>"
        "</text:changed-region></text:tracked-changes>"
        "<text:p>kept<office:annotation><dc:creator>someone</dc:creator>"
        f"{text_p('a comment')}</office:annotation><text:change text:change-id='c1'/> text</text:p>"
        "<text:p><draw:frame><draw:image xlink:href='Pictures/a.png'/><svg:title>a title of a picture</svg:title>"
        "<svg:desc>a description of a picture</svg:desc></draw:frame>a picture line</text:p>"
        "<text:table-of-content><text:table-of-content-source><text:index-title-template>Template"
        f"</text:index-title-template></text:table-of-content-source><text:index-body>{text_p('an entry')}"
        "</text:index-body></text:table-of-content>"
        "<text:p>Report <text:title>Yearly</text:title></text:p>"
    )
    assert ready(extract(odt(body), ODT)) == {"Document": "kept text\na picture line\nan entry\nReport Yearly"}


def test_a_count_of_spaces_that_is_no_document_s_is_cut() -> None:
    result = extract(odt("<text:p>a<text:s text:c='99999999'/>b</text:p>"), ODT)
    assert ready(result) == {"Document": "a" + " " * 100 + "b"}


def test_nesting_as_deep_as_a_document_can_is_read() -> None:
    body = "<text:p>" + "<text:span>" * 480 + "deep" + "</text:span>" * 480 + "</text:p>"
    assert ready(extract(odt(body), ODT)) == {"Document": "deep"}


def test_an_opendocument_spreadsheet_gives_one_part_per_sheet_with_rows_as_tab_separated_text() -> None:
    prices = odf_row(odf_cell("Item"), odf_cell("Cost")) + odf_row(
        odf_cell("Tea"), odf_cell("2.50", office_value_type="float", office_value="2.5")
    )
    result = extract(ods([("Prices", prices), ("Empty", ""), ("Notes", odf_row(odf_cell("x")))]), ODS)
    assert result.detected_type == ODS
    assert result.parts == (("Sheet Prices", "Item\tCost\nTea\t2.50"), ("Sheet Notes", "x"))


def test_a_cell_without_text_reads_as_its_value_says() -> None:
    cells = [
        odf_cell("", office_value_type="float", office_value="1072.1100000000001"),
        odf_cell("", office_value_type="percentage", office_value="0.25"),
        odf_cell("", office_value_type="currency", office_value="3.0"),
        odf_cell("", office_value_type="date", office_date_value="2026-03-04"),
        odf_cell("", office_value_type="boolean", office_boolean_value="true"),
        odf_cell("", office_value_type="string", office_string_value="kept"),
        odf_cell("", office_value_type="time", office_time_value="PT09H05M00S"),
    ]
    result = extract(ods([("S", odf_row(*cells))]), ODS)
    assert ready(result) == {"Sheet S": "1072.11\t25%\t3\t2026-03-04\tTRUE\tkept\tPT09H05M00S"}


def test_a_cell_keeps_what_its_paragraphs_show_and_nothing_else() -> None:
    cell = (
        "<table:table-cell><office:annotation><text:p>a comment</text:p></office:annotation>"
        "<text:p>two<text:tab/>words</text:p><text:p>and<text:line-break/>more</text:p>"
        "<draw:frame><draw:text-box><text:p>a shape</text:p></draw:text-box></draw:frame></table:table-cell>"
    )
    shapes = f"<table:shapes>{frame(text_p('drawn'))}</table:shapes>"
    result = extract(ods([("S", odf_row(cell) + shapes)]), ODS)
    assert ready(result) == {"Sheet S": "two words and more"}


def test_covered_cells_keep_their_column_and_give_nothing() -> None:
    row = odf_row(
        odf_cell("merged", table_number_columns_spanned="2"),
        "<table:covered-table-cell><text:p>hidden</text:p></table:covered-table-cell>",
        odf_cell("next"),
    )
    assert ready(extract(ods([("S", row)]), ODS)) == {"Sheet S": "merged\t\tnext"}


def test_repeated_cells_and_rows_are_read_as_often_as_they_are_shown() -> None:
    cells = odf_row(odf_cell("x", table_number_columns_repeated="3"))
    far = odf_row(
        odf_cell("y"),
        "<table:table-cell table:number-columns-repeated='16000'/>",
        odf_cell("z"),
    )
    rows = odf_row(odf_cell("r"), repeated=3)
    nothing = odf_row("<table:table-cell table:number-columns-repeated='16384'/>", repeated=1_048_576)
    result = extract(ods([("S", cells + far + rows + nothing)]), ODS)
    assert ready(result) == {"Sheet S": "x\tx\tx\ny" + "\t" * 50 + "z\nr\nr\nr"}


@pytest.mark.parametrize(
    "rows",
    [
        odf_row(odf_cell("x"), repeated=10_000_000),
        odf_row(odf_cell("x", table_number_columns_repeated="1000000000")),
        odf_row(odf_cell("x" * 1_000, table_number_columns_repeated="999999"), repeated=999_999),
    ],
    ids=["rows", "cells", "both"],
)
def test_repeats_past_the_character_bound_stop_early(rows: str) -> None:
    refused(within(5, lambda: extract(ods([("S", rows)]), ODS)), FileCode.TOO_LARGE)


def test_an_opendocument_presentation_gives_one_part_per_slide_with_its_notes() -> None:
    table = (
        f"<draw:frame><table:table><table:table-row><table:table-cell>{text_p('c1')}</table:table-cell>"
        f"<table:table-cell>{text_p('c2')}</table:table-cell></table:table-row></table:table></draw:frame>"
    )
    slides = [
        frame(text_p("Title"))
        + f"<draw:custom-shape>{text_p('Shape text')}</draw:custom-shape>"
        + f"<presentation:notes><draw:page-thumbnail/>{frame(text_p('say this'))}</presentation:notes>",
        f"<draw:g>{frame('<text:p>Page <text:page-number>7</text:page-number></text:p>')}</draw:g>"
        "<office:annotation><text:p>a comment</text:p></office:annotation>",
        table,
        "<draw:frame/>",
    ]
    result = extract(odp(slides), ODP)
    assert result.detected_type == ODP
    assert result.parts == (
        ("Slide 1", "Title\nShape text\nNotes:\nsay this"),
        ("Slide 2", "Page"),
        ("Slide 3", "c1\tc2"),
    )


def test_what_is_not_a_slide_in_a_presentation_is_not_read() -> None:
    declared = (
        "<presentation:footer-decl presentation:name='f'>a footer</presentation:footer-decl>"
        f"<draw:page>{frame(text_p('slide words'))}</draw:page>"
    )
    data = odf("presentation", f"<office:presentation>{declared}</office:presentation>")
    assert ready(extract(data, ODP)) == {"Slide 1": "slide words"}


@pytest.mark.parametrize(
    "data",
    [
        odp([frame(text_p("x"))] * 2_001),
        ods([(f"S{n}", odf_row(odf_cell("x"))) for n in range(2_001)]),
    ],
    ids=["slides", "sheets"],
)
def test_more_slides_or_sheets_than_a_document_has_are_too_large(data: bytes) -> None:
    refused(extract(data, "application/octet-stream"), FileCode.TOO_LARGE)


def test_an_opendocument_file_with_a_password_is_encrypted() -> None:
    locked = odt(
        text_p("x"), extra={"META-INF/manifest.xml": odf_manifest(["content.xml"]), "content.xml": b"\x01\x02"}
    )
    refused(extract(locked, ODT), FileCode.ENCRYPTED)
    whole = packaged(
        "application/vnd.oasis.opendocument.text",
        {"META-INF/manifest.xml": odf_manifest(["encrypted-package"]), "encrypted-package": b"\x00\x01"},
    )
    refused(extract(whole, ODT), FileCode.ENCRYPTED)


@pytest.mark.parametrize("name", ["Basic/Standard/Module1.xml", "Basic/", "Scripts/python/run.py"])
def test_an_opendocument_file_with_macros_is_unsupported(name: str) -> None:
    refused(extract(odt(text_p("x"), extra={name: "code"}), ODT), FileCode.MACROS)


def test_an_opendocument_file_s_own_settings_are_no_macros() -> None:
    settings = {"Configurations2/accelerator/current.xml": "x", "settings.xml": "<x/>"}
    assert ready(extract(odt(text_p("x"), extra=settings), ODT)) == {"Document": "x"}


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"content.xml": "<office:document-content"}, FileCode.DAMAGED),
        ({"content.xml": "<document-content/>"}, FileCode.DAMAGED),
        ({"content.xml": '<!DOCTYPE x [<!ENTITY e "x">]>' + odf_content("<office:text/>")}, FileCode.UNSAFE_XML),
        (
            {"content.xml": odf_content("<office:text>" + "<text:p>" * 600 + "</text:p>" * 600 + "</office:text>")},
            FileCode.DAMAGED,
        ),
        ({"META-INF/manifest.xml": "<manifest"}, FileCode.DAMAGED),
    ],
    ids=["broken content", "no body", "document type", "too deep", "broken manifest"],
)
def test_an_opendocument_file_whose_parts_are_broken_is_refused(extra: dict[str, str | bytes], code: FileCode) -> None:
    refused(extract(odt(text_p("x"), extra=extra), ODT), code)


def test_a_zip_that_says_it_is_an_opendocument_and_holds_no_content_is_damaged() -> None:
    data = packaged("application/vnd.oasis.opendocument.text", {"word/document.xml": "<w/>"})
    refused(extract(data, ODT), FileCode.DAMAGED)


@pytest.mark.parametrize("kind", ["graphics", "text-template", "formula"])
def test_an_opendocument_of_a_kind_that_is_not_read_is_unsupported(kind: str) -> None:
    refused(extract(odf(kind, "<office:drawing/>"), "application/octet-stream"), FileCode.UNSUPPORTED_TYPE)


@pytest.mark.parametrize("declared", ["text/plain", "application/octet-stream", ODT, "text/html"])
def test_a_flat_opendocument_file_is_unsupported(declared: str) -> None:
    flat = odf_content("<office:text><text:p>x</text:p></office:text>").replace("document-content", "document")
    refused(extract(flat.encode(), declared), FileCode.UNSUPPORTED_TYPE)
    assert ready(extract(b"<office:document>a note about a format</office:document>", "text/plain"))
