"""``robots.txt`` as RFC 9309 has it (SCR-03): the rules a site gives, and what happens when it gives none."""

from __future__ import annotations

import threading

import pytest

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.modules.scrape.adapters.robots import CACHE_SECONDS, MAX_ROBOTS_BYTES, Robots, parse_robots
from tests.cpu_budget import within
from tests.deadlines import AMPLE_SECONDS, socket_waits
from tests.public_web import Names, client, redirect, reply, web_server

PRODUCT = "PageReader"


def allows(text: str, target: str, *, product: str = PRODUCT) -> bool:
    return parse_robots(text.encode(), product).allows(target)


def rules(text: str) -> str:
    return f"User-agent: *\n{text}"


# ------------------------------------------------------------------------------------------------------------ which group


def test_the_group_that_names_the_product_wins_over_the_group_for_everyone() -> None:
    text = "User-agent: *\nDisallow: /\n\nUser-agent: pagereader\nDisallow: /private\n"

    assert allows(text, "/open")
    assert not allows(text, "/private")
    assert not allows(text, "/open", product="Other")  # everyone else is refused


@pytest.mark.parametrize("line", ["PageReader", "PAGEREADER", "PageReader/2.0", "pagereader (see example)"])
def test_a_user_agent_line_is_matched_by_its_product_token_without_case(line: str) -> None:
    assert not allows(f"User-agent: {line}\nDisallow: /x\n", "/x")


@pytest.mark.parametrize("line", ["PageReaderPlus", "Page", "Reader"])
def test_a_name_that_only_looks_alike_is_another_crawler(line: str) -> None:
    assert allows(f"User-agent: {line}\nDisallow: /x\n", "/x")


def test_every_group_that_names_the_product_counts() -> None:
    text = "User-agent: PageReader\nDisallow: /a\n\nUser-agent: Other\nDisallow: /o\n\nUser-agent: PageReader\nDisallow: /b\n"

    assert not allows(text, "/a")
    assert not allows(text, "/b")
    assert allows(text, "/o")


def test_user_agent_lines_one_after_another_are_one_group_blank_lines_and_other_records_included() -> None:
    text = "User-agent: Other\n\nSitemap: https://site.test/map.xml\nUser-agent: PageReader\nCrawl-delay: 5\nDisallow: /x\n"

    assert not allows(text, "/x")
    assert not allows(text, "/x", product="Other")


def test_rules_before_any_user_agent_line_belong_to_no_one() -> None:
    assert allows("Disallow: /\nUser-agent: *\nDisallow: /x\n", "/y")


# ------------------------------------------------------------------------------------------------------------ which rule


@pytest.mark.parametrize(
    ("text", "target", "allowed"),
    [
        ("Disallow:", "/anything", True),
        ("Disallow: /", "/", False),
        ("Disallow: /a", "/a/b?c=1", False),
        ("Disallow: /a", "/b", True),
        ("Disallow: /a/", "/a", True),
        ("Disallow: /A", "/a", True),  # paths are compared with their case
        ("Disallow: /a\nAllow: /a/b", "/a/b/c", True),  # the longest rule decides
        ("Disallow: /a/b\nAllow: /a", "/a/b/c", False),
        ("Disallow: /same\nAllow: /same", "/same", True),  # a tie is allowed
        ("Allow: /same\nDisallow: /same", "/same", True),
        ("Disallow: /*.pdf$", "/files/x.pdf", False),
        ("Disallow: /*.pdf$", "/files/x.pdf?page=2", True),
        ("Disallow: /*.pdf", "/files/x.pdf?page=2", False),
        ("Disallow: /a*b*c", "/a-1-b-2-c-3", False),
        ("Disallow: /a*b*c$", "/abcabc", False),
        ("Disallow: /a*b$", "/abx", True),
        ("Disallow: /a$", "/a", False),
        ("Disallow: /a$", "/ab", True),
        ("Disallow: *private", "/x/private/y", False),
        ("Disallow: /search?q=", "/search?q=x", False),
        ("Disallow: relative", "/relative", True),  # not a path: nothing to match
    ],
)
def test_the_longest_rule_that_matches_decides(text: str, target: str, allowed: bool) -> None:
    assert allows(rules(text), target) is allowed


