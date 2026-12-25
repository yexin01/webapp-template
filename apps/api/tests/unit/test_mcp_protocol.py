"""The MCP protocol rules on plain data (DEC-016): ``app.modules.mcp.domain`` and ``service``.

The 2026-07-28 Streamable HTTP transport, served statelessly, and the 2025-11-25 and 2025-06-18 revisions for a
client that opens with ``initialize``. No HTTP here: ``test_mcp_routes.py`` drives the endpoint.

Evidence: mocked. No MCP client or Clerk instance took part.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.kernel.errors import DependencyUnavailableError, NotFoundError
from app.kernel.pagination import PageCursor, encode_cursor
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.mcp import domain, service
from app.modules.mcp.domain import (
    HEADER_MISMATCH,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    UNSUPPORTED_PROTOCOL_VERSION,
    Era,
    Message,
    ProtocolError,
)
from app.modules.mcp.service import ServerInfo

SERVER = ServerInfo(name="Test API", version="0.1.0")
MODERN = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientCapabilities": {},
}


def raw(value: Any) -> bytes:
    return json.dumps(value).encode()


def refused(code: int, call: Any, *args: Any) -> ProtocolError:
    with pytest.raises(ProtocolError) as raised:
        call(*args)
    assert raised.value.code == code
    return raised.value


def named(cases: dict[str, Any]) -> list[Any]:
    return [pytest.param(value, id=name) for name, value in cases.items()]


def test_the_error_codes_are_the_numbers_json_rpc_and_mcp_give_them() -> None:
    """The wire contract a client branches on: JSON-RPC 2.0 §5.1, and MCP's HeaderMismatch and
    UnsupportedProtocolVersion (2026-07-28). The other tests compare with these names, so they pin the numbers."""
    assert (PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS) == (-32700, -32600, -32601, -32602)
    assert (HEADER_MISMATCH, UNSUPPORTED_PROTOCOL_VERSION) == (-32020, -32022)
    # An internal error (JSON-RPC), and the 2025 revisions' "resource not found", which 2026-07-28 replaced.
    assert (domain.INTERNAL_ERROR, domain.RESOURCE_NOT_FOUND) == (-32603, -32002)


# -- One message per body --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_id", "expected"),
    [
        ("a", "a"),
        ("", ""),
        ("x" * 128, "x" * 128),
        (0, 0),
        (-1, -1),
        (2**63 - 1, 2**63 - 1),
        (-(2**63), -(2**63)),
    ],
)
def test_a_request_has_a_string_or_64_bit_integer_id(request_id: Any, expected: Any) -> None:
    message = domain.parse_message(raw({"jsonrpc": "2.0", "id": request_id, "method": "tools/list"}))
    assert message == Message(method="tools/list", params={}, id=expected)
    assert not message.is_notification


def test_a_message_without_an_id_is_a_notification() -> None:
    message = domain.parse_message(raw({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    assert message.is_notification
    assert message.params == {}


def test_params_are_kept() -> None:
    params = {"name": "list_widgets", "arguments": {"limit": 2}, "_meta": META}
    assert domain.parse_message(raw({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})).params == (
        params
    )


@pytest.mark.parametrize(
    "body",
    named(
        {
            "empty": b"",
            "not JSON": b"{not json",
            "not UTF-8": b'{"jsonrpc": "2.0", "id": 1, "method": "\xff"}',
            "a byte order mark": b'\xef\xbb\xbf{"jsonrpc": "2.0", "id": 1, "method": "x"}',
            "a key twice": b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "method": "tools/call"}',
            "a key twice, nested": b'{"jsonrpc": "2.0", "id": 1, "method": "x", "params": {"a": 1, "a": 2}}',
            "NaN": b'{"jsonrpc": "2.0", "id": 1, "method": "x", "params": {"n": NaN}}',
            "Infinity": b'{"jsonrpc": "2.0", "id": 1, "method": "x", "params": {"n": Infinity}}',
            "-Infinity": b'{"jsonrpc": "2.0", "id": 1, "method": "x", "params": {"n": -Infinity}}',
            "an integer of 5,000 digits": b'{"jsonrpc": "2.0", "id": ' + b"1" * 5_000 + b', "method": "x"}',
            "nested 100,000 levels": b"[" * 100_000 + b"]" * 100_000,
            "two values": b'{"jsonrpc": "2.0", "id": 1, "method": "x"} {}',
        }
    ),
)
def test_a_body_that_is_not_one_json_value_is_a_parse_error(body: bytes) -> None:
    """-32700, never another exception: a ``RecursionError`` or the integer-size limit would otherwise be a 500."""
    error = refused(PARSE_ERROR, domain.parse_message, body)
    assert error.request_id is None


@pytest.mark.parametrize(
    "value",
    named(
        {
            "a batch": [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}],
            "an empty batch": [],
            "a number": 1,
            "a string": "tools/list",
            "null": None,
            "no jsonrpc": {"id": 1, "method": "tools/list"},
            "jsonrpc 1.0": {"jsonrpc": "1.0", "id": 1, "method": "tools/list"},
            "jsonrpc as a number": {"jsonrpc": 2.0, "id": 1, "method": "tools/list"},
            "a null id": {"jsonrpc": "2.0", "id": None, "method": "tools/list"},
            "a true id": {"jsonrpc": "2.0", "id": True, "method": "tools/list"},
            "a false id": {"jsonrpc": "2.0", "id": False, "method": "tools/list"},
            "a float id": {"jsonrpc": "2.0", "id": 1.5, "method": "tools/list"},
            "a whole float id": {"jsonrpc": "2.0", "id": 1.0, "method": "tools/list"},
            "an object id": {"jsonrpc": "2.0", "id": {}, "method": "tools/list"},
            "a list id": {"jsonrpc": "2.0", "id": [1], "method": "tools/list"},
            "an id of 129 characters": {"jsonrpc": "2.0", "id": "x" * 129, "method": "tools/list"},
            "an id past 64 bits": {"jsonrpc": "2.0", "id": 2**63, "method": "tools/list"},
            "an id below 64 bits": {"jsonrpc": "2.0", "id": -(2**63) - 1, "method": "tools/list"},
        }
    ),
)
def test_anything_but_one_request_or_notification_is_an_invalid_request_without_an_id(value: Any) -> None:
    error = refused(INVALID_REQUEST, domain.parse_message, raw(value))
    assert error.request_id is None


def test_an_id_that_cannot_be_sent_back_is_invalid() -> None:
    """A lone surrogate in the id would fail the response's encoding, a 500."""
    body = b'{"jsonrpc": "2.0", "id": "\\ud800", "method": "tools/list"}'
    assert refused(INVALID_REQUEST, domain.parse_message, body).request_id is None


