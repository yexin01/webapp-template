"""The text operations' bounds (TXT-02): their defaults, what a value may be, the threads an operation holds, and
that the pack is wired to the model of the ``llm`` pack and has no mode of its own."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError
from app.modules.llm.adapters import MockChatModel
from app.modules.llm.api import LanguageModelService
from app.modules.nlp.module import build_nlp
from app.settings import request_thread_reservations
from tests.conftest import make_settings


def test_the_defaults_bound_an_operation() -> None:
    settings = make_settings()
    assert settings.nlp_run_seconds == 80
    assert settings.nlp_calls_per_user_per_minute == 20
    assert settings.nlp_max_concurrent_runs == 4


@pytest.mark.parametrize(
    "override",
    [
        {"nlp_run_seconds": 9},
        {"nlp_run_seconds": 601},
        {"nlp_calls_per_user_per_minute": 0},
        {"nlp_calls_per_user_per_minute": 601},
        {"nlp_max_concurrent_runs": 0},
        {"nlp_max_concurrent_runs": 17},
    ],
    ids=lambda o: f"{next(iter(o))}={next(iter(o.values()))}",
)
def test_a_value_outside_its_bound_stops_startup(override: dict[str, Any]) -> None:
    with pytest.raises(ConfigError, match=next(iter(override)).upper()):
        make_settings(**override)


def test_the_bounds_themselves_are_taken() -> None:
    low = make_settings(nlp_run_seconds=10, nlp_calls_per_user_per_minute=1, nlp_max_concurrent_runs=1)
    high = make_settings(nlp_run_seconds=600, nlp_calls_per_user_per_minute=600, nlp_max_concurrent_runs=16)
    assert (low.nlp_run_seconds, high.nlp_run_seconds) == (10, 600)


def test_an_operation_holds_no_request_thread_but_declares_its_bound() -> None:
    [reservation] = [r for r in request_thread_reservations(make_settings()) if r.setting == "NLP_MAX_CONCURRENT_RUNS"]
    assert reservation.threads == 0
    assert "threads of their own" in reservation.reason


def test_the_pack_has_no_setting_but_its_three_bounds() -> None:
    """TXT-01: no mode, no provider and no key of its own; the model is the ``llm`` pack's."""
    assert sorted(name for name in type(make_settings()).model_fields if name.startswith("nlp_")) == [
        "nlp_calls_per_user_per_minute",
        "nlp_max_concurrent_runs",
        "nlp_run_seconds",
    ]


def test_the_module_is_built_on_the_model_it_is_given_and_adds_routes_and_nothing_else() -> None:
    """TXT-01, AST-04: no probe (the model's is the ``llm`` pack's), no job, no table, and no tool for a model."""
    # The limiter is only handed on to the service; the list of languages runs in a request transaction.
    kernel = SimpleNamespace(rate_limiter=None, request_transaction=lambda: None)
    auth = SimpleNamespace(authenticate=lambda: None, personal=lambda: None, organization=lambda: None)
    settings = make_settings(nlp_run_seconds=45, nlp_max_concurrent_runs=2, nlp_calls_per_user_per_minute=7)
    model = LanguageModelService(MockChatModel())
    module = build_nlp(settings, kernel, auth, model=model)  # type: ignore[arg-type]
    service = module.service
    assert (service._model, service._run_seconds, service._per_minute) == (model, 45, 7)
    assert service.available
    contribution = module.contribution
    assert len(contribution.routers) == 1
    assert [route.path for route in contribution.routers[0].routes] == [  # type: ignore[attr-defined]
        "/nlp/languages",
        *(
            f"{base}/nlp/{operation}"
            for operation in ("summarize", "classify", "extract", "translate", "redact")
            for base in ("", "/orgs/{org_id}")
        ),
    ]
    others = {
        name: value
        for name, value in vars(contribution).items()
        if name != "routers" and value not in (None, [], (), {})
    }
    assert others == {}
