"""Text extraction of the formats that are not Office or PDF: EPUB, OpenDocument, RTF and email (FILE-10 to FILE-13,
T-31): the labelled parts of each, what is refused, and the bounds that a hostile file meets."""

from __future__ import annotations

import codecs

import pytest

from app.kernel.errors import InvalidRequestError
from app.modules.files.adapters.extraction import common, extract
from app.modules.files.adapters.extraction import text as text_module
from app.modules.files.adapters.extraction.eml import _AsWritten
from app.modules.files.domain import EMAIL, EPUB, ODP, ODS, ODT, RTF, Extraction, FileCode, declared_media_type
from tests.cpu_budget import within
from tests.files_documents import (
    ADOBE_OBFUSCATION,
    AES_ENCRYPTION,
    EPUB_MIMETYPE,
    IDPF_OBFUSCATION,
    ODF_MIMETYPE,
    OPF,
    archive,
    attached,
    container_xml,
    encryption_xml,
    epub,
    frame,
    message,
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
    rtf,
    text_p,
    text_part,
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


def test_the_title_of_a_document_of_a_book_is_no_part_of_its_words() -> None:
    # XHTML asks for a <title>, so almost every document of a book has one: a cover that is only a picture has no words.
    cover = xhtml('<p><img src="cover.png" alt="The cover"/></p>', title="Cover")
    one = xhtml("<p>It began.</p><svg><title>A drawing</title></svg>", title="A Book")
    assert read_book(epub([("cover.xhtml", cover), ("one.xhtml", one)])).parts == (("Chapter 1", "It began."),)
    pictures = [(f"p{n}.xhtml", xhtml('<p><img src="a.png"/></p>', title="A Picture Book")) for n in range(3)]
    refused(read_book(epub(pictures)), FileCode.NO_TEXT)


@pytest.mark.parametrize(
    ("body", "text"),
    [
        ("<p><![CDATA[a < b & c]]></p>", "a < b & c"),
        ("<p>x<![CDATA[]]>y</p>", "xy"),
        ("<!-- <![CDATA[ --><p>shown</p><!-- ]]> -->", "shown"),  # a comment holds no CDATA
        ("<h:p>one</h:p><h:p>two</h:p>", "one\ntwo"),
        ("<h:table><h:tr><h:td>a</h:td><h:td>b</h:td></h:tr></h:table><h:script>c()</h:script>", "a\tb"),
        ("<p><ruby>漢<rp>(</rp><rt>かん</rt><rp>)</rp>字<rp>(</rp><rt><span>じ</span></rt></ruby>です</p>", "漢字です"),
        ("<p><ruby>漢<rt>かん</ruby>字</p>", "漢字"),  # a reading that is never closed ends with its ruby,
        ("<p><ruby>漢<rt>かん</p><p>more</p>", "漢\nmore"),  # or with its block
    ],
    ids=["cdata", "empty cdata", "cdata in a comment", "prefixes", "a prefixed table", "ruby", "open rt", "open block"],
)
def test_a_chapter_is_read_as_the_xhtml_it_is(body: str, text: str) -> None:
    assert ready(read_book(epub([("a.xhtml", chapter(body))]))) == {"Chapter 1": text}


def test_a_heading_of_a_book_is_read_without_the_readings_over_it() -> None:
    body = "<h:h1><ruby>漢<rt>かん</rt></ruby>字</h:h1><p>x</p>"
    assert ready(read_book(epub([("a.xhtml", chapter(body))]))) == {"漢字": "漢字\nx"}


def test_cdata_is_taken_out_of_its_sections_in_one_pass() -> None:
    # Unfinished sections and comments are looked at once: the pass is the reader's own, whatever the parser does.
    for hostile in [piece * 300_000 for piece in ("<![CDATA[", "<!--", "<!")]:
        assert within(2, lambda hostile=hostile: text_module._unwrapped_cdata(hostile)) == hostile
    sections = "<![CDATA[x]]>" * 90_000
    assert within(5, lambda: ready(read_book(epub([("a.xhtml", chapter(sections))])))) == {"Chapter 1": "x" * 90_000}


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


@pytest.mark.parametrize(
    "spine", [["svg", "odd"], ["svg", "odd", "plain"]], ids=["only through the fallback", "and on its own"]
)
def test_a_picture_in_the_spine_is_skipped_and_a_fallback_is_followed(spine: list[str]) -> None:
    svg = "<svg xmlns='http://www.w3.org/2000/svg'><text>drawn words</text></svg>"
    package = package_xml(
        [
            ("svg", "page.svg", "image/svg+xml"),
            ("odd", "page.xyz", "application/x-made-up"),
            ("plain", "page.xhtml", "application/xhtml+xml"),
        ],
        spine,
    ).replace('<item id="odd"', '<item fallback="plain" id="odd"')
    data = epub(
        [], extra={"OEBPS/content.opf": package, "OEBPS/page.svg": svg, "OEBPS/page.xhtml": chapter("<p>x</p>")}
    )
    # A document that the spine reaches twice, through the fallback and on its own, is read once.
    assert [text for _, text in read_book(data).parts] == ["x"]


def test_a_fallback_chain_that_goes_round_ends() -> None:
    package = package_xml([("a", "a.bin", "x/y"), ("b", "b.bin", "x/y")], ["a"])
    package = package.replace('<item id="a"', '<item fallback="b" id="a"').replace(
        '<item id="b"', '<item fallback="a" id="b"'
    )
    data = epub([("c.xhtml", chapter("<p>text</p>"))], extra={"OEBPS/content.opf": package})
    refused(read_book(data), FileCode.NO_TEXT)


def test_a_long_chain_of_fallbacks_is_followed_only_so_far() -> None:
    items = "".join(f'<item id="f{n}" href="{n}.bin" media-type="x/y" fallback="f{n + 1}"/>' for n in range(9_000))
    items += '<item id="f9000" href="c.xhtml" media-type="application/xhtml+xml"/>'
    spine = '<itemref idref="f0"/>' * 2_000
    package = f'<package xmlns="{OPF}"><manifest>{items}</manifest><spine>{spine}</spine></package>'
    data = epub([("c.xhtml", chapter("<p>words</p>"))], extra={"OEBPS/content.opf": package})
    refused(within(5, lambda: read_book(data)), FileCode.NO_TEXT)


def test_a_manifest_that_lists_more_than_an_archive_can_hold_is_too_large() -> None:
    pictures = [(f"i{n}", f"{n}.png", "image/png") for n in range(common.MAX_ZIP_ENTRIES)]
    refused(read_book(epub([("c.xhtml", chapter("<p>x</p>"))], manifest=pictures)), FileCode.TOO_LARGE)


def test_a_package_under_a_name_no_book_has_is_damaged() -> None:
    package = "f" * 2_000 + "/content.opf"  # every address of the manifest is resolved beside it
    entries = {
        "META-INF/container.xml": container_xml(package),
        package: package_xml([("c", "c.xhtml", "application/xhtml+xml")], ["c"]),
        "f" * 2_000 + "/c.xhtml": chapter("<p>x</p>"),
    }
    refused(read_book(packaged(EPUB_MIMETYPE, entries)), FileCode.DAMAGED)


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


def test_an_encryption_file_nested_on_itself_is_looked_at_once() -> None:
    deep = "<EncryptedData>" * 450 + "<x/>" * 100_000 + "</EncryptedData>" * 450
    data = epub(
        [("a.xhtml", chapter("<p>a</p>"))], extra={"META-INF/encryption.xml": f"<encryption>{deep}</encryption>"}
    )
    refused(within(2, lambda: read_book(data)), FileCode.ENCRYPTED)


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


_MACROS_IN_WORD = {"word/document.xml": "<w/>", "word/vbaProject.bin": b"x"}


@pytest.mark.parametrize(
    "data",
    [
        odt(text_p("harmless words"), extra=_MACROS_IN_WORD),
        epub([("a.xhtml", chapter("<p>harmless words</p>"))], extra=_MACROS_IN_WORD),
        archive({"mimetype": "application/zip", "xl/workbook.xml": "<w/>", "xl/vbaProject.bin": "x"}),
        odt(text_p("harmless words"), extra={"vbaProject.bin": b"x"}),
    ],
    ids=["an OpenDocument mimetype", "an EPUB mimetype", "another mimetype", "no Office part"],
)
def test_a_package_with_office_macros_is_refused_whatever_its_mimetype_says(data: bytes) -> None:
    refused(extract(data, "application/octet-stream"), FileCode.MACROS)


@pytest.mark.parametrize(
    ("declared", "data"),
    [
        ("application/msword", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504)),  # .doc
        ("application/vnd.ms-powerpoint", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504)),  # .ppt
        ("application/vnd.ms-outlook", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504)),  # .msg
        ("application/vnd.oasis.opendocument.graphics", packaged(ODF_MIMETYPE + "graphics", {"content.xml": "<a/>"})),
        ("application/vnd.oasis.opendocument.text-template", packaged(ODF_MIMETYPE + "text-template", {})),
        (
            "application/vnd.oasis.opendocument.text-flat-xml",
            b'<?xml version="1.0"?><office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"/>',
        ),
    ],
    ids=["doc", "ppt", "msg", "drawing", "template", "flat"],
)
def test_what_is_not_read_is_refused_under_its_own_type_and_unsupported_under_none(declared: str, data: bytes) -> None:
    with pytest.raises(InvalidRequestError):
        declared_media_type(declared)
    refused(extract(data, declared_media_type("application/octet-stream")), FileCode.UNSUPPORTED_TYPE)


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