@pytest.mark.parametrize(
    "value",
    named(
        {
            "a result": {"jsonrpc": "2.0", "id": 7, "result": {}},
            "an error": {"jsonrpc": "2.0", "id": 7, "error": {"code": 1, "message": "x"}},
            "no method": {"jsonrpc": "2.0", "id": 7},
            "an empty method": {"jsonrpc": "2.0", "id": 7, "method": ""},
            "a method that is no string": {"jsonrpc": "2.0", "id": 7, "method": 5},
            "params that are a string": {"jsonrpc": "2.0", "id": 7, "method": "x", "params": "a"},
            "params that are null": {"jsonrpc": "2.0", "id": 7, "method": "x", "params": None},
        }
    ),
)
def test_a_request_that_is_malformed_otherwise_keeps_its_id(value: Any) -> None:
    assert refused(INVALID_REQUEST, domain.parse_message, raw(value)).request_id == 7


def test_params_that_are_a_list_are_invalid_params() -> None:
    body = raw({"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": [1]})
    assert refused(INVALID_PARAMS, domain.parse_message, body).request_id == 7


# -- The version a request is served under ---------------------------------------------------------


def request(method: str, params: dict[str, Any] | None = None, request_id: int = 1) -> Message:
    return Message(method=method, params=params if params is not None else {}, id=request_id)


@pytest.mark.parametrize(
    ("asked", "served"),
    [
        ("2025-11-25", "2025-11-25"),
        ("2025-06-18", "2025-06-18"),
        ("2026-07-28", "2025-11-25"),
        ("2025-03-26", "2025-11-25"),
        ("1900-01-01", "2025-11-25"),
        ("", "2025-11-25"),
    ],
)
def test_initialize_negotiates_a_legacy_version_and_ignores_the_header(asked: str, served: str) -> None:
    """2025-11-25 lifecycle: the version asked for if the server has it, else its newest. The modern one is not
    negotiated through ``initialize``, which 2026-07-28 removed."""
    message = request("initialize", {"protocolVersion": asked, "capabilities": {}})
    assert domain.served_version(message, ["garbage\x01", "two"]) == served
    assert domain.era_of(served) is Era.LEGACY


@pytest.mark.parametrize("asked", [None, 20251125, ["2025-11-25"]])
def test_initialize_must_name_a_version(asked: Any) -> None:
    params = {} if asked is None else {"protocolVersion": asked}
    assert refused(INVALID_PARAMS, domain.served_version, request("initialize", params), []).request_id == 1


@pytest.mark.parametrize("version", ["2026-07-28", "2025-11-25", "2025-06-18"])
def test_any_other_request_is_served_under_the_version_its_header_names(version: str) -> None:
    assert domain.served_version(request("tools/list"), [version]) == version


@pytest.mark.parametrize(
    "headers",
    named(
        {
            "none": [],
            "two": [MODERN, MODERN],
            "a control character": ["2026-07-28\x00"],
            "a character beyond ASCII": ["2026-07-28é"],
            "a delete character": ["2026-07-28\x7f"],
        }
    ),
)
def test_a_missing_repeated_or_malformed_version_header_is_a_header_mismatch(headers: list[str]) -> None:
    assert refused(HEADER_MISMATCH, domain.served_version, request("tools/list"), headers).request_id == 1


