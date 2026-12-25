"""Documents built in code for the tests of files: ordinary ones and hostile ones (T-31). No binary is committed."""

from __future__ import annotations

import io
import zipfile
import zlib
from collections.abc import Sequence
from xml.sax.saxutils import escape, quoteattr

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


# -- EPUB and OpenDocument: a ZIP whose first entry, stored, names its kind ------------------------------------------

CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
OPF = "http://www.idpf.org/2007/opf"
XHTML = "http://www.w3.org/1999/xhtml"
XENC = "http://www.w3.org/2001/04/xmlenc#"
EPUB_MIMETYPE = "application/epub+zip"
ODF_MIMETYPE = "application/vnd.oasis.opendocument."
# The two ways a publisher obfuscates a font, which change nothing of a book's text.
IDPF_OBFUSCATION = "http://www.idpf.org/2008/embedding"
ADOBE_OBFUSCATION = "http://ns.adobe.com/pdf/enc#RC"
AES_ENCRYPTION = "http://www.w3.org/2001/04/xmlenc#aes128-cbc"

_ODF_NAMESPACES = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "dc": "http://purl.org/dc/elements/1.1/",
}
_ODF_DECLARED = " ".join(f'xmlns:{prefix}="{address}"' for prefix, address in _ODF_NAMESPACES.items())


def packaged(mimetype: str, entries: dict[str, str | bytes]) -> bytes:
    """A ZIP whose first entry, stored without compression, names its kind, as EPUB and OpenDocument require. An entry
    named ``mimetype`` says it instead of ``mimetype``."""
    entries = dict(entries)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("mimetype", entries.pop("mimetype", mimetype), compress_type=zipfile.ZIP_STORED)
        for name, content in entries.items():
            zipped.writestr(name, content)
    return out.getvalue()


def xhtml(body: str, title: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
        f'<html xmlns="{XHTML}"><head><title>{escape(title)}</title></head><body>{body}</body></html>'
    )


def container_xml(package: str = "OEBPS/content.opf") -> str:
    return (
        f'<?xml version="1.0"?><container version="1.0" xmlns="{CONTAINER}"><rootfiles>'
        f"<rootfile full-path={quoteattr(package)} media-type='application/oebps-package+xml'/>"
        "</rootfiles></container>"
    )


def package_xml(items: Sequence[tuple[str, str, str]], spine: Sequence[str]) -> str:
    """The package file: ``items`` are (id, href, media type); ``spine`` holds ids, or whole ``itemref`` elements."""
    manifest = "".join(f"<item id={quoteattr(i)} href={quoteattr(h)} media-type={quoteattr(m)}/>" for i, h, m in items)
    references = "".join(r if r.startswith("<") else f"<itemref idref={quoteattr(r)}/>" for r in spine)
    return (
        f'<?xml version="1.0"?><package xmlns="{OPF}" version="3.0" unique-identifier="id">'
        f"<metadata/><manifest>{manifest}</manifest><spine>{references}</spine></package>"
    )


def epub(
    documents: Sequence[tuple[str, str | bytes]],
    *,
    spine: Sequence[str] | None = None,
    manifest: Sequence[tuple[str, str, str]] = (),
    extra: dict[str, str | bytes] | None = None,
) -> bytes:
    """A book whose package is ``OEBPS/content.opf``. ``documents`` are (href, content), listed as XHTML with the ids
    ``c1``, ``c2`` and so on; ``manifest`` adds (id, href, media type) items; the spine is every document in order
    unless it is given. ``extra`` adds or replaces entries of the archive."""
    items = [(f"c{n}", href, "application/xhtml+xml") for n, (href, _) in enumerate(documents, start=1)]
    entries: dict[str, str | bytes] = {
        "META-INF/container.xml": container_xml(),
        "OEBPS/content.opf": package_xml([*items, *manifest], [i for i, _, _ in items] if spine is None else spine),
    }
    entries.update((f"OEBPS/{href}", content) for href, content in documents)
    return packaged(EPUB_MIMETYPE, {**entries, **(extra or {})})


def encryption_xml(entries: Sequence[tuple[str, str]]) -> str:
    """``META-INF/encryption.xml``: (algorithm, path from the root of the archive) of what is encrypted."""
    data = "".join(
        f"<enc:EncryptedData><enc:EncryptionMethod Algorithm={quoteattr(algorithm)}/>"
        f"<enc:CipherData><enc:CipherReference URI={quoteattr(path)}/></enc:CipherData></enc:EncryptedData>"
        for algorithm, path in entries
    )
    return f'<?xml version="1.0"?><encryption xmlns="{CONTAINER}" xmlns:enc="{XENC}">{data}</encryption>'


