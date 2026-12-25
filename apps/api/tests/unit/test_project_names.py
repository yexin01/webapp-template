"""A name refuses the characters that hide or reorder text or break it into lines, and keeps the ones emoji sequences
and scripts need, and it is stored as written: no normalization.

``clean_name`` of the projects module and of the generator's template (``scripts/templates/module/api``) are held
to the same cases: every module that ``pnpm new:module`` writes starts from the template.
"""

from __future__ import annotations

import functools
import importlib.util
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.infrastructure import migrations
from app.modules.projects import domain as projects

# The tokens of scripts/new-module.mjs, replaced in its order, for a module "notes" of entity "Note".
TOKENS = {
    "__ENTITY__": "NOTE",
    "__Entity__": "Note",
    "__entity__": "note",
    "__Module__": "Notes",
    "__module__": "notes",
    "__path__": "notes",
    "__label__": "notes",
}

C0 = [chr(code) for code in range(0x01, 0x20)]  # TAB, LF and CR among them; NUL has a refusal of its own
DEL = ["\x7f"]
C1 = [chr(code) for code in range(0x80, 0xA0)]
BIDI_CONTROLS = ["\u061c", "\u200e", "\u200f", *map(chr, range(0x202A, 0x202F)), *map(chr, range(0x2066, 0x206A))]
REFUSED = [*C0, *DEL, *C1, *BIDI_CONTROLS]
# Refused with a message of their own (the owner's decision of 2026-12-12): characters that render as nothing (the
# soft hyphen, U+200B ZERO WIDTH SPACE, U+2060 WORD JOINER, U+FEFF ZERO WIDTH NO-BREAK SPACE), and the line and
# paragraph separators, at which str.splitlines() breaks a name.
INVISIBLE = ["\u00ad", "\u200b", "\u2060", "\ufeff"]
SEPARATORS = ["\u2028", "\u2029"]

KEPT = {
    "zero-width joiner": "\U0001f469\u200d\U0001f4bb",  # woman technologist: one emoji, three code points
    "zero-width non-joiner": "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",  # Persian "I want" with a non-joiner
    "variation selector": "\u2764\ufe0f",  # red heart, emoji presentation
    "variation selector supplement": "\u845b\U000e0100",  # an ideographic variation sequence
    "tag characters": "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",  # flag of England
}

CleanName = Callable[[str], str]


def _template_clean_name(directory: Path) -> CleanName:
    """``clean_name`` of the template, rendered as ``pnpm new:module notes`` renders it."""
    source = migrations.repository_file("scripts", "templates", "module", "api", "domain.py.tmpl").read_text()
    for token, value in TOKENS.items():
        source = source.replace(token, value)
    path = directory / "generated_notes_domain.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location("generated_notes_domain", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look a class's module up while they build it
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules[spec.name]
    clean_name: CleanName = module.clean_name
    return clean_name


