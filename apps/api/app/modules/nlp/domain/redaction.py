"""Taking what identifies a person out of a text (TXT-05): IBANs, email addresses, IP addresses, card numbers and
phone numbers, each replaced by a mark that names its kind. Patterns, and a checksum where the kind has one. No
model, so it can run before a text leaves the process.

It finds what has a form. It does not find a name, a street, a date of birth or a number written in words, and a
phone number is a guess by its form: no numbering plan is checked.

Four rules hold for every kind.

The patterns read the text as a person reads it, not as it is stored (``_as_read``): without the characters that
show nothing and the marks drawn on a character, with the digits of every script, the full-width forms and the
mathematical alphabets as ASCII, and with every dash and every space as the plain one. The answer is made of the text
itself: a mark replaces all that its match covered there, the hidden characters inside it included.

A kind looks only at what the kinds before it left (``_PASSES``), each piece on its own, so a match never overlaps
another and a number is not lost because another kind took a part of the run it stands in. The more a form proves,
the earlier its kind looks. A full stop of Chinese or Japanese may end a sentence or be a point of what stands before
it. So an IP address, a card and a phone number are looked for with it read both ways, and an email address with it
read as is decided for it and as that end: what any reading finds is marked (``_in_each``).

Every pattern starts only where a run of its characters starts, and what it tries from there is bounded, so the work
grows with the length of the text and no faster. Where something else follows a match, the match ends there: it is
not refused for it. What is taken off a run of digits because it has the form of something else (the hour of a time,
the minutes before a number) can make a match shorter, and is never the reason that there is none: where the rest
is no match and the whole run is one, the whole run is taken. A date as ISO 8601 writes it is the one form that is
never a part of a phone number.

Nothing of a card or of a phone number is left because a number stands beside it, though that number passes the
checksum with a part of it: every number that passes is a card, and those that share digits are one mark (``_cards``).
Nor because a name or an address is joined to it: what an address mark leaves of a card or of an IPv6 address it cut,
or any mark of a phone number, is marked too (``_left_of_cut_cards``, ``_left_of_cut_v6``, ``_left_of_cut_numbers``).
Standard library and kernel only.
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from bisect import bisect_left, bisect_right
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
Claim = tuple[int, int, RedactionKind]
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
    read, either = _full_stops(text, read, places)
    # A text with a stop of Chinese or Japanese is read in two ways, and one without has one reading. A number is looked
    # for with each stop as the mark that ends what stands before it and as a point, anything else with each as it was
    # decided and as that mark.
    stops = _STOP in either
    numbers = (either, either.replace(_STOP, ".")) if stops else (either,)
    others = (read, either) if stops else (read,)
    phones = RedactionKind.PHONE in kinds
    claimed: list[Claim] = []
    for kind, find in _PASSES:
        if kind not in kinds:
            continue
        if phones:
            find = _BESIDE_PHONES.get(find, find)
        copies = numbers if kind in _NUMBERS else others
        found = [(first, last, kind) for first, last in _in_each(copies, claimed, find)]
        if found:
            claimed = sorted(claimed + found)
        if find is _v6:  # before the cards and the phone numbers, which would take what is left of one for theirs
            claimed = sorted(claimed + list(_left_of_cut_v6(numbers, claimed)))
        if kind is RedactionKind.CARD:  # before the phone numbers, which would take what is left of a card for one
            claimed = sorted(claimed + list(_left_of_cut_cards(numbers, claimed, find)))
    if phones:
        claimed = sorted(claimed + list(_left_of_cut_numbers(numbers, claimed)))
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


def _in_what_is_left(text: str, claimed: Sequence[Claim], find: Finder) -> Iterator[Span]:
    """What ``find`` finds in the pieces of ``text`` that no claim covers, each piece as a text of its own: a claimed
    match is a wall."""
    at = 0
    for start, end in [(start, end) for start, end, _ in claimed] + [(len(text), len(text))]:
        if start > at:
            yield from ((at + first, at + last) for first, last in find(text[at:start]))
        at = end


def _in_each(copies: Sequence[str], claimed: Sequence[Claim], find: Finder) -> list[Span]:
    """What ``find`` finds in what is left of each of ``copies``, which are readings of one text: matches that overlap
    are one."""
    return _joined(sorted(span for copy in copies for span in _in_what_is_left(copy, claimed, find)))


def _left_of_cut_v6(copies: Sequence[str], claimed: Sequence[Claim]) -> Iterator[Claim]:
    """Marks for what an email address or an IBAN left of an IPv6 address that it took a part of. An address written out
    in full is none without its last group, which a name joined to it takes
    (``2001:db8:1:2:3:4:5:6-ada@example.com``)."""
    if all(kind is RedactionKind.IP for _, _, kind in claimed):
        return
    starts = [start for start, _, _ in claimed]
    for first, last in _in_each(copies, (), _v6):
        gaps, over = _across(claimed, starts, first, last)
        if any(kind is not RedactionKind.IP for _, _, kind in over):
            yield from _marks_on(copies[0], gaps, RedactionKind.IP)


def _left_of_cut_cards(copies: Sequence[str], claimed: Sequence[Claim], find: Finder) -> Iterator[Claim]:
    """Marks for what an address or an IBAN left of a card number it took a part of: a name joined to the card's last
    group by a dash or a point makes that group a part of an email address (``4111 1111 1111 1111-ada@example.com``).
    The cards that the text has once its IBANs are out are looked for, and what of one that an email or IP address cuts
    stands under no mark gets one of its own; so does the rest of a card that an IBAN ends inside (``_past_ibans``).
    ``find`` is the finder of the cards, and ``copies`` the readings of the text.
    """
    text = copies[0]  # the digits are at the same places in every reading
    ibans = [claim for claim in claimed if claim[2] is RedactionKind.IBAN]
    starts = [start for start, _, _ in claimed]
    cut = [
        (first, last)
        for first, last in _in_each(copies, ibans, find)
        if any(kind in _ADDRESSES for _, _, kind in _across(claimed, starts, first, last)[1])
    ]
    for first, last in _joined(sorted(cut + list(_past_ibans(text, ibans)))):
        yield from _marks_on(text, _across(claimed, starts, first, last)[0], RedactionKind.CARD)


def _past_ibans(text: str, ibans: Sequence[Claim]) -> Iterator[Span]:
    """From the end of an IBAN to the end of a card that it ends inside: a country, two digits and a card's first
    groups can pass an IBAN's checksum by chance (``DE80 3704 0044 4111 1111 1111 1111``). A card written as one is
    printed, and nothing else: an IBAN is followed by numbers too."""
    for start, end, _ in ibans:
        furthest = end
        for group in _DIGIT_GROUP.finditer(text, start + 4, end):
            if (run := _GROUPS.match(text, group.start(), end + _PAST_AN_IBAN)) is None:
                continue  # the digits after the country are a part of a longer group
            groups = _BETWEEN_GROUPS.split(run.group())
            for after in _card_ends(groups, 0):
                stop = run.start() + len(" ".join(groups[:after]))
                if stop > furthest and _written_as_a_card(text[run.start() : stop]):
                    furthest = stop
        if furthest > end:
            yield end, furthest


def _left_of_cut_numbers(copies: Sequence[str], claimed: Sequence[Claim]) -> Iterator[Claim]:
    """Marks for what other marks left of phone numbers they took a part of.

    A card can end or start inside a phone number beside it (the checksum passes one time in ten), and an email address
    can take the last group of a number that a name is joined to (``+1 202 555 0100-ada@example.com``). So the phone
    numbers that the text has once its IBANs are out are looked for, and what of one that another mark cuts stands
    under no mark gets one of its own. Four digits at most beside a card written as cards are stay: a security code, an
    expiry date, a year, the code of a country. Not ones that start with 0 before the card, as an area code does.
    """
    text = copies[0]
    ibans = [claim for claim in claimed if claim[2] is RedactionKind.IBAN]
    numbers = _joined(sorted(span for find in (_with_a_plus, _national) for span in _in_each(copies, ibans, find)))
    starts = [start for start, _, _ in claimed]
    for first, last in numbers:
        gaps, over = _across(claimed, starts, first, last)
        cutting = [claim for claim in over if claim[2] is not RedactionKind.PHONE]
        if not cutting:
            continue
        cards = [start for start, _, kind in cutting if kind is RedactionKind.CARD]
        last_card = cards[-1] if cards else first  # where the last card among them starts
        codes = (
            all(kind is RedactionKind.CARD and _written_as_a_card(text[start:end]) for start, end, kind in cutting)
            and sum(_digit(c) for since, to in gaps for c in text[since:to]) <= 4
            and not any(to <= last_card and text[since:to].startswith("0") for since, to in gaps)
        )
        if not codes:
            yield from _marks_on(text, gaps, RedactionKind.PHONE)


def _across(claimed: Sequence[Claim], starts: list[int], first: int, last: int) -> tuple[list[Span], list[Claim]]:
    """The parts of ``first`` to ``last`` that no claim covers, and the claims that overlap it. ``starts`` are those
    of ``claimed``, which are in order."""
    gaps: list[Span] = []
    over: list[Claim] = []
    at = first
    index = max(bisect_right(starts, first) - 1, 0)
    while index < len(claimed) and claimed[index][0] < last:
        start, end, _ = claimed[index]
        if end > first:
            over.append(claimed[index])
            gaps.append((at, start))
            at = max(at, end)
        index += 1
    gaps.append((at, last))
    return gaps, over


def _marks_on(text: str, gaps: Sequence[Span], kind: RedactionKind) -> Iterator[Claim]:
    """A mark of ``kind`` on each of ``gaps`` that holds a letter or a digit (what a number has of them are digits, an
    IPv6 address has letters too), without the space, dash, point or slash that joined it to what was cut off."""
    for since, to in gaps:
        piece = text[since:to]
        if any(map(str.isalnum, piece)):
            start = since + len(piece) - len(piece.lstrip(" -/." + _STOP))
            yield start, since + len(piece.rstrip(" -/." + _STOP)), kind


def _joined(spans: Sequence[Span]) -> list[Span]:
    """``spans``, in the order of their starts, with those that overlap made one."""
    joined: list[Span] = []
    for start, end in spans:
        if joined and start < joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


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
# The full stops of Chinese and Japanese: the ideographic one, the full-width point and the half-width form. For an
# email address one is read as the point that a host name may be written with, and where it is none, as the comma it is
# told from: a mark that ends what stands before it. An email address is looked for in that reading and with each as
# such a mark (``_STOP``), and a number with each as such a mark and as a point.
_FULL_STOPS = re.compile("[\u3002\uff0e\uff61]")
_NO_POINT = "\u3001"
_STOP = "\u3002"  # each of them, in the copy of the text where every one is a mark that ends what stands before it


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


def _full_stops(text: str, read: str, places: list[int] | None) -> tuple[str, str]:
    """``read``, the copy of ``text``, with each full stop of Chinese or Japanese that ends a sentence read as one
    again, and the same copy with every one of them as ``_STOP``.

    Such a stop is a point where an ASCII letter follows it, and after an at sign while the host has no point yet, where
    a letter of any script follows (``用户@例子。中国``). The full-width one is a point before a digit too. The copy has
    none of the characters that show nothing, so none of them decides.
    """
    made = list(read)
    either = list(read)
    for stop in _FULL_STOPS.finditer(text):
        index = stop.start() if places is None else bisect_left(places, stop.start())
        either[index] = _STOP
        after = _at(made, index + 1)
        if _letter(after) or (stop.group() == "\uff0e" and _digit(after)):
            continue
        if after.isalpha() and _after_an_at_sign(made, index):
            continue
        made[index] = _NO_POINT
    return "".join(made), "".join(either)


def _after_an_at_sign(read: Sequence[str], index: int) -> bool:
    """Whether the characters before ``index`` are the start of a host, after its at sign and with no point yet. The
    walk back stops at the stop before, so that a text of them is walked once."""
    at = index - 1
    while at >= 0 and (read[at].isalnum() or read[at] in "-_"):
        at -= 1
    return at >= 0 and read[at] == "@"


def _at(text: Sequence[str], index: int) -> str:
    """The character at ``index``, and nothing before the start or after the end."""
    return text[index] if 0 <= index < len(text) else ""


def _in_a_word(character: str) -> bool:
    """Whether ``character`` is one that the name of a program or an order number is written with. The letters of
    other scripts are not: a text written without spaces between its words (Chinese, Japanese, Korean) has a letter
    directly before a number and directly after it."""
    return character.isascii() and (character.isalnum() or character == "_")


def _digit(character: str) -> bool:
    return len(character) == 1 and character in _DIGITS


def _letter(character: str) -> bool:
    return character.isascii() and character.isalpha()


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
    country's length whatever follows: the checksum, which one text in ninety-seven passes, is the evidence. Every
    start is tried, and IBANs that overlap are one mark, so that one that passes by chance takes nothing from another.
    """
    found: list[Span] = []
    for start in _IBAN_START.finditer(text):
        length = _IBAN_LENGTHS.get(start.group()[:2].upper())
        if length is None:
            continue
        rest = _IBAN_REST[length].match(text, start.end())
        if rest is not None and _is_iban((start.group() + rest.group()).translate(_BETWEEN_IBAN_CHARACTERS).upper()):
            found.append((start.start(), rest.end()))
    yield from _joined(found)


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
_ADDRESS = (
    r"(?P<local>[\w.%+'-]++)@"
    r"(?:[^\W_][\w-]*+\.)+"
    r"(?:[xX][nN]--[A-Za-z0-9-]*[A-Za-z0-9]|[^\W\d_]{2,}+)"
)
_EMAIL = re.compile(r"(?<![\w.%+'-])" + _ADDRESS)
# And one that starts directly where another ends, in the run of its host (``ada@example.com-bob@example.com``).
_NEXT_EMAIL = re.compile(_ADDRESS)
# A host after its at sign, with its last label, which may go on in another script.
_HOST = re.compile(r"(?:[^\W_][\w-]*+\.)+(?P<last>[^\W_][\w-]*+)")
_LETTERS = re.compile(r"[^\W\d_]*+")
_XN = re.compile(r"[xX][nN]--[A-Za-z0-9-]*[A-Za-z0-9]")
_NUMBER = re.compile(r"[0-9-]+")
# The scripts written without a space between words, and Korean, whose particles are written against a word: Thai, Lao,
# Myanmar, Khmer, Hangul, the kana, Bopomofo and the ideographs.
_UNSPACED = (
    "\u0e00-\u0eff\u1000-\u109f\u1100-\u11ff\u1780-\u17ff\u3005-\u3007\u3040-\u30ff\u3100-\u318f\u31a0-\u31ff"
    "\u3400-\u4dbf\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\U00020000-\U0003ffff"
)
_SCRIPTS_MEET = re.compile(f"(?<=[{_UNSPACED}])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[{_UNSPACED}])")
_IN_AN_UNSPACED_SCRIPT = re.compile(f"[{_UNSPACED}]")