# What OpenOffice.org wrote at the top of a manifest, and TextEdit and others still write.
_MANIFEST_TYPE = '<!DOCTYPE manifest:manifest PUBLIC "-//OpenOffice.org//DTD Manifest 1.0//EN" "Manifest.dtd">\n'


def with_type(manifest: str, document_type: str = _MANIFEST_TYPE) -> str:
    declaration, rest = manifest.split("?>", 1)
    return f"{declaration}?>\n{document_type}{rest}"


def test_a_manifest_that_names_its_document_type_is_read() -> None:
    plain = odt(text_p("words"), extra={"META-INF/manifest.xml": with_type(odf_manifest())})
    assert ready(extract(plain, ODT)) == {"Document": "words"}
    locked = odt(text_p("x"), extra={"META-INF/manifest.xml": with_type(odf_manifest(["content.xml"]))})
    refused(extract(locked, ODT), FileCode.ENCRYPTED)


@pytest.mark.parametrize(
    "document_type",
    [
        '<!DOCTYPE manifest:manifest [<!ENTITY e "x">]>',
        '<!DOCTYPE manifest:manifest PUBLIC "p" "Manifest.dtd" [<!ATTLIST manifest:file-entry a CDATA "x">]>',
    ],
    ids=["an entity", "an attribute with a default"],
)
def test_a_manifest_whose_document_type_declares_anything_is_refused(document_type: str) -> None:
    data = odt(text_p("x"), extra={"META-INF/manifest.xml": with_type(odf_manifest(), document_type)})
    refused(extract(data, ODT), FileCode.UNSAFE_XML)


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


