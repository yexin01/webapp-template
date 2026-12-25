"""Taking what identifies a person out of a text (TXT-05): IBANs, email addresses, IP addresses, card numbers and
phone numbers, each replaced by a mark that names its kind. Patterns, and a checksum where the kind has one. No
model, so it can run before a text leaves the process.

It finds what has a form. It does not find a name, a street, a date of birth or a number written in words, and a
phone number is a guess by its form: no numbering plan is checked.

Three rules hold for every kind.

The patterns read the text as a person reads it, not as it is stored (``_as_read``): without the characters that
show nothing and the marks drawn on a character, with the digits of every script, the full-width forms and the
mathematical alphabets as ASCII, and with every dash and every space as the plain one. The answer is made of the text
itself: a mark replaces all that its match covered there, the hidden characters inside it included.

A kind looks only at what the kinds before it left (``_PASSES``), each piece on its own, so a match never overlaps
another and a number is not lost because another kind took a part of the run it stands in. The more a form proves,
the earlier its kind looks.

Every pattern starts only where a run of its characters starts, and what it tries from there is bounded, so the work
grows with the length of the text and no faster. Where something else follows a match, the match ends there: it is
not refused for it. Standard library and kernel only.
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import accumulate

from app.kernel.text import visible


class Kind(StrEnum):
    """What can be taken out, in the order in which the kinds look at a text."""

    IBAN = "iban"
    EMAIL = "email"
    IP = "ip"
    CARD = "card"
    PHONE = "phone"


ALL_KINDS: tuple[Kind, ...] = tuple(Kind)


@dataclass(frozen=True)
class Redacted:
    """A text with ``[iban]``, ``[email]``, ``[ip]``, ``[card]`` or ``[phone]`` where a match stood, and how many of
    each kind were replaced: every kind is in ``counts``, with 0 for one not asked for or not found."""

    text: str
    counts: Mapping[Kind, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


Span = tuple[int, int]
Finder = Callable[[str], Iterator[Span]]

_DIGITS = "0123456789"


def redact(text: str, kinds: Collection[Kind] = ALL_KINDS) -> Redacted:
    """``text`` without the matches of ``kinds``, and their counts.

    The text is first cleaned of the characters that hide or reorder text (the kernel's ``visible``), and comes back
    without them. The few the kernel keeps, because a script or an emoji needs them, stay where nothing is taken out.
    """
    text = visible(text)
    read, places = _as_read(text)
    claimed: list[tuple[int, int, Kind]] = []
    for kind, find in _PASSES:
        if kind not in kinds:
            continue
        found: list[tuple[int, int, Kind]] = []
        at = 0
        for start, end, _ in (*claimed, (len(read), len(read), kind)):
            if start > at:  # what the kinds before left, as a text of its own: a claimed match is a wall
                found += [(at + first, at + last, kind) for first, last in find(read[at:start])]
            at = end
        if found:
            claimed = sorted(claimed + found)
    counts = dict.fromkeys(Kind, 0)
    pieces: list[str] = []
    at = 0
    for start, end, kind in claimed:
        if places is not None:
            start, end = places[start], places[end]
        pieces += (text[at:start], f"[{kind.value}]")
        counts[kind] += 1
        at = end
    pieces.append(text[at:])
    return Redacted("".join(pieces), counts)


# -- The text as a person reads it -----------------------------------------------------------------------------------

_GONE = 0  # stands for a character that shows nothing, until those are cut out: ``visible`` left no NUL in the text
_GONE_RUN = re.compile("\x00+")
_DASH = frozenset("\u2010\u2011\u2012\u2013\u2014\u2015\u2212")  # hyphens, dashes and the minus sign
_AS_ASCII = {
    "\u3002": ".",  # the ideographic full stop, which a host name may be written with
    "\u2019": "'",  # the apostrophe a word processor writes
}
# The forms of a character that are read as the character: the full-width and the small ones, the letters and digits
# of the mathematical alphabets. Not a superscript, a subscript or a circled digit: the mark of a footnote after a
# number is no digit of it, and neither is the number of a list item before one.
_READ_AS_THEIR_CHARACTER = frozenset({"", "<font>", "<wide>", "<narrow>", "<small>", "<compat>", "<noBreak>"})
# The long-vowel mark of Japanese, which stands for a dash where a number is typed in full-width digits.
_LONG_VOWEL_MARK = re.compile(r"(?<=[0-9])\u30fc(?=[0-9])")


class _AsRead(dict[int, int]):
    """A table for ``str.translate`` that is worked out as it is used, one entry for each character of the text."""

    def __missing__(self, code: int) -> int:
        self[code] = read = _read_as(chr(code))
        return read


def _read_as(character: str) -> int:
    """The code of the one character that ``character`` is read as. Always one for one, so that places stay."""
    if character < "\x80":
        return ord(character)
    if character.isdecimal():  # a digit of any script, the full-width and the mathematical ones among them
        return ord("0") + unicodedata.decimal(character)
    category = unicodedata.category(character)
    if category == "Cf" or category.startswith("M"):
        # Joiners and directional marks, and what is drawn on the character before: an accent written apart, the
        # sign of a vowel, a selector of its form, the line under it, the key around it.
        return _GONE
    if category == "Zs":  # every space that is not a line end: no-break, thin, ideographic
        return ord(" ")
    form = unicodedata.decomposition(character)
    if form and (form.split(" ", 1)[0] if form.startswith("<") else "") in _READ_AS_THEIR_CHARACTER:
        whole = unicodedata.normalize("NFKC", character)
        character = whole if len(whole) == 1 else character
    if character in _DASH:
        return ord("-")
    return ord(_AS_ASCII.get(character, character))


def _as_read(text: str) -> tuple[str, list[int] | None]:
    """The copy the patterns read, and for each of its characters (and for its end) the place in ``text`` it came
    from: None when the two are the same length, which is nearly always."""
    folded = _LONG_VOWEL_MARK.sub("-", text.translate(_AsRead()))
    if "\x00" not in folded:
        return folded, None
    kept: list[str] = []
    places: list[int] = []
    at = 0
    for gone in _GONE_RUN.finditer(folded):
        kept.append(folded[at : gone.start()])
        places.extend(range(at, gone.start()))
        at = gone.end()
    kept.append(folded[at:])
    places.extend(range(at, len(folded) + 1))
    return _LONG_VOWEL_MARK.sub("-", "".join(kept)), places


def _at(text: str, index: int) -> str:
    """The character at ``index``, and nothing before the start or after the end."""
    return text[index] if 0 <= index < len(text) else ""


def _in_a_word(character: str) -> bool:
    return character.isalnum() or character == "_"


def _digit(character: str) -> bool:
    return len(character) == 1 and character in _DIGITS


# -- IBANs -----------------------------------------------------------------------------------------------------------

# How long an IBAN is in each country of the IBAN registry (ISO 13616, kept by SWIFT): release 99, December 2024.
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
        (28, "AL AZ BY CY DO GT HN HU LB NI PL SV"),
        (29, "BR EG PS QA UA"),
        (30, "JO KW MU YE"),
        (31, "MT SC"),
        (32, "LC"),
        (33, "RU"),
    )
    for country in countries.split()
}
# Where a run of letters and digits starts, or directly after the word IBAN.
_IBAN_START = re.compile(r"(?:(?<![^\W_])|(?<=[Ii][Bb][Aa][Nn]))[A-Za-z]{2}[0-9]{2}")
# After the country and the check digits: the rest of that country's length. Before any character there may be a
# space or two, a dash, or the end of a line.
_IBAN_REST = {
    length: re.compile(rf"(?:[ \n-]{{0,2}}[A-Za-z0-9]){{{length - 4}}}") for length in set(_IBAN_LENGTHS.values())
}
_BETWEEN_IBAN_CHARACTERS = str.maketrans("", "", " \n-")


def _ibans(text: str) -> Iterator[Span]:
    """IBANs: a country of the registry, two check digits, as many letters and digits as that country's IBANs have,
    and the checksum of ISO 7064 (mod 97-10). Unbroken, in groups with spaces or dashes, or over the end of a line,
    in either case.

    It starts where a run of letters and digits starts, or directly after the word IBAN, and ends with its country's
    length whatever follows: the checksum, which one text in ninety-seven passes, is the evidence.
    """
    after = 0
    for start in _IBAN_START.finditer(text):
        if start.start() < after:
            continue
        length = _IBAN_LENGTHS.get(start.group()[:2].upper())
        if length is None:
            continue
        rest = _IBAN_REST[length].match(text, start.end())
        if rest is not None and _is_iban((start.group() + rest.group()).translate(_BETWEEN_IBAN_CHARACTERS).upper()):
            after = rest.end()
            yield start.start(), after


def _is_iban(iban: str) -> bool:
    if not 2 <= int(iban[2:4]) <= 98:
        return False
    # The country and the check digits moved to the end, each letter as its number (A is 10): 1 modulo 97.
    moved = iban[4:] + iban[:4]
    return int("".join(str(int(character, 36)) for character in moved)) % 97 == 1


# -- Emails ----------------------------------------------------------------------------------------------------------

_LONGEST_LOCAL_PART = 64
# A run of letters, digits and . _ % + - ' (any script), an at sign, and a host of two labels or more whose last one
# is letters, or the ASCII form of an internationalized one (xn--). The run and the labels are taken whole and never
# given back (``++``, ``*+``), which keeps the work linear. No quoted local part ("a b"@...), no address literal
# (a@[192.0.2.1]) and no host without a dot.
_EMAIL = re.compile(
    r"(?<![\w.%+'-])(?P<local>[\w.%+'-]++)@"
    r"(?:[^\W_][\w-]*+\.)+"
    r"(?:[xX][nN]--[A-Za-z0-9-]*[A-Za-z0-9]|[^\W\d_]{2,}+)"
)


def _emails(text: str) -> Iterator[Span]:
    """Email addresses. One ends at its last label, whatever follows (an underscore, a dash, a digit), and starts at
    most 64 characters before its at sign, the most a local part has. An apostrophe is a part of one (o'brien@) and
    not its start, where it is a quotation mark."""
    for found in _EMAIL.finditer(text):
        start = max(found.start(), found.end("local") - _LONGEST_LOCAL_PART)
        while text[start] == "'" and start + 1 < found.end("local"):
            start += 1
        yield start, found.end()


# -- IP addresses ----------------------------------------------------------------------------------------------------

_LONGEST_V6 = 45  # 0000:0000:0000:0000:0000:ffff:255.255.255.255
_V6_RUN = re.compile(r"(?<![0-9A-Fa-f:.])[0-9A-Fa-f:.]{2,}")
_ZONE = re.compile(r"%[0-9A-Za-z_~-]{1,16}(?:\.[0-9A-Za-z_~-]{1,16}){0,3}")
_DOTTED = re.compile(r"(?<![0-9.])[0-9]+(?:\.[0-9]+)*")
_V4_LENGTH = range(7, 16)  # from 0.0.0.0 to 255.255.255.255


def _v6(text: str) -> Iterator[Span]:
    """IPv6 addresses, as ``ipaddress`` parses them (whether a text is an address; never which kind of address it
    is): compressed, with an IPv4 tail, with a zone. The brackets around one stay.

    A letter directly before or after one refuses it, unlike the other kinds: the names of a program have the same
    form (``fd::File``), and half a name under a mark helps nobody.
    """
    for run in _V6_RUN.finditer(text):
        start, end = run.span()
        if _in_a_word(text[end : end + 1]):
            continue
        if start and _in_a_word(text[start - 1]):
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
    """IPv4 addresses: four parts from 0 to 255 of three digits at most, that are not part of a longer dotted number
    (``1.2.3.4.5``) and do not follow a letter (``v1.2.3.4``). What follows one ends it."""
    for run in _DOTTED.finditer(text):
        start, end = run.span()
        if end - start not in _V4_LENGTH or (start and _in_a_word(text[start - 1])):
            continue
        parts = run.group().split(".")
        if len(parts) == 4 and all(len(part) <= 3 and int(part) <= 255 for part in parts):
            yield start, end


# -- Cards -----------------------------------------------------------------------------------------------------------

_CARD_DIGITS = range(13, 20)
_LONGEST_CARD = 19
_FIRST_GROUPS = 3  # every group of a card but its last has at least three digits
# Groups of digits with one space or one dash between them: 4111 1111 1111 1111, 4111-1111-1111-1111.
_GROUPS = re.compile(r"(?<![0-9])[0-9]+(?:[ -][0-9]+)*")
_BETWEEN_GROUPS = re.compile(r"[ -]")
_DOUBLED = str.maketrans(_DIGITS, "0246813579")  # a digit, and the sum of the digits of its double
_PHONE_FIRST = 8  # after a plus, the first eight digits are a phone number's
_LONGER_THAN_A_PHONE = 16  # and a number of fifteen digits at most is one


def _cards(text: str) -> Iterator[Span]:
    """Card numbers: 13 to 19 digits that pass the Luhn checksum and do not start with 0, unbroken or in groups.

    A card is some whole groups of a run: from the left the first group that starts one, and of the numbers that
    start there the longest. So an expiry date, a security code or an order number beside it does not hide it, and
    sixteen digits inside a longer unbroken number are no card. No card is made of the digits around a decimal
    point or of one digit repeated (sixteen zeros pass the checksum). After a plus, what could be a phone number is
    one: no card starts in its first eight digits, but for one of sixteen digits or more from the plus on.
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
        barred = 0  # how many groups hold the first digits of a phone number
        if first and text[first - 1] == "+":
            digits = 0
            while barred < len(groups) and digits < _PHONE_FIRST:
                digits += len(groups[barred])
                barred += 1
        at = 0
        while at < len(groups):
            least = _LONGER_THAN_A_PHONE if barred and at == 0 else _CARD_DIGITS.start
            end = None if at in skipped or 0 < at < barred else _card_ends(groups, at, skipped, least)
            if end is None:
                at += 1
            else:
                yield starts[at], starts[end - 1] + len(groups[end - 1])
                at = end


def _card_ends(groups: list[str], at: int, skipped: set[int], least: int) -> int | None:
    """The index after the last group of the longest card of ``least`` digits or more that starts with group ``at``,
    if one does."""
    if groups[at][0] == "0":
        return None
    digits = 0
    best = None
    for index in range(at, len(groups)):
        size = len(groups[index])
        digits += size
        if digits > _LONGEST_CARD or index in skipped:
            break
        if digits >= least and digits in _CARD_DIGITS and _is_card("".join(groups[at : index + 1])):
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


# -- Phones ----------------------------------------------------------------------------------------------------------

_PLUS_DIGITS = range(8, 16)
_WHOLE = 10  # a number with a plus that has this many digits can be whole
_FEWEST_NATIONAL = 9
_UNBROKEN = range(10, 13)
# +44 20 7946 0958, +1 (202) 555-0100, +1.202.555.0100, +49 30 / 1234567: a plus, then groups of digits with a
# space, a dash, a dot, a slash or a parenthesis between them.
_PLUS = re.compile(r"(?<![\w+])\+[0-9]+(?:(?: ?\(|\) ?| ?/ ?|[ .-])[0-9]+)*")
_JOINS = "./-"  # what joins two groups of digits into one thing: a date, a decimal number, the end of a number
# 020 7946 0958, (202) 555-0100, 030/1234567: groups of digits with one space or one dash between them. The first one
# may stand in parentheses, or before a slash when it starts with 0, as an area code is written.
_NATIONAL = re.compile(r"(?<!\w)(?:\([0-9]{1,5}\) ?|0[0-9]{1,5} ?/ ?)?[0-9]+(?:[ -][0-9]+)*")
_DIGIT_GROUP = re.compile(r"[0-9]+")
# A date as ISO 8601 writes it is no part of a phone number.
_DATE = re.compile(r"(?<![0-9])[12][0-9]{3}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])(?![0-9])")


def _with_a_plus(text: str) -> Iterator[Span]:
    """Phone numbers with a plus: 8 to 15 digits, in whole groups from the plus on.

    The plus says that a number starts, and nothing says where it ends, so it ends where something else starts: at
    the hour of a time (``+44 20 7946 0958 10:30``), and, once it has ten digits, at a group that a dot, a dash or a
    slash joins to the next (a date, a decimal number).
    """
    for run in _PLUS.finditer(text):
        end = digits = 0
        inside = False  # whether the group before is joined to this one
        for group in _DIGIT_GROUP.finditer(text, run.start(), run.end()):
            after = group.end()
            joins = after < run.end() and text[after : after + 2].lstrip()[:1] in _JOINS
            if digits + after - group.start() >= _PLUS_DIGITS.stop or (joins and not inside and digits >= _WHOLE):
                break
            if _at(text, after) == ":" and _digit(_at(text, after + 1)):
                break
            digits += after - group.start()
            end = after
            inside = joins
        if digits in _PLUS_DIGITS:
            yield run.start(), end


def _national(text: str) -> Iterator[Span]:
    """Phone numbers without a plus: two groups of digits or more with nine digits or more in all, with one space or
    one dash between groups. Or one unbroken number of 10 to 12 digits that starts with one 0, as most countries
    write a number from within the country.

    Nothing but its form says that such a number is one, and a run of digits that holds a number and more is taken
    whole: a number beside it cannot be told from a part of it. What belongs to something else is left out of the
    run first: a date, the hour of a time, the whole part of a decimal number, and the groups joined to a name
    (``ORD-2024-000123456``, ``#12345-678``).
    """
    for run in _NATIONAL.finditer(text):
        first, last = run.span()
        if last - first <= _FEWEST_NATIONAL:
            continue
        at = first
        for date in _DATE.finditer(text, first, last):
            yield from _number(text, at, date.start())
            at = date.end()
        yield from _number(text, at, last)


def _number(text: str, first: int, last: int) -> Iterator[Span]:
    """The phone number that the groups of ``text[first:last]`` are, without those that belong to something else."""
    groups = [group.span() for group in _DIGIT_GROUP.finditer(text, first, last)]
    if not groups:
        return
    low, high = 0, len(groups)
    start = first if text[first] == "(" else groups[0][0]
    before, earlier = _at(text, start - 1), _at(text, start - 2)
    if before == "#" or (before in ("-", "/") and _in_a_word(earlier)) or (before in (".", ":") and _digit(earlier)):
        # The first group is the end of a name, of a decimal number or of a time, and so is every group a dash joins
        # to it.
        low = 1
        while low < high and text[groups[low][0] - 1] == "-":
            low += 1
    after = groups[-1][1]
    if _at(text, after) in (".", ",", ":") and _digit(_at(text, after + 1)):
        # The last group is the whole part of a decimal number or the hour of a time.
        high -= 1
        while high > low and text[groups[high][0] - 1] == "-":
            high -= 1
    kept = groups[low:high]
    if len(kept) == 1:
        since, to = kept[0]
        if to - since not in _UNBROKEN or text[since] != "0" or text[since + 1] == "0":
            return
    elif sum(to - since for since, to in kept) < _FEWEST_NATIONAL:
        return
    yield (start if low == 0 else kept[0][0]), kept[-1][1]


_PASSES: tuple[tuple[Kind, Finder], ...] = (
    (Kind.IBAN, _ibans),
    (Kind.EMAIL, _emails),
    (Kind.IP, _v6),
    (Kind.IP, _v4),
    (Kind.CARD, _cards),
    (Kind.PHONE, _with_a_plus),
    (Kind.PHONE, _national),
)