def _emails(text: str) -> Iterator[Span]:
    """Email addresses. One ends at its last label, whatever follows (an underscore, a dash, a digit), and starts at
    most 64 characters before its at sign, the most a local part has. An apostrophe is a part of one (o'brien@) and
    not its start, where it is a quotation mark.

    In a text written without spaces (Chinese, Japanese, Thai, or Korean with its particles) the words around an
    address are in the run of its characters: it ends where its host is whole (``_host_ends``), and starts where its
    local part does (``_local_start``). One written all in such a script is found.

    A local part has no space in it. Where it is a number, the groups of digits before it are one with it
    (``020 7946 0958@example.com``): the number is one, and part of it is not left in the text."""
    at = 0
    for end in (*_host_ends(text), len(text)):
        yield from ((at + first, at + last) for first, last in _addresses(text[at:end]))
        at = end


def _host_ends(text: str) -> Iterator[int]:
    """Where an address ends because another script goes on in the last label of its host (``ada@example.comまで``):
    where a point and a whole last label stand before the change of script, and no further ``.label`` follows.
    Elsewhere the script is a part of the host (``user@abc中文.com``)."""
    at = text.find("@")
    while at >= 0:
        if (host := _HOST.match(text, at + 1)) is not None:
            label = host.start("last")
            letters = _LETTERS.match(text, label)
            for meet in _SCRIPTS_MEET.finditer(text, label, host.end()):
                end = meet.start()
                whole = letters is not None and label + 2 <= end <= letters.end()
                if whole or _XN.fullmatch(text, label, end):
                    yield end
                    break
                if letters is not None and end > letters.end():
                    break
        at = text.find("@", at + 1)


