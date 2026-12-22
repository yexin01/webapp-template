"""AWS Signature Version 4 for S3, with the standard library (FILE-01): a presigned address (the query string) and a
server's request (the ``Authorization`` header). Paths are given already percent-encoded (``uri_encode``).

Facts from the Amazon S3 developer guide (read 2026-12-22): every byte but A-Z a-z 0-9 - . _ ~ is encoded, a slash in
an object key stays; a presigned address signs no payload (``UNSIGNED-PAYLOAD``) and every parameter of its query but
the signature; the headers signed are lower case, sorted, their values trimmed. tests/unit/test_files_s3.py holds the
guide's worked examples.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import quote, urlsplit

ALGORITHM = "AWS4-HMAC-SHA256"
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"


def uri_encode(value: str, *, encode_slash: bool) -> str:
    return quote(value, safe="" if encode_slash else "/")


def _query(params: Mapping[str, str]) -> str:
    pairs = sorted((uri_encode(k, encode_slash=True), uri_encode(v, encode_slash=True)) for k, v in params.items())
    return "&".join(f"{name}={value}" for name, value in pairs)


def _headers(headers: Mapping[str, str]) -> tuple[str, str]:
    """The canonical headers and the names signed."""
    ordered = sorted((name.lower(), " ".join(value.split())) for name, value in headers.items())
    return "".join(f"{name}:{value}\n" for name, value in ordered), ";".join(name for name, _ in ordered)


def _scope(amz_date: str, region: str) -> str:
    return f"{amz_date[:8]}/{region}/s3/aws4_request"


def _signature(
    method: str,
    path: str,
    query: str,
    headers: Mapping[str, str],
    payload_hash: str,
    *,
    secret_key: str,
    region: str,
    amz_date: str,
) -> str:
    canonical_headers, names = _headers(headers)
    canonical = "\n".join((method, path, query, canonical_headers, names, payload_hash))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    to_sign = "\n".join((ALGORITHM, amz_date, _scope(amz_date, region), digest))
    key = f"AWS4{secret_key}".encode()
    for part in (amz_date[:8], region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()


def presigned_url(
    method: str,
    origin: str,
    path: str,
    *,
    params: Mapping[str, str],
    headers: Mapping[str, str],
    access_key: str,
    secret_key: str,
    region: str,
    now: datetime,
    expires_in: int,
) -> str:
    """An address that makes exactly this request until ``expires_in`` seconds after ``now``: ``headers`` must be sent
    as signed (``host`` is added)."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    signed = {**headers, "host": urlsplit(origin).netloc}
    query = _query(
        {
            **params,
            "X-Amz-Algorithm": ALGORITHM,
            "X-Amz-Credential": f"{access_key}/{_scope(amz_date, region)}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(expires_in),
            "X-Amz-SignedHeaders": _headers(signed)[1],
        }
    )
    signature = _signature(
        method, path, query, signed, UNSIGNED_PAYLOAD, secret_key=secret_key, region=region, amz_date=amz_date
    )
    return f"{origin}{path}?{query}&X-Amz-Signature={signature}"


def signed_headers(
    method: str,
    host: str,
    path: str,
    *,
    params: Mapping[str, str],
    headers: Mapping[str, str],
    payload_hash: str,
    access_key: str,
    secret_key: str,
    region: str,
    now: datetime,
) -> dict[str, str]:
    """The headers of a server's request, the signature in ``authorization``: never in the address."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    signed = {
        **{name.lower(): value for name, value in headers.items()},
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    signature = _signature(
        method, path, _query(params), signed, payload_hash, secret_key=secret_key, region=region, amz_date=amz_date
    )
    authorization = (
        f"{ALGORITHM} Credential={access_key}/{_scope(amz_date, region)},"
        f"SignedHeaders={_headers(signed)[1]},Signature={signature}"
    )
    return {**signed, "authorization": authorization}
