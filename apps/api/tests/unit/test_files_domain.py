"""The rules of a file before any adapter: its name, declared type and size, its object keys, the name it is
downloaded under, and what an extraction ends as (FILE-04, FILE-05, FILE-06, FILE-07, T-31, T-32)."""

from __future__ import annotations

import re
from uuid import UUID

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.files.domain import (
    DECLARED_TYPES,
    DOCX,
    EMAIL,
    EPUB,
    MAX_NAME_LENGTH,
    ODP,
    ODS,
    ODT,
    PPTX,
    RTF,
    XLSX,
    Extraction,
    FileCode,
    FileStatus,
    clean_name,
    declared_media_type,
    declared_size,
    final_key,
    may_delete,
    may_delete_any,
    owner_segment,
    safe_disposition,
    staging_key,
    unreadable,
    why_unreadable,
)
from app.modules.ocr.api import PICTURE_TYPES  # pack:ocr

FILE = UUID("00000000-0000-4000-8000-00000000f11e")
USER = UUID("00000000-0000-4000-8000-00000000a11c")
ORG = UUID("00000000-0000-4000-8000-0000000a0001")


@pytest.mark.parametrize(
    "name",
    [
        "report.pdf",
        "Q3 results (final).xlsx",
        "résumé \u2013 naïve café.docx",
        "семинар.pptx",
        "会議.txt",
        "a" * MAX_NAME_LENGTH,
        ".gitignore",
        "no-extension",
        "👩‍💻 notes.md",
    ],
)
def test_a_name_a_person_would_give_is_kept(name: str) -> None:
    """FILE-04, FILE-07."""
    assert clean_name(name) == name


def test_surrounding_whitespace_is_not_part_of_a_name() -> None:
    """FILE-07."""
    assert clean_name("  notes.txt \t") == "notes.txt"


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("", "empty"),
        ("   ", "only spaces"),
        (".", "this folder"),
        ("..", "the parent folder"),
        ("../../etc/passwd", "a path"),
        ("folder/notes.txt", "a path"),
        ("C:\\temp\\notes.txt", "a Windows path"),
        ("notes\x00.txt", "a NUL"),
        ("notes\n.txt", "a line break"),
        ("notes\r\n.txt", "a header injection"),
        ("notes\x1b[31m.txt", "a terminal escape"),
        ("notes\x7f.txt", "DEL"),
        ("invoice\u202egnp.exe", "a right-to-left override"),
        ("a\u2066b.txt", "a bidi isolate"),
        ("a\u200bb.txt", "a zero-width space"),
        ("a\ufeffb.txt", "a byte order mark"),
        ("a\u2028b.txt", "a line separator"),
        ("a\ud800b.txt", "a lone surrogate"),
        ("notes\U000e0041\U000e0042.txt", "tag characters, which show nothing and can spell words to a model"),
        ("a\u200d\u200d\u200db.txt", "a run of joiners, which can spell hidden data"),
        ("\u0301", "a combining mark alone: a row with nothing to read or click"),
        ("\u2800", "the blank braille pattern, which shows nothing"),
        ("a" * 300, "300 characters"),
    ],
)
def test_a_name_that_could_mislead_or_escape_is_refused(name: str, why: str) -> None:
    """FILE-07, T-31: names with paths, control characters, bidirectional overrides or 300 characters."""
    with pytest.raises(InvalidRequestError) as refused:
        clean_name(name)
    # The refusal never quotes the name: it can end up in a log or an error monitor (FILE-09).
    assert len(name.strip()) < 3 or name not in str(refused.value), why


@pytest.mark.parametrize(
    ("declared", "stored"),
    [
        ("application/pdf", "application/pdf"),
        ("APPLICATION/PDF", "application/pdf"),
        (DOCX, DOCX),
        (PPTX, PPTX),
        (XLSX, XLSX),
        ("text/plain; charset=utf-8", "text/plain"),
        ("text/markdown", "text/markdown"),
        ("text/x-markdown", "text/x-markdown"),
        ("text/csv", "text/csv"),
        ("application/vnd.ms-excel", "application/vnd.ms-excel"),  # what Windows calls a .csv
        ("text/tab-separated-values", "text/tab-separated-values"),
        ("text/html", "text/html"),
        ("application/json", "application/json"),
        ("application/octet-stream", "application/octet-stream"),  # the browser did not know
        (EPUB, EPUB),
        (ODT, ODT),
        (ODS, ODS),
        (ODP, ODP),
        (RTF, RTF),
        ("text/rtf", "text/rtf"),  # what some systems call a .rtf file
        (EMAIL, EMAIL),
    ],
)
def test_the_declared_types_text_can_be_read_from_are_accepted(declared: str, stored: str) -> None:
    """FILE-02."""
    assert declared_media_type(declared) == stored


@pytest.mark.parametrize(
    "declared",
    [
        "",
        "image/gif",
        "application/zip",
        "application/msword",
        "application/vnd.ms-word.document.macroEnabled.12",
        "application/vnd.ms-excel.sheet.macroEnabled.12",
        "application/x-msdownload",
        "image/svg+xml",
        "text/javascript",
        "application/xhtml+xml",
        "application/vnd.oasis.opendocument.text-flat-xml",
        "application/vnd.oasis.opendocument.graphics",
        "application/vnd.ms-outlook",  # an Outlook message is not an .eml file
        "text",
        "text/plain\r\nx-injected: 1",
    ],
)
def test_another_declared_type_is_refused(declared: str) -> None:
    """FILE-02, T-31: a macro document and anything no text can be read from."""
    with pytest.raises(InvalidRequestError):
        declared_media_type(declared)