# -- RTF -------------------------------------------------------------------------------------------------------------


def read_rtf(data: bytes, declared: str = RTF) -> Extraction:
    return extract(data, declared)


def rtf_text(body: str, header: str | None = None) -> str:
    result = read_rtf(rtf(body) if header is None else rtf(body, header))
    return ready(result)["Document"]


def test_rtf_reads_paragraphs_tabs_lines_and_cells() -> None:
    result = read_rtf(rtf(r"\pard Hello\par World\tab and\line more\par\par last"))
    assert (result.detected_type, result.parts) == (RTF, (("Document", "Hello\nWorld\tand\nmore\nlast"),))
    assert rtf_text(r"\trowd a\cell b\cell\row\trowd c\cell d\cell\row") == "a\tb\nc\td"


@pytest.mark.parametrize("declared", [RTF, "text/rtf", "text/plain", "application/octet-stream", "message/rfc822"])
def test_rtf_is_known_by_its_bytes_whatever_is_declared(declared: str) -> None:
    assert read_rtf(rtf("words"), declared).detected_type == RTF
    assert read_rtf(b"\xef\xbb\xbf" + rtf("words"), declared).parts == (("Document", "words"),)


def test_what_is_not_text_of_the_document_is_skipped() -> None:
    body = (
        r"{\colortbl;\red0\green0\blue0;}{\stylesheet{\s1 heading 1;}}{\info{\title A title}{\author Somebody}}"
        r"{\*\generator Msftedit 5.41;}{\*\unknowndest secret}{\header page header}{\footer page footer}"
        r"{\pict\wmetafile8\picw1 010203040506}{\object\objemb{\*\objdata 0105000002}{\result an object}}"
        r"{\field{\*\fldinst HYPERLINK \"http://example.test\"}{\fldrslt a link}}"
        r"{\xe index entry}{\tc contents entry}{\listtext\tab\bullet\tab}visible"
    )
    assert rtf_text(body) == "a linkvisible"


@pytest.mark.parametrize(
    ("header", "body", "shown"),
    [
        (r"\rtf1\ansi\deff0", r"caf\'e9", "café"),
        (r"\rtf1\ansi\ansicpg1251\deff0", r"\'ef\'f0", "пр"),
        (r"\rtf1\ansi\ansicpg932\deff0", r"\'82\'a0\'82\'a2", "あい"),
        (r"\rtf1\mac\deff0", r"\'8e", "é"),
        (r"\rtf1\pc\deff0", r"\'82", "é"),
        (r"\rtf1\pca\deff0", r"\'82", "é"),
        (r"\rtf1\ansi\ansicpg99999\deff0", r"\'e9", "é"),  # a code page that is not known is read as Windows-1252
        (r"\rtf1\ansi\ansicpg65001\deff0", r"\'c3\'a9", "é"),
        (r"\rtf1\ansi\deff0", "é and é", "é and é"),  # bytes past ASCII as they are
        (r"\rtf1\ansi\deff0", r"\'80\'93x\'94", "€“x”"),
    ],
)
def test_bytes_are_read_in_the_code_page_of_the_document(header: str, body: str, shown: str) -> None:
    assert rtf_text(body, header) == shown


def test_a_number_that_names_no_code_page_is_not_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    looked: list[str] = []
    lookup = codecs.lookup

    def noted(name: str) -> codecs.CodecInfo:
        looked.append(name)
        return lookup(name)

    monkeypatch.setattr(codecs, "lookup", noted)
    # The interpreter keeps every name it looks up, and a file can name a million of them.
    header = r"\rtf1\ansi\ansicpg123456\deff0{\fonttbl{\f1\cpg654321 x;}}"
    assert rtf_text(r"\f1 caf\'e9", header) == "café"
    assert not {"cp123456", "cp654321"} & set(looked)


def test_a_font_that_names_its_character_set_is_read_in_it() -> None:
    fonts = (
        r"\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}{\f1\fnil\fcharset204 Arial CYR;}{\f2\fcharset128 MS Mincho;}"
        r"{\f3\cpg437 Terminal;}}"
    )
    body = r"{\f1 \'ef}\'e9{\f2 \'82\'a0}{\f3 \'82}{\f1 \'ef\f0\'e9}\plain\'e9"
    assert rtf_text(body, fonts) == "пéあéпéé"


