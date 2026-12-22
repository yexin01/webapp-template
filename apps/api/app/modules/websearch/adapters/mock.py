"""The mock search: made-up pages, the same every time, without a key or a call (WEB-01). They are about "your
search", or about the query for a caller that asks for that (``WebSearch.echo_query``: the page's route)."""

from __future__ import annotations

from app.modules.websearch.domain import SearchResult, WebSearch

# A query that contains this finds nothing, so that the empty state can be seen.
NOTHING = "nothing"
_TOPIC_LENGTH = 80


class MockSearch:
    name = "mock"

    def search(self, search: WebSearch) -> tuple[SearchResult, ...]:
        if NOTHING in search.query.lower():
            return ()
        topic = search.query[:_TOPIC_LENGTH] if search.echo_query else "your search"
        made = "The mock provider made this up."
        pages = (
            (
                "https://example.com/overview",
                f"{topic}: an overview",
                f"What is known about {topic}, in short. {made}",
                "2026-01-15T09:00:00Z",
            ),
            (
                "https://example.org/questions",
                f"Questions and answers about {topic}",
                f"People ask about {topic}, and others answer. {made}",
                None,
            ),
            ("https://example.net/closer-look", f"A closer look at {topic}", f"{topic}, in detail. {made}", None),
        )
        found = (
            SearchResult.from_provider(url=url, title=title, snippet=snippet, published=published)
            for url, title, snippet, published in pages
        )
        return tuple(result for result in found if result is not None)
