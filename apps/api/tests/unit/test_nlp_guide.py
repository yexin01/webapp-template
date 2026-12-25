"""The examples of docs/features/nlp.md, held to the code (TXT-01, TXT-06).

Readers of the guide copy its requests and its Python, so each is tested as it is written there: every recipe is a
request the routes take and the mock model answers, the Python runs against the service, and the numbers the guide
gives are the code's. The request the guide sends over HTTP is sent to the route itself, with the answer the guide
prints under it, in ``integration/test_nlp_routes.py``.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from app.kernel.tenancy import ContextKind, TenantContext
from app.modules import nlp
from app.modules.llm.adapters import MockChatModel
from app.modules.llm.api import LanguageModelService
from app.modules.nlp import domain, routes
from app.modules.nlp.domain import model
from app.modules.nlp.service import TextService
from app.modules.nlp.settings import NlpSettings

GUIDE = Path(__file__).parents[4] / "docs/features/nlp.md"
CTX = TenantContext(user_id=uuid.uuid4(), external_user_id="user_a", kind=ContextKind.PERSONAL)


class Unlimited:
    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        return None


@pytest.fixture
def texts() -> TextService:
    """The service on the mock model: what a clone answers with before it has a key."""
    return TextService(
        LanguageModelService(MockChatModel()),
        Unlimited(),  # type: ignore[arg-type]
        run_seconds=80.0,
        max_concurrent_runs=2,
        calls_per_user_per_minute=20,
    )


def blocks(fence: str) -> list[str]:
    """What stands in each block of the guide that is fenced ```` ```<fence> ````, in the guide's order."""
    written = GUIDE.read_text(encoding="utf-8")
    found: list[str] = re.findall(rf"^```{re.escape(fence)}\n(.*?)^```$", written, re.MULTILINE | re.DOTALL)
    assert found, f"docs/features/nlp.md has no block ```{fence}"
    return found


def test_each_recipe_that_sorts_a_text_is_a_request_the_api_takes(texts: TextService) -> None:
    """Which language a text is in, and what it feels like, are requests to classify (ADR-0010). Each is taken as
    it is written, and the mock, which names the first label, answers with one that was offered."""
    recipes = blocks("json classify")
    assert len(recipes) == 2
    for recipe in recipes:
        asked = routes.ClassifyRequest.model_validate_json(recipe)
        made = texts.classify(CTX, asked.text, asked.as_labels(), multiple=asked.multiple, redact=asked.redact)
        assert made.labels == (asked.labels[0].name,)


def test_the_recipe_that_reads_names_out_of_a_text_is_a_request_the_api_takes(texts: TextService) -> None:
    """Whom and what a text names is a request to extract. The mock finds nobody: every field of the recipe is a
    list, and a list that is not required is empty on the mock."""
    [recipe] = blocks("json extract")
    asked = routes.ExtractRequest.model_validate_json(recipe)
    made = texts.extract(CTX, asked.text, asked.as_fields(), redact=asked.redact)
    assert routes.ExtractionOut.of(made).values == {field.name: [] for field in asked.fields}
    assert asked.redact
    assert made.removed is not None  # the recipe asks for redaction first, so the answer says what was taken out


def test_a_field_that_is_not_required_is_null_on_the_mock_and_a_list_is_empty(texts: TextService) -> None:
    asked = routes.ExtractRequest.model_validate(
        {"text": "A letter.", "fields": [{"name": "total", "type": "number"}, {"name": "people", "many": True}]}
    )
    made = texts.extract(CTX, asked.text, asked.as_fields())
    assert routes.ExtractionOut.of(made).values == {"total": None, "people": []}
    assert "`null` for a field that is not required (a list is `[]`)" in GUIDE.read_text(encoding="utf-8")


def test_each_example_of_what_redaction_gives_is_what_it_gives() -> None:
    examples = re.findall(r"`([^`]+)` gives `([^`]+)`", GUIDE.read_text(encoding="utf-8"))
    assert len(examples) > 5
    assert [(text, given) for text, given in examples if domain.redact(text).text != given] == []