@pytest.mark.parametrize(
    ("version", "requested"),
    [
        ("1900-01-01", "1900-01-01"),
        ("2025-03-26", "2025-03-26"),
        ("DRAFT-2027-v1", "DRAFT-2027-v1"),
        ("2026-07-28, 2025-11-25", ""),
        ("x" * 65, ""),
        ("<script>", ""),
    ],
)
def test_an_unsupported_version_lists_the_supported_ones(version: str, requested: str) -> None:
    """The request's version is echoed only when it has the shape of one, so the answer reflects no other text."""
    error = refused(UNSUPPORTED_PROTOCOL_VERSION, domain.served_version, request("tools/list"), [version])
    assert error.data == {"supported": ["2026-07-28", "2025-11-25", "2025-06-18"], "requested": requested}
    assert error.message == "Unsupported protocol version"
    assert error.request_id == 1


FEATURE_METHODS = {
    "tools/list",
    "tools/call",
    "resources/list",
    "resources/templates/list",
    "resources/read",
    "prompts/list",
    "prompts/get",
}


def test_each_era_answers_its_own_methods() -> None:
    assert domain.methods(MODERN) == {"server/discover", *FEATURE_METHODS}
    assert domain.methods("2025-11-25") == domain.methods("2025-06-18") == {"initialize", "ping", *FEATURE_METHODS}


@pytest.mark.parametrize("method", ["subscriptions/listen", "resources/subscribe", "completion/complete"])
@pytest.mark.parametrize("version", [MODERN, "2025-11-25", "2025-06-18"])
def test_the_server_pushes_nothing_and_completes_nothing(method: str, version: str) -> None:
    """No subscription, no change notice and no argument completion: what is not offered is not a method."""
    assert method not in domain.methods(version)


# -- What a 2026-07-28 request must also meet ------------------------------------------------------


def modern(method: str, params: dict[str, Any] | None = None) -> Message:
    return request(method, {"_meta": META, **(params or {})})


def headers(method: str | None = None, name: str | None = None) -> dict[str, list[str]]:
    return {
        "mcp-method": [method] if method is not None else [],
        "mcp-name": [name] if name is not None else [],
    }


def b64(text: str) -> str:
    return "=?base64?" + base64.b64encode(text.encode()).decode() + "?="


def test_a_request_that_meets_every_rule_passes() -> None:
    domain.check_modern_request(modern("tools/list"), MODERN, headers("tools/list"))
    domain.check_modern_request(
        modern("tools/call", {"name": "list_widgets"}), MODERN, headers("tools/call", "list_widgets")
    )


@pytest.mark.parametrize(
    "params",
    named(
        {
            "no _meta": {},
            "_meta that is no object": {"_meta": "x"},
            "no protocol version": {"_meta": {"io.modelcontextprotocol/clientCapabilities": {}}},
            "a protocol version that is no string": {
                "_meta": {**META, "io.modelcontextprotocol/protocolVersion": 2026}
            },
            "no client capabilities": {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}},
            "client capabilities that are no object": {
                "_meta": {**META, "io.modelcontextprotocol/clientCapabilities": []}
            },
        }
    ),
)
def test_every_request_carries_its_version_and_capabilities_in_meta(params: dict[str, Any]) -> None:
    """Basic protocol, ``_meta``: a request missing a required field is malformed: -32602 (400 on HTTP)."""
    message = request("tools/list", params)
    assert refused(INVALID_PARAMS, domain.check_modern_request, message, MODERN, headers("tools/list")).request_id == 1


def test_the_version_in_meta_must_be_the_headers() -> None:
    message = request("tools/list", {"_meta": {**META, "io.modelcontextprotocol/protocolVersion": "2025-11-25"}})
    assert refused(HEADER_MISMATCH, domain.check_modern_request, message, MODERN, headers("tools/list")).request_id == 1


@pytest.mark.parametrize(
    "method_headers",
    named(
        {
            "missing": [],
            "repeated": ["tools/list", "tools/list"],
            "another method": ["tools/call"],
            "another case": ["Tools/List"],
            "with a control character": ["tools/list\x0b"],
            "in Base64, which Mcp-Method does not take": [b64("tools/list")],
        }
    ),
)
def test_mcp_method_must_be_the_method(method_headers: list[str]) -> None:
    received = {"mcp-method": method_headers, "mcp-name": []}
    assert refused(HEADER_MISMATCH, domain.check_modern_request, modern("tools/list"), MODERN, received).request_id == 1


@pytest.mark.parametrize(
    "name_headers",
    named(
        {
            "missing": [],
            "repeated": ["list_widgets", "list_widgets"],
            "another tool": ["list_projects"],
            "another case": ["List_Widgets"],
            "Base64 of another tool": [b64("list_projects")],
            "Base64 that is malformed": ["=?base64?not base64!?="],
            # Strict Base64: a decoder that skipped the "$" would read the name of the tool.
            "Base64 of the tool with a character outside its alphabet": ["=?base64?bGlz$dF93aWRnZXRz?="],
            "Base64 of bytes that are no UTF-8": ["=?base64?" + base64.b64encode(b"\xff\xfe").decode() + "?="],
            "markers in upper case": ["=?BASE64?" + base64.b64encode(b"list_widgets").decode() + "?="],
            "a character HTTP does not allow": ["list_widgetsé"],
        }
    ),
)
def test_on_tools_call_mcp_name_must_be_the_tool_once_decoded(name_headers: list[str]) -> None:
    received = {"mcp-method": ["tools/call"], "mcp-name": name_headers}
    message = modern("tools/call", {"name": "list_widgets"})
    assert refused(HEADER_MISMATCH, domain.check_modern_request, message, MODERN, received).request_id == 1