def odf_manifest(encrypted: Sequence[str] = ()) -> str:
    """``META-INF/manifest.xml``; each of ``encrypted`` is listed with what an encrypted entry is listed with."""
    namespace = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
    entries = "".join(
        f"<manifest:file-entry manifest:full-path={quoteattr(path)} manifest:media-type='text/xml'>"
        "<manifest:encryption-data manifest:checksum='x'><manifest:algorithm manifest:algorithm-name='a'/>"
        "</manifest:encryption-data></manifest:file-entry>"
        for path in encrypted
    )
    return (
        f'<?xml version="1.0"?><manifest:manifest xmlns:manifest="{namespace}">'
        f"<manifest:file-entry manifest:full-path='/' manifest:media-type=''/>{entries}</manifest:manifest>"
    )


def odf_content(body: str) -> str:
    """``content.xml``; ``body`` is what ``office:body`` holds."""
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {_ODF_DECLARED} office:version="1.3">'
        f"<office:body>{body}</office:body></office:document-content>"
    )


def odf(kind: str, body: str, *, extra: dict[str, str | bytes] | None = None) -> bytes:
    """An OpenDocument file: ``kind`` is "text", "spreadsheet" or "presentation"."""
    entries: dict[str, str | bytes] = {"META-INF/manifest.xml": odf_manifest(), "content.xml": odf_content(body)}
    return packaged(ODF_MIMETYPE + kind, {**entries, **(extra or {})})


def odt(body: str, *, extra: dict[str, str | bytes] | None = None) -> bytes:
    return odf("text", f"<office:text>{body}</office:text>", extra=extra)


def ods(sheets: Sequence[tuple[str, str]], *, extra: dict[str, str | bytes] | None = None) -> bytes:
    """``sheets`` are (name, the ``table:table-row`` elements of the sheet)."""
    tables = "".join(f"<table:table table:name={quoteattr(name)}>{rows}</table:table>" for name, rows in sheets)
    return odf("spreadsheet", f"<office:spreadsheet>{tables}</office:spreadsheet>", extra=extra)


def odp(slides: Sequence[str], *, extra: dict[str, str | bytes] | None = None) -> bytes:
    """``slides`` hold what each ``draw:page`` holds."""
    pages = "".join(f"<draw:page draw:name='page{n}'>{body}</draw:page>" for n, body in enumerate(slides, start=1))
    return odf("presentation", f"<office:presentation>{pages}</office:presentation>", extra=extra)


def text_p(text: str) -> str:
    return f"<text:p>{escape(text)}</text:p>"


def frame(content: str) -> str:
    return f"<draw:frame><draw:text-box>{content}</draw:text-box></draw:frame>"


def odf_cell(text: str, **attributes: str) -> str:
    """A cell; ``office_value_type="float"`` writes the attribute ``office:value-type``, and so on."""
    written = "".join(
        f" {name.split('_', 1)[0]}:{name.split('_', 1)[1].replace('_', '-')}={quoteattr(value)}"
        for name, value in attributes.items()
    )
    inside = f"<text:p>{escape(text)}</text:p>" if text else ""
    return f"<table:table-cell{written}>{inside}</table:table-cell>"


def odf_row(*cells: str, repeated: int = 1) -> str:
    times = f" table:number-rows-repeated='{repeated}'" if repeated > 1 else ""
    return f"<table:table-row{times}>{''.join(cells)}</table:table-row>"


# -- RTF -------------------------------------------------------------------------------------------------------------

RTF_HEADER = r"\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\froman Times New Roman;}}"


def rtf(body: str, header: str = RTF_HEADER) -> bytes:
    """A document of one group: ``header`` and then ``body``. Each character is one byte, as Latin-1 writes it."""
    return ("{" + header + body + "}").encode("latin-1")


# -- Email -----------------------------------------------------------------------------------------------------------


def message(
    headers: Sequence[tuple[str, str]],
    body: str | bytes = "",
    *,
    parts: Sequence[bytes] | None = None,
    subtype: str = "mixed",
    boundary: str = "frontier",
) -> bytes:
    """A message, or a part of one, as its bytes: header lines, a blank line, the body. With ``parts`` it is a
    ``multipart/<subtype>`` that holds them."""
    lines = [f"{name}: {value}" for name, value in headers]
    if parts is None:
        data = body.encode() if isinstance(body, str) else body
    else:
        lines.append(f'Content-Type: multipart/{subtype}; boundary="{boundary}"')
        opening = f"--{boundary}\r\n".encode()
        data = b"".join(opening + part + b"\r\n" for part in parts) + f"--{boundary}--\r\n".encode()
    return "".join(line + "\r\n" for line in lines).encode() + b"\r\n" + data


def text_part(body: str, subtype: str = "plain", *, headers: Sequence[tuple[str, str]] = ()) -> bytes:
    return message([("Content-Type", f"text/{subtype}; charset=utf-8"), *headers], body)


def attached(name: str, content_type: str = "application/octet-stream", body: str = "attached bytes") -> bytes:
    return message([("Content-Type", content_type), ("Content-Disposition", f'attachment; filename="{name}"')], body)
