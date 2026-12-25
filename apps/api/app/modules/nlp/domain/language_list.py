"""The languages a text is translated to or summarized in (TXT-04): the official languages of the European Union and
the most spoken of the others. Each is a BCP 47 tag and its English name, the name a model is given.

Only a name of this table reaches a prompt, never a caller's own words for a language. Standard library and kernel
only.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.kernel.errors import InvalidRequestError

_NO_SPACE_BETWEEN_SENTENCES = frozenset({"ja", "zh-Hans", "zh-Hant"})


@dataclass(frozen=True)
class Language:
    tag: str
    name: str

    @property
    def between_sentences(self) -> str:
        """What is written between two sentences: a space, and nothing in Chinese and Japanese."""
        return "" if self.tag in _NO_SPACE_BETWEEN_SENTENCES else " "


LANGUAGES: tuple[Language, ...] = tuple(
    Language(tag, name)
    for tag, name in (
        ("ar", "Arabic"),
        ("bn", "Bengali"),
        ("bg", "Bulgarian"),
        ("zh-Hans", "Chinese (Simplified)"),
        ("zh-Hant", "Chinese (Traditional)"),
        ("hr", "Croatian"),
        ("cs", "Czech"),
        ("da", "Danish"),
        ("nl", "Dutch"),
        ("en", "English"),
        ("et", "Estonian"),
        ("fi", "Finnish"),
        ("fr", "French"),
        ("de", "German"),
        ("el", "Greek"),
        ("he", "Hebrew"),
        ("hi", "Hindi"),
        ("hu", "Hungarian"),
        ("id", "Indonesian"),
        ("ga", "Irish"),
        ("it", "Italian"),
        ("ja", "Japanese"),
        ("ko", "Korean"),
        ("lv", "Latvian"),
        ("lt", "Lithuanian"),
        ("mt", "Maltese"),
        ("mr", "Marathi"),
        ("nb", "Norwegian Bokm\u00e5l"),
        ("fa", "Persian"),
        ("pl", "Polish"),
        ("pt", "Portuguese"),
        ("ro", "Romanian"),
        ("ru", "Russian"),
        ("sk", "Slovak"),
        ("sl", "Slovenian"),
        ("es", "Spanish"),
        ("sw", "Swahili"),
        ("sv", "Swedish"),
        ("ta", "Tamil"),
        ("te", "Telugu"),
        ("th", "Thai"),
        ("tr", "Turkish"),
        ("uk", "Ukrainian"),
        ("ur", "Urdu"),
        ("vi", "Vietnamese"),
    )
)
MAX_TAG_LENGTH = 35  # the longest tag BCP 47 asks software to take

_BY_TAG = {language.tag.lower(): language for language in LANGUAGES}
_UNKNOWN = "This is not a language of the list. GET /api/v1/nlp/languages gives the tags that can be asked for."


def language_of(tag: str) -> Language:
    """The language with this tag, whatever the case it is written in. One that is not in the table is an
    ``InvalidRequestError``, which does not repeat what was sent."""
    found = _BY_TAG.get(tag.strip().lower())
    if found is None:
        raise InvalidRequestError(_UNKNOWN)
    return found
