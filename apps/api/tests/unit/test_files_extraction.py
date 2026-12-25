"""Text extraction from bytes (FILE-06, T-31): the labelled parts of each kind of file, what is refused, and the
bounds that a hostile file meets."""

from __future__ import annotations

import io
import time
import tracemalloc
import zipfile
from collections.abc import Callable
from decimal import Decimal

import cryptography  # noqa: F401  # pypdf opens an AES file only with it; this project has it through pyjwt[crypto]
import pytest
from pypdf import PdfWriter

from app.modules.files.adapters.extraction import common, extract, office
from app.modules.files.adapters.extraction.common import Parts, UnreadableError, feed, xml_parser
from app.modules.files.domain import (
    DOCX,
    EMAIL,
    EPUB,
    ODS,
    ODT,
    PPTX,
    RTF,
    XLSX,
    Extraction,
    FileCode,
    FileStatus,
    names_no_place,
)
from tests.cpu_budget import within
from tests.files_documents import (
    R,
    S,
    archive,
    cell_styles,
    docx,
    drawing_paragraph,
    epub,
    message,
    number_cell,
    odf_cell,
    odf_row,
    ods,
    odt,
    paragraph,
    pdf,
    pptx,
    raw_pdf,
    rtf,
    shared_cell,
    styled_cell,
    table,
    text_box,
    text_p,
    word_xml,
    xhtml,
    xlsx,
)


def ready(result: Extraction) -> dict[str, str]:
    assert (result.status, result.code) == (FileStatus.READY, None), result.code
    return dict(result.parts)


def refused(result: Extraction, code: FileCode) -> Extraction:
    unsupported = code in {FileCode.NO_TEXT, FileCode.UNSUPPORTED_TYPE, FileCode.ENCRYPTED, FileCode.MACROS}
    assert result.code is code, result.code
    assert result.status is (FileStatus.UNSUPPORTED if unsupported else FileStatus.FAILED)
    assert result.parts == ()
    return result


# -- PDF -------------------------------------------------------------------------------------------------------------


def test_a_pdf_gives_one_part_per_page() -> None:
    result = extract(pdf(["First (page)", "", "Third page"]), "application/pdf")
    assert result.detected_type == "application/pdf"
    assert result.parts == (("Page 1", "First (page)"), ("Page 3", "Third page"))


def test_a_pdf_with_no_text_layer_is_unsupported() -> None:
    refused(extract(pdf(["", ""]), "application/pdf"), FileCode.NO_TEXT)


