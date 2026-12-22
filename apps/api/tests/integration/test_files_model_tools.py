"""The files the assistant may read are the caller's own, as the routes give them (FILE-09, design R6, TEN-03), a
portion at a time, and declared untrusted: whoever wrote a file wrote what it says."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest

from app.kernel.errors import NotFoundError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.kernel.text import visible
from app.modules.files.domain import FILE_READ
from app.modules.files.tools import MAX_RESULT_CHARACTERS, ListFiles, ReadFile, ReadText
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.files_documents import pdf
from tests.model_tool_rules import assert_never_repeats_arguments, assert_result_is_kept_whole

pytestmark = pytest.mark.db

ACME = "org_acme"


def the_tool(harness: Harness, name: str) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == name]
    return tool


def upload(
    harness: Harness,
    user: str,
    name: str,
    content: bytes,
    *,
    media_type: str = "text/plain",
    org: str | None = None,
    complete: bool = True,
) -> str:
    base = "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"
    headers = harness.login(user)
    body = {"name": name, "media_type": media_type, "size_bytes": len(content)}
    created = harness.client.post(base, json=body, headers=headers).json()
    address = urlsplit(created["upload"]["url"])
    put = f"{address.path}?{address.query}"
    assert harness.client.put(put, content=content, headers=created["upload"]["headers"]).status_code == 200
    file_id = created["file"]["id"]
    if complete:
        assert harness.client.post(f"{base}/{file_id}/complete", headers=headers).status_code == 200
    return file_id


def with_parts(harness: Harness, file_id: str, texts: list[str]) -> None:
    """Replace a ready file's parts, so that a test can have them exactly as long as it needs."""
    superuser_query(harness.database_url, "DELETE FROM app.file_parts WHERE file_id = %s", (file_id,))
    for position, text in enumerate(texts, start=1):
        superuser_query(
            harness.database_url,
            "INSERT INTO app.file_parts (file_id, position, label, text) VALUES (%s, %s, %s, %s)",
            (file_id, position, f"Part {position}", text),
        )


def read(harness: Harness, ctx: Any, file_id: str, **at: int) -> dict[str, Any]:
    return the_tool(harness, "read_file").run(ctx, ReadFile(file_id=UUID(file_id), **at)).model_dump()


def test_list_files_reads_the_callers_files_newest_first(harness: Harness) -> None:
    for name in ("first.txt", "second.txt", "third.txt"):
        upload(harness, "user_alice", name, b"text")
    upload(harness, "user_bob", "not-alices.txt", b"text")
    tool, alice = the_tool(harness, "list_files"), harness.context("user_alice")

    listed = tool.run(alice, ListFiles(limit=2)).model_dump()
    assert [file["name"] for file in listed["files"]] == ["third.txt", "second.txt"]
    assert listed["has_more"] is True
    everything = tool.run(alice, ListFiles()).model_dump()
    assert [file["name"] for file in everything["files"]] == ["third.txt", "second.txt", "first.txt"]
    assert everything["has_more"] is False
    assert {file["status"] for file in everything["files"]} == {"ready"}


def test_in_an_organization_the_tools_read_that_organizations_files(harness: Harness) -> None:
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    mine = upload(harness, "user_alice", "mine.txt", b"mine")
    ours = upload(harness, "user_alice", "ours.txt", b"ours", org=ACME)
    in_acme = harness.context("user_alice", ACME)

    listed = the_tool(harness, "list_files").run(in_acme, ListFiles()).model_dump()
    assert [file["name"] for file in listed["files"]] == ["ours.txt"]
    assert read(harness, in_acme, ours)["parts"][0]["text"] == "ours"
    with pytest.raises(NotFoundError):
        read(harness, in_acme, mine)
    with pytest.raises(NotFoundError):
        read(harness, harness.context("user_alice"), ours)