@pytest.mark.parametrize("name", ["list_widgets", "liste é", " padded ", "line\nbreak", "=?base64?literal?=", ""])
def test_mcp_name_in_base64_is_compared_once_decoded(name: str) -> None:
    """Transport, "Value Encoding": a name that is not plain ASCII, or that looks like the sentinel, comes in Base64."""
    domain.check_modern_request(modern("tools/call", {"name": name}), MODERN, headers("tools/call", b64(name)))


def test_a_tool_call_must_name_a_tool_before_its_header_is_compared() -> None:
    message = modern("tools/call", {"name": 5})
    assert (
        refused(INVALID_PARAMS, domain.check_modern_request, message, MODERN, headers("tools/call", "5")).request_id
        == 1
    )


@pytest.mark.parametrize(
    "method", ["server/discover", "tools/list", "resources/list", "resources/templates/list", "prompts/list"]
)
def test_a_method_that_names_nothing_needs_no_mcp_name(method: str) -> None:
    """A list has no name to mirror, so a stray header is not read."""
    domain.check_modern_request(modern(method), MODERN, headers(method, "anything"))
    domain.check_modern_request(modern(method), MODERN, headers(method))


NAMED_REQUESTS = [
    ("resources/read", "uri", "app://projects/8f14e45f-ceea-467f-a8b2-6a2f0e7a1b23"),
    ("prompts/get", "name", "summarize_project"),
]


@pytest.mark.parametrize(("method", "key", "name"), NAMED_REQUESTS)
def test_mcp_name_mirrors_what_a_read_and_a_prompt_name(method: str, key: str, name: str) -> None:
    """Transport, "Request Metadata": ``Mcp-Name`` is ``params.name`` or ``params.uri``, in Base64 or plain."""
    message = modern(method, {key: name})
    domain.check_modern_request(message, MODERN, headers(method, name))
    domain.check_modern_request(message, MODERN, headers(method, b64(name)))
    for wrong in ([], [name, name], ["another"], [b64("another")]):
        received = {"mcp-method": [method], "mcp-name": wrong}
        refused(HEADER_MISMATCH, domain.check_modern_request, message, MODERN, received)


@pytest.mark.parametrize(("method", "key", "name"), NAMED_REQUESTS)
def test_a_read_and_a_prompt_name_what_they_ask_for_with_a_string(method: str, key: str, name: str) -> None:
    for params in ({}, {key: 5}, {key: None}):
        refused(INVALID_PARAMS, domain.check_modern_request, modern(method, params), MODERN, headers(method, "5"))


@pytest.mark.parametrize(
    ("value", "decoded"),
    [
        ("plain", "plain"),
        ("with space\tand tab", "with space\tand tab"),
        ("=?base64??=", ""),
        ("=?base64?=", "=?base64?="),  # too short to be the sentinel: compared as it is
        # The transport's own examples ("Value Encoding"):
        ("us-west1", "us-west1"),
        ("=?base64?SGVsbG8sIOS4lueVjA==?=", "Hello, 世界"),
        ("=?base64?IHBhZGRlZCA=?=", " padded "),
        ("=?base64?bGluZTEKbGluZTI=?=", "line1\nline2"),
        ("=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?=", "=?base64?literal?="),
    ],
)
def test_a_header_value_is_decoded_only_from_the_sentinel_form(value: str, decoded: str) -> None:
    assert domain.decoded_header(value) == decoded


def test_base64_must_keep_its_padding() -> None:
    """Every example in the transport is padded Base64 (RFC 4648 §4); a value cut short is refused, not repaired."""
    message = modern("tools/call", {"name": "list_widget"})
    padded = b64("list_widget")
    assert padded.endswith("=?=")
    domain.check_modern_request(message, MODERN, headers("tools/call", padded))
    unpadded = padded.removesuffix("=?=") + "?="
    refused(HEADER_MISMATCH, domain.check_modern_request, message, MODERN, headers("tools/call", unpadded))