def encrypted(data: bytes, user: str, owner: str | None = None) -> bytes:
    writer = PdfWriter(clone_from=io.BytesIO(data))
    writer.encrypt(user_password=user, owner_password=owner, algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_pdf_that_needs_a_password_is_unsupported_and_one_that_opens_without_is_read() -> None:
    refused(extract(encrypted(pdf(["secret text"]), "hunter2"), "application/pdf"), FileCode.ENCRYPTED)
    assert ready(extract(encrypted(pdf(["open text"]), "", "owner"), "application/pdf")) == {"Page 1": "open text"}


def test_a_damaged_pdf_fails() -> None:
    refused(extract(b"%PDF-1.7\nnot a document at all", "application/pdf"), FileCode.DAMAGED)


def test_a_pdf_past_the_page_bound_fails_before_its_pages_are_read() -> None:
    refused(extract(pdf(["x"] * 2_001), "application/pdf"), FileCode.TOO_LARGE)


def test_a_pdf_without_its_table_is_repaired_only_up_to_75_mb() -> None:
    """FILE-06, T-31: to repair a broken cross-reference table pypdf reads the whole file once more, which since 7 it
    does for a file of up to 75 MB only. A larger one is damaged or too large, by how its table is broken; only
    ``FILES_MAX_BYTES`` above that lets it in."""
    body = pdf(["kept text"]).partition(b"xref\n0 ")[0]
    trailer = b"\ntrailer\n<< /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"

    def no_table(padding: bytes) -> bytes:
        return body + padding + trailer % 999_999_999

    def broken_line(padding: bytes) -> bytes:  # where a subsection of the table should name its first object
        return body + padding + b"xref\n/X" + trailer % len(body + padding)

    large = b"%" + b"a" * 75_000_000 + b"\n"
    for damaged, code in ((no_table, FileCode.DAMAGED), (broken_line, FileCode.TOO_LARGE)):
        assert ready(extract(damaged(b""), "application/pdf")) == {"Page 1": "kept text"}
        refused(extract(damaged(large), "application/pdf"), code)


@pytest.mark.parametrize(
    ("cmap", "code"),
    [
        (b"beginbfchar\n" + b"00 " * 2_000_000 + b"\nendbfchar", FileCode.TOO_LARGE),
        (b"beginbfrange\n00 ff " + b"00 " * 2_000_000 + b"\nendbfrange", None),
    ],
    ids=["a line of characters", "a line of a range"],
)
def test_a_line_of_millions_in_a_character_map_is_not_split_whole(cmap: bytes, code: FileCode | None) -> None:
    """FILE-06, T-31, CVE-2026-150312: a few kilobytes of a PDF. pypdf before 7.2 split the whole line into its words
    before it looked at how many there were, and took well over 100 MB."""
    data = raw_pdf(b"BT /F1 12 Tf (a) Tj ET", to_unicode=cmap)
    assert len(data) < 20_000
    tracemalloc.start()
    try:
        result = extract(data, "application/pdf")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.code is code, result.code
    assert peak < 60_000_000


def test_a_character_map_is_counted_before_it_is_cut() -> None:
    """FILE-06, T-31: 24 KB of a PDF. pypdf before 7.3.1 cut the whole map at every ``<`` before it counted anything,
    and asked for some 800 MB, which only Linux's limit on the reading process stopped."""
    data = raw_pdf(b"BT /F1 12 Tf (a) Tj ET", to_unicode=b"<00>" * 6_000_000)
    assert len(data) < 30_000
    tracemalloc.start()
    try:
        result = extract(data, "application/pdf")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.code is FileCode.TOO_LARGE, result.code
    assert peak < 200_000_000


# -- Word ------------------------------------------------------------------------------------------------------------


def test_word_headings_start_parts_and_tables_text_boxes_and_footnotes_are_read() -> None:
    styles = (
        '<w:style w:type="paragraph" w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Plain"><w:name w:val="Plain"/></w:style>'
    )
    body = (
        paragraph("Before any heading")
        + paragraph("Chapter one", "berschrift1")
        + table([["a", "b"], ["c", "d"]])
        + text_box("Inside a box")
        + paragraph("Body text", "Plain")
        + paragraph("Chapter two", "Heading2")
        + "<w:p><w:r><w:t>one</w:t><w:tab/><w:t>two</w:t><w:br/><w:t>three</w:t></w:r>"
        "<w:del><w:r><w:delText>gone</w:delText></w:r></w:del>"
        "<w:r><w:instrText>PAGE</w:instrText></w:r></w:p>"
    )
    footnotes = (
        f'<w:footnote w:type="separator" w:id="0">{paragraph("sep")}</w:footnote>'
        f'<w:footnote w:id="1">{paragraph("A footnote")}</w:footnote>'
    )
    result = extract(docx(body, footnotes=footnotes, styles=styles), DOCX)
    assert result.detected_type == DOCX
    assert result.parts == (
        ("Document", "Before any heading"),
        ("Chapter one", "Chapter one\na\tb\nc\td\nInside a box\nBody text"),
        ("Chapter two", "Chapter two\none\ttwo\nthree"),
        ("Footnotes", "A footnote"),
    )


def test_a_word_document_with_no_text_is_unsupported() -> None:
    refused(extract(docx("<w:p/>"), DOCX), FileCode.NO_TEXT)


# -- PowerPoint ------------------------------------------------------------------------------------------------------


def test_powerpoint_gives_one_part_per_slide_in_presentation_order_with_notes() -> None:
    slides = [
        (drawing_paragraph("Title") + drawing_paragraph("Point"), drawing_paragraph("Say this")),
        (drawing_paragraph("Second") + drawing_paragraph("7", field="slidenum"), None),
    ]
    result = extract(pptx(slides), PPTX)
    assert result.detected_type == PPTX
    assert result.parts == (("Slide 1", "Title\nPoint\nNotes:\nSay this"), ("Slide 2", "Second"))


# -- Excel -----------------------------------------------------------------------------------------------------------


def test_excel_gives_one_part_per_sheet_with_rows_as_tab_separated_text() -> None:
    rows = (
        f'<row r="1">{shared_cell("A1", 0)}{shared_cell("C1", 1)}</row>'
        f'<row r="2">{number_cell("A2", "1.5")}<c r="B2" t="b"><v>1</v></c>'
        '<c r="C2" t="inlineStr"><is><t>inline</t></is></c><c r="D2" t="str"><f>A1</f><v>formula</v></c></row>'
    )
    strings = ["Name", "Total"]
    result = extract(
        xlsx([("Budget", rows), ("Empty", ""), ("Notes", f"<row>{shared_cell('A1', 1)}</row>")], strings=strings), XLSX
    )
    assert result.detected_type == XLSX
    assert result.parts == (("Sheet Budget", "Name\t\tTotal\n1.5\tTRUE\tinline\tformula"), ("Sheet Notes", "Total"))


def test_a_million_empty_rows_cost_little() -> None:
    rows = '<row r="1"/>' * 1_000_000 + f'<row r="1000001">{number_cell("A1000001", "42")}</row>'
    started = time.monotonic()
    assert ready(extract(xlsx([("Sheet1", rows)]), XLSX)) == {"Sheet Sheet1": "42"}
    assert time.monotonic() - started < 30


def test_shared_strings_repeated_past_the_character_bound_stop_early() -> None:
    """A small file whose cells point at one long string over and over would otherwise build gigabytes."""
    rows = "".join(f"<row>{shared_cell(f'A{i}', 0)}</row>" for i in range(1, 100_001))
    started = time.monotonic()
    refused(extract(xlsx([("Big", rows)], strings=["x" * 30_000]), XLSX), FileCode.TOO_LARGE)
    assert time.monotonic() - started < 10


def test_a_far_column_does_not_pad_without_end() -> None:
    rows = f'<row r="1">{number_cell("A1", "1")}{number_cell("XFD1", "2")}</row>'
    [(_, text)] = extract(xlsx([("S", rows)]), XLSX).parts
    assert text.startswith("1\t")
    assert text.endswith("2")
    assert len(text) < 100


def test_a_cell_counts_when_it_is_read_whether_or_not_its_row_closes() -> None:
    """FILE-06, T-31: a row that opens drops the cells before it. They were read, and each looked at its shared
    string, so they count: else a few kilobytes of cells and rows cost as much work as they like."""
    cells = f"{shared_cell('A1', 0)}<row/>" * 8_000
    data = xlsx([("S", cells)], strings=["x\t" * 15_000])
    refused(within(5, lambda: extract(data, XLSX)), FileCode.TOO_LARGE)


def test_the_tabs_between_far_apart_cells_count_against_the_bound_as_the_rows_are_built() -> None:
    """A row of two cells far apart is mostly tabs: counted with its values, so the sheet stops at the bound."""
    row = f'<row r="1">{number_cell("A1", "1")}{number_cell("AZ1", "2")}</row>'
    reader = office._Sheet([], 200)
    parser = xml_parser()
    parser.StartElementHandler, parser.EndElementHandler = reader.start, reader.end
    parser.CharacterDataHandler = reader.data
    with pytest.raises(UnreadableError):
        feed(parser, iter([f"<sheetData>{row * 100}</sheetData>".encode()]))
    assert sum(len(line) for line in reader.lines) <= 200 + 60  # the row that passed the bound is the last


# -- The work grows with the file, not faster -----------------------------------------------------------------------


def test_a_table_row_of_a_hundred_thousand_cells_is_read_once() -> None:
    """FILE-06, T-31: a row of an HTML table is not joined again at every cell (over 30 s of work when it was)."""
    page = b"<!doctype html><table><tr>" + b"<td>x</td>" * 100_000
    result = within(10, lambda: extract(page, "text/html"))
    assert (result.status, "".join(text for _, text in result.parts).count("x")) == (FileStatus.READY, 100_000)


def test_a_namespace_of_thousands_of_characters_is_refused() -> None:
    """FILE-06, T-31: every element of a namespace carries its whole address, so a long one, a few bytes compressed,
    multiplies the work of reading. No document needs more than a line."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = f'<w:document xmlns:w="{w}" xmlns="{"u" * 10_000}"><w:body><w:p><w:r><w:t>x</w:t></w:r></w:p></w:body>' + (
        "<a/></w:document>"
    )
    refused(extract(archive({"word/document.xml": body}), DOCX), FileCode.DAMAGED)


def test_a_shared_string_inside_another_is_counted_once() -> None:
    """FILE-06: what the shared strings hold is kept once however their tags nest, so the bound on their characters
    bounds their memory, and no string is joined again at every closing tag."""
    nested = "<sst><si><si><t>Budget</t></si></si></sst>"
    rows = f"<row>{shared_cell('A1', 0)}{shared_cell('B1', 1)}</row>"
    result = extract(xlsx([("S", rows)], extra={"xl/sharedStrings.xml": nested}), XLSX)
    assert result.parts == (("Sheet S", "Budget"),)


# -- Text and HTML ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "declared", "text"),
    [
        ("Grüße".encode(), "text/plain", "Grüße"),
        (b"\xef\xbb\xbfwith a mark", "text/plain", "with a mark"),
        ("Grüße".encode("utf-16"), "text/plain", "Grüße"),
        ("plain words".encode("utf-16-le"), "text/plain", "plain words"),
        ("Grüße “quoted”".encode("cp1252"), "text/plain", "Grüße “quoted”"),
        # A stray byte, or a character cut off at the end, does not turn every accent of the file into two letters.
        ("Grüße, Köln".encode() + b"\xff", "text/plain", "Grüße, Köln\ufffd"),
        ("Grüße, Köln".encode() + b"\xc3", "text/plain", "Grüße, Köln\ufffd"),
        # A byte pair of Windows-1252 that happens to be UTF-8 ("ß“") does not make its file UTF-8.
        ("„Maß“ für Öl".encode("cp1252"), "text/plain", "„Maß“ für Öl"),
        (b"a,b\r\n1,2\r\n", "text/csv", "a,b\n1,2"),
        (b"# Title\n\ntext", "text/markdown", "# Title\n\ntext"),
        (b'{"a": 1}', "application/json", '{"a": 1}'),
        (b"a\x00b", "text/plain", None),
    ],
)
def test_text_is_read_in_the_encoding_its_bytes_show(data: bytes, declared: str, text: str | None) -> None:
    result = extract(data, declared)
    if text is None:
        refused(result, FileCode.UNSUPPORTED_TYPE)
    else:
        assert result.parts == (("Document", text),)


def test_a_long_file_with_a_stray_byte_is_still_utf8() -> None:
    """The count that decides goes a piece at a time, and a character across two pieces is one character."""
    result = extract(b"." + "ü".encode() * 700_000 + b"\xff", "text/plain")
    text = "".join(part for _, part in result.parts)
    assert text == "." + "ü" * 700_000 + "\ufffd"


@pytest.mark.parametrize(
    ("declared", "detected"),
    [
        ("text/csv", "text/csv"),
        ("application/vnd.ms-excel", "text/csv"),
        ("text/x-markdown", "text/markdown"),
        ("application/json", "application/json"),
        ("application/octet-stream", "text/plain"),
        ("application/pdf", "text/plain"),  # the type comes from the bytes
        (DOCX, "text/plain"),
    ],
)
def test_the_detected_type_of_text(declared: str, detected: str) -> None:
    assert extract(b"some words", declared).detected_type == detected


def test_html_gives_its_text_without_scripts_or_styles() -> None:
    page = (
        b"<!DOCTYPE html><html><head><meta charset='iso-8859-1'><title>T</title><style>p{}</style></head>"
        b"<body><script>alert('x')</script><h1>Head\xe9</h1><p>one\n   two</p><table><tr><td>a</td><td>b</td></tr>"
        b"</table><pre>  kept\n  spaces</pre>&lt;b&gt;</body></html>"
    )
    result = extract(page, "application/octet-stream")
    assert result.detected_type == "text/html"
    assert result.parts == (("Document", "T\nHeadé\none two\na\tb\n  kept\n  spaces\n<b>"),)


def test_a_csv_with_one_line_of_ten_million_characters_fails_in_linear_time() -> None:
    started = time.monotonic()
    refused(extract(b"a," * 5_000_000, "text/csv"), FileCode.TOO_LARGE)
    assert time.monotonic() - started < 10


def test_long_text_is_cut_into_parts_at_line_ends() -> None:
    lines = "".join(f"line {i:06d}\n" for i in range(30_000))
    result = extract(lines.encode(), "text/plain")
    assert result.status is FileStatus.READY
    assert [label for label, _ in result.parts] == ["Document", "Document (2)", "Document (3)", "Document (4)"]
    assert all(len(text) <= 100_000 for _, text in result.parts)
    assert "\n".join(text for _, text in result.parts) == lines.strip()


def test_the_label_for_no_place_is_known_on_every_piece_of_a_long_text() -> None:
    pieces = [label for label, _ in extract(("a word\n" * 60_000).encode(), "text/plain").parts]
    assert len(pieces) > 1
    assert all(map(names_no_place, pieces))
    assert not any(map(names_no_place, ["", "Page 1", "Documents", "Document two", "The Document (2)"]))


def test_control_characters_and_lone_surrogates_never_reach_the_database() -> None:
    text = ready(extract(docx(paragraph("a&#x9;b")), DOCX))["Document"]
    assert text == "a&#x9;b"  # escaped text stays text
    assert ready(extract(b"a\x07b\x1bc", "text/plain")) == {"Document": "abc"}


def test_surrogates_and_controls_are_removed_from_labels_and_text() -> None:
    """A PDF's text layer can hold them; no database column or JSON response can."""
    parts = Parts()
    parts.add("Page\x00 \ud8001", "a\ud800b\x00c\r\nd\x1f")
    assert parts.found == [("Page 1", "abc\nd")]


def test_what_hides_or_reorders_text_is_taken_out_before_it_is_stored_and_counted() -> None:
    """A file is text from outside: an override, a zero-width space or a tag character would show a person one thing
    and give a model another, and a form feed between pages must not join two words (``app.kernel.text.visible``)."""
    given = "pay\u202eevil\u202c now\x0cnext\u200b page\U000e0041 done\x0bend"
    result = extract(given.encode(), "text/plain")
    assert result.parts == (("Document", "payevil now\nnext page done\nend"),)
    assert result.characters == len(result.parts[0][1])


def test_a_label_from_the_file_is_one_visible_line() -> None:
    """Sheet and heading names are the file's own words."""
    sheet = xlsx([("Bud\u202eget\u200b  2026", f"<row>{number_cell('A1', '1')}</row>")])
    assert list(ready(extract(sheet, XLSX))) == ["Sheet Budget 2026"]
    parts = Parts()
    parts.add("H" * 500, "text")
    [(label, _)] = parts.found
    assert len(label) <= 200
    assert label.endswith("\u2026")


def test_an_empty_text_is_unsupported() -> None:
    refused(extract(b" \n\t ", "text/plain"), FileCode.NO_TEXT)


@pytest.mark.parametrize(
    "nothing",
    ["\u200d", "\u2800 \u2800", "\u0301\u0301", " \ufe0f\n\u200d ", "\u00a0\u3000", "\u200d\n\u2800\n\u0301"],
    ids=["a joiner", "blank Braille", "accents with no letter", "a selector and a joiner", "wide spaces", "lines"],
)
def test_a_text_of_which_nothing_is_seen_is_unsupported(nothing: str) -> None:
    """``visible`` keeps a joiner, a selector and an accent for the letters that need them, and a blank Braille
    pattern is a sign: a file of nothing else has no text for a person, a search or a model
    (``app.kernel.text.shows_something``)."""
    refused(extract(nothing.encode(), "text/plain"), FileCode.NO_TEXT)


def test_a_part_of_which_nothing_is_seen_is_not_kept_or_counted() -> None:
    """A page of a PDF or a sheet that shows nothing is no part, so the parts beside it keep their places."""
    parts = Parts()
    parts.add("Page 1", "\u200d\u2800\n\u0301")
    parts.add("Page 2", "words \u200d")
    assert parts.found == [("Page 2", "words \u200d")]
    assert parts.characters == len("words \u200d")


# -- Refused and hostile ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00",
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03",
        b"\x7fELF\x02\x01\x01\x00" + bytes(100),
        archive({"notes.txt": "not an office file"}),
        archive({"META-INF/MANIFEST.MF": "Manifest-Version: 1.0"}),
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504),  # an old .doc or .xls
    ],
    ids=["png", "jpeg", "gzip", "elf", "zip", "jar", "ole"],
)
def test_what_is_not_a_document_is_unsupported(data: bytes) -> None:
    refused(extract(data, "application/octet-stream"), FileCode.UNSUPPORTED_TYPE)


