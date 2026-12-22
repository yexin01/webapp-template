"""The scrape routes over HTTP (SCR-05): who may call them, what they answer and each way they refuse, personally and for
an organization. What a read does is tests/unit/test_scrape_*.py; the pages here are the mock's."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

ORG = "org_acme"
ELSEWHERE = "org_other"
PERSONAL = ["/api/v1/scrape", "/api/v1/scrape/pages"]
ORGANIZATION = [f"/api/v1/orgs/{ORG}/scrape", f"/api/v1/orgs/{ORG}/scrape/pages"]
ROUTES = PERSONAL + ORGANIZATION
ARTICLE = {"url": "https://example.com/article"}


def member(make_harness: Callable[..., Harness], **settings: Any) -> tuple[Harness, dict[str, str]]:
    """A harness where ``user_a`` belongs to ``ORG``, and the headers of their session."""
    h = make_harness(settings)
    h.directory.set("user_a", [ExternalMembership(ORG, Role.MEMBER)])
    return h, h.login("user_a")


@pytest.mark.parametrize("path", [PERSONAL[0], ORGANIZATION[0]])
def test_a_page_is_answered_with_what_was_asked_and_where_it_ended(
    make_harness: Callable[..., Harness], path: str
) -> None:
    h, headers = member(make_harness)

    response = h.client.post(path, json=ARTICLE, headers=headers)

    assert response.status_code == 200, response.text
    page = response.json()
    assert page.keys() == {
        "url", "final_url", "title", "description", "language", "markdown", "words", "links", "truncated",
        "needs_javascript", "fetched_at",
    }  # fmt: skip
    assert (page["url"], page["final_url"]) == (ARTICLE["url"], ARTICLE["url"])
    assert page["title"]
    assert page["markdown"]
    assert page["words"] > 10
    assert page["links"]
    assert page["links"][0]["url"].startswith("http")
    assert (page["truncated"], page["needs_javascript"]) == (False, False)
    assert page["fetched_at"] == h.clock.now().isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize("path", [PERSONAL[1], ORGANIZATION[1]])
def test_the_pages_of_a_site_are_answered(make_harness: Callable[..., Harness], path: str) -> None:
    h, headers = member(make_harness)

    response = h.client.post(path, json={"url": "https://example.com/"}, headers=headers)

    assert response.status_code == 200, response.text
    found = response.json()
    assert found.keys() == {"url", "source", "pages", "truncated"}
    assert found["source"] in ("sitemap", "links")
    assert found["pages"]
    assert all(page.startswith("https://example.com/") for page in found["pages"])


@pytest.mark.parametrize("path", ROUTES)
def test_an_address_that_is_never_requested_is_a_400(make_harness: Callable[..., Harness], path: str) -> None:
    h, headers = member(make_harness)

    response = h.client.post(path, json={"url": "ftp://example.com/file"}, headers=headers)

    assert (response.status_code, response.json()["code"]) == (400, "INVALID_REQUEST")


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/", "http://localhost/"]
)
def test_a_read_that_leaves_the_process_refuses_an_address_of_this_network(
    make_harness: Callable[..., Harness], url: str
) -> None:
    """SEC-01, T-30: the wiring gives the direct reader the guarded client. Nothing is connected to."""
    h, headers = member(make_harness, scrape_mode="sandbox")

    for path in PERSONAL:
        response = h.client.post(path, json={"url": url}, headers=headers)

        assert (response.status_code, response.json()["code"]) == (400, "INVALID_REQUEST"), response.text


@pytest.mark.parametrize("path", ROUTES)
def test_a_body_without_an_address_is_a_422(make_harness: Callable[..., Harness], path: str) -> None:
    h, headers = member(make_harness)

    for body in ({}, {"url": ""}, {"url": "https://example.com/" + "a" * 2_048}, {**ARTICLE, "depth": 2}):
        assert h.client.post(path, json=body, headers=headers).status_code == 422, body


@pytest.mark.parametrize("path", ROUTES)
def test_an_impersonated_session_is_a_403(make_harness: Callable[..., Harness], path: str) -> None:
    h, _headers = member(make_harness)

    response = h.client.post(path, json=ARTICLE, headers=h.login("user_a", actor="user_staff"))

    assert response.status_code == 403


@pytest.mark.parametrize("path", [f"/api/v1/orgs/{ELSEWHERE}/scrape", f"/api/v1/orgs/{ELSEWHERE}/scrape/pages"])
def test_an_organization_the_caller_is_not_in_is_a_404(make_harness: Callable[..., Harness], path: str) -> None:
    h, headers = member(make_harness)

    assert h.client.post(path, json=ARTICLE, headers=headers).status_code == 404


@pytest.mark.parametrize("path", ROUTES)
def test_past_the_limit_a_read_is_a_429_that_says_when_to_try_again(
    make_harness: Callable[..., Harness], path: str
) -> None:
    h, headers = member(make_harness, scrape_pages_per_user_per_minute=1)

    assert h.client.post(path, json=ARTICLE, headers=headers).status_code == 200
    refused = h.client.post(path, json=ARTICLE, headers=headers)

    assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
    assert int(refused.headers["retry-after"]) > 0


def test_the_shared_day_budget_is_spent_by_every_user_and_both_operations(
    make_harness: Callable[..., Harness],
) -> None:
    h, headers = member(make_harness, scrape_pages_global_per_day=2)

    assert h.client.post(PERSONAL[0], json=ARTICLE, headers=headers).status_code == 200
    assert h.client.post(PERSONAL[1], json=ARTICLE, headers=headers).status_code == 200
    refused = h.client.post(PERSONAL[0], json=ARTICLE, headers=h.login("user_b"))

    assert (refused.status_code, refused.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.audit_log") == [(0,)]


def test_a_persons_day_of_pages_is_their_own_and_comes_back_with_the_next_one(
    make_harness: Callable[..., Harness],
) -> None:
    """SCR-05: one person cannot use up everyone's pages."""
    h, headers = member(make_harness, scrape_pages_per_user_per_day=2)
    assert h.client.post(PERSONAL[0], json=ARTICLE, headers=headers).status_code == 200
    assert h.client.post(PERSONAL[1], json=ARTICLE, headers=headers).status_code == 200

    refused = h.client.post(ORGANIZATION[0], json=ARTICLE, headers=headers)  # one day for both workspaces

    assert (refused.status_code, refused.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert refused.json()["detail"] == "Your web pages for today are used up. Try again later."
    assert int(refused.headers["retry-after"]) == 86_400 - int(h.clock.now().timestamp()) % 86_400
    assert h.client.post(PERSONAL[0], json=ARTICLE, headers=h.login("user_b")).status_code == 200
    h.clock.advance(days=1)
    assert h.client.post(PERSONAL[0], json=ARTICLE, headers=h.login("user_a")).status_code == 200


def test_everyones_used_up_day_of_pages_is_said_in_the_log_once_a_day(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """SCR-05: whoever runs the app hears that nobody can read any more, and not once a request."""
    h, _ = member(make_harness, scrape_pages_global_per_day=1)

    def read(user: str) -> int:
        return h.client.post(PERSONAL[0], json=ARTICLE, headers=h.login(user)).status_code

    def lines() -> list[tuple[str, str]]:
        said = [r for r in caplog.records if r.getMessage() == "scrape_budget_exhausted"]
        return [(r.levelname, getattr(r, "scope", "")) for r in said]

    with caplog.at_level(logging.WARNING):
        assert read("user_a") == 200
        assert lines() == []
        assert (read("user_b"), read("user_c")) == (429, 429)
        assert lines() == [("WARNING", "global")]

        h.clock.advance(days=1)
        assert (read("user_a"), read("user_b")) == (200, 429)
        assert lines() == [("WARNING", "global")] * 2


@pytest.mark.parametrize("path", ROUTES)
def test_with_scrape_disabled_every_route_is_a_503(make_harness: Callable[..., Harness], path: str) -> None:
    h, headers = member(make_harness, scrape_mode="disabled")

    response = h.client.post(path, json=ARTICLE, headers=headers)

    assert response.status_code == 503, response.text
    # Nothing of the pack's was counted; an organization's route does count the read of its membership.
    spent = superuser_query(h.database_url, "SELECT bucket_key FROM app.rate_limit_counters")
    assert [key for (key,) in spent if key.startswith("scrape")] == []


# pack:assistant:start
def test_with_reading_switched_off_the_assistant_is_offered_no_tool_for_it(
    make_harness: Callable[..., Harness],
) -> None:
    def offered(harness: Harness) -> list[str]:
        return [tool.name for tool in harness.container.model_tools()]

    assert "read_web_page" in offered(make_harness())
    assert "read_web_page" not in offered(make_harness({"scrape_mode": "disabled"}))


# pack:assistant:end
