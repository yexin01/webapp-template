"""What the text operations take and give (TXT-01, TXT-02, TXT-04): who may run them, how much they take, what a
label and a field are, and what an answer holds. No frameworks.

Nothing here repeats a text, a label or a field in an error: a message says which one by its position (TXT-06).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.text import one_line, shows_something, visible
from app.modules.nlp.domain.language_list import Language
from app.modules.nlp.domain.redaction import RedactionKind

# Anyone signed in may run a text operation: it reads nothing of a tenant, and its cost is bounded by limits.
NLP_RUN = Permission("nlp:run", personal=True, org_roles=ALL_ROLES)

# The most characters of text each operation takes, counted after the characters that show nothing are gone.
MAX_SUMMARIZE_CHARACTERS = 200_000
MAX_TRANSLATE_CHARACTERS = 50_000
MAX_CLASSIFY_CHARACTERS = 20_000
MAX_EXTRACT_CHARACTERS = 20_000
MAX_REDACT_CHARACTERS = 200_000
# What a request may send as a text, a name or a description before it is cleaned, as a multiple of what is taken
# of it: the characters that show nothing are not counted, and the schema of a request needs a number.
RAW_TEXT_FACTOR = 2

# A text longer than a part is read in parts, one model call each.
SUMMARY_PART_CHARACTERS = 12_000
TRANSLATION_PART_CHARACTERS = 6_000
# A text shorter than this is its own summary: no model is asked.
OWN_SUMMARY_CHARACTERS = 400
# The words asked of the summary of one part of a long text: enough to keep its names, numbers and dates.
MIN_PART_WORDS = 100
MAX_PART_WORDS = 400
# A summary of more characters than this for each word that was asked for is much longer than was asked: a word and
# the space after it are about seven characters in English, and about ten in the languages with the longest words.
MOST_CHARACTERS_A_WORD = 20

MIN_LABELS = 2
MAX_LABELS = 50
MAX_LABEL_NAME_LENGTH = 60
MAX_DESCRIPTION_LENGTH = 200  # of a label and of a field
MIN_FIELDS = 1
MAX_FIELDS = 30
FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
MAX_FIELD_NAME_LENGTH = 40
MIN_CHOICES = 2
MAX_CHOICES = 50
MAX_CHOICE_LENGTH = 60


class SummaryLength(StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"

    @property
    def words(self) -> int:
        """About how many words the model is asked for."""
        return {SummaryLength.SHORT: 60, SummaryLength.MEDIUM: 150, SummaryLength.LONG: 400}[self]


class SummaryFormat(StrEnum):
    PARAGRAPH = "paragraph"
    BULLETS = "bullets"


def output_tokens_for(words: int) -> int:
    """The most tokens an answer of about ``words`` words may take. Generous on purpose: a word is several tokens
    in some languages, and a model that thinks counts its thinking against the same number. It bounds what a model
    that ignores the length can cost, not the length."""
    return 1_024 + 8 * words


def part_words_for(words: int, parts: int) -> int:
    """About how many words the summary of one of ``parts`` parts is asked to have, for a summary of ``words``
    words of the whole: together about twice the whole, so that the last call has something to choose from."""
    return min(MAX_PART_WORDS, max(MIN_PART_WORDS, 2 * words // parts))


def most_characters_for(words: int) -> int:
    """The most characters a summary of about ``words`` words may have. A longer one is sent back as too long: what
    a long text's parts give is read again by the model, and what a caller gets is about what it asked for."""
    return MOST_CHARACTERS_A_WORD * words


class FieldType(StrEnum):
    STRING = "string"
    NUMBER = "number"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    DATE = "date"  # YYYY-MM-DD
    CHOICE = "choice"  # one of the field's ``values``


# The types a field can hold several of (``many``).
LISTABLE = frozenset({FieldType.STRING, FieldType.NUMBER, FieldType.INTEGER})


@dataclass(frozen=True)
class Label:
    """A category a text can be sorted into. The description tells the model what belongs there."""

    name: str
    description: str = ""


@dataclass(frozen=True)
class Field:
    """One thing to find in a text. A field that is not ``required`` is ``None`` when the text does not say."""

    name: str
    type: FieldType = FieldType.STRING
    description: str = ""
    required: bool = False
    many: bool = False  # a list of values; of strings, numbers or integers only
    values: tuple[str, ...] = ()  # of a choice


Scalar = str | int | float | bool
Value = Scalar | tuple[str, ...] | tuple[int, ...] | tuple[float, ...] | None


@dataclass(frozen=True)
class Run:
    """Who answered and what it cost: the model, how many calls it took, and their tokens. No call, no model."""

    provider: str | None = None
    model: str | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Summary:
    text: str
    unchanged: bool  # the text was short enough to be its own summary
    parts: int  # how many parts the text was read in
    run: Run
    # What redaction took out before the model saw the text, if that was asked for.
    removed: Mapping[RedactionKind, int] | None = None


@dataclass(frozen=True)
class Classification:
    labels: tuple[str, ...]  # of the names offered: exactly one, or with ``multiple`` any number, none included
    run: Run
    removed: Mapping[RedactionKind, int] | None = None


@dataclass(frozen=True)
class Extraction:
    values: Mapping[str, Value]  # every field asked for, in the order asked
    run: Run
    removed: Mapping[RedactionKind, int] | None = None


@dataclass(frozen=True)
class Translation:
    text: str
    target: Language
    source: Language | None  # as the caller named it
    unchanged: bool  # the source named is the target
    parts: int
    run: Run
    removed: Mapping[RedactionKind, int] | None = None


class UnusableAnswerError(DependencyUnavailableError):
    """The model answered, and its answer failed the check (TXT-04): twice, or once where a second try is not made (a
    translation that did not end). A 503, as for any failure of the model: asking again can work, since a model does
    not answer the same way twice. The tokens of every try are counted."""


