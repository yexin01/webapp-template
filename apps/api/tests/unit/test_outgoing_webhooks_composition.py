"""Startup refuses an offer of a public event that could not reach a customer as it should (HOOK-02): one that breaks
a rule, and one that the endpoints would never be sent."""

from __future__ import annotations

from typing import Any

import pytest

from app import bootstrap
from app.bootstrap import build_container
from app.kernel.public_events import PublicEvent
from app.modules.outgoing_webhooks.domain import DeliveryDue
from app.modules.projects.domain import ProjectCreated
from tests.conftest import make_settings


def also_offer(monkeypatch: pytest.MonkeyPatch, builder: str, name: str) -> None:
    """``bootstrap.<builder>`` returns a module that offers one more event."""
    build = getattr(bootstrap, builder)

    def build_and_offer(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        offer = PublicEvent(name, "A test offers it.", ProjectCreated, data=("project_id",))
        module.contribution.public_events.append(offer)
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_offer)


def test_a_name_offered_twice_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    also_offer(monkeypatch, "build_identity", "project.created")

    with pytest.raises(ValueError, match=r"public event 'project\.created' is offered twice"):
        build_container(make_settings())


def test_an_offer_of_a_module_built_too_late_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    # The operator tools are built from the finished container, after outgoing_webhooks has read what is offered.
    also_offer(monkeypatch, "build_diagnostics", "tools.opened")

    with pytest.raises(ValueError, match="a module built after outgoing_webhooks offers public events"):
        build_container(make_settings())


def test_an_attempt_to_send_is_slow_work() -> None:
    """It waits for a customer's server, so it runs on the places of slow events and holds back no other event
    (ARCH-15; ``tests/integration/test_outbox_slow.py`` proves what that means for any slow type). Making the
    deliveries of an event waits for nobody."""
    container = build_container(make_settings())
    try:
        handlers = container.kernel.handlers
        assert handlers.is_slow(DeliveryDue.event_type)
        assert not handlers.is_slow(ProjectCreated.event_type)
    finally:
        container.close()
