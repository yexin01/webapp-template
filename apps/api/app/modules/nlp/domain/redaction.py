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
not refused for it. What is taken off a run of digits because it has the form of something else (the hour of a time,
the minutes before a number) can make a match shorter, and is never the reason that there is none: where the rest
is no match and the whole run is one, the whole run is taken. A date as ISO 8601 writes it is the one form that is
never a part of a number. Standard library and kernel only.
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import accumulate

from app.kernel.text import visible


class RedactionKind(StrEnum):
    """What can be taken out, in the order in which the kinds look at a text."""

    IBAN = "iban"
    EMAIL = "email"
    IP = "ip"
    CARD = "card"
    PHONE = "phone"


ALL_KINDS: tuple[RedactionKind, ...] = tuple(RedactionKind)


@dataclass(frozen=True)
class Redacted:
    """A text with ``[iban]``, ``[email]``, ``[ip]``, ``[card]`` or ``[phone]`` where a match stood, and how many of
    each kind were replaced: every kind is in ``counts``, with 0 for one not asked for or not found."""

    text: str
    counts: Mapping[RedactionKind, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


Span = tuple[int, int]
Finder = Callable[[str], Iterator[Span]]

_DIGITS = "0123456789"


def redact(text: str, kinds: Collection[RedactionKind] = ALL_KINDS) -> Redacted:
    """``text`` without the matches of ``kinds``, and their counts.

    The text is first cleaned of the characters that hide or reorder text (the kernel's ``visible``), and comes back
    without them. The few the kernel keeps, because a script or an emoji needs them, stay where nothing is taken out.

    A kind that is not asked for leaves nothing in clear that another kind asked for would take: a number that is a
    phone number after a plus when phone numbers are looked for is a card number when they are not.
    """
    text = visible(text)
    read, places = _as_read(text)
    phones = RedactionKind.PHONE in kinds
    claimed: list[tuple[int, int, RedactionKind]] = []
    for kind, find in _PASSES:
        if kind not in kinds:
            continue
        if phones:
            find = _BESIDE_PHONES.get(find, find)
        found: list[tuple[int, int, RedactionKind]] = []
        at = 0
        for start, end, _ in (*claimed, (len(read), len(read), kind)):
            if start > at:  # what the kinds before left, as a text of its own: a claimed match is a wall
                found += [(at + first, at + last, kind) for first, last in find(read[at:start])]
            at = end
        if found:
            claimed = sorted(claimed + found)
    counts = dict.fromkeys(RedactionKind, 0)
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
    """Whether ``character`` is one that the name of a program or an order number is written with. The letters of
    other scripts are not: a text written without spaces between its words (Chinese, Japanese, Korean) has a letter
    directly before a number and directly after it."""
    return character.isascii() and (character.isalnum() or character == "_")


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
# Where a run of ASCII letters and digits starts, or directly after the word IBAN.
_IBAN_START = re.compile(r"(?:(?<![A-Za-z0-9])|(?<=[Ii][Bb][Aa][Nn]))[A-Za-z]{2}[0-9]{2}")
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

    It starts where a run of ASCII letters and digits starts, or directly after the word IBAN, and ends with its
    country's length whatever follows: the checksum, which one text in ninety-seven passes, is the evidence.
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
    not its start, where it is a quotation mark.

    A local part has no space in it. So of a number written in groups directly before an at sign
    (``020 7946 0958@example.com``) the last group is the address's, and the groups before it are left to the kinds
    that look after this one, which do not see a number in them."""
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

    An ASCII letter directly before or after one refuses it, unlike the other kinds: the names of a program have
    the same form (``fd::File``), and half a name under a mark helps nobody.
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
    (``1.2.3.4.5``) and do not follow an ASCII letter (``v1.2.3.4``). What follows one ends it."""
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


def _cards(text: str, phones: Sequence[Span] = ()) -> Iterator[Span]:
    """Card numbers: 13 to 19 digits that pass the Luhn checksum and do not start with 0, unbroken or in groups.

    A card is some whole groups of a run: from the left the first group that starts one, and of the numbers that
    start there the longest. So an expiry date, a security code or an order number beside it does not hide it, and
    sixteen digits inside a longer unbroken number are no card. No card is one digit repeated (sixteen zeros pass
    the checksum).

    What stands before or after the run changes nothing, with one exception: one unbroken number directly after a
    digit and a point is the fraction of a decimal number (``0.4111111111111111``), and a fraction printed in full
    passes the checksum one time in ten.

    ``phones`` are the phone numbers that will be taken after this pass (``_cards_beside_phones``), in their order.
    """
    phone_starts = [start for start, _ in phones]
    for run in _GROUPS.finditer(text):
        first, last = run.span()
        if last - first < _CARD_DIGITS.start:
            continue
        groups = _BETWEEN_GROUPS.split(run.group())
        if len(groups) == 1 and first >= 2 and text[first - 1] == "." and text[first - 2] in _DIGITS:
            continue
        starts = list(accumulate((len(group) + 1 for group in groups), initial=first))
        at = 0
        while at < len(groups):
            end = _card_ends(groups, at)
            if end is None:
                at += 1
                continue
            start, stop = starts[at], starts[end - 1] + len(groups[end - 1])
            phone = bisect_right(phone_starts, start) - 1
            if phone >= 0 and phones[phone][1] > start:  # it starts inside a phone number
                ends = phones[phone][1]
                if ends >= stop or _card_starts_later(groups, starts, at, ends):
                    at += 1
                    continue
            yield start, stop
            at = end


def _cards_beside_phones(text: str) -> Iterator[Span]:
    """Card numbers where phone numbers are looked for after them.

    A plus says that a phone number starts, so what the phone finder takes from a plus on is left to it
    (``_with_a_plus`` itself is asked, so that the two cannot disagree): fifteen digits that pass the checksum are a
    phone number after a plus. A number that reaches past what the phone finder takes is a card
    (``+1 4111 1111 1111 1111``: seventeen digits are no phone number), and of several such numbers the one that
    starts last: a phone number and a card side by side are each whole, though the last groups of the one pass the
    checksum with the first groups of the other one time in ten.

    Without phone numbers among the kinds a plus changes nothing (``redact``): nobody would take what is left.
    """
    return _cards(text, list(_with_a_plus(text)))


def _card_starts_later(groups: list[str], starts: list[int], at: int, phone_ends: int) -> bool:
    """Whether a card that reaches past the phone number that ends at ``phone_ends`` starts after group ``at``: in
    that number, or directly after it."""
    for index in range(at + 1, len(groups)):
        end = _card_ends(groups, index)
        if end is not None and starts[end - 1] + len(groups[end - 1]) > phone_ends:
            return True
        if starts[index] >= phone_ends:
            break
    return False


def _card_ends(groups: list[str], at: int) -> int | None:
    """The index after the last group of the longest card that starts with group ``at``, if one does."""
    if groups[at][0] == "0":
        return None
    digits = 0
    best = None
    for index in range(at, len(groups)):
        size = len(groups[index])
        digits += size
        if digits > _LONGEST_CARD:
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


# -- Phones ----------------------------------------------------------------------------------------------------------

_PLUS_DIGITS = range(8, 16)
_WHOLE = 10  # a number with a plus that has this many digits can be whole
_FEWEST_NATIONAL = 9
_UNBROKEN = range(10, 13)
# +44 20 7946 0958, +1 (202) 555-0100, +1.202.555.0100, +49 30 / 1234567: a plus, then groups of digits with a
# space, a dash, a dot, a slash or a parenthesis between them. Not the plus of a sum, directly after a digit.
_PLUS = re.compile(r"(?<![0-9])\+[0-9]+(?:(?: ?\(|\) ?| ?/ ?|[ .-])[0-9]+)*")
# 020 7946 0958, (202) 555-0100, 030/1234567: groups of digits with one space or one dash between them. The first one
# may stand in parentheses, or before a slash when it starts with 0, as an area code is written. A run starts where
# digits start, and at an opening parenthesis whatever stands before it (1(202) 555-0100).
_NATIONAL = re.compile(r"(?:(?<![0-9])|(?=\())(?:\([0-9]{1,5}\) ?|0[0-9]{1,5} ?/ ?)?[0-9]+(?:[ -][0-9]+)*")
_SLASH_AHEAD = re.compile(r" ?/ ?[0-9]")
_DIGIT_GROUP = re.compile(r"[0-9]+")
# A date as ISO 8601 writes it is no part of a phone number.
_DATE = re.compile(r"(?<![0-9])[12][0-9]{3}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])(?![0-9])")
# A date with its year, as it stands after a number: 25.12.2026, 12/25/2026, 2026-12-25.
_DATE_AHEAD = re.compile(
    r"(?:(?:19|20)[0-9]{2}([./-])[0-9]{1,2}\1[0-9]{1,2}|[0-9]{1,2}([./-])[0-9]{1,2}\2(?:19|20)[0-9]{2})(?![0-9])"
)
# The forms of a time, 10:30 and 10:30:00. An hour has one or two digits and is 23 at most, and two digits follow
# its colon. Minutes and seconds are two digits after an hour and a colon, or after an hour, minutes and a colon;
# the hour starts a word of its own, or follows the T of a timestamp.
_LAST_HOUR = 23
_MINUTES_AHEAD = re.compile(r":[0-5][0-9](?![0-9])")
_CLOCK_BEHIND = re.compile(r"(?:(?<![0-9A-Za-z_.:])|(?<=[0-9]T))(?:[01]?[0-9]|2[0-3])(?::[0-5][0-9])?:\Z")
_LONGEST_CLOCK = len("10:30:")


def _with_a_plus(text: str) -> Iterator[Span]:
    """Phone numbers with a plus: 8 to 15 digits, in whole groups from the plus on. A plus directly after a digit
    is the plus of a sum (``1+2025550100``); after anything else it starts a number (``Tel+44 20 7946 0958``).

    The plus says that a number starts, and nothing says where it ends, so it ends where something else starts: at
    the time after it (``+44 20 7946 0958 10:30``), at the group that would make it longer than fifteen digits, and,
    once it has ten digits, at a date with its year (``+44 20 7946 0958 25.12.2026``).
    """
    for run in _PLUS.finditer(text):
        groups = [group.span() for group in _DIGIT_GROUP.finditer(text, run.start(), run.end())]
        before = _before_the_time(text, groups)
        end = _plus_ends(text, groups[:before])
        if end is None and before < len(groups):
            end = _plus_ends(text, groups)
        if end is not None:
            yield run.start(), end


def _plus_ends(text: str, groups: list[Span]) -> int | None:
    """Where the number of ``groups`` after a plus ends, when it is one."""
    digits = 0
    end = None
    for since, to in groups:
        if digits + to - since >= _PLUS_DIGITS.stop:
            break
        if digits >= _WHOLE and text[since - 1] == " " and _DATE_AHEAD.match(text, since):
            break
        digits += to - since
        end = to
    return end if digits in _PLUS_DIGITS else None


def _national(text: str) -> Iterator[Span]:
    """Phone numbers without a plus: two groups of digits or more with nine digits or more in all, with one space or
    one dash between groups. Or one unbroken number of 10 to 12 digits that starts with one 0, as most countries
    write a number from within the country.

    Nothing but its form says that such a number is one, and a run of digits that holds a number and more is taken
    whole: a number beside it cannot be told from a part of it. A comma or a point after it ends it, whatever
    follows (a row of a table has its numbers between commas). What has the form of something else is left out of
    the run: a date as ISO 8601 writes it, the time after the number (``020 7946 0958 10:30``) and the minutes of
    the time before it (``10:30 020 7946 0958``). And a run without a space that is joined to what stands before it
    is left alone, as the end of a name (``ORD-2024-000123456``, ``#12345-678901``, ``SKU12345-678901``) or the
    fraction of a decimal number (``0.0123456789``). With a space in it, such a run is a number after a label
    (``T-020 7946 0958``, ``Tel020 7946 0958``).

    Not found, by this design: an unbroken number that does not start with one 0 (``2025550100``); groups with
    points between them and no plus (``202.555.0100``); a number joined to a word before it without a space in it
    (``cell-202-555-0100``, ``Fax/07700900123``); and the last group of a number when it has the form of an hour
    before a colon and two digits and the groups before it are a number without it (``01 23 45 67 89 18:30`` keeps
    its ``18``, as ``020 7946 0958 10:30`` keeps its ``10``).

    Taken for a number, though it may be none: an amount of nine digits or more written with spaces
    (``123 456 789,50``), a row of numbers (``12 13 14 15 16``), a name with numbers that goes on after a space
    (``#12345-678 2 items``), and a date and a time written with spaces (``2024 12 31 23:59``). The form does not
    tell them from a number, and a number left in clear costs more than a mark too many.
    """
    at = 0
    while (run := _NATIONAL.search(text, at)) is not None:
        first, last = run.span()
        found: list[Span] = []
        rest = _NATIONAL.search(text, first + 2) if _starts_with_minutes(text, first, last) else None
        if rest is not None:  # what follows the minutes is a run of its own
            found, at = _of_the_run(text, *rest.span())
        if not found:
            found, at = _of_the_run(text, first, last)
        yield from found


def _of_the_run(text: str, first: int, last: int) -> tuple[list[Span], int]:
    """The phone numbers of the run ``text[first:last]``, and where the next run is looked for.

    A run ends before a slash. When its last group is an area code before one (``34 030/1234567``), a number starts
    there: it is a run of its own when the groups before it are a number (``020 7946 0958 030/1234567``), and a part
    of this run when they are not.
    """
    code = _area_code_at_the_end(text, first, last)
    if code is not None:
        found = list(_numbers(text, first, code[0]))
        if found:
            return found, code[0]
        last = code[1]
    return list(_numbers(text, first, last)), last


def _area_code_at_the_end(text: str, first: int, last: int) -> Span | None:
    """The run that starts with the last group of ``text[first:last]``, when that group is an area code before a
    slash, other groups stand before it, and the run is a number."""
    if not _SLASH_AHEAD.match(text, last):
        return None
    start = last
    while start > first and text[start - 1] in _DIGITS:
        start -= 1
    run = _NATIONAL.match(text, start) if start > first else None
    if run is None or run.end() <= last or next(_numbers(text, *run.span()), None) is None:
        return None
    return run.span()


def _numbers(text: str, first: int, last: int) -> Iterator[Span]:
    """The phone numbers of the run ``text[first:last]``: one, or one on each side of a date."""
    if last - first <= _FEWEST_NATIONAL:
        return
    at = first
    for date in _DATE.finditer(text, first, last):
        yield from _number(text, at, date.start())
        at = date.end()
    yield from _number(text, at, last)


def _number(text: str, first: int, last: int) -> Iterator[Span]:
    """The phone number that the groups of ``text[first:last]`` are, without those that belong to a time."""
    groups = [group.span() for group in _DIGIT_GROUP.finditer(text, first, last)]
    if not groups:
        return
    start = first if text[first] == "(" else groups[0][0]
    kept = groups[: _before_the_time(text, groups)]
    if start == groups[0][0] and " " not in text[start : (kept or groups)[-1][1]]:
        before, earlier = _at(text, start - 1), _at(text, start - 2)
        if (
            before == "#"
            or _in_a_word(before)
            or (before in ("-", "/") and _in_a_word(earlier))
            or (before == "." and _digit(earlier))
        ):
            # The end of a name or of a decimal number, which has no space in it. With one, the run is a number
            # after a label (``T-020 7946 0958``) or after the number of a list item (``1.020 7946 0958``).
            return
    if _is_number(text, kept):
        yield start, kept[-1][1]
    elif len(kept) < len(groups) and _is_number(text, groups):
        yield start, groups[-1][1]


def _is_number(text: str, groups: list[Span]) -> bool:
    """Whether ``groups`` have the form of a phone number without a plus."""
    if len(groups) == 1:
        since, to = groups[0]
        return to - since in _UNBROKEN and text[since] == "0" and text[since + 1] != "0"
    return sum(to - since for since, to in groups) >= _FEWEST_NATIONAL


def _before_the_time(text: str, groups: list[Span]) -> int:
    """How many of ``groups`` stand before the time that ends the run: all of them when none does.

    The last group is the hour of a time when it has the form of one and a colon and two digits follow it. The
    hours that a dash joins to it are of the same time (``9-10:30``). A time stands apart from the number, after a
    space: an hour joined to the number by anything else is a group of the number.
    """
    last = len(groups) - 1
    if last < 0 or not (_is_hour(text, groups[last]) and _MINUTES_AHEAD.match(text, groups[last][1])):
        return len(groups)
    while last and text[groups[last][0] - 1] == "-" and _is_hour(text, groups[last - 1]):
        last -= 1
    return last if last == 0 or text[groups[last][0] - 1] == " " else len(groups)


def _is_hour(text: str, group: Span) -> bool:
    since, to = group
    return to - since <= 2 and int(text[since:to]) <= _LAST_HOUR


def _starts_with_minutes(text: str, first: int, last: int) -> bool:
    """Whether the run ``text[first:last]`` goes on after a first group that is the minutes or the seconds of the
    time that stands directly before it."""
    if last - first < 4 or text[first] not in "012345" or _digit(text[first + 2]) or text[first + 1] not in _DIGITS:
        return False
    return _CLOCK_BEHIND.search(text, max(0, first - _LONGEST_CLOCK), first) is not None


_PASSES: tuple[tuple[RedactionKind, Finder], ...] = (
    (RedactionKind.IBAN, _ibans),
    (RedactionKind.EMAIL, _emails),
    (RedactionKind.IP, _v6),
    (RedactionKind.IP, _v4),
    (RedactionKind.CARD, _cards),
    (RedactionKind.PHONE, _with_a_plus),
    (RedactionKind.PHONE, _national),
)
# The finder that stands in for another when phone numbers are among the kinds asked for.
_BESIDE_PHONES: dict[Finder, Finder] = {_cards: _cards_beside_phones}