@pytest.mark.parametrize(
    ("pattern", "target"),
    [
        ("/café", "/caf%C3%A9"),
        ("/caf%c3%a9", "/caf%C3%A9"),
        ("/%7Ejoe", "/~joe"),
        ("/~joe", "/%7Ejoe"),
        ("/a%2Fb", "/a%2fb"),
    ],
)
def test_percent_escapes_are_compared_in_one_form(pattern: str, target: str) -> None:
    assert not allows(rules(f"Disallow: {pattern}"), target)


def test_an_escaped_reserved_character_is_not_the_character() -> None:
    assert allows(rules("Disallow: /a%2Fb"), "/a/b")


@pytest.mark.parametrize(
    ("pattern", "target"),
    [
        ("/path/file-with-a-%2A.html", "/path/file-with-a-*.html"),  # RFC 9309, figure 6
        ("/path/file-with-a-%2a.html", "/path/file-with-a-%2A.html"),
        ("/path/foo-%24", "/path/foo-$"),  # RFC 9309, figure 6
        ("/a$b", "/a$b"),  # a "$" that does not end a rule is the character
        ("/a$b", "/a%24b"),
        ("/a$*.html", "/a$b.html"),
    ],
)
def test_a_star_or_dollar_of_an_address_is_matched_by_its_escape(pattern: str, target: str) -> None:
    assert not allows(rules(f"Disallow: {pattern}"), target)


def test_an_escaped_star_or_dollar_of_a_rule_is_no_wildcard_and_no_anchor() -> None:
    assert allows(rules("Disallow: /a-%2A.html"), "/a-x.html")
    assert allows(rules("Disallow: /a%24"), "/a")


def test_robots_txt_itself_is_always_allowed() -> None:
    assert allows(rules("Disallow: /"), "/robots.txt")


def test_byte_order_mark_comments_line_ends_and_spacing_are_read_past() -> None:
    text = "\ufeff# rules\r\n  user-AGENT : *  # everyone\rDisallow:/x # not this\n"

    assert not allows(text, "/x")


@pytest.mark.parametrize("mark", ["\u2028", "\u2029", "\x85", "\x0c", "\x0b", "\x1c"])
def test_only_carriage_returns_and_line_feeds_end_a_line(mark: str) -> None:
    text = rules(f"Disallow: /x\n# a note{mark}Allow: /x\n")  # all of the second line is a comment

    assert not allows(text, "/x")


def test_the_sitemaps_a_file_names_are_kept_whatever_group_they_stand_in() -> None:
    text = "Sitemap: https://site.test/one.xml\nUser-agent: Other\nDisallow: /\nsitemap:https://site.test/two.xml\n"

    found = parse_robots(text.encode(), PRODUCT)

    assert found.sitemaps == ("https://site.test/one.xml", "https://site.test/two.xml")


def test_a_pattern_of_many_stars_costs_no_more_than_its_length() -> None:
    hostile = rules("Disallow: /" + "*a" * 100_000 + "*b\n")

    assert within(2, lambda: allows(hostile, "/" + "a" * 2_000))


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n", b"\r"])
def test_a_file_cut_off_in_the_middle_of_a_line_leaves_that_line_out(line_end: bytes) -> None:
    content = line_end.join([b"User-agent: *", b"Disallow: /a", b"Allow: /"])  # the rest of the last rule never came

    assert not parse_robots(content, PRODUCT, truncated=True).allows("/a")
    assert parse_robots(content, PRODUCT, truncated=True).allows("/")


# ------------------------------------------------------------------------------------------------------------ fetching


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def answering(robots: bytes):
    return lambda seen: robots if seen.path == "/robots.txt" else reply(body=b"<p>page</p>")


def reader(site, names: dict | None = None, **options) -> Robots:
    table = Names(names or {"site.test": ["127.0.0.1"], "other.test": ["127.0.0.1"]})
    return Robots(client(table, http=site), PRODUCT, **options)


def ask(robots: Robots, url: str = "http://site.test/private/x", *, deadline: float = AMPLE_SECONDS) -> None:
    robots.require_allowed(url, deadline_seconds=deadline)


TEXT = {"content_type": "text/plain"}
RULES = reply(body=b"User-agent: *\nDisallow: /private\n", **TEXT)