def test_the_numbers_without_a_plus_are_as_long_as_the_guide_says() -> None:
    said = "at least two groups with 9 digits or more in all, or an unbroken number of 10 to 12 digits"
    assert said in GUIDE.read_text(encoding="utf-8")
    found = {  # whether each is taken for a phone number
        "020 794 60": False,  # two groups of eight digits
        "020 794 609": True,
        "12 13 14 15 16 17 18 19 20 21 22 23": True,  # groups have no most
        "015112345": False,  # nine digits unbroken
        "0151123456": True,
        "015112345678": True,
        "0151123456789": False,  # thirteen
    }
    assert {text: domain.redact(text).text == "[phone]" for text in found} == found


def test_a_summary_of_the_longest_text_can_take_as_many_parts_as_the_guide_says(texts: TextService) -> None:
    """A part ends where a paragraph does: short paragraphs between paragraphs as long as a part leave half of the
    parts almost empty."""
    pair = "x\n\n" + "y" * model.SUMMARY_PART_CHARACTERS + "\n\n"
    worst = pair * (model.MAX_SUMMARIZE_CHARACTERS // len(pair)) + "x"
    assert f"to {texts.summarize(CTX, worst).parts} parts" in GUIDE.read_text(encoding="utf-8")


def test_the_python_the_guide_shows_runs_against_the_service(texts: TextService) -> None:
    """TXT-06: another module's calls, as the guide writes them. The mock names the first label and fills a model of
    the caller's own with the simplest value of each type; redaction alone needs no service."""
    [code] = blocks("python calling")
    shown: dict[str, Any] = {"__name__": "calling_of_the_guide"}
    exec(compile(code, str(GUIDE), "exec"), shown)  # noqa: S102 - the guide's own code

    kind, invoice = shown["file_a_letter"](texts, CTX, "Invoice 4471 for Ada Lovelace: 120.50, not paid yet.")

    assert kind == "invoice"
    assert invoice == shown["Invoice"](customer="mock", total=0)
    assert shown["for_a_ticket"]("Call +44 20 7946 0958 or write to ada@example.com.") == (
        "Call [phone] or write to [email]."
    )


def test_the_settings_the_guide_lists_are_the_packs_with_their_defaults_and_bounds() -> None:
    """TXT-02: each row of the guide's table of settings gives the default and the bounds that ``NlpSettings``
    has, and there is a row for every setting."""
    rows = {
        name.lower(): (default, about)
        for name, default, about in re.findall(
            r"^\| `(NLP_[A-Z_]+)` \| `([^`]+)` \| (.+) \|$", GUIDE.read_text(encoding="utf-8"), re.MULTILINE
        )
    }
    assert set(rows) == set(NlpSettings.model_fields)
    settings = NlpSettings()
    for name, field in NlpSettings.model_fields.items():
        default, about = rows[name]
        assert default == f"{getattr(settings, name):g}", name
        bounds = {type(bound).__name__: bound for bound in field.metadata}
        assert f", {bounds['Ge'].ge:g} to {bounds['Le'].le:g}" in about, name


def test_the_numbers_the_guide_gives_are_the_codes() -> None:
    """A bound that changes in the code fails here until the guide says the new one. Each line is a sentence of the
    guide with its numbers taken from where the code has them."""
    guide = GUIDE.read_text(encoding="utf-8")
    short, medium, long = (length.words for length in model.SummaryLength)
    # One sentence of the guide gives each pair.
    assert model.MAX_REDACT_CHARACTERS == model.MAX_SUMMARIZE_CHARACTERS
    assert model.MAX_EXTRACT_CHARACTERS == model.MAX_CLASSIFY_CHARACTERS
    summary_parts = -(-model.MAX_SUMMARIZE_CHARACTERS // model.SUMMARY_PART_CHARACTERS)
    translation_parts = -(-model.MAX_TRANSLATE_CHARACTERS // model.TRANSLATION_PART_CHARACTERS)
    a_word_more = model.output_tokens_for(1) - model.output_tokens_for(0)
    # A part closes when the next paragraph does not fit, so two parts side by side hold more than one part does.
    most_parts = 2 * (model.MAX_SUMMARIZE_CHARACTERS // (model.SUMMARY_PART_CHARACTERS + 1)) + 1
    of_a_part = model.most_characters_for(model.part_words_for(model.SummaryLength.LONG.words, summary_parts))
    more = len(
        domain.split_into_parts("\n\n".join(["x" * of_a_part] * most_parts), model.SUMMARY_PART_CHARACTERS).parts
    )
    said = [
        f"1 to {model.MAX_SUMMARIZE_CHARACTERS:,} characters to summarize or to redact, "
        f"{model.MAX_TRANSLATE_CHARACTERS:,} to translate, {model.MAX_CLASSIFY_CHARACTERS:,} to classify or to "
        "extract from",
        f"lists the {len(domain.LANGUAGES)} languages",
        f"`short` (about {short} words), `medium` (about {medium}, the default) or `long` (about {long})",
        f"true for a text shorter than {model.OWN_SUMMARY_CHARACTERS} characters",
        f"`labels`: {model.MIN_LABELS} to {model.MAX_LABELS}, each a `name` of 1 to {model.MAX_LABEL_NAME_LENGTH} "
        f"characters on one line and an optional `description` of at most {model.MAX_DESCRIPTION_LENGTH}",
        f"`fields`: {model.MIN_FIELDS} to {model.MAX_FIELDS}, each a `name`",
        f"at most {model.MAX_FIELD_NAME_LENGTH} characters, used once",
        f"`choice` with {model.MIN_CHOICES} to {model.MAX_CHOICES} `values` of at most {model.MAX_CHOICE_LENGTH} "
        "characters",
        f"parts of at most {model.SUMMARY_PART_CHARACTERS:,} characters for a summary and "
        f"{model.TRANSLATION_PART_CHARACTERS:,} for a translation",
        f"a summary has at most {model.MOST_CHARACTERS_A_WORD} characters for each word that was asked for",
        f"| Summarize | Under {model.OWN_SUMMARY_CHARACTERS} characters | 0 |",
        f"| Summarize | Up to {model.SUMMARY_PART_CHARACTERS:,} characters | 1 |",
        f"| Summarize | {model.MAX_SUMMARIZE_CHARACTERS:,} characters | {summary_parts + 1} to {most_parts + 1}: "
        f"one for each of {summary_parts} to {most_parts} parts",
        f"Up to {more} more when those summaries are together longer than {model.SUMMARY_PART_CHARACTERS:,}",
        f"| Classify, extract | Up to {model.MAX_CLASSIFY_CHARACTERS:,} characters | 1 |",
        f"| Translate | Up to {model.TRANSLATION_PART_CHARACTERS:,} characters | 1 |",
        f"| Translate | {model.MAX_TRANSLATE_CHARACTERS:,} characters | {translation_parts}, or more",
        f"| Redact | Up to {model.MAX_REDACT_CHARACTERS:,} characters | 0 |",
        f"at most {model.output_tokens_for(0):,} tokens and {a_word_more} for each word asked for",
    ]
    assert [sentence for sentence in said if sentence not in guide] == []
    assert routes.SummarizeRequest.model_fields["length"].default is model.SummaryLength.MEDIUM


def test_no_name_a_package_of_the_pack_gives_is_a_modules_name_in_another_case() -> None:
    """A file system that does not tell capitals from small letters (macOS, Windows) answers that a file
    ``domain/NAME.py`` is there when ``domain/name.py`` is. The check of what a guide says to copy asks exactly that
    of every ``from package import NAME``, so there a name a package gives would be taken for a module the list
    does not bring. This holds the rule on every file system, the case-sensitive one of CI included."""
    clashes = []
    for package in (nlp, domain):
        [folder] = package.__path__
        modules = {
            path.stem.lower(): path.stem
            for path in Path(folder).iterdir()
            if path.suffix == ".py" or (path / "__init__.py").is_file()
        }
        assert modules, folder
        clashes += [
            f"{package.__name__}.{name} and {modules[name.lower()]}.py"
            for name in vars(package)
            if modules.get(name.lower(), name) != name
        ]
    assert clashes == []