def _addresses(text: str) -> Iterator[Span]:
    after = 0
    found = _EMAIL.search(text)
    marks = "'"  # what a local part does not start with
    while found is not None:
        local_end = found.end("local")
        start = max(_local_start(text, found.start(), local_end), local_end - _LONGEST_LOCAL_PART)
        while text[start] in marks and start + 1 < local_end:
            start += 1
        if _NUMBER.fullmatch(text, start, local_end):
            while start - after >= 2 and text[start - 1] in " -" and _digit(text[start - 2]):
                start -= 1
                while start > after and _digit(text[start - 1]):
                    start -= 1
        after = found.end()
        yield start, after
        found, marks = _NEXT_EMAIL.match(text, after), "'-._%+"  # joined to the last by one of these
        if found is None:
            found, marks = _EMAIL.search(text, after), "'"


def _local_start(text: str, start: int, end: int) -> int:
    """Where the local part starts in ``text[start:end]``, the run of its characters before an at sign. Where ASCII
    meets a script written without spaces, what stands before is the sentence around it: the local part is what follows
    the last such place. A run that ends in that script has the ASCII before it too (``zhang张伟@``)."""
    meets = [meet.start() for meet in _SCRIPTS_MEET.finditer(text, start + 1, end)]
    if meets and not _IN_AN_UNSPACED_SCRIPT.match(text, meets[-1]):
        return meets[-1]
    return meets[-2] if len(meets) > 1 else start