# -- Answers ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "era", "status"),
    [
        (PARSE_ERROR, None, 400),
        (INVALID_REQUEST, None, 400),
        (HEADER_MISMATCH, None, 400),
        (UNSUPPORTED_PROTOCOL_VERSION, None, 400),
        (INVALID_PARAMS, Era.MODERN, 400),
        (HEADER_MISMATCH, Era.MODERN, 400),
        (METHOD_NOT_FOUND, Era.MODERN, 404),
        (INVALID_PARAMS, Era.LEGACY, 200),
        (METHOD_NOT_FOUND, Era.LEGACY, 200),
        (HEADER_MISMATCH, Era.LEGACY, 400),
        (UNSUPPORTED_PROTOCOL_VERSION, Era.LEGACY, 400),
        (domain.INTERNAL_ERROR, Era.MODERN, 500),
        (domain.INTERNAL_ERROR, Era.LEGACY, 200),
        (domain.RESOURCE_NOT_FOUND, Era.LEGACY, 200),
    ],
)
def test_the_http_status_of_an_error(code: int, era: Era | None, status: int) -> None:
    assert domain.http_status(code, era) == status


def test_an_error_has_the_requests_id_or_none_at_all() -> None:
    assert domain.error_response(ProtocolError(PARSE_ERROR, "Parse error.")) == {
        "jsonrpc": "2.0",
        "error": {"code": PARSE_ERROR, "message": "Parse error."},
    }
    assert domain.error_response(ProtocolError(INVALID_PARAMS, "x", data={"a": 1}, request_id="r")) == {
        "jsonrpc": "2.0",
        "id": "r",
        "error": {"code": INVALID_PARAMS, "message": "x", "data": {"a": 1}},
    }


HIDDEN = {
    "an escape": "\x1b",
    "a null": "\x00",
    "a carriage return": "\r",
    "a vertical tab": "\x0b",
    "a delete": "\x7f",
    "a C1 control": "\x9b",
    "a zero-width space": "\u200b",
    "a word joiner": "\u2060",
    "an invisible separator": "\u2063",
    "a byte order mark": "\ufeff",
    "a right-to-left override": "\u202e",
    "a left-to-right embedding": "\u202a",
    "a pop directional formatting": "\u202c",
    "a first-strong isolate": "\u2068",
    "a pop directional isolate": "\u2069",
    "a tag character": "\U000e0041",
    "the cancel tag": "\U000e007f",
    "a lone surrogate": "\ud800",
    "a soft hyphen": "\u00ad",
    "an inhibit symmetric swapping": "\u206a",
    "an interlinear annotation anchor": "\ufff9",
}


@pytest.mark.parametrize("hidden", named(HIDDEN))
def test_sanitize_removes_what_hides_or_reorders_text(hidden: str) -> None:
    assert domain.sanitize(f"pro{hidden}ject") == "project"


def test_a_terminal_escape_sequence_loses_its_escape_and_so_its_effect() -> None:
    assert domain.sanitize("\x1b[31mred\x1b[0m") == "[31mred[0m"


@pytest.mark.parametrize(
    "kept",
    [
        "tab\tand\nnewline",
        "\U0001f468\u200d\U0001f469\u200d\U0001f467",  # a family emoji, joined by ZWJ
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",  # Persian with a ZWNJ
        "a\u200eb\u200fc",  # left-to-right and right-to-left marks
        "plain text, ünïcödé and 日本語",
    ],
)
def test_sanitize_keeps_what_scripts_and_emoji_need(kept: str) -> None:
    assert domain.sanitize(kept) == kept


# The first and the last character of each range the table removes, so that an edge cannot move unnoticed.
REMOVED_EDGES = {
    "U+0000": "\x00",
    "U+0008": "\x08",
    "U+000B": "\x0b",
    "U+000C": "\x0c",
    "U+000D": "\r",
    "U+001F": "\x1f",
    "U+007F": "\x7f",
    "U+0080": "\x80",
    "U+009F": "\x9f",
    "U+200B": "\u200b",
    "U+2060": "\u2060",
    "U+2064": "\u2064",
    "U+FEFF": "\ufeff",
    "U+202A": "\u202a",
    "U+202E": "\u202e",
    "U+2066": "\u2066",
    "U+2069": "\u2069",
    "U+00AD": "\u00ad",
    "U+206A": "\u206a",
    "U+206F": "\u206f",
    "U+FFF9": "\ufff9",
    "U+FFFB": "\ufffb",
    "U+D800": "\ud800",
    "U+DFFF": "\udfff",
    "U+E0000": "\U000e0000",
    "U+E007F": "\U000e007f",
}


@pytest.mark.parametrize("removed", named(REMOVED_EDGES))
def test_sanitize_removes_each_range_from_its_first_character_to_its_last(removed: str) -> None:
    assert domain.sanitize(f"pro{removed}ject") == "project"


# What borders a removed range, and what stays on purpose, one character at a time.
KEPT = {
    "a tab": "\t",
    "a newline": "\n",
    "a space": " ",
    "a tilde, before DEL": "~",
    "a no-break space, after the C1 controls": "\u00a0",
    "a not sign, before the soft hyphen": "\u00ac",
    "a registered sign, after the soft hyphen": "\u00ae",
    "a hair space, before U+200B": "\u200a",
    "a zero-width non-joiner": "\u200c",
    "a zero-width joiner": "\u200d",
    "a left-to-right mark": "\u200e",
    "a right-to-left mark": "\u200f",
    "an Arabic letter mark": "\u061c",
    "a paragraph separator, before U+202A": "\u2029",
    "a narrow no-break space, after U+202E": "\u202f",
    "a medium mathematical space, before U+2060": "\u205f",
    "a superscript zero, after U+206F": "\u2070",
    "U+D7FF, before the surrogates": "\ud7ff",
    "U+E000, after the surrogates": "\ue000",
    "U+FFF8, before U+FFF9": "\ufff8",
    "an object replacement character, after U+FFFB": "\ufffc",
    "the emoji presentation selector": "\ufe0f",
    "an ideographic variation selector": "\U000e0100",
}