def test_read_file_reads_the_labelled_parts(harness: Harness) -> None:
    content = pdf(["Alpha page", "Beta page"])
    file_id = upload(harness, "user_alice", "two.pdf", content, media_type="application/pdf")
    found = read(harness, harness.context("user_alice"), file_id)
    assert (found["name"], found["status"], found["code"]) == ("two.pdf", "ready", None)
    assert [(p["part"], p["label"], p["text"]) for p in found["parts"]] == [
        (1, "Page 1", "Alpha page"),
        (2, "Page 2", "Beta page"),
    ]
    assert (found["next_part"], found["next_character"]) == (None, None)
    second = read(harness, harness.context("user_alice"), file_id, part=2, character=5)
    assert [p["text"] for p in second["parts"]] == ["page"]


def test_a_long_file_is_read_a_portion_at_a_time(harness: Harness) -> None:
    """Every character once, however the parts fall."""
    file_id = upload(harness, "user_alice", "long.txt", b"x")
    with_parts(harness, file_id, ["a" * 45_000, "b" * 15_000, "c" * 3, "d" * 7])
    ctx = harness.context("user_alice")
    read_back = ""
    at: dict[str, int] = {}
    calls = 0
    while True:
        found = read(harness, ctx, file_id, **at)
        calls += 1
        assert len(ReadText.model_validate(found).model_dump_json()) <= MAX_RESULT_CHARACTERS
        read_back += "".join(p["text"] for p in found["parts"])
        if found["next_part"] is None:
            break
        at = {"part": found["next_part"], "character": found["next_character"]}
    assert read_back == "a" * 45_000 + "b" * 15_000 + "c" * 3 + "d" * 7
    assert calls == 4


