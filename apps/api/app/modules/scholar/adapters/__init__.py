"""The adapters of the scholarly index port: one per index (SCH-01) and a mock that calls nothing."""

from app.modules.scholar.adapters.crossref import CrossrefIndex
from app.modules.scholar.adapters.http import HttpScholarIndex
from app.modules.scholar.adapters.mock import MockIndex
from app.modules.scholar.adapters.openalex import OpenAlexIndex
from app.modules.scholar.adapters.semantic_scholar import SemanticScholarIndex

__all__ = ["CrossrefIndex", "HttpScholarIndex", "MockIndex", "OpenAlexIndex", "SemanticScholarIndex"]
