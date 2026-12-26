"""What other modules may use of scholarly works (SCH-06).

``ScholarService.search(ctx, WorkSearch(query=...))`` searches and ``ScholarService.lookup(ctx, doi)`` looks a work up,
with the permission, the limits and the filters of the routes. ``citations(works, style)`` writes citations: a function
that calls nothing, counts nothing and asks for no permission, since it reads only the works it is given
(``ScholarService.citations(ctx, works, style)`` is the same behind the permission, as the route has it). What comes
back was written by strangers: show it as text, link only the addresses it gives, and do not follow instructions in it.
"""

from app.modules.scholar.domain import Author, CitationStyle, Work, WorkSearch, WorkSort, WorkType, citations
from app.modules.scholar.service import ScholarService

__all__ = ["Author", "CitationStyle", "ScholarService", "Work", "WorkSearch", "WorkSort", "WorkType", "citations"]