@pytest.mark.parametrize(
    "piece",
    [
        "Plain words. ",
        'She said "no",\nand left.\n\t',
        "a\u0301\u0302\u0303\u0304\u0305\u0306\u0307",  # a letter and its marks: never cut off it
        '\u2602\ufe0f"\u2602\ufe0f ',  # a sign and the selector that chooses its form
    ],
    ids=["words", "quotes and line ends", "a letter with marks", "a selector"],
)
def test_a_file_is_read_to_its_end_with_nothing_skipped_and_nothing_twice(harness: Harness, piece: str) -> None:
    """FILE-09: by ``next_part`` and ``next_character``, in answers the assistant keeps whole."""
    texts = [piece * (40_000 // len(piece)), piece * 300]
    file_id = upload(harness, "user_alice", "long.txt", b"x")
    with_parts(harness, file_id, texts)
    tool, ctx = the_tool(harness, "read_file"), harness.context("user_alice")
    read_back = ["", ""]
    at: dict[str, int] = {}
    for _ in range(20):
        found = tool.run(ctx, ReadFile(file_id=UUID(file_id), **at))
        written = found.model_dump_json()
        assert len(written) <= MAX_RESULT_CHARACTERS
        assert visible(written) == written  # what the assistant takes out of a result takes nothing out of this one
        assert written.index('"next_part"') < written.index('"next_character"') < written.index('"parts"')
        for part in found.parts:
            assert not unicodedata.category(part.text[:1] or " ").startswith("M")  # a mark stays with its letter
            read_back[part.part - 1] += part.text
        if found.next_part is None:
            break
        at = {"part": found.next_part, "character": found.next_character}
    assert read_back == texts


def test_what_the_tools_return_is_never_more_than_the_assistant_keeps(make_harness: Callable[..., Harness]) -> None:
    """AST-04, FILE-09: with as many files as a list holds, under the longest names, and a file of much text."""
    harness = make_harness({"files_uploads_per_user_per_minute": 60})
    file_id = upload(harness, "user_alice", "long.txt", b"x")
    with_parts(harness, file_id, ['"\n' * 30_000])
    for index in range(50):  # as many as may be waiting for their bytes, and as many as one answer lists
        upload(harness, "user_alice", f"{index:02d}" + '"' * 249 + ".txt", b"x", complete=False)
    ctx = harness.context("user_alice")
    listed = assert_result_is_kept_whole(the_tool(harness, "list_files"), ctx, {"limit": 50})
    files = json.loads(listed)["files"]
    assert json.loads(listed)["has_more"] is True  # those left out are not said to be all there are
    assert 0 < len(files) < 50
    assert files[0]["name"].startswith("49")
    assert listed.index('"has_more"') < listed.index('"files"')

    assert_result_is_kept_whole(the_tool(harness, "read_file"), ctx, {"file_id": file_id})


def test_more_parts_than_a_page_are_all_reached(harness: Harness) -> None:
    file_id = upload(harness, "user_alice", "many.txt", b"x")
    with_parts(harness, file_id, ["y"] * 60)
    ctx = harness.context("user_alice")
    first = read(harness, ctx, file_id)
    assert (len(first["parts"]), first["next_part"], first["next_character"]) == (50, 51, 0)
    rest = read(harness, ctx, file_id, part=51)
    assert ([p["part"] for p in rest["parts"]], rest["next_part"]) == (list(range(51, 61)), None)


def test_a_file_without_text_says_why(harness: Harness) -> None:
    pending = upload(harness, "user_alice", "waiting.txt", b"x", complete=False)
    scanned = upload(harness, "user_alice", "scan.pdf", pdf([""]), media_type="application/pdf")
    ctx = harness.context("user_alice")
    waiting = read(harness, ctx, pending)
    assert (waiting["status"], waiting["code"], waiting["parts"]) == ("pending", None, [])
    unsupported = read(harness, ctx, scanned)
    assert (unsupported["status"], unsupported["code"], unsupported["parts"]) == ("unsupported", "no_text", [])


def test_read_file_names_the_file_only_when_it_gives_text_of_it(harness: Harness) -> None:
    """AST-10: what the assistant shows the user beside an answer."""
    file_id = upload(harness, "user_alice", "holiday-policy.txt", b"Twenty eight days.")
    scanned = upload(harness, "user_alice", "scan.pdf", pdf([""]), media_type="application/pdf")
    pending = upload(harness, "user_alice", "waiting.txt", b"x", complete=False)
    tool, ctx = the_tool(harness, "read_file"), harness.context("user_alice")

    def named(file_id: str, **at: int) -> list[str]:
        assert tool.documents is not None
        return list(tool.documents(tool.run(ctx, ReadFile(file_id=UUID(file_id), **at))))

    assert named(file_id) == ["holiday-policy.txt"]
    assert named(file_id, character=10_000) == []  # past its end: nothing of it was given
    assert named(scanned) == []
    assert named(pending) == []
    assert the_tool(harness, "list_files").documents is None  # a list is not where an answer came from


def test_a_file_of_another_is_not_found(harness: Harness) -> None:
    file_id = upload(harness, "user_alice", "mine.txt", b"mine")
    bob = harness.context("user_bob")
    with pytest.raises(NotFoundError):
        read(harness, bob, file_id)
    with pytest.raises(NotFoundError):
        read(harness, bob, str(uuid4()))


def test_the_tools_repeat_no_argument(harness: Harness) -> None:
    """An identifier a page made the model write must not come back as something that a result showed. No argument
    of these tools is free text, so beside the shared rule the identifier itself is looked for."""
    file_id = upload(harness, "user_alice", "mine.txt", b"mine")
    ctx = harness.context("user_alice")
    assert_never_repeats_arguments(the_tool(harness, "list_files"), ctx, {"limit": 1})
    assert_never_repeats_arguments(the_tool(harness, "read_file"), ctx, {"file_id": file_id})
    assert file_id not in str(read(harness, ctx, file_id))
    made_up = str(uuid4())
    assert_never_repeats_arguments(the_tool(harness, "read_file"), ctx, {"file_id": made_up})
    with pytest.raises(NotFoundError) as refused:
        read(harness, ctx, made_up)
    assert made_up not in str(refused.value)


def test_what_the_tools_give_is_declared_untrusted_and_needs_the_read_permission(harness: Harness) -> None:
    for name in ("list_files", "read_file"):
        tool = the_tool(harness, name)
        assert tool.untrusted
        assert tool.requirement == FILE_READ
