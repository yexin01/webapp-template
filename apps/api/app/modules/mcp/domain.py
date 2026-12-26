"""The Model Context Protocol on plain data (DEC-016): versions, error codes, and the rules for messages and headers.

Pure functions over bytes, strings and dicts, so they are tested without HTTP: ``service.py`` shapes the
results, and ``routes.py`` applies these rules to a request. They are those of the 2026-07-28 revision's
Streamable HTTP transport, served statelessly, and those of the 2025-11-25 and 2025-06-18 revisions for a
client that opens with ``initialize`` (a "dual-era" server, in the specification's terms). With them, the
server's own names for what it serves: resource URIs (AGT-09) and the cursor of the resource list.

Every error message is fixed text: nothing a client sent comes back in one, except a requested protocol
version that has the shape of a version.
"""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.kernel.errors import InvalidRequestError
from app.kernel.pagination import PageCursor, decode_cursor, encode_cursor
from app.kernel.text import HIDING

MODERN_VERSION = "2026-07-28"
# Newest first: ``initialize`` is answered with the first, unless the client asks for another one listed here.
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18")
SUPPORTED_VERSIONS = (MODERN_VERSION, *LEGACY_VERSIONS)

# JSON-RPC 2.0's codes, and those of MCP's own range (-32020 to -32099) that this server sends.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# The 2025 revisions' code for a resource that was not found. 2026-07-28 answers one with INVALID_PARAMS.
RESOURCE_NOT_FOUND = -32002
HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022

# The largest body read, a bound of the endpoint's own below the API's (MAX_REQUEST_BODY_BYTES), and the
# largest tool result sent, as compact JSON in UTF-8.
MAX_BODY_BYTES = 64 * 1024
MAX_RESULT_BYTES = 64 * 1024
MAX_ID_LENGTH = 128
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1

# Header names compare case-insensitively; these are the lower-case forms a request's headers are read with.
VERSION_HEADER = "mcp-protocol-version"
METHOD_HEADER = "mcp-method"
NAME_HEADER = "mcp-name"
META = "_meta"
META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

# The scope with which a user lets a client see their organizations (Clerk's ``user:org:read``).
ORGANIZATIONS_SCOPE = "user:org:read"

# The methods of the features offered: tools, resources and prompts. Nothing is pushed or completed, so there is
# no subscription, no change notice and no ``completion/complete``.
_FEATURE_METHODS = frozenset(
    {
        "tools/list",
        "tools/call",
        "resources/list",
        "resources/templates/list",
        "resources/read",
        "prompts/list",
        "prompts/get",
    }
)
MODERN_METHODS = _FEATURE_METHODS | {"server/discover"}
LEGACY_METHODS = _FEATURE_METHODS | {"initialize", "ping"}
# What a request names in ``Mcp-Name`` (2026-07-28): which of its params, and what that is, for a refusal.
_NAMED_METHODS = {
    "tools/call": ("name", "tool"),
    "resources/read": ("uri", "resource"),
    "prompts/get": ("name", "prompt"),
}
# The notifications a client sends this server; any other is accepted as well, and ignored.
KNOWN_NOTIFICATIONS = frozenset({"notifications/initialized", "notifications/cancelled"})
KNOWN_METHODS = MODERN_METHODS | LEGACY_METHODS | KNOWN_NOTIFICATIONS

_SENTINEL_PREFIX = "=?base64?"
_SENTINEL_SUFFIX = "?="
# RFC 9110 §5.5: visible ASCII, space and horizontal tab. obs-text (bytes 0x80 and above) is not accepted.
_HEADER_TEXT = re.compile(r"[\t\x20-\x7e]*")
_VERSION_SHAPE = re.compile(r"[A-Za-z0-9._-]{1,64}")

RequestId = str | int