# -- IP addresses ----------------------------------------------------------------------------------------------------

_LONGEST_V6 = 45  # 0000:0000:0000:0000:0000:ffff:255.255.255.255
_MOST_COLONS = 8  # ::2:3:4:5:6:7:8
_V6_RUN = re.compile(r"(?<![0-9A-Fa-f:.])[0-9A-Fa-f:.]{2,}")
_ZONE = re.compile(r"%[0-9A-Za-z_~-]{1,16}(?:\.[0-9A-Za-z_~-]{1,16}){0,3}")
_DOTTED = re.compile(r"[0-9]+(?:\.[0-9]+)*")  # an IPv4 address at the end of an IPv6 one, or the number it is in
# Four parts joined by points, that are not a part of a longer dotted number. ``_STOP`` may be one of the points or the
# end of what stands before it, so a match is tried at every place, and those that overlap are one address.
_V4 = re.compile(r"(?=(?<![0-9.])([0-9]{1,3}(?:[.\u3002][0-9]{1,3}){3})(?![0-9]|\.[0-9]))")
_V4_POINT = re.compile(r"[.\u3002]")


def _v6(text: str) -> Iterator[Span]:
    """IPv6 addresses, as ``ipaddress`` parses them (whether a text is an address; never which kind of address it
    is): compressed, with an IPv4 tail, with a zone. The brackets around one stay.

    A run of hex digits, colons and points can hold more than an address: a label before it (``地址:2001:db8::1``,
    ``host1234:2001:db8::1``) and what a colon or a point joins to it after it (``2001:db8::1:x``). So an address is a
    part of a run that parses, that starts where the run does or after a colon, and ends where it does or before a colon
    or a point; from each such start the longest one is taken (``_v6_end``), and those that overlap are one mark.

    The names of a program have the same form. An ASCII letter directly after one refuses it, unlike the other kinds
    (``fd::File``): half a name under a mark helps nobody. So do two colons directly beside letters alone
    (``std::abs``, ``a::b::c``). And after a word the start of the run may be the word's (``x86::add``,
    ``addr2001:db8::1``): the address is what follows the first colon where that is one, and the run from its start
    only where it is written out in full (``addr2001:db8:1:2:3:4:5:6``).
    """
    for run in _V6_RUN.finditer(text):
        first, last = run.span()
        while first < last and text[first] == ".":  # the full stop of an abbreviation before it
            first += 1
        colons = [at for at in range(first, last) if text[at] == ":"]
        if len(colons) < 2:
            continue
        ends = [at for at in range(first, last) if text[at] in ":."] + [last]
        after_a_word = first == run.start() and _letter(_at(text, first - 1))
        parts = {at + 1: _v6_end(text, at + 1, last, colons, ends) for at in colons}  # those that start after a colon
        yield from ((start, end) for start, end in parts.items() if end is not None)
        if after_a_word and parts[colons[0] + 1] is not None:
            continue  # what stands before the first colon is the word's, and stays
        if (end := _v6_end(text, first, last, colons, ends, in_full=after_a_word)) is not None:
            yield first, end