@pytest.mark.parametrize("kept", named(KEPT))
def test_sanitize_keeps_what_borders_a_removed_range_and_the_marks_and_selectors(kept: str) -> None:
    """The joiners, the directional marks (which embed nothing) and the variation selectors stay: scripts, emoji and
    ideographs need them. Other invisible characters stay as well; the docstring of ``sanitize`` names them."""
    assert domain.sanitize(f"pro{kept}ject") == f"pro{kept}ject"


# The ranges the owner added on 2026-12-12 (DEC-016), whole: characters that render as nothing, or that hide or
# reshape the text around them.
ADDED_RANGES = {
    "the soft hyphen, U+00AD": [0x00AD],
    "the deprecated format characters, U+206A to U+206F": list(range(0x206A, 0x2070)),
    "the interlinear annotation characters, U+FFF9 to U+FFFB": list(range(0xFFF9, 0xFFFC)),
}


@pytest.mark.parametrize("points", named(ADDED_RANGES))
def test_sanitize_removes_every_character_of_each_added_range(points: list[int]) -> None:
    assert [domain.sanitize(f"pro{chr(point)}ject") for point in points] == ["project"] * len(points)
    assert domain.sanitize("pro" + "".join(map(chr, points)) + "ject") == "project"


def test_a_string_made_only_of_removed_characters_is_left_empty_and_stays_in_the_result() -> None:
    """Nothing hidden is left, and the field is still there, empty: a value is never dropped or replaced."""
    removed = "".join([*REMOVED_EDGES.values(), *(chr(point) for points in ADDED_RANGES.values() for point in points)])
    assert domain.sanitize(removed) == ""
    assert domain.sanitize({"name": removed, "tags": [removed]}) == {"name": "", "tags": [""]}
    result = service.tool_output({"name": removed}, MODERN, SERVER)
    assert result["structuredContent"] == {"name": ""}
    assert result["content"] == [{"type": "text", "text": '{"name":""}'}]


def test_sanitize_reaches_every_string_and_key_and_leaves_other_values_alone() -> None:
    value = {"na\u202eme": ["a\u200bb", {"c\x1b": "d\U000e0041"}], "n": 1, "f": 1.5, "b": True, "z": None}
    assert domain.sanitize(value) == {"name": ["ab", {"c": "d"}], "n": 1, "f": 1.5, "b": True, "z": None}


def test_the_size_of_a_result_is_its_compact_json_in_utf_8() -> None:
    assert domain.to_json({"a": [1, "é"]}) == '{"a":[1,"é"]}'
    assert domain.json_size({"a": [1, "é"]}) == len('{"a":[1,"é"]}'.encode())


# -- Results ---------------------------------------------------------------------------------------


def test_a_modern_result_is_complete_and_names_the_server() -> None:
    assert service.complete({"x": 1}, MODERN, SERVER) == {
        "resultType": "complete",
        "x": 1,
        "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "Test API", "version": "0.1.0"}},
    }


@pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18"])
def test_a_legacy_result_has_its_revisions_shape(version: str) -> None:
    assert service.complete({"x": 1}, version, SERVER, cacheable=True) == {"x": 1}


def test_discover_lists_every_version_with_the_caching_hints() -> None:
    assert service.discover(SERVER) == {
        "resultType": "complete",
        "supportedVersions": ["2026-07-28", "2025-11-25", "2025-06-18"],
        "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
        "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "Test API", "version": "0.1.0"}},
        "ttlMs": 300_000,
        "cacheScope": "public",
    }


def test_initialize_answers_with_the_negotiated_version() -> None:
    assert service.initialize("2025-06-18", SERVER) == {
        "protocolVersion": "2025-06-18",
        "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
        "serverInfo": {"name": "Test API", "version": "0.1.0"},
    }


def test_tools_list_is_one_cacheable_page() -> None:
    descriptors = [{"name": "a"}, {"name": "b"}]
    listed = service.tools_list(descriptors, {"_meta": META}, MODERN, SERVER, 1)
    assert (listed["tools"], listed["ttlMs"], listed["cacheScope"]) == (descriptors, 300_000, "public")
    assert service.tools_list(descriptors, {"cursor": None}, "2025-11-25", SERVER, 1) == {"tools": descriptors}


@pytest.mark.parametrize("cursor", ["next", "", 0])
def test_tools_list_issued_no_cursor_so_none_is_valid(cursor: Any) -> None:
    assert refused(INVALID_PARAMS, service.tools_list, [], {"cursor": cursor}, MODERN, SERVER, 9).request_id == 9


