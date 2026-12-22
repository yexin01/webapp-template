"""The adapters of the search port: one per provider (WEB-01) and a mock that calls nothing."""

from app.modules.websearch.adapters.brave import BraveSearch
from app.modules.websearch.adapters.exa import ExaSearch
from app.modules.websearch.adapters.http import HttpSearchEngine
from app.modules.websearch.adapters.mock import MockSearch
from app.modules.websearch.adapters.tavily import TavilySearch

__all__ = ["BraveSearch", "ExaSearch", "HttpSearchEngine", "MockSearch", "TavilySearch"]