def test_a_password_protected_office_file_is_encrypted() -> None:
    data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504) + "EncryptedPackage".encode("utf-16-le")
    refused(extract(data, DOCX), FileCode.ENCRYPTED)


def test_a_macro_document_is_unsupported() -> None:
    refused(extract(docx(paragraph("x"), extra={"word/vbaProject.bin": b"\x00"}), DOCX), FileCode.MACROS)


def test_a_broken_archive_is_damaged() -> None:
    refused(extract(docx(paragraph("x"))[:200], DOCX), FileCode.DAMAGED)
    refused(extract(b"PK\x03\x04" + b"junk" * 10, DOCX), FileCode.DAMAGED)


def test_an_encrypted_archive_entry_is_encrypted() -> None:
    data = bytearray(docx(paragraph("x")))
    name = b"word/document.xml"
    local = data.index(name) - 30
    central = data.index(name, local + 31 + len(name)) - 46
    data[local + 6] |= 1
    data[central + 8] |= 1
    refused(extract(bytes(data), DOCX), FileCode.ENCRYPTED)


def bomb(megabytes: int) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zipped,
        zipped.open("word/document.xml", "w", force_zip64=True) as entry,
    ):
        entry.write(word_xml("document", "<w:body>").encode()[: -len("</w:document>")])
        for _ in range(megabytes):
            entry.write(b" " * 1_000_000)
        entry.write(b"</w:body></w:document>")
    return out.getvalue()


