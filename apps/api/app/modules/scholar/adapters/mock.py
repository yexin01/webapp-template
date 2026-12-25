"""The mock index: made-up works, the same every time, without a key or a call (SCH-01). They are about "your
search", or about the query for a caller that asks for that (``WorkSearch.echo_query``: the page's route).

Their authors are made up, and so are their venues. Their DOIs are under ``10.5555``, a prefix that examples use
and no publisher. One of the works can be read for free, one has no abstract, and one was retracted, so that a page
shows each of those states.
"""

from __future__ import annotations

from app.modules.scholar.domain import Author, Byline, Work, WorkSearch, WorkType, sorted_works

# A query that contains this finds nothing, so that the empty state can be seen.
NOTHING = "nothing"
# The DOI that no work has, so that "no such work" can be seen. Any other DOI is a made-up work's.
MISSING = "10.5555/missing"
_TOPIC_LENGTH = 80
_MADE_UP = "The mock index made this up."


def _byline(*names: str | tuple[str, str]) -> Byline:
    """The authors named: a person by a given and a family name, an organization by its one name."""
    found = (
        Author.from_index(name=name) if isinstance(name, str) else Author.from_index(given=name[0], family=name[1])
        for name in names
    )
    return Byline(authors=tuple(author for author in found if author is not None))


def _works(topic: str) -> tuple[Work, ...]:
    found = (
        Work.from_index(
            id="mock-1",
            doi="10.5555/mock.overview",
            title=f"{topic}: an overview",
            byline=_byline(("Ada", "Quillfeather"), ("Bram", "van der Tindle"), ("Cleo", "Marrowby")),
            published="2024-03-15",
            venue="Journal of Imaginary Results",
            type=WorkType.ARTICLE,
            abstract=f"What is known about {topic}, in short. {_MADE_UP}",
            open_access_url="https://example.org/mock/overview.pdf",
            cited_by=42,
            retracted=False,
            volume="12",
            issue="3",
            pages="101",
            last_page="118",
            publisher="Imaginary Press",
        ),
        Work.from_index(
            id="mock-2",
            doi="10.5555/mock.questions",
            title=f"Open questions about {topic}",
            byline=_byline("Society for Imaginary Research"),
            published="2021",
            venue="Imaginary Preprints",
            type=WorkType.PREPRINT,
            cited_by=7,
            retracted=False,
        ),
        Work.from_index(
            id="mock-3",
            doi="10.5555/mock.closer-look",
            title=f"A closer look at {topic}",
            byline=_byline(("Cleo", "Marrowby"), ("Ada", "Quillfeather")),
            published="2019-11",
            venue="Annals of Made-Up Studies",
            type=WorkType.ARTICLE,
            abstract=f"{topic}, in detail. This work was retracted. {_MADE_UP}",
            cited_by=310,
            retracted=True,
            volume="4",
            pages="e2019",
            publisher="Imaginary Press",
        ),
    )
    return tuple(work for work in found if work is not None)


class MockIndex:
    name = "mock"
    max_concurrent = None

    def search(self, search: WorkSearch) -> tuple[Work, ...]:
        if NOTHING in search.query.lower():
            return ()
        topic = search.query[:_TOPIC_LENGTH] if search.echo_query else "your search"
        return sorted_works(_works(topic), search.sort)

    def lookup(self, doi: str) -> Work | None:
        if doi == MISSING:
            return None
        for work in _works("your search"):
            if work.doi == doi:
                return work
        return Work.from_index(
            id=f"mock:{doi}",
            doi=doi,
            title="A work that the mock index made up for this DOI",
            byline=_byline(("Ada", "Quillfeather")),
            published="2020",
            venue="Journal of Imaginary Results",
            type=WorkType.ARTICLE,
            abstract=f"The mock index has a work for every DOI but {MISSING}. {_MADE_UP}",
            cited_by=0,
            retracted=False,
        )