def test_a_page_the_rules_disallow_is_refused_with_a_reason() -> None:
    with web_server(answering(RULES)) as site:
        robots = reader(site)
        ask(robots, "http://site.test/open")
        with pytest.raises(InvalidRequestError, match=r"rules .* do not allow"):
            ask(robots)

    assert [seen.path for seen in site.requests] == ["/robots.txt"]  # and the second time from memory
    assert site.requests[0].headers["user-agent"] == "TestReader/1.0"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410, 429])
def test_a_site_without_rules_to_give_allows_everything(status: int) -> None:
    with web_server(answering(reply(status, b"Disallow: /", **TEXT))) as site:
        ask(reader(site))


@pytest.mark.parametrize("status", [500, 502, 503, 300, 304])
def test_a_site_that_fails_to_give_its_rules_is_not_read(status: int) -> None:
    with web_server(answering(reply(status))) as site, pytest.raises(DependencyUnavailableError, match=r"robots\.txt"):
        ask(reader(site))


def test_a_site_that_answers_nothing_is_not_read() -> None:
    with web_server(lambda _seen: b"") as site, pytest.raises(DependencyUnavailableError):
        ask(reader(site))


def test_redirects_of_robots_txt_are_followed_and_their_rules_apply_to_the_site_that_was_asked() -> None:
    def respond(seen):
        if seen.headers["host"].startswith("site.test"):
            return redirect(f"http://other.test:{site.port}/elsewhere")
        return RULES

    with web_server(respond) as site, pytest.raises(InvalidRequestError, match="do not allow"):
        ask(reader(site))


def test_a_redirect_of_robots_txt_to_a_private_address_is_refused_like_any_other() -> None:
    moved = lambda _seen: redirect("http://10.0.0.7/robots.txt")  # noqa: E731

    with web_server(moved) as site, pytest.raises(InvalidRequestError, match="public web server"):
        ask(reader(site))


def test_only_the_beginning_of_a_very_large_file_is_read() -> None:
    body = b"User-agent: *\nDisallow: /private\n" + b"# padding\n" * (MAX_ROBOTS_BYTES // 10) + b"Disallow: /open\n"
    assert len(body) > MAX_ROBOTS_BYTES

    with web_server(answering(reply(body=body, **TEXT))) as site:
        robots = reader(site)
        with pytest.raises(InvalidRequestError):
            ask(robots)
        ask(robots, "http://site.test/open")  # the rule past the limit was never read


def test_the_rules_are_kept_ten_minutes_for_each_site_then_asked_for_again() -> None:
    clock = Clock()
    with web_server(answering(RULES)) as site:
        robots = reader(site, clock=clock)
        ask(robots, "http://site.test/a")
        clock.now += CACHE_SECONDS - 1
        ask(robots, "http://site.test/b")
        ask(robots, "http://other.test/b")
        clock.now += 2
        ask(robots, "http://site.test/c")

    assert [seen.headers["host"].split(":")[0] for seen in site.requests] == ["site.test", "other.test", "site.test"]


def test_a_failure_to_give_rules_is_not_remembered() -> None:
    answers = [reply(503), reply(404)]
    with web_server(lambda _seen: answers.pop(0)) as site:
        robots = reader(site)
        with pytest.raises(DependencyUnavailableError):
            ask(robots)
        ask(robots)


def test_what_is_remembered_is_bounded() -> None:
    large = reply(body=b"User-agent: *\n" + b"Disallow: /x/y/z/0123456789\n" * 8_000, **TEXT)
    names = {f"s{number}.test": ["127.0.0.1"] for number in range(40)}

    with web_server(answering(large)) as site:
        robots = reader(site, names)
        for name in names:
            ask(robots, f"http://{name}/open")
        ask(robots, "http://s0.test/open")  # the oldest was forgotten to make room

    assert len(site.requests) == 41
    assert robots.remembered_bytes <= Robots.MAX_REMEMBERED_BYTES


def test_the_rules_are_asked_for_within_the_time_that_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    over = threading.Event()

    def slow(_seen):
        over.wait(30)
        return RULES

    waits = socket_waits(monkeypatch)
    with web_server(slow) as site:
        try:
            with pytest.raises(DependencyUnavailableError):
                ask(reader(site), deadline=0.3)
        finally:
            over.set()

    assert waits
    assert max(waits) <= 0.3 + 1e-6  # no operation on the socket was allowed past the deadline