def test_a_tool_output_is_structured_and_the_same_json_as_text_once_sanitized() -> None:
    result = service.tool_output({"name": "a\u202eb", "emoji": "\U0001f469\u200d\U0001f4bb"}, MODERN, SERVER)
    clean = {"name": "ab", "emoji": "\U0001f469\u200d\U0001f4bb"}
    assert result["structuredContent"] == clean
    assert result["content"] == [{"type": "text", "text": domain.to_json(clean)}]
    assert (result["isError"], result["resultType"]) == (False, "complete")


def test_a_tool_output_over_64_kib_is_an_error_that_says_so() -> None:
    def output(size: int) -> dict[str, str]:
        return {"v": "x" * (size - len('{"v":""}'))}

    assert domain.json_size(output(65_536)) == 65_536
    assert service.tool_output(output(65_536), MODERN, SERVER)["isError"] is False
    too_large = service.tool_output(output(65_537), MODERN, SERVER)
    assert too_large["isError"] is True
    assert "structuredContent" not in too_large
    assert "larger than 65536 bytes" in too_large["content"][0]["text"]


def test_a_tool_error_is_sanitized_text() -> None:
    assert service.tool_error("NOT_FOUND: gone\u202e", "2025-11-25", SERVER) == {
        "content": [{"type": "text", "text": "NOT_FOUND: gone"}],
        "isError": True,
    }


def test_invalid_arguments_name_the_fields_and_the_kinds_of_error_and_no_value() -> None:
    text = service.invalid_arguments_text([(("limit",), "less_than_equal"), (("filters", 0, "x" * 100), "missing")])
    assert text == (
        "Invalid arguments (see the tool's inputSchema): limit: less_than_equal; filters.0." + "x" * 64 + ": missing."
    )
    assert service.invalid_arguments_text([((), "model_type")]).endswith("(the arguments): model_type.")


def test_invalid_arguments_list_at_most_20() -> None:
    text = service.invalid_arguments_text([((f"f{n}",), "missing") for n in range(25)])
    assert text.count(": missing") == 20
    assert text.endswith("; and 5 more.")


@pytest.mark.parametrize(("count", "ending"), [(20, "; f19: missing."), (21, "; f19: missing; and 1 more.")])
def test_invalid_arguments_count_the_rest_only_past_20(count: int, ending: str) -> None:
    assert service.invalid_arguments_text([((f"f{n}",), "missing") for n in range(count)]).endswith(ending)


# -- list_organizations ----------------------------------------------------------------------------

USER = uuid4()


def member(org: str, role: Role) -> TenantContext:
    return TenantContext(
        user_id=USER,
        external_user_id="user_1",
        kind=ContextKind.ORGANIZATION,
        org_id=uuid4(),
        external_org_id=org,
        role=role,
    )


def test_list_organizations_keeps_the_granted_ones_the_user_is_in_with_their_role() -> None:
    memberships = {"org_b": Role.MEMBER, "org_a": Role.ADMIN}

    def resolve(org: str) -> TenantContext:
        if org not in memberships:
            raise NotFoundError()
        return member(org, memberships[org])

    assert service.list_organizations(["org_b", "org_gone", "org_a", "org_b"], resolve) == [
        {"org_id": "org_a", "role": "admin"},
        {"org_id": "org_b", "role": "member"},
    ]
    assert service.list_organizations([], resolve) == []


def test_list_organizations_refuses_a_context_for_another_organization() -> None:
    with pytest.raises(RuntimeError, match="another context"):
        service.list_organizations(["org_a"], lambda _org: member("org_z", Role.ADMIN))


def test_list_organizations_passes_on_any_other_failure() -> None:
    def down(_org: str) -> TenantContext:
        raise DependencyUnavailableError()

    with pytest.raises(DependencyUnavailableError):
        service.list_organizations(["org_a"], down)


# -- Resource URIs, list cursors and cut texts (AGT-09) ------------------------------------------------

RECORD = UUID("8f14e45f-ceea-467f-a8b2-6a2f0e7a1b23")


@pytest.mark.parametrize(
    ("ref", "uri"),
    [
        (domain.ResourceRef("projects", RECORD), f"app://projects/{RECORD}"),
        (domain.ResourceRef("projects", RECORD, "org_1"), f"app://orgs/org_1/projects/{RECORD}"),
        (domain.ResourceRef("k2-b_c", RECORD, "org_-9"), f"app://orgs/org_-9/k2-b_c/{RECORD}"),
    ],
)
def test_a_resource_uri_names_the_kind_the_record_and_its_organization(ref: domain.ResourceRef, uri: str) -> None:
    assert domain.resource_uri(ref) == uri
    assert domain.parse_resource_uri(uri) == ref