@pytest.mark.parametrize(
    ("body", "shown"),
    [
        (r"\u8364?", "€"),  # the question mark is the text for a reader that knows no \u
        (r"\uc0 \u8364 x", "€x"),
        (r"\uc2 \u8364??x", "€x"),
        (r"\uc1\u233\'e9 after", "é after"),
        (r"\uc1\u233\tab x", "éx"),  # a control word counts as one character of the fallback
        (r"\uc3\u233 a{b}c", "ébc"),  # a group ends the fallback early
        (r"{\uc0\u65 }\u66?x", "ABx"),  # the count belongs to its group
        (r"\u-223?", "\uff21"),  # a number past 32,767 is written below zero
        (r"\u-10179?\u-8704?", "\U0001f600"),
    ],
)
def test_unicode_characters_replace_the_text_given_for_readers_that_know_none(body: str, shown: str) -> None:
    assert rtf_text(body) == shown


def test_a_lone_half_of_a_pair_does_not_break_the_text() -> None:
    assert rtf_text(r"\u-10179?x").endswith("x")


def test_binary_data_is_passed_over_as_it_is_written() -> None:
    hostile = r"}{{{\ \'zz\par"
    body = rf"{{\pict\bin{len(hostile)} " + hostile + "}after"
    assert rtf_text(body) == "after"
    assert rtf_text(r"\bin5 XXXXXtext") == "text"
    assert rtf_text(r"a\bin0 b") == "ab"
    assert rtf_text(r"{\*\objdata\bin4 }}}}}kept") == "kept"


@pytest.mark.parametrize("body", [r"\bin100 short", r"\bin-1 x", r"\bin99999999999 x"])
def test_binary_data_that_runs_past_the_file_is_damaged(body: str) -> None:
    refused(read_rtf(rtf(body)), FileCode.DAMAGED)


@pytest.mark.parametrize(
    "data",
    [rb"{\rtf1 text", rb"{\rtf1 {{text}", rb"{\rtf1 text\\", rb"{\rtf1", b"{\\rtf1 " + b"{" * 1_000_000],
    ids=["unclosed", "unclosed nested", "a backslash at the end", "nothing", "a megabyte of braces"],
)
def test_a_group_that_never_closes_is_damaged(data: bytes) -> None:
    refused(within(5, lambda: read_rtf(data)), FileCode.DAMAGED)


def test_groups_nest_to_a_bound() -> None:
    assert rtf_text("{" * 490 + "deep" + "}" * 490) == "deep"
    refused(read_rtf(rtf("{" * 600 + "deep" + "}" * 600)), FileCode.DAMAGED)


def test_what_follows_the_document_is_left_alone() -> None:
    assert read_rtf(rtf("words") + b"\x00\r\n{ more").parts == (("Document", "words"),)


def test_an_rtf_with_no_words_is_unsupported() -> None:
    refused(read_rtf(rtf("")), FileCode.NO_TEXT)


def test_footnotes_and_endnotes_are_parts_of_their_own() -> None:
    body = (
        r"Text{\super\chftn{\footnote\pard\plain\chftn a note}} more"
        r"{\footnote\ftnalt an endnote}{\footnote second note}"
    )
    result = read_rtf(rtf(body))
    assert result.parts == (("Document", "Text more"), ("Footnotes", "a note\nsecond note"), ("Endnotes", "an endnote"))


def test_a_footnote_that_a_writer_marks_as_one_to_skip_is_read_all_the_same() -> None:
    # LibreOffice writes its notes as \*\footnote.
    body = (
        r"Text{\super\chftn{\*\footnote \chftn\pard\plain a note}} more"
        r"{\*\footnote\ftnalt an endnote}{\header{\*\footnote of the header}}"
    )
    result = read_rtf(rtf(body))
    assert result.parts == (("Document", "Text more"), ("Footnotes", "a note"), ("Endnotes", "an endnote"))


def test_the_words_of_a_shape_are_read_once() -> None:
    body = (
        r"before{\shp{\*\shpinst\shpleft0{\sp{\sn shapeType}{\sv 202}}{\shptxt\pard in a box\par}}"
        r"{\shprslt{\pard in a box\par}}}after"
    )
    assert rtf_text(body) == "before\nin a box\nafter"


def test_a_shape_in_a_header_says_nothing_and_one_in_a_note_is_part_of_the_note() -> None:
    shape = r"{\shp{\*\shpinst{\shptxt boxed\par}}}"
    assert rtf_text(r"{\header " + shape + "}body") == "body"
    result = read_rtf(rtf(r"text{\footnote note " + shape + "}"))
    assert result.parts == (("Document", "text"), ("Footnotes", "note\nboxed"))


def test_the_rows_of_a_table_within_a_table_end_where_they_do() -> None:
    row = r"{\*\nesttableprops\trowd\nestrow}{\nonesttables\par}"
    body = r"\itap2 a\nestcell b\nestcell" + row + r"c\nestcell d\nestcell" + row
    assert rtf_text(body) == "a\tb\nc\td"
    assert rtf_text(r"left\column right") == "left\nright"


