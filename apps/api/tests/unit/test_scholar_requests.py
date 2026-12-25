"""The bodies of the scholar routes, without HTTP (SCH-02, SCH-05): a work as a search returns it is a work the
citations route takes back, unchanged, whatever an index wrote in it."""

from __future__ import annotations

import random

import pytest
from pydantic import ValidationError

from app.modules.scholar.adapters import MockIndex
from app.modules.scholar.domain import (
    MAX_ABSTRACT_LENGTH,
    MAX_AUTHORS,
    MAX_DETAIL_LENGTH,
    MAX_DOI_LENGTH,
    MAX_ID_LENGTH,
    MAX_NAME_LENGTH,
    MAX_PUBLISHER_LENGTH,
    MAX_SUFFIX_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_VENUE_LENGTH,
    Author,
    Byline,
    Work,
    WorkSearch,
    WorkType,
)
from app.modules.scholar.routes import ScholarCitedWork, ScholarWork, to_works
from tests.unit.test_scholar_domain import _AUTHOR_FIELDS, _WORK_FIELDS, _hostile_value


def sent_back(work: Work) -> ScholarCitedWork:
    """``work`` as a client sends it back: the JSON of the answer, read as the body of a request."""
    return ScholarCitedWork.model_validate_json(ScholarWork.of(work).model_dump_json())


def test_the_works_of_the_mock_go_back_unchanged() -> None:
    works = MockIndex().search(WorkSearch(query="sleep", echo_query=True))
    assert len(works) == 3
    assert to_works([sent_back(work) for work in works]) == list(works)


def test_a_work_made_of_anything_goes_back_unchanged() -> None:
    """SCH-02: "works as the search returned them". The request's bounds are those of a work, so no answer of a
    search is refused by the citations route, and nothing of it is changed on the way."""
    drawn = random.Random(20261228)
    compared = 0
    for _ in range(400):
        people = [Author.from_index(**{name: _hostile_value(drawn) for name in _AUTHOR_FIELDS}) for _ in range(3)]
        byline = Byline.of(
            people * drawn.choice((1, 1, 30)),
            lambda made: made if isinstance(made, Author) else None,
            total=drawn.choice((3, 90, 3_000)),
            complete=drawn.random() < 0.5,
        )
        made = Work.from_index(
            **{name: _hostile_value(drawn) for name in _WORK_FIELDS},  # type: ignore[arg-type]
            byline=byline,
            type=drawn.choice(tuple(WorkType)),
        )
        if made is not None:
            assert sent_back(made).to_work() == made
            compared += 1
    assert compared > 200


def test_a_work_with_every_part_as_long_as_one_may_be_goes_back_unchanged() -> None:
    """The longest of each part: the bound of the request is not below the bound of a work."""
    people = [
        Author.from_index(family="F" * MAX_NAME_LENGTH, given="G" * MAX_NAME_LENGTH, suffix="S" * MAX_SUFFIX_LENGTH)
    ]
    longest = Work.from_index(
        id="i" * MAX_ID_LENGTH,
        doi="10.5555/" + "d" * (MAX_DOI_LENGTH - len("10.5555/")),
        title="t" * MAX_TITLE_LENGTH,
        byline=Byline.of(people * 60, lambda made: made if isinstance(made, Author) else None),
        published="2024-03-15",
        venue="v" * MAX_VENUE_LENGTH,
        abstract="a" * MAX_ABSTRACT_LENGTH,
        open_access_url="https://example.org/" + "p" * 2_000,
        cited_by=2**53,
        retracted=True,
        volume="1" * MAX_DETAIL_LENGTH,
        issue="2" * MAX_DETAIL_LENGTH,
        pages="3" * MAX_DETAIL_LENGTH,
        publisher="p" * MAX_PUBLISHER_LENGTH,
    )
    assert longest is not None
    assert (len(longest.id), len(longest.doi or ""), len(longest.title), len(longest.abstract)) == (
        MAX_ID_LENGTH,
        MAX_DOI_LENGTH,
        MAX_TITLE_LENGTH,
        MAX_ABSTRACT_LENGTH,
    )
    assert (len(longest.authors), longest.authors_left_out, longest.last_author) == (MAX_AUTHORS, 10, people[0])
    assert sent_back(longest).to_work() == longest


@pytest.mark.parametrize(
    ("part", "length"),
    [
        ("id", MAX_ID_LENGTH),
        ("title", MAX_TITLE_LENGTH),
        ("venue", MAX_VENUE_LENGTH),
        ("abstract", MAX_ABSTRACT_LENGTH),
        ("volume", MAX_DETAIL_LENGTH),
        ("issue", MAX_DETAIL_LENGTH),
        ("pages", MAX_DETAIL_LENGTH),
        ("publisher", MAX_PUBLISHER_LENGTH),
    ],
)
def test_a_part_one_character_longer_than_a_work_holds_is_refused(part: str, length: int) -> None:
    """SCH-02: nor is the bound of the request above the bound of a work, so a longer text is refused (422) and
    never cut without a word."""
    assert ScholarCitedWork.model_validate({"id": "w1", part: "x" * length}).to_work() is not None
    with pytest.raises(ValidationError):
        ScholarCitedWork.model_validate({"id": "w1", part: "x" * (length + 1)})
