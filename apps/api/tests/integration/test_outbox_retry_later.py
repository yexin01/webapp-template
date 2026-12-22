"""A handler that expects to fail now and then says so with ``RetryLaterError``: the event is retried like any failed one,
and the line that reports it is a warning without a traceback, so that another system being down is not an error of
this one."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import uuid4

import pytest

from app.kernel.events import Delivered, RetryLaterError
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db


def test_retry_later_is_a_failed_attempt_reported_as_a_warning(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    def later(_delivered: Delivered[ProjectCreated]) -> None:
        raise RetryLaterError("the other system is down")

    harness.container.kernel.handlers.subscribe(ProjectCreated, "test.later", later)
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity("user_a"))
    with harness.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))

    with caplog.at_level(logging.INFO):
        assert harness.container.kernel.outbox.drain().retried == 1

    [(status, attempts, available_at, error)] = superuser_query(
        harness.database_url, "SELECT status, attempts, available_at, last_error FROM app.outbox"
    )
    assert (status, attempts, available_at) == ("pending", 1, harness.clock.now() + timedelta(seconds=30))
    assert "test.later" in error
    [line] = [r for r in caplog.records if r.getMessage() == "outbox_handler_retry"]
    assert (line.levelno, line.exc_info, line.handler, line.attempt) == (logging.WARNING, None, "test.later", 1)  # type: ignore[attr-defined]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert "the other system is down" not in caplog.text