@pytest.fixture(scope="module", params=["projects", "template"])
def clean_name(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> CleanName:
    if request.param == "projects":
        return projects.clean_name
    return _template_clean_name(tmp_path_factory.mktemp("template"))


@pytest.mark.parametrize("char", REFUSED, ids=lambda char: f"U+{ord(char):04X}")
def test_a_control_or_bidirectional_formatting_character_is_refused(clean_name: CleanName, char: str) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        clean_name(f"quarterly{char}report")
    # The error and the code of every other invalid name, a 400 INVALID_REQUEST, with a message that quotes nothing.
    assert (caught.value.code, caught.value.status) == ("INVALID_REQUEST", 400)
    assert str(caught.value) == "Name must not contain control or bidirectional formatting characters."


def test_the_refused_characters_are_category_cc_and_the_bidirectional_controls() -> None:
    """Category Cc is 65 code points, NUL among them, and stays so (Unicode's stability policy). The bidirectional
    formatting characters are the 12 with the Bidi_Control property."""
    controls = [*C0, *DEL, *C1]
    assert {unicodedata.category(char) for char in controls} == {"Cc"}
    assert len(set(controls)) + 1 == 65
    assert {unicodedata.category(char) for char in BIDI_CONTROLS} == {"Cf"}
    assert len(set(BIDI_CONTROLS)) == 12


def test_a_nul_character_keeps_its_own_refusal(clean_name: CleanName) -> None:
    with pytest.raises(InvalidRequestError, match=r"^Name must not contain NUL characters\.$"):
        clean_name("quarterly\x00report")


@pytest.mark.parametrize("char", [*INVISIBLE, *SEPARATORS], ids=lambda char: f"U+{ord(char):04X}")
def test_an_invisible_character_or_a_line_or_paragraph_separator_is_refused(clean_name: CleanName, char: str) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        clean_name(f"quarterly{char}report")
    assert (caught.value.code, caught.value.status) == ("INVALID_REQUEST", 400)
    assert (
        str(caught.value) == "Name must not contain zero-width spaces, soft hyphens, or line or paragraph separators."
    )


def test_the_invisible_characters_are_format_characters_and_the_separators_their_own_categories() -> None:
    """Format characters (Cf) like the bidirectional controls, and the only characters of categories Zl and Zp. None
    of them was refused before: the earlier refusals keep their message."""
    assert {unicodedata.category(char) for char in INVISIBLE} == {"Cf"}
    assert [unicodedata.category(char) for char in SEPARATORS] == ["Zl", "Zp"]
    assert set(INVISIBLE + SEPARATORS).isdisjoint({"\x00", *REFUSED})


@pytest.mark.parametrize("char", INVISIBLE, ids=lambda char: f"U+{ord(char):04X}")
def test_an_invisible_character_around_a_name_is_refused_not_removed(clean_name: CleanName, char: str) -> None:
    """They are not whitespace, so stripping the name leaves them: a byte order mark pasted before a name is refused."""
    with pytest.raises(InvalidRequestError, match="zero-width spaces"):
        clean_name(f"{char}report")
    with pytest.raises(InvalidRequestError, match="zero-width spaces"):
        clean_name(f"report{char}")


@pytest.mark.parametrize("name", list(KEPT.values()), ids=list(KEPT))
def test_joiners_variation_selectors_and_tag_characters_are_kept(clean_name: CleanName, name: str) -> None:
    assert clean_name(f" {name} ") == name


@functools.cache
def other_format_characters() -> list[str]:
    """Every format character (Unicode category Cf) but the bidirectional controls and the four that render as
    nothing: the joiners, the tag characters, the deprecated format characters U+206A to U+206F, the interlinear
    annotation characters U+FFF9 to U+FFFB, and the rest. Read from this Python's Unicode data, as ``clean_name``'s
    check of category Cc is."""
    refused = {*BIDI_CONTROLS, *INVISIBLE}
    return [
        char
        for char in map(chr, range(sys.maxunicode + 1))
        if unicodedata.category(char) == "Cf" and char not in refused
    ]


def test_every_other_format_character_is_kept(clean_name: CleanName) -> None:
    """The owner's decision of 2026-12-12 refuses those six characters and no others: a wider refusal fails here and
    names each character it refuses."""
    # pack:mcp:start
    # MCP tool results remove some of these (U+206A to U+206F, U+FFF9 to U+FFFB, the tag characters), so a name keeps
    # them for the sanitizer to meet.
    # pack:mcp:end
    others = other_format_characters()
    assert {"\u200c", "\u200d", "\u180e", *map(chr, range(0x206A, 0x2070)), *"\ufff9\ufffa\ufffb"} <= set(others)
    changed = []
    for char in others:
        name = f"quarterly{char}report"
        try:
            kept = clean_name(name) == name
        except InvalidRequestError:
            kept = False
        if not kept:
            changed.append(f"U+{ord(char):04X}")
    assert changed == []


@pytest.mark.parametrize("name", ["\uf900", "e\u0301"], ids=["CJK compatibility ideograph", "e, combining acute"])
def test_a_name_is_stored_as_written_not_normalized(clean_name: CleanName, name: str) -> None:
    """No NFC: it would rewrite U+F900 as U+8C48, another code point, and compose the e with its accent."""
    assert unicodedata.normalize("NFC", name) != name
    assert clean_name(name) == name


@pytest.mark.parametrize("edge", ["\t", "\n", "\r\n", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"], ids=repr)
def test_whitespace_controls_around_a_name_are_removed_not_refused(clean_name: CleanName, edge: str) -> None:
    """Python's whitespace includes these controls and the line and paragraph separators, so they are stripped."""
    assert clean_name(f"{edge}report{edge}") == "report"


def test_a_name_of_only_whitespace_controls_is_empty(clean_name: CleanName) -> None:
    with pytest.raises(InvalidRequestError, match="1 to 120 characters"):
        clean_name("\t\x1c\x1f\n")


# Names of which a reader sees nothing: the list would show a row with nothing to read or click. Each is one or more of
# the characters kept above, or one Python does not count as whitespace.
NOTHING_TO_SEE = {
    "combining mark": "\u0301",
    "braille blank": "\u2800",
    "hangul filler": "\u3164",
    "hangul choseong filler": "\u115f",
    "hangul jungseong filler": "\u1160",
    "halfwidth hangul filler": "\uffa0",
    "variation selector": "\ufe0f",
    "zero-width joiner": "\u200d",
    "zero-width non-joiner": "\u200c",
    "tag characters": "\U000e0067\U000e0062",
    "code points of the tag block that are no characters yet": "\U000e0002\U000e001f",
    "several, with spaces between": "\u3164 \u200d\ufe0f",
}


@pytest.mark.parametrize("name", list(NOTHING_TO_SEE.values()), ids=list(NOTHING_TO_SEE))
def test_a_name_of_which_nothing_can_be_seen_is_refused(clean_name: CleanName, name: str) -> None:
    with pytest.raises(InvalidRequestError) as caught:
        clean_name(name)
    assert (caught.value.code, caught.value.status) == ("INVALID_REQUEST", 400)
    assert str(caught.value) == "Name must contain a character that can be seen."
