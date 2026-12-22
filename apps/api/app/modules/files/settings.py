"""Files configuration (FILE-01): where files are kept, and the bounds on them."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation

_BUCKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
_REGION = re.compile(r"[a-z0-9-]{1,40}")
# Printable ASCII but "/": it goes into a header, as one segment of a signature's credential.
_ACCESS_KEY = re.compile(r"[!-.0-~]{3,256}")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


LARGEST_FILE_BYTES = 100_000_000  # the most FILES_MAX_BYTES can be set to


class FilesSettings(BaseModel):
    files_mode: Mode = Mode.MOCK
    # An S3-compatible store: its endpoint (a path is kept, as Supabase Storage's has one) and a private bucket.
    files_s3_endpoint: str | None = None
    files_s3_region: str = "auto"
    files_s3_bucket: str | None = None
    files_s3_access_key_id: SecretStr | None = None
    files_s3_secret_access_key: SecretStr | None = None
    # The largest file. Extraction holds it in memory.
    files_max_bytes: int = Field(default=20_000_000, ge=1_024, le=LARGEST_FILE_BYTES)
    files_max_total_bytes_per_owner: int = Field(default=1_000_000_000, ge=1_024)
    files_uploads_per_user_per_minute: int = Field(default=20, ge=1, le=1_000)
    # Every declaration gives an address that takes bytes, counted in the quota or not: this bounds them.
    files_uploads_per_user_per_day: int = Field(default=500, ge=1, le=100_000)
    files_url_ttl_seconds: int = Field(default=600, ge=60, le=3_600)
    # The folder of mock mode; unset, one of this user's in the system's temporary folder.
    files_local_dir: str | None = None
    # Completions in flight at once per API instance, on threads of their own.
    files_max_concurrent_store_calls: int = Field(default=8, ge=1, le=64)
    files_extract_seconds: int = Field(default=60, ge=1, le=240)


def _endpoint_problem(value: str) -> str | None:
    try:
        split = urlsplit(value)
        split.port  # noqa: B018 - raises ValueError for a port that is not a number
    except ValueError:
        return "FILES_S3_ENDPOINT must be a URL such as https://<account>.r2.cloudflarestorage.com"
    if (
        split.scheme not in ("http", "https")
        or not split.hostname
        or split.query
        or split.fragment
        or split.username is not None
        or any(c.isspace() for c in value)
    ):
        return "FILES_S3_ENDPOINT must be a URL such as https://<account>.r2.cloudflarestorage.com"
    if split.scheme == "http" and split.hostname not in _LOCAL_HOSTS:
        return "FILES_S3_ENDPOINT must use https (http is accepted for a store on this machine only)"
    return None


def files_problems(s: FilesSettings, core: CoreSettings) -> list[str]:
    problems = mode_problems("FILES_MODE", s.files_mode, core.app_env)
    calling = s.files_mode in (Mode.SANDBOX, Mode.LIVE)
    required = {
        "FILES_S3_ENDPOINT": s.files_s3_endpoint,
        "FILES_S3_BUCKET": s.files_s3_bucket,
        "FILES_S3_ACCESS_KEY_ID": secret(s.files_s3_access_key_id),
        "FILES_S3_SECRET_ACCESS_KEY": secret(s.files_s3_secret_access_key),
    }
    if calling:
        problems += [f"{name} is required when FILES_MODE is sandbox or live" for name, v in required.items() if not v]
    if s.files_s3_endpoint and (problem := _endpoint_problem(s.files_s3_endpoint)):
        problems.append(problem)
    if s.files_s3_bucket and not _BUCKET.fullmatch(s.files_s3_bucket):
        problems.append("FILES_S3_BUCKET must be a bucket name, without a slash")
    if not _REGION.fullmatch(s.files_s3_region):
        problems.append("FILES_S3_REGION must be a region name such as auto or eu-central-1")
    if (key := secret(s.files_s3_access_key_id)) and not _ACCESS_KEY.fullmatch(key):
        problems.append("FILES_S3_ACCESS_KEY_ID must be an access key ID, without spaces or slashes")
    # It is never sent, but a pasted space or line break would make every signature wrong.
    if not all("!" <= c <= "~" for c in secret(s.files_s3_secret_access_key)):
        problems.append("FILES_S3_SECRET_ACCESS_KEY must be printable ASCII without spaces or line breaks")
    return problems


def files_reservations(s: FilesSettings) -> list[Reservation]:
    """The request threads completions may hold: none, as the reason says."""
    return [
        Reservation(
            "FILES_MAX_CONCURRENT_STORE_CALLS",
            0,
            "completions, which wait for the store, run on threads of their own, at most this many at once",
        )
    ]
