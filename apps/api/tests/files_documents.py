"""Documents built in code for the tests of files: ordinary ones and hostile ones (T-31). No binary is committed."""

from __future__ import annotations

import io
import zipfile
import zlib
from collections.abc import Sequence
from xml.sax.saxutils import escape

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
NOTES_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"


def archive(entries: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name, content in entries.items():
            zipped.writestr(name, content)
    return out.getvalue()


def relationships(targets: Sequence[tuple[str, str, str]]) -> str:
    """(id, type, target) triples."""
    rows = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{target}"/>' for i, t, target in targets)
    return f'<Relationships xmlns="{PACKAGE}">{rows}</Relationships>'


# -- Word ------------------------------------------------------------------------------------------------------------


def paragraph(text: str, style: str | None = None) -> str:
    properties = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{properties}<w:r><w:t xml:space='preserve'>{escape(text)}</w:t></w:r></w:p>"


def table(rows: Sequence[Sequence[str]]) -> str:
    body = "".join(
        "<w:tr>" + "".join(f"<w:tc><w:tcPr/>{paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in rows
    )
    return f"<w:tbl><w:tblPr/>{body}</w:tbl>"


def text_box(text: str) -> str:
    """A paragraph holding a text box, with the fallback drawing that repeats its text for old readers."""
    box = f"<w:txbxContent>{paragraph(text)}</w:txbxContent>"
    return (
        f"<w:p><w:r><mc:AlternateContent><mc:Choice Requires='wps'><w:drawing>{box}</w:drawing></mc:Choice>"
        f"<mc:Fallback><w:pict>{box}</w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>"
    )


def word_xml(root: str, body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><w:{root} xmlns:w="{W}" xmlns:mc="{MC}">{body}</w:{root}>'


def docx(body: str, *, footnotes: str = "", styles: str = "", extra: dict[str, str | bytes] | None = None) -> bytes:
    entries: dict[str, str | bytes] = {
        "[Content_Types].xml": "<Types/>",
        "word/document.xml": word_xml("document", f"<w:body>{body}</w:body>"),
    }
    if footnotes:
        entries["word/footnotes.xml"] = word_xml("footnotes", footnotes)
    if styles:
        entries["word/styles.xml"] = word_xml("styles", styles)
    return archive({**entries, **(extra or {})})


# -- PowerPoint ------------------------------------------------------------------------------------------------------


def drawing_paragraph(text: str, field: str | None = None) -> str:
    run = (
        f"<a:fld type='{field}'><a:t>{escape(text)}</a:t></a:fld>" if field else f"<a:r><a:t>{escape(text)}</a:t></a:r>"
    )
    return f"<a:p>{run}</a:p>"


def slide_xml(root: str, body: str) -> str:
    shapes = f"<p:cSld><p:spTree><p:sp><p:txBody>{body}</p:txBody></p:sp></p:spTree></p:cSld>"
    return f'<p:{root} xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}">{shapes}</p:{root}>'


def pptx(slides: Sequence[tuple[str, str | None]]) -> bytes:
    """(body paragraphs, notes paragraphs) for each slide, in the order of the presentation. The files are numbered
    backwards, so that only the presentation's own list gives the order."""
    entries: dict[str, str | bytes] = {"[Content_Types].xml": "<Types/>"}
    listed, rels = [], []
    for position, (body, notes) in enumerate(slides, start=1):
        number = len(slides) - position + 1
        listed.append(f'<p:sldId id="{255 + position}" r:id="rId{position}"/>')
        rels.append((f"rId{position}", "slide", f"slides/slide{number}.xml"))
        entries[f"ppt/slides/slide{number}.xml"] = slide_xml("sld", body)
        if notes is not None:
            entries[f"ppt/slides/_rels/slide{number}.xml.rels"] = relationships(
                [("rId1", NOTES_TYPE, f"../notesSlides/notesSlide{number}.xml")]
            )
            entries[f"ppt/notesSlides/notesSlide{number}.xml"] = slide_xml("notes", notes)
    entries["ppt/presentation.xml"] = (
        f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{"".join(listed)}</p:sldIdLst></p:presentation>'
    )
    entries["ppt/_rels/presentation.xml.rels"] = relationships(rels)
    return archive(entries)


# -- Excel -----------------------------------------------------------------------------------------------------------


def shared_cell(ref: str, index: int) -> str:
    return f'<c r="{ref}" t="s"><v>{index}</v></c>'


def number_cell(ref: str, value: str) -> str:
    return f'<c r="{ref}"><v>{value}</v></c>'


def styled_cell(ref: str, value: str, style: int | str) -> str:
    return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'


def cell_styles(number_formats: Sequence[int], own: dict[int, str] | None = None) -> str:
    """``xl/styles.xml`` with a cell style for each number format, in order, and the workbook's own formats. A date
    format stands where no cell's style leads, among the named styles and the conditional ones."""
    codes = "".join(
        f'<numFmt numFmtId="{i}" formatCode="{escape(code, {chr(34): "&quot;"})}"/>' for i, code in (own or {}).items()
    )
    styles = "".join(f'<xf numFmtId="{i}"/>' for i in number_formats)
    return (
        f'<styleSheet xmlns="{S}"><numFmts>{codes}</numFmts><cellStyleXfs><xf numFmtId="14"/></cellStyleXfs>'
        f'<cellXfs>{styles}</cellXfs><dxfs><dxf><numFmt numFmtId="0" formatCode="yyyy"/></dxf></dxfs></styleSheet>'
    )


def xlsx(
    sheets: Sequence[tuple[str, str]], *, strings: Sequence[str] = (), extra: dict[str, str | bytes] | None = None
) -> bytes:
    """(name, sheetData rows) for each sheet, and the shared strings."""
    listed, rels = [], []
    entries: dict[str, str | bytes] = {"[Content_Types].xml": "<Types/>"}
    for position, (name, rows) in enumerate(sheets, start=1):
        listed.append(f'<sheet name="{escape(name)}" sheetId="{position}" r:id="rId{position}"/>')
        rels.append((f"rId{position}", "worksheet", f"worksheets/sheet{position}.xml"))
        entries[f"xl/worksheets/sheet{position}.xml"] = (
            f'<worksheet xmlns="{S}"><sheetData>{rows}</sheetData></worksheet>'
        )
    entries["xl/workbook.xml"] = f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>{"".join(listed)}</sheets></workbook>'
    entries["xl/_rels/workbook.xml.rels"] = relationships(rels)
    if strings:
        items = "".join(f"<si><t>{escape(s)}</t></si>" for s in strings)
        entries["xl/sharedStrings.xml"] = f'<sst xmlns="{S}">{items}</sst>'
    return archive({**entries, **(extra or {})})


# -- PDF -------------------------------------------------------------------------------------------------------------


def _pdf_file(objects: Sequence[bytes]) -> bytes:
    out = io.BytesIO()
    out.write(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    out.write("".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return out.getvalue()


def _compressed_stream(data: bytes) -> bytes:
    body = zlib.compress(data)
    return f"<< /Length {len(body)} /Filter /FlateDecode >>\nstream\n".encode() + body + b"\nendstream"


def raw_pdf(content: bytes, *, encoding: str = "", to_unicode: bytes | None = None) -> bytes:
    """A one-page PDF with exactly this content stream, compressed. ``encoding`` is the font's, as PDF writes it, and
    ``to_unicode`` the font's character map, compressed too."""
    mapped = "" if to_unicode is None else "/ToUnicode 6 0 R "
    font = f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica {mapped}{encoding}>>".encode()
    return _pdf_file(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            font,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
            b"/Contents 5 0 R >>",
            _compressed_stream(content),
            *([] if to_unicode is None else [_compressed_stream(to_unicode)]),
        ]
    )


def pdf(pages: Sequence[str], *, second_page: bytes = b"") -> bytes:
    """A PDF with one line of text on each page; an empty string makes a page without a text layer. ``second_page`` is
    what the second page's dictionary holds besides."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        literal = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 712 Td ({literal}) Tj ET".encode("latin-1") if text else b""
        besides = second_page if i == 1 else b""
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            + besides
            + f" /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    return _pdf_file(objects)