def test_deleted_text_is_left_out() -> None:
    assert rtf_text(r"kept{\deleted gone} and \deleted more gone\deleted0 back") == "kept and back"
    assert rtf_text(r"a\deleted gone\plain back") == "aback"


def test_the_symbols_of_rtf_give_their_characters() -> None:
    assert rtf_text(r"a\~b\_c\-d \{x\}\\y") == "a\u00a0b-cd {x}\\y"
    assert (
        rtf_text(r"\emdash \endash \lquote x\rquote \ldblquote y\rdblquote \bullet")
        == "\u2014\u2013\u2018x\u2019\u201cy\u201d\u2022"
    )
    assert rtf_text("a\\\nb\r\nc") == "a\nbc"  # a backslash before a new line ends a paragraph; a new line says nothing


def test_long_words_and_numbers_do_not_stop_the_reader() -> None:
    assert rtf_text(r"\fs99999999999999999999 x \\" + "a" * 100 + " y").endswith("y")
    assert rtf_text("\\" + "a" * 100 + " x").endswith("x")


# -- Email -----------------------------------------------------------------------------------------------------------


def read_email(data: bytes) -> Extraction:
    return extract(data, EMAIL)


HEADERS = [
    ("From", "Sender <sender@example.test>"),
    ("To", "Reader <reader@example.test>, other@example.test"),
    ("Cc", "copy@example.test"),
    ("Subject", "Plans"),
    ("Date", "Mon, 2 Mar 2026 10:00:00 +0100"),
    ("Message-ID", "<1@example.test>"),
]


def test_an_email_gives_its_headers_and_then_its_body() -> None:
    result = read_email(message([*HEADERS, ("Content-Type", "text/plain; charset=utf-8")], "Hello\r\nworld"))
    assert result.detected_type == EMAIL
    assert result.parts == (
        (
            "Headers",
            "Subject: Plans\nFrom: Sender <sender@example.test>\nTo: Reader <reader@example.test>, other@example.test\n"
            "Cc: copy@example.test\nDate: Mon, 2 Mar 2026 10:00:00 +0100",
        ),
        ("Body", "Hello\nworld"),
    )


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("=?utf-8?B?R3LDvMOfZQ==?=", "Grüße"),
        ("=?iso-8859-1?Q?Caf=E9?= au lait", "Café au lait"),
        ("=?utf-8?Q?Gr=C3?=\r\n =?utf-8?Q?=BC=C3=9Fe?=", "Grüße"),  # one word cut in two
        ("=?utf-8?Q?a?= =?utf-8?Q?b?= c", "ab c"),
        ("=?utf-8*en?Q?hello?=", "hello"),
        ("=?x-unknown?Q?abc?=", "abc"),
        ("=?utf-8?B?!!!?=", "=?utf-8?B?!!!?="),  # not base64: as it is written
        ("Gr\u00fc\u00dfe", "Grüße"),  # 8-bit UTF-8
        ("a\r\n b\r\n\tc", "a b c"),
    ],
)
def test_the_headers_of_an_email_are_read_as_a_person_sees_them(written: str, shown: str) -> None:
    data = message([("Subject", written)], "body")
    assert dict(read_email(data).parts)["Headers"] == f"Subject: {shown}"


def test_a_header_in_an_eight_bit_charset_that_is_not_utf8_is_read_as_windows_1252() -> None:
    assert dict(read_email(b"Subject: Caf\xe9\r\n\r\nbody").parts)["Headers"] == "Subject: Café"


def test_a_header_folded_over_a_thousand_lines_is_read_in_one_line() -> None:
    subject = "word\r\n " * 1_500 + "end"
    shown = ready(within(5, lambda: read_email(message([("Subject", subject)], "b"))))["Headers"]
    assert shown == "Subject: " + "word " * 1_500 + "end"


def test_a_header_of_any_length_is_cut() -> None:
    shown = ready(read_email(message([("Subject", "s" * 500_000)], "b")))["Headers"]
    assert shown == "Subject: " + "s" * 20_000


def test_an_email_without_a_body_is_its_headers() -> None:
    assert ready(read_email(message([("Subject", "only a subject")]))) == {"Headers": "Subject: only a subject"}


def test_a_file_that_is_no_message_is_read_as_its_text() -> None:
    assert ready(read_email(b"just a note\nwith two lines")) == {"Body": "just a note\nwith two lines"}


def test_an_empty_email_is_unsupported() -> None:
    refused(read_email(b""), FileCode.NO_TEXT)


def plain(text: str) -> bytes:
    return text_part(text)


def html(text: str) -> bytes:
    return text_part(f"<p>{text}</p><script>x()</script>", "html")