class RefusedError(InvalidRequestError):
    """The model declined to work on the text. A 400: the same request would be declined again, and billed again."""


UNUSABLE = (
    "The model's answer could not be used, and neither could its second try. Nothing is returned, and the tokens "
    "of both tries are counted. Try again."
)
UNFINISHED = (
    "The model's translation stopped before its end, so it is not given. Nothing is returned, and the tokens used "
    "are counted. Try again, or with a shorter text."
)
REFUSED = "The model declined to work on this text. Sending it again would be declined again."
OUT_OF_TIME = (
    "The text needs more time than one request has. Nothing is returned, and the tokens used so far are counted. "
    "Try a shorter text."
)


# The variation selectors, as ``kernel.text`` has them, where one stands after whitespace.
_SELECTOR_AFTER_SPACE = re.compile("(?<=\\s)[\u180b-\u180d\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]+")


def shown(text: str) -> str:
    """``visible(text)`` without the whitespace around it, and the same however often it is taken.

    After a space a variation selector selects nothing, and ``visible`` keeps it after a space that is not ASCII.
    With the space gone from around the text, or made the one space of a line, a second cleaning took the selector
    out: the route would count one text and the service read another, and a name could be a selector and nothing
    else. So a selector after whitespace goes here, in one pass over the text."""
    return _SELECTOR_AFTER_SPACE.sub("", visible(text)).strip()


def whole_line(text: str) -> str:
    """``text`` on one line and never cut: what is too long is refused, not shortened."""
    line = shown(text)
    return one_line(line, len(line) + 1)


def clean_text(text: str, most: int) -> str:
    """``text`` as an operation reads it: without the characters that show nothing and the whitespace around it,
    with something in it that can be seen (``kernel.text.shows_something``), and no longer than ``most``
    characters."""
    text = shown(text)
    if not shows_something(text):
        raise InvalidRequestError("The text is empty.")
    if len(text) > most:
        raise InvalidRequestError(f"The text is longer than {most:,} characters.")
    return text


def clean_labels(labels: Sequence[Label]) -> tuple[Label, ...]:
    """The labels as the model is given them: each name and description on one line, from ``MIN_LABELS`` to
    ``MAX_LABELS`` of them, no two with the same name whatever the case."""
    if not MIN_LABELS <= len(labels) <= MAX_LABELS:
        raise InvalidRequestError(f"A text is sorted into {MIN_LABELS} to {MAX_LABELS} labels.")
    cleaned: list[Label] = []
    seen: dict[str, int] = {}
    for position, label in enumerate(labels, start=1):
        name = _line(label.name, MAX_LABEL_NAME_LENGTH)
        if not name:
            raise InvalidRequestError(f"Label {position} needs a name of 1 to {MAX_LABEL_NAME_LENGTH} characters.")
        if (first := seen.setdefault(name.casefold(), position)) != position:
            raise InvalidRequestError(f"Labels {first} and {position} have the same name.")
        cleaned.append(Label(name, _description(label.description, f"label {position}")))
    return tuple(cleaned)


def clean_fields(fields: Sequence[Field]) -> tuple[Field, ...]:
    """The fields as the model is asked for them: from ``MIN_FIELDS`` to ``MAX_FIELDS``, each name a lower-case
    identifier used once, a list only of strings or numbers, values only for a choice and then 2 to 50 of them."""
    if not MIN_FIELDS <= len(fields) <= MAX_FIELDS:
        raise InvalidRequestError(f"A text is read for {MIN_FIELDS} to {MAX_FIELDS} fields.")
    cleaned: list[Field] = []
    seen: dict[str, int] = {}
    for position, field in enumerate(fields, start=1):
        if not FIELD_NAME.fullmatch(field.name):
            raise InvalidRequestError(
                f"Field {position} needs a name of lower-case letters, digits and underscores that starts with a "
                f"letter, {MAX_FIELD_NAME_LENGTH} characters at most."
            )
        if (first := seen.setdefault(field.name, position)) != position:
            raise InvalidRequestError(f"Fields {first} and {position} have the same name.")
        if field.many and field.type not in LISTABLE:
            raise InvalidRequestError(f"Field {position} can be a list only of strings, numbers or integers.")
        values = _choices(field, position)
        description = _description(field.description, f"field {position}")
        cleaned.append(Field(field.name, field.type, description, field.required, field.many, values))
    return tuple(cleaned)


def _choices(field: Field, position: int) -> tuple[str, ...]:
    if field.type is not FieldType.CHOICE:
        if field.values:
            raise InvalidRequestError(f"Field {position} has values, and only a choice has them.")
        return ()
    if not MIN_CHOICES <= len(field.values) <= MAX_CHOICES:
        raise InvalidRequestError(f"Field {position} is a choice, which has {MIN_CHOICES} to {MAX_CHOICES} values.")
    values = tuple(_line(value, MAX_CHOICE_LENGTH) for value in field.values)
    if not all(values):
        raise InvalidRequestError(
            f"A value of field {position} is empty or longer than {MAX_CHOICE_LENGTH} characters."
        )
    if len({value.casefold() for value in values}) != len(values):
        raise InvalidRequestError(f"Two values of field {position} are the same.")
    return values


def _line(text: str, most: int) -> str:
    """``text`` on one line, or nothing if that is longer than ``most`` characters."""
    line = whole_line(text)
    return line if len(line) <= most else ""


def _description(text: str, of: str) -> str:
    line = whole_line(text)
    if len(line) > MAX_DESCRIPTION_LENGTH:
        raise InvalidRequestError(f"The description of {of} is longer than {MAX_DESCRIPTION_LENGTH} characters.")
    return line