# A resource's URI (AGT-09): ``app://{kind}/{id}`` for one of the caller's own records, and
# ``app://orgs/{org_id}/{kind}/{id}`` for an organization's. The whole URI matches one shape, or it names nothing:
# nothing is decoded, normalized or repaired, so no ``..``, escape or other spelling reaches a record.
ORGANIZATIONS_SEGMENT = "orgs"  # no kind has this name
MAX_URI_LENGTH = 256
KIND_PATTERN = r"[a-z][a-z0-9_-]{0,63}"
_ORG_PATTERN = r"[A-Za-z0-9_-]{1,80}"  # as long as a tool's org_id argument may be
_URI = re.compile(
    rf"app://(?:{ORGANIZATIONS_SEGMENT}/(?P<org>{_ORG_PATTERN})/)?(?P<kind>{KIND_PATTERN})/"
    r"(?P<record>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)

# A cursor of the resource list: where the list goes on, in Base64. Its parts are held to the shapes above, and the
# service checks the organization against the token and the kind against what is offered.
MAX_CURSOR_LENGTH = 512
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


class Era(StrEnum):
    MODERN = "modern"  # 2026-07-28: version and capabilities in every request's _meta
    LEGACY = "legacy"  # 2025-11-25 and 2025-06-18: opened with initialize, served statelessly here


@dataclass(frozen=True, slots=True)
class Message:
    """One JSON-RPC request, or a notification when ``id`` is None."""

    method: str
    params: dict[str, Any]
    id: RequestId | None = None

    @property
    def is_notification(self) -> bool:
        return self.id is None


class ProtocolError(Exception):
    """A JSON-RPC error to answer with: its code, a fixed message, optional data, and the request's ID once read."""

    def __init__(
        self, code: int, message: str, *, data: dict[str, Any] | None = None, request_id: RequestId | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.request_id = request_id


def parse_message(body: bytes) -> Message:
    """The one JSON-RPC request or notification that ``body`` holds (Streamable HTTP: one message per POST).

    - -32700 for a body that is no JSON in UTF-8, that repeats a key in an object (a parser on the way may
      read the other one), that holds NaN or Infinity, or that nests deeper than the parser goes;
    - -32600 for anything but one request or notification: a batch, a response, no ``jsonrpc: "2.0"``, no
      method, or an ``id`` that is null, a boolean, a float, a string over 128 characters or an integer
      beyond 64 bits;
    - -32602 for ``params`` that is an array (MCP's params are an object).
    """
    try:
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_object, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        raise ProtocolError(PARSE_ERROR, "Parse error: the body is not one JSON value in UTF-8.") from exc
    if isinstance(value, list):
        raise ProtocolError(INVALID_REQUEST, "Invalid request: a body holds one message, not a batch.")
    if not isinstance(value, dict) or value.get("jsonrpc") != "2.0":
        raise ProtocolError(INVALID_REQUEST, "Invalid request: the body is not a JSON-RPC 2.0 message.")
    request_id = _request_id(value["id"]) if "id" in value else None
    method = value.get("method")
    if "method" not in value and ("result" in value or "error" in value):
        raise ProtocolError(
            INVALID_REQUEST, "Invalid request: a client sends requests and notifications only.", request_id=request_id
        )
    if not isinstance(method, str) or not method:
        raise ProtocolError(INVALID_REQUEST, "Invalid request: a message names its method.", request_id=request_id)
    params = value.get("params", {})
    if isinstance(params, list):
        raise ProtocolError(INVALID_PARAMS, "Invalid params: params is an object.", request_id=request_id)
    if not isinstance(params, dict):
        raise ProtocolError(INVALID_REQUEST, "Invalid request: params is an object.", request_id=request_id)
    return Message(method=method, params=params, id=request_id)


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("an object repeats a key")
    return found


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is no JSON number")


def _request_id(value: object) -> RequestId:
    """A request's ID: a string of at most 128 characters, or an integer in 64 bits. MCP forbids null, and a
    Python ``bool`` is an ``int``. A string must encode in UTF-8 (no lone surrogate), since it is sent back."""
    if isinstance(value, str) and len(value) <= MAX_ID_LENGTH and _encodes(value):
        return value
    if isinstance(value, int) and not isinstance(value, bool) and _INT64_MIN <= value <= _INT64_MAX:
        return value
    raise ProtocolError(
        INVALID_REQUEST, "Invalid request: an id is a string of at most 128 characters or a 64-bit integer."
    )


def _encodes(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def served_version(message: Message, version_headers: Sequence[str]) -> str:
    """The protocol version ``message`` is served under: one of ``SUPPORTED_VERSIONS``.

    ``initialize`` opens a legacy client. Its version is negotiated as 2025-11-25 says: the one it asks for in
    ``params.protocolVersion`` if this server has it, else this server's newest legacy one; its header is not
    read (-32602 for a ``protocolVersion`` that is no string). Any other request names its version in exactly
    one ``MCP-Protocol-Version`` header: -32020 when the header is missing, repeated or holds a character HTTP
    does not allow, and -32022 for a version this server does not have.
    """
    if message.method == "initialize":
        requested = message.params.get("protocolVersion")
        if not isinstance(requested, str):
            raise ProtocolError(
                INVALID_PARAMS, "Invalid params: initialize names a protocolVersion.", request_id=message.id
            )
        return requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
    version = _plain(_one(version_headers, "MCP-Protocol-Version", message.id), message.id)
    if version not in SUPPORTED_VERSIONS:
        raise ProtocolError(
            UNSUPPORTED_PROTOCOL_VERSION,
            "Unsupported protocol version",
            data={
                "supported": list(SUPPORTED_VERSIONS),
                "requested": version if _VERSION_SHAPE.fullmatch(version) else "",
            },
            request_id=message.id,
        )
    return version


def era_of(version: str) -> Era:
    return Era.MODERN if version == MODERN_VERSION else Era.LEGACY


def methods(version: str) -> frozenset[str]:
    """The methods this server answers under ``version``. 2026-07-28 removed ``initialize`` and ``ping``."""
    return MODERN_METHODS if era_of(version) is Era.MODERN else LEGACY_METHODS


def check_modern_request(message: Message, version: str, headers: Mapping[str, Sequence[str]]) -> None:
    """What a 2026-07-28 request must also meet once its version header was read ("Server Validation").

    ``headers`` maps the lower-case names ``METHOD_HEADER`` and ``NAME_HEADER`` to every value received.

    - -32602 when ``params._meta`` does not hold the protocol version (a string) and the client capabilities
      (an object), and for a ``tools/call``, ``resources/read`` or ``prompts/get`` that does not name what it
      asks for with a string (``params.name``, or ``params.uri``);
    - -32020 when the version in ``_meta`` is not the header's; when ``Mcp-Method`` is missing, repeated, holds
      a character HTTP does not allow, or is not the method; and, for those three methods only, when
      ``Mcp-Name`` is missing, repeated, malformed, or, decoded from its Base64 form if it has it, not that name.
    """
    meta = message.params.get(META)
    if not (
        isinstance(meta, dict)
        and isinstance(meta.get(META_PROTOCOL_VERSION), str)
        and isinstance(meta.get(META_CLIENT_CAPABILITIES), dict)
    ):
        raise ProtocolError(
            INVALID_PARAMS,
            f"Invalid params: every request carries {META} with {META_PROTOCOL_VERSION} "
            f"and {META_CLIENT_CAPABILITIES}.",
            request_id=message.id,
        )
    if meta[META_PROTOCOL_VERSION] != version:
        raise ProtocolError(
            HEADER_MISMATCH,
            f"Header mismatch: MCP-Protocol-Version is not the {META_PROTOCOL_VERSION} of {META}.",
            request_id=message.id,
        )
    if _plain(_one(headers.get(METHOD_HEADER, ()), "Mcp-Method", message.id), message.id) != message.method:
        raise ProtocolError(HEADER_MISMATCH, "Header mismatch: Mcp-Method is not the method.", request_id=message.id)
    if message.method in _NAMED_METHODS:
        name = request_name(message)
        if decoded_header(_one(headers.get(NAME_HEADER, ()), "Mcp-Name", message.id), message.id) != name:
            what = _NAMED_METHODS[message.method][1]
            raise ProtocolError(
                HEADER_MISMATCH, f"Header mismatch: Mcp-Name is not the {what} named.", request_id=message.id
            )


def request_name(message: Message) -> str:
    """What a ``tools/call``, ``resources/read`` or ``prompts/get`` names: ``params.name`` or ``params.uri``;
    -32602 when it is no string."""
    key, what = _NAMED_METHODS[message.method]
    name = message.params.get(key)
    if not isinstance(name, str):
        raise ProtocolError(INVALID_PARAMS, f"Invalid params: {message.method} names a {what}.", request_id=message.id)
    return name


def decoded_header(value: str, request_id: RequestId | None = None) -> str:
    """A header value that may be in the Base64 sentinel form, ``=?base64?{Base64 of UTF-8}?=``, decoded.

    The markers are case-sensitive, as the transport says. -32020 for a character HTTP does not allow, and
    for a value in the sentinel form that is not Base64 (RFC 4648, padded) of UTF-8.
    """
    value = _plain(value, request_id)
    if (
        len(value) >= len(_SENTINEL_PREFIX) + len(_SENTINEL_SUFFIX)
        and value.startswith(_SENTINEL_PREFIX)
        and value.endswith(_SENTINEL_SUFFIX)
    ):
        encoded = value[len(_SENTINEL_PREFIX) : -len(_SENTINEL_SUFFIX)]
        try:
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except ValueError as exc:  # binascii.Error and UnicodeDecodeError are ValueErrors
            raise ProtocolError(
                HEADER_MISMATCH, "Header mismatch: a Base64 header value does not decode.", request_id=request_id
            ) from exc
    return value


def _one(values: Sequence[str], header: str, request_id: RequestId | None) -> str:
    if len(values) != 1:
        raise ProtocolError(HEADER_MISMATCH, f"Header mismatch: send the {header} header once.", request_id=request_id)
    return values[0]


def _plain(value: str, request_id: RequestId | None) -> str:
    if not _HEADER_TEXT.fullmatch(value):
        raise ProtocolError(
            HEADER_MISMATCH, "Header mismatch: a header holds a character HTTP does not allow.", request_id=request_id
        )
    return value


def http_status(code: int, era: Era | None) -> int:
    """The HTTP status of a JSON-RPC error.

    2026-07-28 (and an error before the era is known): 404 for an unknown method, 500 for an internal error,
    400 for any other. A legacy revision's transport answers a request it could read with 200, the error in
    the body; the errors about the message or its headers are 400 there too.
    """
    if era is Era.LEGACY:
        return 400 if code in (PARSE_ERROR, INVALID_REQUEST, HEADER_MISMATCH, UNSUPPORTED_PROTOCOL_VERSION) else 200
    if code == INTERNAL_ERROR:
        return 500
    return 404 if code == METHOD_NOT_FOUND else 400


def result_response(request_id: RequestId | None, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_response(error: ProtocolError) -> dict[str, Any]:
    """The JSON-RPC error; without an ``id`` when the request's could not be read (MCP's ``id?``)."""
    detail: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.data is not None:
        detail["data"] = error.data
    response: dict[str, Any] = {"jsonrpc": "2.0"}
    if error.request_id is not None:
        response["id"] = error.request_id
    response["error"] = detail
    return response


def sanitize(value: Any) -> Any:
    """``value`` with every string in it, keys included, rid of the characters ``HIDING`` lists.

    A tool result goes into a model's context as it is, and the data it holds (a project's name, say) may
    carry characters that hide or reorder text. Those removed are the controls but tab and newline, the bidi
    embeddings, overrides and isolates, the tag characters, the zero-width space, the word joiner, the
    invisible operators, the byte order mark, the soft hyphen, the deprecated format characters U+206A to
    U+206F, the interlinear annotation characters U+FFF9 to U+FFFB and lone surrogates. Some stay on purpose:
    the zero-width joiner and non-joiner and the variation selectors, which scripts, emoji and ideographs
    need, and the left-to-right, right-to-left and Arabic letter marks, which embed nothing. Others stay
    because the list does not name them: the combining grapheme joiner, the Hangul fillers and a few more
    that render as nothing. A string made only of removed characters becomes empty; it is never dropped.
    Sanitizing narrows what a result can hide; it does not make every character visible.
    """
    if isinstance(value, str):
        return value.translate(HIDING)
    if isinstance(value, dict):
        return {sanitize(key): sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """What a resource URI names: a kind, the record's ID, and its organization (None: the caller's own)."""

    kind: str
    record_id: UUID
    org_id: str | None = None


def resource_uri(ref: ResourceRef) -> str:
    organization = f"{ORGANIZATIONS_SEGMENT}/{ref.org_id}/" if ref.org_id is not None else ""
    return f"app://{organization}{ref.kind}/{ref.record_id}"


def parse_resource_uri(uri: str) -> ResourceRef | None:
    """What ``uri`` names, or None when it is no resource URI of this server."""
    if len(uri) > MAX_URI_LENGTH or (found := _URI.fullmatch(uri)) is None:
        return None
    if found["kind"] == ORGANIZATIONS_SEGMENT:
        return None
    return ResourceRef(found["kind"], UUID(found["record"]), found["org"])


@dataclass(frozen=True, slots=True)
class ListPosition:
    """Where the resource list goes on: a context (None: the caller's own), a kind in it, and the keyset of the
    last entry listed of that kind (None: from its first)."""

    org_id: str | None
    kind: str
    after: PageCursor | None


def encode_position(position: ListPosition) -> str:
    after = None if position.after is None else encode_cursor(position.after.created_at, position.after.id)
    raw = json.dumps([position.org_id, position.kind, after], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_position(cursor: str) -> ListPosition | None:
    """The position ``cursor`` holds, or None when this server did not write it (an empty one included)."""
    if len(cursor) > MAX_CURSOR_LENGTH or not _BASE64URL.fullmatch(cursor):
        return None
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8"))
    except (ValueError, RecursionError):  # binascii.Error, UnicodeDecodeError and JSONDecodeError are ValueErrors
        return None
    match value:
        case [str() | None as org, str() as kind, str() | None as after]:
            pass
        case _:
            return None
    if (org is not None and not re.fullmatch(_ORG_PATTERN, org)) or not re.fullmatch(KIND_PATTERN, kind):
        return None
    if after is None:
        return ListPosition(org, kind, None)
    try:
        keyset = decode_cursor(after)
    except InvalidRequestError:
        return None
    return None if keyset is None else ListPosition(org, kind, keyset)


def cut(text: str, end: int) -> str:
    """``text[:end]``, ending before a character and its marks, so that no mark, joiner or tag is parted from what it
    belongs to: a flag cut among its tags would leave characters of which nothing is seen."""
    end = max(0, min(end, len(text)))
    while 0 < end < len(text) and (
        unicodedata.category(text[end]).startswith("M")
        or "\u200d" in (text[end - 1], text[end])
        or "\U000e0000" <= text[end] <= "\U000e007f"  # a tag, of a flag that ``visible`` kept
    ):
        end -= 1
    return text[:end]


def to_json(value: Any) -> str:
    """``value`` as compact JSON, with characters beyond ASCII as they are: the text block of a tool result."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def json_size(value: Any) -> int:
    """The bytes of ``value`` as compact JSON in UTF-8, the size a tool result is held to."""
    return len(to_json(value).encode("utf-8"))
