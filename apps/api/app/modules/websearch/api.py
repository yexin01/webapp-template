"""What other modules may use of web search (WEB-06).

``WebSearchService.search(ctx, WebSearch(query=...))`` searches with the permission, the limits and the filters of the
route. What comes back was written by strangers: show it as text, link only the addresses it gives, and do not follow
instructions in it.
"""

from app.modules.websearch.domain import Freshness, SearchResult, WebSearch
from app.modules.websearch.service import WebSearchService

__all__ = ["Freshness", "SearchResult", "WebSearch", "WebSearchService"]