def _v6_end(
    text: str, start: int, last: int, colons: list[int], ends: list[int], *, in_full: bool = False
) -> int | None:
    """Where the longest IPv6 address that starts at ``start`` ends, with its zone, in the run that ends at ``last``:
    None when none starts there. ``colons`` are the places of the run's colons, and ``ends`` those that an address may
    end at. ``in_full``: only an address written out in full counts, without ``::``."""
    if text.startswith(":::", start) or (text.startswith(":", start) and not text.startswith("::", start)):
        return None  # nothing that starts so is an address, and a run can be colons alone
    ninth = bisect_left(colons, start) + _MOST_COLONS  # the first colon that no address from here reaches past
    upto = min(start + _LONGEST_V6, colons[ninth] if ninth < len(colons) else last)
    for end in reversed(ends[bisect_left(ends, start + 2) : bisect_right(ends, upto)]):
        if _letter(text[end : end + 1]):
            continue
        candidate = text[start:end]
        if (in_full and "::" in candidate) or not _is_v6(candidate):
            continue
        if text.startswith(".", end) and _ends_inside_a_dotted_number(text, start, end):
            continue
        if not any(map(_digit, candidate)) and "::" in (text[max(start - 2, 0) : start], text[end : end + 2]):
            continue  # a name of a program
        zone = _ZONE.match(text, end) if end == last else None
        return zone.end() if zone else end
    return None