def test_the_only_pictures_accepted_are_those_that_can_be_read() -> None:
    """FILE-02: no picture holds text that the file's reader can read, so none is accepted without a reader of them."""
    readable: set[str] = set()
    readable |= set(PICTURE_TYPES)  # pack:ocr
    assert {declared for declared in DECLARED_TYPES if declared.startswith("image/")} == readable


def test_a_declared_size_within_the_limit_is_accepted() -> None:
    """FILE-05."""
    assert declared_size(1, 100) == 1
    assert declared_size(100, 100) == 100


@pytest.mark.parametrize("size", [0, -1, 101])
def test_an_empty_or_too_large_file_is_refused(size: int) -> None:
    """FILE-05: an empty file, and one past FILES_MAX_BYTES."""
    with pytest.raises(InvalidRequestError):
        declared_size(size, 100)


def test_keys_are_made_of_identifiers_and_never_of_names() -> None:
    """FILE-04, T-32: the owner leads each key, a user and an organization apart."""
    assert owner_segment(None, USER) == f"user/{USER}"
    assert owner_segment(ORG, None) == f"org/{ORG}"
    assert staging_key(None, USER, FILE) == f"staging/user/{USER}/{FILE}"
    assert staging_key(ORG, None, FILE) == f"staging/org/{ORG}/{FILE}"
    final = final_key(None, USER, FILE)
    assert re.fullmatch(rf"files/user/{USER}/{FILE}/[0-9a-f]{{32}}", final)
    # Each completion attempt writes a key of its own, so no attempt overwrites what another one completed.
    assert final_key(None, USER, FILE) != final


def test_a_key_names_exactly_one_owner() -> None:
    """FILE-04, T-32."""
    for org_id, user_id in ((None, None), (ORG, USER)):
        with pytest.raises(ValueError, match="exactly one"):
            owner_segment(org_id, user_id)


@pytest.mark.parametrize(
    ("name", "disposition"),
    [
        ("report.pdf", "attachment; filename=\"report.pdf\"; filename*=UTF-8''report.pdf"),
        ('a "quoted".txt', "attachment; filename=\"a _quoted_.txt\"; filename*=UTF-8''a%20%22quoted%22.txt"),
        ("résumé.pdf", "attachment; filename=\"r_sum_.pdf\"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf"),
        ("a;b=c.txt", "attachment; filename=\"a_b_c.txt\"; filename*=UTF-8''a%3Bb%3Dc.txt"),
        ("100%.txt", "attachment; filename=\"100_.txt\"; filename*=UTF-8''100%25.txt"),
    ],
)
def test_a_download_is_an_attachment_under_a_safe_name(name: str, disposition: str) -> None:
    """FILE-07: the plain name holds only ASCII that cannot end its quotes; filename* carries the rest, encoded."""
    assert safe_disposition(name) == disposition


def context(kind: ContextKind = ContextKind.PERSONAL, role: Role | None = None, user: UUID = USER) -> TenantContext:
    org = ORG if kind is ContextKind.ORGANIZATION else None
    return TenantContext(user, "user_x", kind, org, "org_x" if org else None, role)


def test_an_admin_or_the_uploader_may_delete() -> None:
    """FILE-04: file:delete is an admin's, or the member's who uploaded the file."""
    other = UUID("00000000-0000-4000-8000-0000000000b0")
    member = context(ContextKind.ORGANIZATION, Role.MEMBER)
    assert may_delete(member, created_by=USER)
    assert not may_delete(member, created_by=other)
    assert not may_delete(member, created_by=None)  # the uploader's account is gone: only an admin
    assert may_delete(context(ContextKind.ORGANIZATION, Role.ADMIN), created_by=other)
    assert may_delete(context(), created_by=USER)
    assert may_delete_any(context())
    assert may_delete_any(context(ContextKind.ORGANIZATION, Role.ADMIN))
    assert not may_delete_any(member)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (FileCode.NO_TEXT, FileStatus.UNSUPPORTED),
        (FileCode.UNSUPPORTED_TYPE, FileStatus.UNSUPPORTED),
        (FileCode.ENCRYPTED, FileStatus.UNSUPPORTED),
        (FileCode.MACROS, FileStatus.UNSUPPORTED),
        (FileCode.DAMAGED, FileStatus.FAILED),
        (FileCode.TOO_LARGE, FileStatus.FAILED),
        (FileCode.TOO_SLOW, FileStatus.FAILED),
        (FileCode.UNSAFE_XML, FileStatus.FAILED),
        (FileCode.OBJECT_MISSING, FileStatus.FAILED),
        (FileCode.PROCESSING_FAILED, FileStatus.FAILED),
    ],
)
def test_each_reason_text_could_not_be_read_ends_as_unsupported_or_failed(code: FileCode, status: FileStatus) -> None:
    """FILE-06: what can never be read is unsupported; what went wrong is failed."""
    extraction = unreadable(code, "application/pdf")
    assert (extraction.status, extraction.code, extraction.parts) == (status, code, ())
    assert extraction.characters == 0


def test_the_characters_of_an_extraction_are_those_of_its_parts() -> None:
    """FILE-06."""
    extraction = Extraction(FileStatus.READY, None, "text/plain", (("a", "xyz"), ("b", "é")))
    assert extraction.characters == 4


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("plan.txt", "plan.txt"),
        ("n" * 255, "n" * 199 + "\u2026"),
        ("a\u202eb\nc.txt", "ab c.txt"),
    ],
    ids=["a name", "a long name", "hidden characters and two lines"],
)
def test_the_body_of_a_notice_is_the_name_on_one_line_and_the_reason(name: str, shown: str) -> None:
    assert why_unreadable(name, FileCode.ENCRYPTED) == f"{shown}: it is encrypted or protected."


def test_a_code_without_words_is_told_as_a_failure() -> None:
    assert why_unreadable("a.txt", None) == "a.txt: reading it failed."