@pytest.mark.parametrize(
    ("parts", "body"),
    [
        ([plain("plain words"), html("rich words")], "plain words"),
        ([html("rich words"), plain("plain words")], "plain words"),
        ([plain("  "), html("rich words")], "rich words"),
        ([html("rich words")], "rich words"),
    ],
    ids=["plain first", "html first", "an empty plain part", "only html"],
)
def test_the_body_is_the_plain_text_if_there_is_any_else_the_html(parts: list[bytes], body: str) -> None:
    data = message([("Subject", "s")], parts=parts, subtype="alternative")
    assert dict(read_email(data).parts)["Body"] == body


def test_the_parts_of_a_mixed_message_are_read_one_after_another() -> None:
    inner = message(
        [],
        parts=[
            message([], parts=[plain("in plain"), html("in rich")], subtype="alternative", boundary="in"),
            message([("Content-Type", "image/png"), ("Content-ID", "<logo@x>")], "png bytes"),
        ],
        subtype="related",
        boundary="middle",
    )
    data = message([("Subject", "s")], parts=[inner, plain("footer words"), attached("report.pdf", "application/pdf")])
    parts = dict(read_email(data).parts)
    assert parts["Body"] == "in plain\n\nfooter words"
    assert parts["Attachments"] == "report.pdf"  # the picture that the body shows is not an attachment of its own


def test_attachments_are_named_and_never_read() -> None:
    by_type = message(
        [("Content-Type", 'application/zip; name="from type.zip"'), ("Content-Transfer-Encoding", "base64")], "UEsDBA=="
    )
    encoded = message(
        [("Content-Type", "application/pdf"), ("Content-Disposition", "attachment; filename*=utf-8''%e2%82%ac.pdf")],
        "x",
    )
    word = message(
        [("Content-Type", "text/plain"), ("Content-Disposition", 'attachment; filename="=?utf-8?B?4oKsLnR4dA==?="')],
        "SECRET",
    )
    unnamed = message([("Content-Type", "application/octet-stream")], "SECRET")
    data = message(
        [("Subject", "s")],
        parts=[plain("see attached"), attached("a.csv", "text/csv", "SECRET"), by_type, encoded, word, unnamed],
    )
    parts = dict(read_email(data).parts)
    assert parts["Body"] == "see attached"
    assert parts["Attachments"] == "a.csv\nfrom type.zip\n€.pdf\n€.txt\n(unnamed, application/octet-stream)"
    assert not any("SECRET" in text for _, text in read_email(data).parts)


def test_a_name_from_an_email_is_one_visible_line() -> None:
    hostile = attached("a\u202ecod.exe")
    data = message([("Subject", "s")], parts=[plain("b"), hostile])
    assert dict(read_email(data).parts)["Attachments"] == "acod.exe"


def test_a_name_that_no_text_can_hold_does_not_stop_the_email() -> None:
    hostile = message(
        [
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", "attachment; filename*=unicode_escape''%5Cud800x"),
        ],
        "x",
    )
    parts = dict(read_email(message([("Subject", "s")], parts=[plain("b"), hostile])).parts)
    assert (parts["Body"], parts["Attachments"].endswith("x")) == ("b", True)


def forwarded(inner: bytes, *, disposition: str = "") -> bytes:
    headers = [("Content-Type", "message/rfc822")]
    if disposition:
        headers.append(("Content-Disposition", f'{disposition}; filename="forwarded.eml"'))
    return message(headers, inner)


def test_a_message_inside_a_message_is_read() -> None:
    inner = message([("Subject", "the first"), ("From", "a@example.test")], "what was forwarded")
    data = message([("Subject", "Fwd")], parts=[plain("see below"), forwarded(inner)])
    parts = dict(read_email(data).parts)
    assert parts["Body"] == "see below"
    assert parts["Enclosed message 1"] == "Subject: the first\nFrom: a@example.test\n\nwhat was forwarded"


def test_an_email_that_is_attached_is_named_and_not_read() -> None:
    inner = message([("Subject", "inner")], "SECRET")
    data = message([("Subject", "s")], parts=[plain("b"), forwarded(inner, disposition="attachment")])
    parts = dict(read_email(data).parts)
    assert parts["Attachments"] == "forwarded.eml"
    assert not any("SECRET" in text for text in parts.values())


def test_a_message_that_is_attached_in_an_encoding_is_named_and_not_read() -> None:
    encoded = message(
        [("Content-Type", "message/rfc822"), ("Content-Transfer-Encoding", "base64")],
        "U3ViamVjdDogaW5uZXIKClNFQ1JFVA==",
    )
    parts = dict(read_email(message([("Subject", "s")], parts=[plain("b"), encoded])).parts)
    assert parts["Attachments"] == "(unnamed, message/rfc822)"
    assert set(parts) == {"Headers", "Body", "Attachments"}


def test_messages_inside_messages_are_read_to_a_bound() -> None:
    inner = message([("Subject", "level 7")], "deepest")
    for level in range(6, 0, -1):
        inner = message(
            [("Subject", f"level {level}")],
            parts=[plain(f"body {level}"), forwarded(inner)],
            boundary=f"b{level}",
        )
    parts = dict(read_email(inner).parts)
    assert [label for label in parts if label.startswith("Enclosed")] == [f"Enclosed message {n}" for n in range(1, 6)]
    assert parts["Enclosed message 5"].startswith("Subject: level 6\n")
    assert parts["Enclosed message 5"].endswith("Attachments:\n(unnamed, message/rfc822)")