def _ends_inside_a_dotted_number(text: str, start: int, end: int) -> bool:
    """Whether the address ``text[start:end]``, which a point follows, would cut an IPv4 address in two: its own, where
    more numbers follow its four (``fe80::1.192.0.2`` before ``.1``), or the one that its last group starts
    (``::ffff:192`` before ``.000.002.001``, which ``ipaddress`` does not take as a part of an IPv6 address)."""
    number = _DOTTED.match(text, text.rfind(":", start, end) + 1)
    return number is not None and number.end() > end and ("." in text[start:end] or number[0].count(".") == 3)


def _is_v6(candidate: str) -> bool:
    # What could be no address is not parsed: one can start at every group of a long run.
    if "::" not in candidate:
        if candidate.count(":") != (6 if "." in candidate else 7):  # all eight groups, or six and an IPv4 address
            return False
    elif ":::" in candidate or candidate.count("::") > 1 or not candidate.strip(":."):
        return False
    try:
        ipaddress.IPv6Address(candidate)
    except ValueError:
        return False
    return True


def _v4(text: str) -> Iterator[Span]:
    """IPv4 addresses: four parts from 0 to 255 of three digits at most, that are not part of a longer dotted number
    (``1.2.3.4.5``) and do not follow an ASCII letter (``v1.2.3.4``). What follows one ends it. A ``_STOP`` is a point
    of one or the end of what stands before it: every address that any reading of them gives is taken."""
    found: list[Span] = []
    for match in _V4.finditer(text):
        start, end = match.span(1)
        if start and _in_a_word(text[start - 1]):
            continue
        if all(int(part) <= 255 for part in _V4_POINT.split(match[1])):
            found.append((start, end))
    yield from _joined(found)


# -- Cards -----------------------------------------------------------------------------------------------------------

_CARD_DIGITS = range(13, 20)
_LONGEST_CARD = 19
_PAST_AN_IBAN = 40  # how far past an IBAN a card that it ends inside can reach: its digits and the signs between them
_FIRST_GROUPS = 3  # every group of a card but its last has at least three digits
# Groups of digits with one space or one dash between them: 4111 1111 1111 1111, 4111-1111-1111-1111.
_GROUPS = re.compile(r"(?<![0-9])[0-9]+(?:[ -][0-9]+)*")
_BETWEEN_GROUPS = re.compile(r"[ -]")
_DOUBLED = str.maketrans(_DIGITS, "0246813579")  # a digit, and the sum of the digits of its double
_AHEAD = 64  # how far past a group the phone finder reads to decide about it: a date, a time, an area code


def _cards(text: str, phones: Sequence[Span] | None = None) -> Iterator[Span]:
    """Card numbers: 13 to 19 digits that pass the Luhn checksum and do not start with 0, unbroken or in groups.

    A card is some whole groups of a run, and any group may start one: so an expiry date, a security code, an order
    number or a phone number beside it does not hide it, and sixteen digits inside a longer unbroken number are no
    card. A number beside a card passes the checksum with a part of it one time in ten: then what shares digits is one
    mark (``_marks_of``), and no digit of the card is left. No card is one digit repeated (sixteen zeros pass the
    checksum).

    What stands before or after the run changes nothing, with one exception: one unbroken number directly after a
    digit and a point is the fraction of a decimal number (``0.4111111111111111``), and a fraction printed in full
    passes the checksum one time in ten.

    ``phones`` are the phone numbers with a plus that will be taken after this pass (``_cards_beside_phones``), in
    their order, and None when no phone numbers are looked for.
    """
    phone_starts = [start for start, _ in phones or ()]
    for run in _GROUPS.finditer(text):
        first, last = run.span()
        if last - first < _CARD_DIGITS.start:
            continue
        groups = _BETWEEN_GROUPS.split(run.group())
        if len(groups) == 1 and first >= 2 and text[first - 1] == "." and text[first - 2] in _DIGITS:
            continue
        starts = accumulate((len(group) + 1 for group in groups), initial=first)
        spans = [(start, start + len(group)) for start, group in zip(starts, groups, strict=False)]
        cards = [(at, end) for at in range(len(groups)) for end in _card_ends(groups, at)]
        if phones:
            cards = _past_the_phone_numbers(cards, spans, phones, phone_starts)
        for at, end in _marks_of(text, spans, cards, phones is not None):
            yield spans[at][0], spans[end - 1][1]


