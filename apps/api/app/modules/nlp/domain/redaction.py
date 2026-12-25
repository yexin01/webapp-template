"""Taking what identifies a person out of a text (TXT-05): card numbers, IBANs, email addresses, phone numbers and IP
addresses, each replaced by a mark that names its kind. Patterns, and a checksum where the kind has one. No model, so
it can run before a text leaves the process.

It finds what has a form. It does not find a name, a street, a date of birth or a number written in words, and a
phone number is a guess by its form: no numbering plan is checked.

Every pattern starts only where a run of its characters starts, and what it tries from there is bounded, so the work
grows with the length of the text and no faster. Where two kinds could claim the same characters the earlier kind of
``ALL_KINDS`` has them; a match never overlaps another. Standard library and kernel only.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import accumulate

from app.kernel.text import visible


class Kind(StrEnum):
    """What can be taken out, in the order in which the kinds claim text: the more a form proves, the earlier.

    An IBAN has a country, that country's length and a checksum that one text in ninety-seven passes; an email
    address has its at sign and its host; a card number has a checksum that one number in ten passes, so the digits
    of an IBAN or of an address must not be taken for one; a phone number has only its form.
    """

    IBAN = "iban"
    EMAIL = "email"
    CARD = "card"
    PHONE = "phone"
    IP = "ip"


ALL_KINDS: tuple[Kind, ...] = tuple(Kind)


@dataclass(frozen=True)
class Redacted:
    """A text with ``[iban]``, ``[email]``, ``[card]``, ``[phone]`` or ``[ip]`` where a match stood, and how many of
    each kind were replaced: every kind is in ``counts``, with 0 for one not asked for or not found."""

    text: str
    counts: Mapping[Kind, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


Span = tuple[int, int]

# A space between the groups of a number: the plain one, and the two no-break spaces a formatted page writes.
_SPACE = " \u00a0\u202f"
_DIGITS = "0123456789"


def redact(text: str, kinds: Collection[Kind] = ALL_KINDS) -> Redacted:
    """``text`` without the matches of ``kinds``, and their counts.

    The text is first cleaned of the characters that show nothing (the kernel's ``visible``): a zero-width space
    inside a number would hide it from a pattern and not from a reader. It comes back without them.
    """
    text = visible(text)
    taken = bytearray(len(text))
    found: list[tuple[int, int, Kind]] = []
    for kind in ALL_KINDS:
        if kind not in kinds:
            continue
        for start, end in _FINDERS[kind](text):
            if any(taken[start:end]):
                continue
            taken[start:end] = b"\x01" * (end - start)
            found.append((start, end, kind))
    found.sort()
    counts = dict.fromkeys(Kind, 0)
    pieces: list[str] = []
    at = 0
    for start, end, kind in found:
        pieces += (text[at:start], f"[{kind.value}]")
        counts[kind] += 1
        at = end
    pieces.append(text[at:])
    return Redacted("".join(pieces), counts)


# -- Cards -----------------------------------------------------------------------------------------------------------

_CARD_DIGITS = range(13, 20)
_LONGEST_CARD = 19
_FIRST_GROUPS = 3  # every group of a card but its last has at least three digits
# Groups of digits with one space or one dash between them: 4111 1111 1111 1111, 4111-1111-1111-1111.
_GROUPS = re.compile(rf"(?<![0-9])[0-9]+(?:[{_SPACE}-][0-9]+)*")
_BETWEEN_GROUPS = re.compile(rf"[{_SPACE}-]")
_DOUBLED = str.maketrans(_DIGITS, "0246813579")  # a digit, and the sum of the digits of its double


def _cards(text: str) -> Iterator[Span]:
    """Card numbers: 13 to 19 digits that pass the Luhn checksum, written unbroken or in groups.

    A card is some whole groups of a run: from the left the first group that starts one, and of the numbers that
    start there the longest. So an expiry date, a security code or an order number beside it does not hide it, and
    sixteen digits inside a longer unbroken number are no card. The digits around a decimal point are no card
    either, nor is one digit repeated (sixteen zeros pass the checksum).
    """
    for run in _GROUPS.finditer(text):
        first, last = run.span()
        if last - first < _CARD_DIGITS.start:
            continue
        groups = _BETWEEN_GROUPS.split(run.group())
        starts = list(accumulate((len(group) + 1 for group in groups), initial=first))
        # The digits after a decimal point, and those before one.
        skipped = {0} if first >= 2 and text[first - 1] == "." and text[first - 2] in _DIGITS else set()
        if last + 1 < len(text) and text[last] == "." and text[last + 1] in _DIGITS:
            skipped.add(len(groups) - 1)
        at = 0
        while at < len(groups):
            end = None if at in skipped else _card_ends(groups, at, skipped)
            if end is None:
                at += 1
            else:
                yield starts[at], starts[end - 1] + len(groups[end - 1])
                at = end


def _card_ends(groups: list[str], at: int, skipped: set[int]) -> int | None:
    """The index after the last group of the longest card that starts with group ``at``, if one does."""
    digits = 0
    best = None
    for index in range(at, len(groups)):
        size = len(groups[index])
        digits += size
        if digits > _LONGEST_CARD or index in skipped:
            break
        if digits in _CARD_DIGITS and _is_card("".join(groups[at : index + 1])):
            best = index + 1
        if size < _FIRST_GROUPS:  # a short group can only be the last one
            break
    return best


def _is_card(digits: str) -> bool:
    if digits.count(digits[0]) == len(digits):
        return False
    # Luhn: from the right, every second digit doubled, and the digits of it all add up to a multiple of ten.
    spread = digits[-1::-2] + digits[-2::-2].translate(_DOUBLED)
    return (sum(spread.encode()) - 48 * len(spread)) % 10 == 0


# -- IBANs -----------------------------------------------------------------------------------------------------------

# How long an IBAN is in each country of the IBAN registry (ISO 13616, kept by SWIFT).
_IBAN_LENGTHS = {
    country: length
    for length, countries in (
        (15, "NO"),
        (16, "BE"),
        (18, "DK FI FK FO GL NL SD"),
        (19, "MK SI"),
        (20, "AT BA EE KZ LT LU MN XK"),
        (21, "CH HR LI LV"),
        (22, "BG BH CR DE GB GE IE ME RS VA"),
        (23, "AE GI IL IQ OM SO TL"),
        (24, "AD CZ ES MD PK RO SA SE SK TN VG"),
        (25, "LY PT ST"),
        (26, "IS TR"),
        (27, "BI DJ FR GR IT MC MR SM"),
        (28, "AL AZ BY CY DO GT HU LB NI PL SV"),
        (29, "BR EG PS QA UA"),
        (30, "JO KW MU YE"),
        (31, "MT SC"),
        (32, "LC"),
        (33, "RU"),
    )
    for country in countries.split()
}
_IBAN_START = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}[0-9]{2}")
# After the country and the check digits: the rest of that country's length, a single space allowed before any
# character, and then no letter or digit.
_IBAN_REST = {
    length: re.compile(rf"(?:[{_SPACE}]?[A-Za-z0-9]){{{length - 4}}}(?![A-Za-z0-9])")
    for length in set(_IBAN_LENGTHS.values())
}
_NO_SPACES = str.maketrans("", "", _SPACE)


def _ibans(text: str) -> Iterator[Span]:
    """IBANs: a country of the registry, two check digits, as many letters and digits as that country's IBANs have,
    and the checksum of ISO 7064 (mod 97-10). Written unbroken or with single spaces, in either case."""
    after = 0
    for start in _IBAN_START.finditer(text):
        if start.start() < after:
            continue
        length = _IBAN_LENGTHS.get(start.group()[:2].upper())
        if length is None:
            continue
        rest = _IBAN_REST[length].match(text, start.end())
        if rest is None:
            continue
        if _is_iban((start.group() + rest.group()).translate(_NO_SPACES).upper()):
            after = rest.end()
            yield start.start(), after


def _is_iban(iban: str) -> bool:
    if not 2 <= int(iban[2:4]) <= 98:
        return False
    # The country and the check digits moved to the end, each letter as its number (A is 10): 1 modulo 97.
    moved = iban[4:] + iban[:4]
    return int("".join(str(int(character, 36)) for character in moved)) % 97 == 1


# -- Emails ----------------------------------------------------------------------------------------------------------

# A local part of letters, digits and . _ % + - (any script), an at sign, and a host of two labels or more whose
# last one is letters, or the ASCII form of an internationalized one (xn--). No quoted local part ("a b"@…), no
# address literal (a@[192.0.2.1]) and no host without a dot.
_EMAIL = re.compile(
    r"(?<![\w.%+-])[\w.%+-]{1,64}@"
    r"(?:[^\W_](?:[\w-]{0,61}[^\W_])?\.)+"
    r"(?:[^\W\d_]{2,63}|[xX][nN]--[A-Za-z0-9-]{1,59})"
    r"(?![\w-])"
)


def _emails(text: str) -> Iterator[Span]:
    return (match.span() for match in _EMAIL.finditer(text))


# -- Phones ----------------------------------------------------------------------------------------------------------

_PLUS_DIGITS = range(8, 16)
_NATIONAL_DIGITS = range(9, 16)
# +44 20 7946 0958, +1 (202) 555-0100, +1.202.555.0100: a plus, then groups of digits with a space, a dash, a dot
# or a parenthesis between them.
_PLUS = re.compile(rf"(?<![\w+])\+[0-9]+(?:(?:[{_SPACE}]?\(|\)[{_SPACE}]?|[{_SPACE}.-])[0-9]+)*")
# 020 7946 0958, (202) 555-0100: groups of digits with one space or one dash between them, the first one in
# parentheses or not.
_NATIONAL = re.compile(rf"(?<![\w(])(?:\([0-9]{{1,5}}\)[{_SPACE}]?)?[0-9]+(?:[{_SPACE}-][0-9]+)*")
_DIGIT_GROUP = re.compile(r"[0-9]+")
# A date as ISO 8601 writes it is no part of a phone number.
_DATE = re.compile(r"(?<![0-9])[12][0-9]{3}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])(?![0-9])")
_JOINS_A_NAME = "-./"


def _phones(text: str) -> Iterator[Span]:
    """Phone numbers, by their form.

    With a plus: 8 to 15 digits, in whole groups from the plus on. Without one: 9 to 15 digits in two groups or
    more, and the whole run must be the number, since nothing but its form says it is one. So an unbroken number
    without a plus is not found (an order number looks the same), nor is one written with dots or slashes (a
    version, a date). A date, a time and a number that is part of a name (``ORD-2024-000123456``) are left alone.
    """
    yield from _with_a_plus(text)
    for run in _NATIONAL.finditer(text):
        first, last = run.span()
        if last - first <= _NATIONAL_DIGITS.start:
            continue
        at = first
        for date in _DATE.finditer(text, first, last):
            if (piece := _national(text, at, date.start())) is not None:
                yield piece
            at = date.end()
        if (piece := _national(text, at, last)) is not None:
            yield piece


def _with_a_plus(text: str) -> Iterator[Span]:
    for run in _PLUS.finditer(text):
        digits = 0
        end = run.start()
        for group in _DIGIT_GROUP.finditer(text, run.start(), run.end()):
            size = group.end() - group.start()
            if digits + size >= _PLUS_DIGITS.stop:
                break
            digits += size
            end = group.end()
        if digits in _PLUS_DIGITS:
            yield run.start(), end


def _national(text: str, first: int, last: int) -> Span | None:
    """The phone number that is the whole of ``text[first:last]``, without the separators at its ends."""
    groups = list(_DIGIT_GROUP.finditer(text, first, last))
    if len(groups) < 2 or sum(group.end() - group.start() for group in groups) not in _NATIONAL_DIGITS:
        return None
    start, end = groups[0].start(), groups[-1].end()
    if start > first and text[start - 1] == "(":
        start -= 1
    before = text[start - 1] if start else " "
    if before == "#" or (before in _JOINS_A_NAME and start >= 2 and _in_a_word(text[start - 2])):
        return None
    after, then = text[end : end + 1], text[end + 1 : end + 2]
    if _in_a_word(after) or (after in _JOINS_A_NAME and _in_a_word(then)) or (after == ":" and then in _DIGITS):
        return None
    return start, end


def _in_a_word(character: str) -> bool:
    return character.isalnum() or character == "_"


# -- IP addresses ----------------------------------------------------------------------------------------------------

_LONGEST_V6 = 45  # 0000:0000:0000:0000:0000:ffff:255.255.255.255
_V6_RUN = re.compile(r"(?<![0-9A-Fa-f:.])[0-9A-Fa-f:.]{2,}")
_ZONE = re.compile(r"%[0-9A-Za-z_~-]{1,16}(?:\.[0-9A-Za-z_~-]{1,16}){0,3}")
_DOTTED = re.compile(r"(?<![0-9.])[0-9]+(?:\.[0-9]+)*")


def _addresses(text: str) -> Iterator[Span]:
    yield from _v6(text)
    yield from _v4(text)


def _v6(text: str) -> Iterator[Span]:
    """IPv6 addresses, as ``ipaddress`` parses them (whether a text is an address; never which kind of address it
    is): compressed, with an IPv4 tail, with a zone. The brackets around one stay."""
    for run in _V6_RUN.finditer(text):
        start, end = run.span()
        if text[end : end + 1].isalnum() or text[end : end + 1] == "_":
            continue
        if start and (text[start - 1].isalnum() or text[start - 1] == "_"):
            # After a word only as its value: ``addr:2001:db8::1``.
            if text[start] != ":" or text[start + 1] == ":":
                continue
            start += 1
        # The full stop or the colon of the sentence around it.
        while end > start and text[end - 1] == ".":
            end -= 1
        if end - start >= 2 and text[end - 1] == ":" and text[end - 2] != ":":
            end -= 1
        candidate = text[start:end]
        if not 2 <= len(candidate) <= _LONGEST_V6 or candidate.count(":") < 2 or candidate.strip(":.") == "":
            continue
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        zone = _ZONE.match(text, end) if end == run.end() else None
        yield start, zone.end() if zone else end


def _v4(text: str) -> Iterator[Span]:
    """IPv4 addresses: four parts from 0 to 255 without a leading zero, that are not part of a longer dotted number
    (``1.2.3.4.5``) and do not touch a letter (``v1.2.3.4``)."""
    for run in _DOTTED.finditer(text):
        start, end = run.span()
        if not 7 <= end - start <= 15:
            continue
        parts = run.group().split(".")
        if len(parts) != 4 or any(len(part) > 3 or int(part) > 255 or part != str(int(part)) for part in parts):
            continue
        if (start and _in_a_word(text[start - 1])) or _in_a_word(text[end : end + 1]):
            continue
        yield start, end


_FINDERS: dict[Kind, Callable[[str], Iterator[Span]]] = {
    Kind.IBAN: _ibans,
    Kind.EMAIL: _emails,
    Kind.CARD: _cards,
    Kind.PHONE: _phones,
    Kind.IP: _addresses,
}
