"""The turns that requests with a key take before they are signed in (``app.kernel.http.api_keys``)."""

import anyio
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.api_keys import key_turns
from app.kernel.infrastructure.db import WORKER_ROLE, Database


def test_half_the_worker_places_wait_at_once_and_the_next_only_for_the_connect_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    database = Database(
        "postgresql://unused",  # nothing connects: the turns are taken before any connection
        api_pool_size=1,
        worker_pool_size=1,
        connect_timeout=0.05,
        statement_timeout_ms=1000,
        request_threads=6,
    )
    assert database.role_waiters_limits[WORKER_ROLE] == 4
    turn = key_turns(database)

    async def together() -> None:
        async with turn(), turn():
            with pytest.raises(DependencyUnavailableError):
                async with turn():
                    pytest.fail("a third turn was granted")
        async with turn(), turn():  # both came back, the one that waited took none
            pass

    anyio.run(together)

    refused = [record for record in caplog.records if record.getMessage() == "api_key_admission_timeout"]
    assert [record.limit for record in refused] == [2]  # type: ignore[attr-defined]