def _cards_beside_phones(text: str) -> Iterator[Span]:
    """Card numbers where phone numbers are looked for after them.

    A plus says that a phone number starts, so what the phone finder takes from a plus on as a number of its own is
    left to it (``_with_a_plus`` itself is asked, so that the two cannot disagree): fifteen digits that pass the
    checksum are a phone number after a plus. A number that reaches past that is a card
    (``+1 4111 1111 1111 1111``: seventeen digits are no phone number).

    Without phone numbers among the kinds a plus changes nothing (``redact``): nobody would take what is left.
    """
    return _cards(text, list(_with_a_plus(text, with_what_is_cut_off=False)))


def _past_the_phone_numbers(
    cards: list[Span], spans: list[Span], phones: Sequence[Span], phone_starts: list[int]
) -> list[Span]:
    """The numbers of ``cards``, each the index of its first group and of the one after its last, that the phone finder
    will not take. One that starts inside a phone number and reaches past its end is left out too where a card that
    starts later, in that number or directly after it, reaches as far: a phone number and a card side by side are each
    whole, though the last groups of the one pass the checksum with the first groups of the other one time in ten."""
    furthest = dict(cards)  # the cards are in the order of their starts, so the last end of each is the furthest
    kept = []
    for at, end in cards:
        start, stop = spans[at][0], spans[end - 1][1]
        phone = bisect_right(phone_starts, start) - 1
        if phone >= 0 and phones[phone][1] > start:  # it starts inside a phone number
            ends = phones[phone][1]
            if stop <= ends or _reaches_as_far(furthest, spans, at, end, ends):
                continue
        kept.append((at, end))
    return kept


def _reaches_as_far(furthest: Mapping[int, int], spans: list[Span], at: int, end: int, phone_ends: int) -> bool:
    """Whether a card that starts after group ``at``, in the phone number that ends at ``phone_ends`` or directly after
    it, reaches to ``end``."""
    for later in range(at + 1, len(spans)):
        if furthest.get(later, 0) >= end:
            return True
        if spans[later][0] >= phone_ends:
            break
    return False


def _marks_of(text: str, spans: list[Span], cards: list[Span], phones: bool) -> list[Span]:
    """What goes under a mark for the numbers of ``cards``: from the left the longest of those that start first, and so
    on after it, so that two cards side by side are two. Where another number that passes shares digits with such a card
    and reaches past it, the card may start or end elsewhere: then those that share digits are one mark. Not where
    the phone finder takes every digit of them that would stay (``phones``: it is asked)."""
    apart: list[Span] = []
    for at, end in dict(cards).items():
        if not apart or at >= apart[-1][1]:
            apart.append((at, end))
    shared = _joined(cards)
    block_ends = {index: end for at, end in shared for index in range(at, end)}
    for (_, end), (following, _) in zip(apart, [*apart, (len(spans), len(spans))][1:], strict=True):
        upto = min(following, block_ends.get(end, end))
        if end < upto and not (phones and _all_taken(text, spans, end, upto, following)):
            return shared
    return apart


def _all_taken(text: str, spans: list[Span], at: int, upto: int, following: int) -> bool:
    """Whether the phone finder takes every digit of the groups ``at`` to ``upto``, which stand after what another
    match takes (a card, a plus number). It is asked as it will be: about the text from the end of that match, to the
    mark of group ``following`` if there is one, or as far as can change what it makes of those groups."""
    since = spans[at - 1][1]
    stop = spans[following][0] if following < len(spans) else len(text)
    numbers = [
        (since + first, since + last) for first, last in _national(text[since : min(stop, spans[upto - 1][1] + _AHEAD)])
    ]
    return all(any(first <= start and end <= last for first, last in numbers) for start, end in spans[at:upto])


def _card_ends(groups: list[str], at: int) -> Iterator[int]:
    """The index after the last group of each card that starts with group ``at``."""
    if groups[at][0] == "0":
        return
    digits = 0
    for index in range(at, len(groups)):
        size = len(groups[index])
        digits += size
        if digits > _LONGEST_CARD:
            break
        if digits in _CARD_DIGITS and _is_card("".join(groups[at : index + 1])):
            yield index + 1
        if size < _FIRST_GROUPS:  # a short group can only be the last one
            break