@pytest.mark.parametrize(
    "uri",
    named(
        {
            "empty": "",
            "another scheme": f"https://projects/{RECORD}",
            "a scheme in upper case": f"APP://projects/{RECORD}",
            "no authority marker": f"app:projects/{RECORD}",
            "no id": "app://projects",
            "an id in upper case": f"app://projects/{str(RECORD).upper()}",
            "an id without hyphens": f"app://projects/{RECORD.hex}",
            "an id in braces": f"app://projects/{{{RECORD}}}",
            "an extra segment": f"app://projects/{RECORD}/more",
            "a trailing slash": f"app://projects/{RECORD}/",
            "a query": f"app://projects/{RECORD}?x=1",
            "a fragment": f"app://projects/{RECORD}#x",
            "a dot segment as the organization": f"app://orgs/../projects/{RECORD}",
            "a dot segment in the path": f"app://projects/../projects/{RECORD}",
            "percent encoded dots": "app://projects/%2e%2e",
            "an encoded slash": f"app://orgs/org_1%2Fprojects/{RECORD}",
            "a backslash": f"app://projects\\{RECORD}",
            "a NUL": f"app://projects/{RECORD}\x00",
            "a trailing newline": f"app://projects/{RECORD}\n",
            "a space": f" app://projects/{RECORD}",
            "an organization that is empty": f"app://orgs//projects/{RECORD}",
            "an organization too long": f"app://orgs/{'o' * 81}/projects/{RECORD}",
            "a kind too long": f"app://{'k' * 65}/{RECORD}",
            "the reserved kind": f"app://orgs/{RECORD}",
            "very long": "app://projects/" + "a" * 10_000,
            "full-width letters": f"app://\uff50rojects/{RECORD}",
        }
    ),
)
def test_anything_else_is_no_resource_uri(uri: str) -> None:
    """One strict shape, matched whole: nothing is decoded, normalized or repaired (AGT-09)."""
    assert domain.parse_resource_uri(uri) is None


AFTER = PageCursor(datetime(2026, 12, 1, 8, 30, tzinfo=UTC), RECORD)


@pytest.mark.parametrize(
    "position",
    [
        domain.ListPosition(None, "projects", None),
        domain.ListPosition("org_1", "files", AFTER),
        domain.ListPosition("o" * 80, "k" * 64, AFTER),
    ],
)
def test_a_list_cursor_carries_where_the_list_goes_on(position: domain.ListPosition) -> None:
    cursor = domain.encode_position(position)
    assert domain.decode_position(cursor) == position
    assert len(cursor) <= domain.MAX_CURSOR_LENGTH
    assert cursor.isascii()
    assert "=" not in cursor


def forged(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "cursor",
    named(
        {
            "empty, which is a cursor and no first page": "",
            "no Base64": "!!!",
            "Base64 cut short": "W",
            "padded": forged('[null,"projects",null]') + "=",
            "no JSON": forged("hello"),
            "no UTF-8": base64.urlsafe_b64encode(b"\xff\xfe").decode().rstrip("="),
            "an object": forged('{"o":null}'),
            "too few parts": forged('[null,"projects"]'),
            "too many parts": forged('[null,"projects",null,1]'),
            "an organization that is no string": forged('[1,"projects",null]'),
            "an organization that no URI could name": forged('["org/1","projects",null]'),
            "no kind": forged("[null,null,null]"),
            "a kind that no URI could name": forged('[null,"Projects",null]'),
            "a keyset that is no string": forged('[null,"projects",5]'),
            "a keyset that is empty": forged('[null,"projects",""]'),
            "a keyset that is no cursor": forged('[null,"projects","zzz"]'),
            "a keyset with no date": forged(f'[null,"projects","{forged(f"yesterday|{RECORD}")}"]'),
            "too long": "A" * (domain.MAX_CURSOR_LENGTH + 1),
        }
    ),
)
def test_a_cursor_this_server_did_not_write_is_refused(cursor: str) -> None:
    assert domain.decode_position(cursor) is None


def test_the_keyset_of_a_list_cursor_is_the_apis_own() -> None:
    cursor = forged(json.dumps([None, "projects", encode_cursor(AFTER.created_at, AFTER.id)]))
    assert domain.decode_position(cursor) == domain.ListPosition(None, "projects", AFTER)


FLAG_OF_ENGLAND = "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"  # a flag and six tags


@pytest.mark.parametrize(
    ("text", "end", "cut"),
    [
        (f"a{FLAG_OF_ENGLAND}b", 2, "a"),  # after the black flag, before its tags
        (f"a{FLAG_OF_ENGLAND}b", 5, "a"),  # among the tags, which show nothing by themselves
        (f"a{FLAG_OF_ENGLAND}b", 8, f"a{FLAG_OF_ENGLAND}"),
        ("abc", 10, "abc"),
        ("abc", 2, "ab"),
        ("abc", 0, ""),
        ("ae\u0301b", 2, "a"),  # an e and the accent that goes on it
        ("e\u0301", 1, ""),
        ("a\U0001f468\u200d\U0001f469b", 2, "a"),  # one emoji of two, joined
        ("a\U0001f468\u200d\U0001f469b", 3, "a"),
        ("a\U0001f468\u200d\U0001f469b", 4, "a\U0001f468\u200d\U0001f469"),
    ],
)
def test_a_cut_text_never_parts_a_character_from_its_marks(text: str, end: int, cut: str) -> None:
    assert domain.cut(text, end) == cut