def test_a_zip_bomb_stops_at_the_decompression_bound() -> None:
    data = bomb(201)
    assert len(data) < 2_000_000
    started = time.monotonic()
    refused(extract(data, DOCX), FileCode.TOO_LARGE)
    assert time.monotonic() - started < 20


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA], ids=["bzip2", "lzma"])
def test_an_entry_compressed_another_way_is_refused_before_it_is_opened(
    method: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE-06, T-31: Python inflates a bzip2 or LZMA entry without a limit of its own, so the running total would
    be checked after the memory is taken. Office writes stored and deflated entries only."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as zipped:
        zipped.writestr("word/document.xml", b" " * 50_000_000)
    data = out.getvalue()
    monkeypatch.setattr(common, "MAX_DECOMPRESSED_BYTES", 1_000_000)
    tracemalloc.start()
    try:
        result = extract(data, DOCX)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    refused(result, FileCode.UNSUPPORTED_TYPE)
    assert peak < 10_000_000


def test_an_archive_with_too_many_entries_fails() -> None:
    entries: dict[str, str | bytes] = {f"word/media/{i}": b"" for i in range(10_000)}
    refused(extract(docx(paragraph("x"), extra=entries), DOCX), FileCode.TOO_LARGE)


ENTITIES = (
    '<?xml version="1.0"?><!DOCTYPE w:document [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
)
EXTERNAL = '<?xml version="1.0"?><!DOCTYPE w:document [<!ENTITY x SYSTEM "file:///etc/passwd">]>'


@pytest.mark.parametrize("prologue", [ENTITIES, EXTERNAL, '<!DOCTYPE w:document SYSTEM "http://x.invalid/a.dtd">'])
def test_xml_with_a_document_type_or_entities_is_refused(prologue: str) -> None:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = f'{prologue}<w:document xmlns:w="{w}"><w:body><w:p><w:r><w:t>x</w:t></w:r></w:p></w:body></w:document>'
    refused(extract(archive({"word/document.xml": body}), DOCX), FileCode.UNSAFE_XML)


def test_entities_in_shared_strings_are_refused() -> None:
    hostile = '<?xml version="1.0"?><!DOCTYPE sst [<!ENTITY a "a">]><sst><si><t>&a;</t></si></sst>'
    data = xlsx([("S", f"<row>{shared_cell('A1', 0)}</row>")], extra={"xl/sharedStrings.xml": hostile})
    refused(extract(data, XLSX), FileCode.UNSAFE_XML)


def test_malformed_xml_is_damaged() -> None:
    refused(extract(archive({"word/document.xml": "<w:document><unclosed>"}), DOCX), FileCode.DAMAGED)


def test_xml_nested_past_any_document_is_damaged() -> None:
    deep = "<w:p>" * 100_000 + "</w:p>" * 100_000
    refused(extract(docx(deep), DOCX), FileCode.DAMAGED)


@pytest.mark.parametrize("part", ["xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"])
def test_a_spreadsheet_part_nested_past_any_document_is_damaged(part: str) -> None:
    """The parts that are streamed have the same bound on depth as those read into a tree."""
    deep = "<x>" * 600 + "</x>" * 600
    data = xlsx([("S", "<row><c t='str'><v>a</v></c></row>")], extra={part: deep})
    refused(extract(data, XLSX), FileCode.DAMAGED)


def test_a_cell_that_names_no_shared_string_is_damaged() -> None:
    refused(extract(xlsx([("S", f"<row>{shared_cell('A1', 5)}</row>")], strings=["only"]), XLSX), FileCode.DAMAGED)


def test_a_presentation_that_names_a_missing_slide_is_damaged() -> None:
    data = pptx([(drawing_paragraph("x"), None)])
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        entries = {name: source.read(name) for name in source.namelist() if name != "ppt/slides/slide1.xml"}
    refused(extract(archive(dict(entries)), PPTX), FileCode.DAMAGED)


def test_too_many_parts_fail() -> None:
    body = "".join(paragraph(f"h{i}", "Heading1") for i in range(10_001))
    refused(extract(docx(body), DOCX), FileCode.TOO_LARGE)


def test_nothing_of_a_files_content_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """FILE-09: pypdf warns about what it repairs, quoting the file; extraction keeps it quiet."""
    broken = pdf(["SECRET-CONTENT"]).replace(b"/Length", b"/SECRET-KEY-CONTENT 1 /Length", 1)
    broken = broken.replace(b"startxref\n", b"startxref\n9")  # a wrong offset makes pypdf warn and rebuild
    extract(broken, "application/pdf")
    assert "SECRET" not in caplog.text
    assert not [r for r in caplog.records if r.name.startswith("pypdf")]


# -- What a cell of a sheet shows ------------------------------------------------------------------------------------


def cell(stored: str, number_format: int | str = 0, *, date1904: bool = False) -> str:
    """What a cell holding ``stored`` reads as, under a number format given by its number or as the workbook's own."""
    own = {164: number_format} if isinstance(number_format, str) else {}
    extra = {"xl/styles.xml": cell_styles([0, 164 if own else number_format], own)}
    if date1904:
        extra["xl/workbook.xml"] = (
            f'<workbook xmlns="{S}" xmlns:r="{R}"><workbookPr date1904="1"/>'
            '<sheets><sheet name="One" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
    data = xlsx([("One", f"<row>{styled_cell('A1', stored, 1)}</row>")], extra=extra)
    return ready(extract(data, XLSX))["Sheet One"]


@pytest.mark.parametrize(
    ("stored", "number_format", "shown"),
    [
        # Numbers as they were typed, not as binary writes them.
        ("19.989999999999998", 0, "19.99"),
        ("2.5000000000000001E-2", 0, "0.025"),
        ("-7.0", 0, "-7"),
        ("1E+22", 0, "1e+22"),
        ("46387", 0, "46387"),
        ("123456789012345678901234567890", 0, "123456789012345678901234567890"),
        ("1E+999", 0, "1E+999"),
        ("n/a.", 0, "n/a."),
        # What a formula leaves past the 15 digits Excel keeps is noise.
        ("1072.1100000000001", 0, "1072.11"),
        ("0.30000000000000004", 0, "0.3"),
        ("0.069999999999999993", 10, "7%"),
        # Built-in date and time formats.
        ("46387", 14, "2026-12-31"),
        ("46387.604166666664", 22, "2026-12-31 14:30"),
        ("0.60416666666666663", 20, "14:30"),
        ("46387.604166666664", 18, "14:30"),
        ("0.6041782407", 21, "14:30:01"),
        ("0.60416666666666663", 21, "14:30"),
        ("1.5208333333333333", 46, "36:30"),
        # The last half second of a day stays in its day: programs write 23:59:59.999, or .997, for "end of the day".
        ("0.99999999", 20, "23:59"),
        ("46387.999999988424", 22, "2026-12-31 23:59"),
        ("46387.999999988424", 14, "2026-12-31"),
        ("46387.999999965279", 22, "2026-12-31 23:59"),
        ("46387.999999965279", 21, "23:59:59"),
        ("46387", 30, "2026-12-31"),
        # A time written with few decimals is a hair short of its minute: 15:30, not 15:29.
        ("46387.6458333", 22, "2026-12-31 15:30"),
        # The workbook's own formats.
        ("46387", "yyyy\\-mm\\-dd", "2026-12-31"),
        ("46387", "[$-409]d\\-mmm\\-yy", "2026-12-31"),
        ("46387", "mmm yy", "2026-12-31"),
        ("46387.5", "dd/mm/yyyy hh:mm", "2026-12-31 12:00"),
        ("0.5", "h:mm AM/PM", "12:00"),
        ("2.5", "[h]:mm:ss", "60:00"),
        ("0.0007523148148148148", "mm:ss", "00:01:05"),
        ("3.5", '0.00" days"', "3.5"),
        ("5", "[Red]0.00;[Blue]-0.00", "5"),
        ("46387", "General", "46387"),
        ("46387", "#,##0\\ \\h", "46387"),
        # Percentages.
        ("0.25", 9, "25%"),
        ("2.5000000000000001E-2", 10, "2.5%"),
        ("0.07", "0.0%", "7%"),
        ("-0.125", "0.0 %;[Red]-0.0 %", "-12.5%"),
        ("5", '0"%"', "5"),
        ("5", "0\\%", "5"),
        # The calendar of 1900, with the 29 February it has and the world did not.
        ("1", 14, "1900-01-01"),
        ("59", 14, "1900-02-28"),
        ("60", 14, "1900-02-29"),
        ("61", 14, "1900-03-01"),
        ("2958465", 14, "9999-12-31"),
        # What is no date in that calendar stays a number.
        ("2958466", 14, "2958466"),
        ("0", 14, "0"),
        ("0.5", 14, "0.5"),
        ("-1", 14, "-1"),
        ("-1.5", 20, "-1.5"),
        ("1E+300", 14, "1e+300"),
    ],
)
def test_a_number_reads_as_its_sheet_shows_it(stored: str, number_format: int | str, shown: str) -> None:
    """FILE-06: a date, a time, a percentage and a price as a person sees them, not as the file stores them."""
    assert cell(stored, number_format) == shown


def test_a_total_that_a_formula_worked_out_reads_as_it_is_meant() -> None:
    """FILE-06: an invoice's total is usually a formula's, stored as binary worked it out. It reads as Excel shows it, to
    15 digits, so that a search for the total finds it."""
    exact = [Decimal(199 + 37 * n) / 100 for n in range(1_200)]
    prices = [float(price) for price in exact]
    totals = [(sum(prices[n : n + 12]), sum(exact[n : n + 12])) for n in range(0, 1_200, 12)]
    some = list(zip(prices, exact, strict=True))[:200]
    totals += [(price * count, value * count) for count, (price, value) in enumerate(some)]  # times a quantity
    totals += [(price * 0.19, value * Decimal("0.19")) for price, value in some]  # a tax of 19 %
    stored = [f"{computed:.17g}" for computed, _ in totals]  # as Excel writes a number
    meant = [format(value.normalize(), "f") for _, value in totals]
    assert sum(a != b for a, b in zip(stored, meant, strict=True)) > 100  # the noise is there to be read away

    rows = "".join(f"<row>{number_cell(f'A{n}', value)}</row>" for n, value in enumerate(stored, start=1))

    assert ready(extract(xlsx([("One", rows)]), XLSX))["Sheet One"].split("\n") == meant


def test_a_workbook_that_counts_its_days_from_1904_gives_the_same_dates() -> None:
    assert cell("44925", 14, date1904=True) == "2026-12-31"
    assert cell("0", 14, date1904=True) == "1904-01-01"
    assert cell("44925.5", 22, date1904=True) == "2026-12-31 12:00"
    assert cell("2957004", 14, date1904=True) == "2957004"


def test_only_numbers_are_read_by_their_style() -> None:
    rows = (
        f'<row>{shared_cell("A1", 0)}<c r="B1" t="b" s="1"><v>1</v></c><c r="C1" t="str" s="1"><v>1.50</v></c>'
        '<c r="D1" t="inlineStr" s="1"><is><t>46387</t></is></c></row>'
    )
    data = xlsx([("One", rows)], strings=["46387"], extra={"xl/styles.xml": cell_styles([0, 14])})
    assert ready(extract(data, XLSX)) == {"Sheet One": "46387\tTRUE\t1.50\t46387"}


@pytest.mark.parametrize(
    ("styles", "style"),
    [
        (None, 1),
        ("<styleSheet><cellXfs><xf", 1),
        (cell_styles([0, 14]), 2),
        (cell_styles([0, 14]), "one"),
        (cell_styles([0, 14]), "²"),
        (cell_styles([0, 999]), 1),
        (cell_styles([0, 164], {164: "y" * 300}), 1),
    ],
    ids=["none", "damaged", "past the end", "no number", "a superscript", "an unknown format", "an endless format"],
)
def test_without_a_style_to_go_by_a_number_is_read_as_it_is(styles: str | None, style: int | str) -> None:
    data = xlsx(
        [("One", f"<row>{styled_cell('A1', '46387', style)}{styled_cell('B1', '19.989999999999998', style)}</row>")],
        extra={} if styles is None else {"xl/styles.xml": styles},
    )
    assert ready(extract(data, XLSX)) == {"Sheet One": "46387\t19.99"}


def test_styles_are_read_as_guardedly_as_every_part() -> None:
    bomb = f'<!DOCTYPE s [<!ENTITY a "aaaa">]><styleSheet xmlns="{S}"><cellXfs/></styleSheet>'
    data = xlsx([("One", f"<row>{number_cell('A1', '1')}</row>")], extra={"xl/styles.xml": bomb})
    refused(extract(data, XLSX), FileCode.UNSAFE_XML)


def test_more_styles_than_a_workbook_has_are_not_kept_and_the_work_grows_with_the_text() -> None:
    """T-31: a hundred thousand styles, formats as long as the file, and as many cells as the text's bound allows."""
    own = {164 + n: "yyyy-mm-dd" for n in range(100_000)} | {10**8: "[" * 1_000_000}
    styles = cell_styles([0, *([14] * 100_000)], own)
    rows = "".join(f"<row>{styled_cell('A1', '46387.5', 1)}</row>" for _ in range(200_000))
    data = xlsx([("One", rows)], extra={"xl/styles.xml": styles})

    result = within(15, lambda: extract(data, XLSX))

    assert result.code is None, result.code
    assert "".join(text for _, text in result.parts).count("2026-12-31") == 200_000


def test_a_style_past_those_that_are_kept_says_nothing() -> None:
    rows = f"<row>{styled_cell('A1', '46387', 100_000)}</row>"
    data = xlsx([("One", rows)], extra={"xl/styles.xml": cell_styles([14] * 100_001)})
    assert ready(extract(data, XLSX)) == {"Sheet One": "46387"}


# -- The largest inputs each reader takes ------------------------------------------------------------------------------

ACUTE = "\u0301"  # a combining mark
PDF = "application/pdf"
# What ends nowhere in the first of these: the reader meets the mark again and again, or looks for its end to the last
# byte.
_OPEN_PART = "<?xml version='1.0'?><!--" + "a" * 20_000_000


def _docx_of(text: str) -> bytes:
    return docx(paragraph(text))


def _docx_part(part: str) -> bytes:
    return archive({"word/document.xml": part})


def _pptx_of(text: str) -> bytes:
    return pptx([(drawing_paragraph(text), None)])


def _xlsx_of(text: str) -> bytes:
    return xlsx([("S", f"<row><c t='str'><v>{text}</v></c></row>")])


LARGEST: list[tuple[str, Callable[[], bytes], str, FileCode | None]] = [
    ("text, one character", lambda: b"a" * 5_000_000, "text/plain", None),
    ("text, a mark that never ends", lambda: b"<!--" * 1_250_000, "text/plain", None),
    ("text, combining marks", lambda: ("a" + ACUTE * 4_999_999).encode(), "text/plain", None),
    ("html, one character", lambda: b"<!doctype html>" + b"<" * 1_000_000, "text/html", None),
    ("html, comments that never end", lambda: b"<!doctype html>" + b"<!--" * 500_000, "text/html", FileCode.NO_TEXT),
    (
        "html, a quote that never ends",
        lambda: b"<!doctype html><a b='" + b"a" * 2_000_000,
        "text/html",
        FileCode.NO_TEXT,
    ),
    ("html, combining marks", lambda: ("<!doctype html>a" + ACUTE * 2_000_000).encode(), "text/html", None),
    ("word, one character", lambda: _docx_of("a" * 4_900_000), DOCX, None),
    ("word, a comment that never ends", lambda: _docx_part(_OPEN_PART), DOCX, FileCode.DAMAGED),
    ("word, combining marks", lambda: _docx_of("a" + ACUTE * 4_900_000), DOCX, None),
    ("powerpoint, one character", lambda: _pptx_of("a" * 4_900_000), PPTX, None),
    (
        "powerpoint, a section that never ends",
        lambda: archive({"ppt/presentation.xml": "<p><![CDATA[" + "a" * 20_000_000}),
        PPTX,
        FileCode.DAMAGED,
    ),
    ("powerpoint, combining marks", lambda: _pptx_of("a" + ACUTE * 4_900_000), PPTX, None),
    ("excel, one character", lambda: _xlsx_of("a" * 4_900_000), XLSX, None),
    (
        "excel, a value that never ends",
        lambda: xlsx([("S", "<row><c><v>" + "a" * 20_000_000)]),
        XLSX,
        FileCode.TOO_LARGE,
    ),
    ("excel, combining marks", lambda: _xlsx_of("a" + ACUTE * 4_900_000), XLSX, None),
    ("pdf, one character", lambda: raw_pdf(b"BT /F1 12 Tf (" + b"a" * 1_000_000 + b") Tj ET"), PDF, None),
    ("pdf, strings that never end", lambda: raw_pdf(b"BT (x) Tj " + b"(" * 1_000_000), PDF, FileCode.DAMAGED),
    # pypdf does not read a page's content that has no operator that could show text.
    ("pdf, strings and nothing that shows them", lambda: raw_pdf(b"BT " + b"(" * 1_000_000), PDF, FileCode.NO_TEXT),
    (
        "pdf, combining marks",
        lambda: raw_pdf(
            b"BT /F1 12 Tf (b" + b"a" * 500_000 + b") Tj ET",
            encoding="/Encoding << /Type /Encoding /Differences [97 /acutecomb] >> ",
        ),
        PDF,
        None,
    ),
    # Marks with no letter show nothing (``kernel.text.shows_something``): every one of them is still looked at once.
    (
        "pdf, combining marks and no letter",
        lambda: raw_pdf(
            b"BT /F1 12 Tf (" + b"a" * 500_000 + b") Tj ET",
            encoding="/Encoding << /Type /Encoding /Differences [97 /acutecomb] >> ",
        ),
        PDF,
        FileCode.NO_TEXT,
    ),
    ("text, combining marks and no letter", lambda: (ACUTE * 4_999_999).encode(), "text/plain", FileCode.NO_TEXT),
    ("epub, one character", lambda: epub([("c.xhtml", xhtml("<p>" + "a" * 4_900_000 + "</p>"))]), EPUB, None),
    ("epub, combining marks", lambda: epub([("c.xhtml", xhtml("<p>a" + ACUTE * 4_900_000 + "</p>"))]), EPUB, None),
    ("opendocument text, one character", lambda: odt(text_p("a" * 4_900_000)), ODT, None),
    ("opendocument text, combining marks", lambda: odt(text_p("a" + ACUTE * 4_900_000)), ODT, None),
    ("opendocument spreadsheet, one character", lambda: ods([("S", odf_row(odf_cell("a" * 4_900_000)))]), ODS, None),
    ("rtf, one character", lambda: rtf("a" * 4_900_000), RTF, None),
    ("rtf, control words and no text", lambda: rtf("\\a " * 500_000), RTF, FileCode.NO_TEXT),
    ("rtf, empty groups", lambda: rtf("{}" * 500_000), RTF, FileCode.NO_TEXT),
    ("rtf, characters by number", lambda: rtf("\\u769?" * 500_000), RTF, FileCode.NO_TEXT),
    ("email, one character", lambda: message([], "a" * 4_900_000), EMAIL, None),
    ("email, combining marks", lambda: message([], "a" + ACUTE * 2_000_000), EMAIL, None),
    (
        "email, a header of words that never end",
        lambda: message([("Subject", "=?utf-8?q?" * 2_000)], "a" * 200_000),
        EMAIL,
        None,
    ),
]


@pytest.mark.parametrize(
    ("build", "declared", "code"), [case[1:] for case in LARGEST], ids=[case[0] for case in LARGEST]
)
def test_the_largest_input_of_each_reader_takes_seconds(
    build: Callable[[], bytes], declared: str, code: FileCode | None
) -> None:
    """FILE-06, T-31: no deadline is checked inside one search or one slice, so each reader's work has to grow with
    its input: one character repeated, a mark that never ends, combining marks. A reader that grew with the square of
    these sizes would take minutes."""
    data = build()
    result = within(15, lambda: extract(data, declared))
    assert result.code is code, result.code
    if code is None:
        assert result.characters >= 100_000