def _written_as_a_card(card: str) -> bool:
    """Whether ``card`` is one card by itself, written as cards are printed: unbroken, in groups of four with any last
    one, or as 4-6-4 and 4-6-5. What two numbers that share digits make together is rarely one."""
    groups = _BETWEEN_GROUPS.split(card)
    digits = "".join(groups)
    if len(digits) not in _CARD_DIGITS or not _is_card(digits):
        return False
    sizes = [len(group) for group in groups]
    return len(sizes) == 1 or sizes in ([4, 6, 4], [4, 6, 5]) or (len(sizes) > 3 and set(sizes[:-1]) == {4})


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
# +44 20 7946 0958, +1 (202)-555-0100, +1.202.555.0100, +49 30 / 1234567: a plus, then groups of digits with a
# space, a dash, a dot, a slash or a parenthesis between them (and one of the first three beside a parenthesis). Not the
# plus of a sum, directly after a digit.
_PLUS = re.compile(r"(?<![0-9])\+[0-9]+(?:(?:[ .-]?\(|\)[ .-]?| ?/ ?|[ .-])[0-9]+)*")
# 020 7946 0958, (202) 555-0100, 030/1234567: groups of digits with one space or one dash between them. The first one
# may stand in parentheses, or before a slash when it starts with 0, as an area code is written. A run starts where
# digits start, and at an opening parenthesis whatever stands before it (1(202) 555-0100).
_NATIONAL = re.compile(r"(?:(?<![0-9])|(?=\())(?:\([0-9]{1,5}\)[ -]?|0[0-9]{1,5} ?/ ?)?[0-9]+(?:[ -][0-9]+)*")
_SLASH_AHEAD = re.compile(r" ?/ ?[0-9]")
_AREA_CODES = 4  # how often a run grows by the number that starts with its area code (``_of_the_run``)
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


def _with_a_plus(text: str, *, with_what_is_cut_off: bool = True) -> Iterator[Span]:
    """Phone numbers with a plus: 8 to 15 digits, in whole groups from the plus on. A plus directly after a digit
    is the plus of a sum (``1+2025550100``); after anything else it starts a number (``Tel+44 20 7946 0958``).

    The plus says that a number starts, and nothing says where it ends, so it ends where something else starts: at
    the time after it (``+44 20 7946 0958 10:30``), at the group that would make it longer than fifteen digits, and,
    once it has ten digits, at a date with its year (``+44 20 7946 0958 25.12.2026``) or an area code in parentheses
    (``+44 20 7946 0958 (202) 555-0100``). ``with_what_is_cut_off``: a number that the fifteen digits end inside goes
    with it (``_plus_ends``).
    """
    for run in _PLUS.finditer(text):
        groups = [group.span() for group in _DIGIT_GROUP.finditer(text, run.start(), run.end())]
        before = _before_the_time(text, groups)
        end = _plus_ends(text, groups[:before], with_what_is_cut_off)
        if end is None and before < len(groups):
            end = _plus_ends(text, groups, with_what_is_cut_off)
        if end is not None:
            yield run.start(), end


def _plus_ends(text: str, groups: list[Span], with_what_is_cut_off: bool) -> int | None:
    """Where the number of ``groups`` after a plus ends, when it is one."""
    digits = before_the_last = 0
    end = None
    for at, (since, to) in enumerate(groups):
        if digits + to - since >= _PLUS_DIGITS.stop:
            # Fifteen digits can end inside the number that follows (``+44 20 7946 0958 020 7946 0959``). Where this one
            # was whole before its last group, and the phone finder would not take all of what is cut off, that goes
            # with it: as far as a number without a plus would reach, to the first sign that is no space and no dash,
            # and not into a date.
            stop = next(
                (
                    i
                    for i in range(at, len(groups))
                    if _DATE.match(text, groups[i][0])
                    or (i > at and text[groups[i - 1][1] : groups[i][0]] not in (" ", "-"))
                ),
                len(groups),
            )
            if (
                with_what_is_cut_off
                and before_the_last >= _WHOLE
                and not _all_taken(text, groups, at, stop, len(groups))
            ):
                end = groups[stop - 1][1]
            break
        if digits >= _WHOLE and (
            (text[since - 1] == " " and _DATE_AHEAD.match(text, since))
            or _DATE.match(text, since)
            or (end and "(" in text[end:since])
        ):
            break
        before_the_last, digits = digits, digits + to - since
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
    for _ in range(_AREA_CODES):
        code = _area_code_at_the_end(text, first, last)
        if code is None:
            break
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
_ADDRESSES = frozenset({RedactionKind.EMAIL, RedactionKind.IP})
_NUMBERS = frozenset({RedactionKind.IP, RedactionKind.CARD, RedactionKind.PHONE})  # looked for in every reading