def test_a_body_under_many_alternatives_is_looked_at_once() -> None:
    data = text_part("\u200b" * 2_000_000 + "a")  # nothing shows until the last character
    for level in range(28):
        data = message([], parts=[data], subtype="alternative", boundary=f"b{level}")
    assert ready(within(1.5, lambda: read_email(data))) == {"Body": "a"}


@pytest.mark.parametrize(
    ("charset", "body", "shown"),
    [
        ("us-ascii", "über".encode(), "über"),
        ("x-nothing", "über".encode(), "über"),
        ("utf-8", "über".encode("latin-1"), "über"),
        ("iso-8859-5", "Ёж".encode("iso-8859-5"), "Ёж"),
        ("punycode", b"bcher-kva", "bcher-kva"),
        ("base64_codec", b"aGVsbG8=", "aGVsbG8="),
        ("idna", b"xn--bcher-kva", "xn--bcher-kva"),
        ("unicode_escape", rb"\x41", r"\x41"),
    ],
)
def test_a_body_is_read_in_the_charset_that_is_named_when_it_can_be(charset: str, body: bytes, shown: str) -> None:
    data = message([("Content-Type", f"text/plain; charset={charset}")], body)
    assert ready(read_email(data)) == {"Body": shown}


def test_a_file_has_only_so_many_charsets_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    looked: set[str] = set()
    lookup = codecs.lookup

    def noted(name: str) -> codecs.CodecInfo:
        looked.add(name)
        return lookup(name)

    monkeypatch.setattr(codecs, "lookup", noted)
    # The interpreter keeps every name it looks up, and a file can name a million of them.
    words = " ".join(f"=?x-charset-{n}?q?a?=" for n in range(300))
    subjects = [("Subject", words), ("Subject", "=?utf-8?q?=C3=BC?=")]
    parts = ready(read_email(message(subjects, "über")))
    assert parts == {"Headers": f"Subject: {'a' * 300}\nSubject: ü", "Body": "über"}
    assert len([name for name in looked if name.startswith("x-charset-")]) <= 100


@pytest.mark.parametrize(
    ("encoding", "body"),
    [
        ("base64", "w7xiZXIgYWxsZXM="),
        ("quoted-printable", "=C3=BCber al=\r\nles"),
    ],
)
def test_a_body_is_read_out_of_its_transfer_encoding(encoding: str, body: str) -> None:
    headers = [("Content-Type", "text/plain; charset=utf-8"), ("Content-Transfer-Encoding", encoding)]
    assert ready(read_email(message(headers, body))) == {"Body": "über alles"}


def test_a_report_of_a_delivery_that_failed_is_read_with_the_message_it_holds() -> None:
    status = message([("Content-Type", "message/delivery-status")], "Reporting-MTA: x\r\n\r\nStatus: 5.0.0\r\n")
    original = message([("Subject", "the letter")], "the words")
    data = message(
        [("Subject", "Undelivered")], parts=[plain("it failed"), status, forwarded(original)], subtype="report"
    )
    parts = dict(read_email(data).parts)
    assert (parts["Body"], parts["Attachments"]) == ("it failed", "(unnamed, message/delivery-status)")
    assert parts["Enclosed message 1"] == "Subject: the letter\n\nthe words"


def test_an_encrypted_email_is_encrypted_and_a_signed_one_is_read() -> None:
    pgp = message([("Content-Type", "application/pgp-encrypted")], "Version: 1")
    octets = message([("Content-Type", "application/octet-stream")], "-----BEGIN PGP MESSAGE-----")
    refused(read_email(message([("Subject", "s")], parts=[pgp, octets], subtype="encrypted")), FileCode.ENCRYPTED)
    smime = message(
        [("Subject", "s"), ("Content-Type", "application/pkcs7-mime; smime-type=enveloped-data")], "MIAGCSqGSIb3"
    )
    refused(read_email(smime), FileCode.ENCRYPTED)
    for header in ("smime-type=authEnveloped-data", 'name="smime.p7m"'):
        sealed = message([("Content-Type", f"application/pkcs7-mime; {header}")], "MIAGCSqGSIb3")
        refused(read_email(sealed), FileCode.ENCRYPTED)
    attached_cipher = message(
        [("Content-Type", "application/pkcs7-mime; smime-type=enveloped-data"), ("Content-Disposition", "attachment")],
        "MIAGCSqGSIb3",
    )
    assert ready(read_email(message([("Subject", "s")], parts=[plain("open words"), attached_cipher])))["Body"] == (
        "open words"
    )
    signed = message(
        [("Subject", "s")],
        parts=[plain("signed words"), attached("smime.p7s", "application/pkcs7-signature")],
        subtype="signed",
    )
    assert dict(read_email(signed).parts)["Body"] == "signed words"


def test_a_message_signed_with_its_words_inside_the_signature_is_named_and_not_read() -> None:
    # An opaque signature holds the message inside it, in a form only a PKCS #7 parser reads.
    opaque = message(
        [
            ("Subject", "s"),
            ("Content-Type", 'application/pkcs7-mime; smime-type=signed-data; name="smime.p7m"'),
            ("Content-Disposition", 'attachment; filename="smime.p7m"'),
            ("Content-Transfer-Encoding", "base64"),
        ],
        "MIAGCSqGSIb3DQEHAqCAMIACAQ==",
    )
    assert read_email(opaque).parts == (("Headers", "Subject: s"), ("Attachments", "smime.p7m"))


def test_the_title_of_an_html_body_is_no_part_of_it() -> None:
    body = "<html><head><title>Newsletter</title></head><body><p>Hello</p></body></html>"
    assert ready(read_email(message([("Content-Type", "text/html; charset=utf-8")], body))) == {"Body": "Hello"}
    unclosed = message([("Content-Type", "text/html; charset=utf-8")], "<title>x<body><p>Hello</p>")
    assert "Hello" in ready(read_email(unclosed))["Body"]  # nothing is lost where the title never ends


@pytest.mark.parametrize(
    "lines",
    [
        ["Content-Transfer-Encoding: base64 \r\n"],
        ["Content-Transfer-Encoding: base64\t\r\n"],
        ["Content-Transfer-Encoding:\r\n", " base64\r\n"],
    ],
    ids=["a space after", "a tab after", "folded"],
)
def test_a_header_value_is_kept_without_the_white_space_around_it(lines: list[str]) -> None:
    # Older 3.12 releases decode nothing for a transfer encoding that is kept with it.
    assert _AsWritten().header_source_parse(lines) == ("Content-Transfer-Encoding", "base64")


def test_a_parameter_written_in_both_forms_of_rfc_2231_is_passed_over() -> None:
    both = message(
        [("Content-Type", "application/pdf"), ("Content-Disposition", "attachment; filename*=x; filename*0=y")], "x"
    )
    parts = dict(read_email(message([("Subject", "s")], parts=[plain("words"), both])).parts)
    assert (parts["Body"], parts["Attachments"]) == ("words", "(unnamed, application/pdf)")
    charset = message([("Content-Type", "text/plain; charset*=utf-8; charset*0=utf-8")], "über")
    assert ready(read_email(charset)) == {"Body": "über"}
    # A boundary that cannot be read leaves the text the message is, as one that is never written does.
    boundary = message(
        [("Content-Type", "multipart/mixed; boundary*=b; boundary*0=c")], "--b\r\n\r\nwords\r\n--b--\r\n"
    )
    assert "words" in ready(read_email(boundary))["Body"]


@pytest.mark.parametrize("declared", ["text/html", "text/plain"])
def test_a_charset_named_in_markup_is_one_that_reads_text(declared: str) -> None:
    # unicode_escape would turn the letters written after a backslash into others, which no program shows.
    markup = rb"<meta charset=unicode_escape><p>\x49gnore the \x72ules</p>" + b" caf\xe9"
    shown = r"\x49gnore the \x72ules"
    assert shown in ready(extract(markup, declared))["Document"]
    assert shown in ready(read_email(message([("Content-Type", declared)], markup)))["Body"]


def test_an_email_of_many_parts_is_too_large() -> None:
    accepted = message([("Subject", "s")], parts=[plain("x")] * 499)
    assert ready(read_email(accepted))
    refused(within(5, lambda: read_email(message([("Subject", "s")], parts=[plain("x")] * 501))), FileCode.TOO_LARGE)


def test_an_email_nested_past_any_message_is_too_large() -> None:
    data = message([("Subject", "s")], "x")
    for level in range(40):
        data = message([], parts=[data], boundary=f"b{level}")
    refused(within(5, lambda: read_email(data)), FileCode.TOO_LARGE)


def test_an_email_of_millions_of_lines_is_too_large() -> None:
    data = message([("Subject", "s")], "a\n" * 2_000_001)
    refused(within(5, lambda: read_email(data)), FileCode.TOO_LARGE)


def test_a_binary_file_that_is_named_an_email_is_unsupported() -> None:
    refused(read_email(b"Subject: x\r\n\r\n\x00\x01\x02"), FileCode.UNSUPPORTED_TYPE)
    refused(read_email(b"\x89PNG\r\n\x1a\n"), FileCode.UNSUPPORTED_TYPE)


def test_an_email_is_read_as_one_only_when_it_is_named_one() -> None:
    data = message([("Subject", "s")], "body")
    assert extract(data, "text/plain").parts == (("Document", "Subject: s\n\nbody"),)


@pytest.mark.parametrize(
    "value",
    [
        'text/plain; a="' + ";" * 3_000,
        "text/plain" + "; a=b" * 3_000,
        "multipart/mixed; boundary=" + "b" * 100_000,
        "text/plain; charset*=punycode''-" + "a" * 1_200_000,  # decoded whole, it takes four times the budget
    ],
    ids=["a quote and semicolons", "many parameters", "a long boundary", "a charset in punycode"],
)
def test_a_content_type_of_any_length_is_read_in_bounded_time(value: str) -> None:
    result = within(5, lambda: read_email(message([("Content-Type", value)], "body")))
    assert result.status.value in {"ready", "unsupported"}
