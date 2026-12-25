"""Redaction (TXT-05): what each pattern finds and what it leaves alone, that matches never overlap, that the counts
are exact, and that the work grows with the text and no faster.

Every value here is documented test data: the card networks' published test numbers, the examples of the IBAN
registry, ``example.com`` and its relatives (RFC 2606), telephone numbers reserved for drama and tests or that
count up or down as the placeholder of a form does, and the address blocks reserved for documentation (RFC 5737,
RFC 3849).
"""

from __future__ import annotations

import re
import time
from collections.abc import Collection, Iterator
from itertools import combinations
from random import Random

import pytest

from app.kernel.text import visible
from app.modules.nlp.domain.redaction import ALL_KINDS, Redacted, RedactionKind, redact


def counts(**found: int) -> dict[RedactionKind, int]:
    return {kind: found.get(kind.value, 0) for kind in RedactionKind}


def only(kind: RedactionKind, text: str) -> str:
    return redact(text, [kind]).text


# -- Cards -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "number",
    [
        "4111111111111111",
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "4012888888881881",
        "4222222222222",  # 13 digits
        "5555 5555 5555 4444",
        "2223003122003222",
        "3782 822463 10005",  # 15 digits, in the groups an American Express card prints
        "371449635398431",
        "6011111111111117",
        "3056 9309 0259 04",  # 14 digits
        "3530111333300000",
        "6200000000000005",
        "6205500000000000004",  # 19 digits
        "4111\u00a01111\u00a01111\u00a01111",  # no-break spaces, as a formatted page writes them
    ],
)
def test_a_card_number_is_found_however_its_groups_are_written(number: str) -> None:
    result = redact(f"Paid with {number}, thanks.")
    assert result.text == "Paid with [card], thanks."
    assert result.counts == counts(card=1)


@pytest.mark.parametrize(
    "text",
    [
        "4111 1111 1111 1112",  # the checksum fails
        "4111111111111112",
        "99994111111111111111999",  # sixteen digits that pass, inside a longer number
        "41111111111111111",  # one digit more
        "411111111111",  # twelve digits
        "4111  1111  1111  1111",  # two spaces between groups
        "4111 - 1111 - 1111 - 1111",
        "4111.1111.1111.1111",
        "0.4111111111111111",  # the fraction of a decimal number, which a float printed in full is
        "0000 0000 0000 0000",  # one digit repeated passes the checksum and is no card
        "0000 0000 0000 0018",  # passes it too, and no card number starts with 0
        "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1",  # groups of one digit
    ],
)
def test_what_is_no_card_number_is_left_alone(text: str) -> None:
    assert only(RedactionKind.CARD, f"Reference {text} of the order") == f"Reference {text} of the order"


def test_a_card_number_is_found_beside_other_numbers() -> None:
    """An expiry date, a security code or an order number next to it does not hide it: a card is some whole groups
    of a run, the first that pass from the left, and the longest of those."""
    assert only(RedactionKind.CARD, "4111 1111 1111 1111 12/27") == "[card] 12/27"
    assert only(RedactionKind.CARD, "order 77 4111111111111111") == "order 77 [card]"
    assert only(RedactionKind.CARD, "4111111111111111,5555555555554444") == "[card],[card]"
    assert only(RedactionKind.CARD, "4111-1111-1111-1111 and 5555 5555 5555 4444") == "[card] and [card]"
    # 4111 1111 1111 1111 123 does not pass as nineteen digits, so the sixteen are the card and the code stays.
    assert only(RedactionKind.CARD, "4111 1111 1111 1111 123") == "[card] 123"


def test_a_decimal_number_beside_a_card_number_does_not_hide_it() -> None:
    assert only(RedactionKind.CARD, "3.14159 4111 1111 1111 1111") == "3.14159 [card]"


def test_what_follows_a_card_number_ends_it() -> None:
    assert only(RedactionKind.CARD, "4111111111111111x") == "[card]x"
    assert only(RedactionKind.CARD, "card4111111111111111_") == "card[card]_"
    assert only(RedactionKind.CARD, "4111 1111 1111 1111.") == "[card]."
    assert only(RedactionKind.CARD, "4111 1111 1111 1111.com") == "[card].com"
    assert only(RedactionKind.CARD, "4111111111111111.5") == "[card].5"
    assert only(RedactionKind.CARD, "4111 1111 1111 1111.5") == "[card].5"
    assert only(RedactionKind.CARD, "4111 1111 1111 1111:30") == "[card]:30"
    assert only(RedactionKind.CARD, "4111 1111 1111 1111,45") == "[card],45"
    # The mark of a footnote is no digit of the number before it, and stays.
    assert only(RedactionKind.CARD, "4111 1111 1111 1111\u00b9") == "[card]\u00b9"
    assert only(RedactionKind.CARD, "4111 1111 1111 111\u00b9") == "4111 1111 1111 111\u00b9"


def test_after_a_plus_a_number_is_a_card_only_when_it_is_too_long_for_a_phone_number() -> None:
    """A phone number has fifteen digits at most. A line of a diff starts with a plus too."""
    assert redact("+4111 1111 1111 1111") == Redacted("+[card]", counts(card=1))
    assert redact("+4111111111111111") == Redacted("+[card]", counts(card=1))
    assert redact("+3782 822463 10005") == Redacted("[phone]", counts(phone=1))  # fifteen digits that pass
    assert redact("+378282246310005") == Redacted("[phone]", counts(phone=1))
    assert redact("+4222222222222") == Redacted("[phone]", counts(phone=1))  # thirteen


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("+378282246310005", "+[card]"),
        ("+3782 822463 10005", "+[card]"),
        ("+4222222222222", "+[card]"),
        ("+1 4222222222222", "+1 [card]"),
        ("+1 4111 1111 1111 1111", "+1 [card]"),
        ("+4111 1111 1111 1111", "+[card]"),
    ],
)
def test_a_plus_changes_nothing_about_a_card_when_phone_numbers_are_not_asked_for(text: str, expected: str) -> None:
    """What the caller did not ask for is no reason to leave a number in clear: nobody would take what the card
    finder left to the phone finder."""
    assert redact(text, [RedactionKind.CARD]) == Redacted(expected, counts(card=1))
    assert redact(text, [RedactionKind.CARD, RedactionKind.EMAIL, RedactionKind.IBAN, RedactionKind.IP]) == Redacted(
        expected, counts(card=1)
    )


@pytest.mark.parametrize(
    ("text", "expected", "found"),
    [
        # Seventeen and eighteen digits from the plus on are no phone number, and the phone finder would stop inside
        # the card.
        ("+1 4111 1111 1111 1111", "+1 [card]", {"card": 1}),
        ("+44 4111 1111 1111 1111", "+44 [card]", {"card": 1}),
        ("+1 4111-1111-1111-1111", "+1 [card]", {"card": 1}),
        # The phone finder takes all of these, whatever follows them.
        ("+1 4222222222222", "[phone]", {"phone": 1}),
        ("+1 4222222222222:30", "[phone]:30", {"phone": 1}),
        ("+1 4222222222222,45", "[phone],45", {"phone": 1}),
        ("+1 4222222222222.5", "[phone]", {"phone": 1}),
        ("+378282246310005:30", "[phone]:30", {"phone": 1}),
        # A time after it is not the phone number's, and a card is not a part of a time.
        ("+1 4222222222222 10:30", "[phone] 10:30", {"phone": 1}),
        # A phone number and a card side by side: each is whole.
        ("+44 20 7946 0958 4111 1111 1111 1111", "[phone] [card]", {"phone": 1, "card": 1}),
        ("+1 202 555 0100 4111-1111-1111-1111", "[phone] [card]", {"phone": 1, "card": 1}),
    ],
)
def test_after_a_plus_a_card_is_left_to_the_phone_finder_only_where_that_takes_all_of_it(
    text: str, expected: str, found: dict[str, int]
) -> None:
    assert redact(text) == Redacted(expected, counts(**found))


def luhn(digits: str) -> bool:
    doubled = [int(digit) * 2 for digit in digits[-2::-2]]
    return (sum(map(int, digits[-1::-2])) + sum(double // 10 + double % 10 for double in doubled)) % 10 == 0


def test_a_phone_number_and_a_card_side_by_side_are_each_whole_when_their_digits_pass_the_checksum_together() -> None:
    """One time in ten, the last groups of a phone number and the first groups of the card after it pass the
    checksum together. After a plus the phone finder says where the phone number ends, and a card starts there."""
    card = "4111 1111 1111 1111"
    phones = [f"+1 202 555 01{last:02d}" for last in range(100)]  # the numbers reserved for drama
    together = [phone for phone in phones if luhn(f"555 01{phone[-2:]} 4111 1111 1111".replace(" ", ""))]
    assert together  # 555 01xx 4111 1111 1111 is fifteen digits in whole groups: a card by its form
    for phone in phones:
        assert redact(f"{phone} {card}") == Redacted("[phone] [card]", counts(phone=1, card=1)), phone


@pytest.mark.parametrize(
    ("text", "expected", "cards_alone"),
    [
        # A number beside a card passes the checksum with a part of it: where the card starts or ends is then not
        # known, and what shares digits is one mark.
        ("14789046 4111 1111 1111 1111", "[card]", "[card]"),
        ("020 4205 5526 4111 1111 1111 1111", "[phone] [card]", "020 4205 [card]"),
        ("030/1578600 4111 1111 1111 1111", "[phone]/[card]", "030/[card]"),
        ("(202) 555 6284 4111 1111 1111 1111", "[phone] [card]", "(202) 555 [card]"),
        # A number that a card takes a part of is marked whole: the two national numbers here pass with no card in them.
        ("020 1318 6091 020 3909 9603", "[phone] [card] [phone]", "020 [card] 9603"),
        ("0800 5306 6612 0800 1108 3416", "[phone] [card]", "0800 5306 [card]"),
        # A code stays beside a card that is written as cards are, and not beside a number that only passes like one.
        ("(202)-555-0163 08204 134839 5555-5555-5555-4444", "[phone]-[card] [card]", "(202)-[card] [card]"),
        # What starts with 0 before a card is no code: a card here passes over a phone number and a date.
        ("020 7946 0194-2026-12-25", "[phone] [card]-25", "020 [card]-25"),
        ("4111 1111 1111 1111 07 27", "[card] 07 27", "[card] 07 27"),
        # An order number that is more than a code is a part of the run of the card, so of a phone number's form.
        ("order 10045678 4111 1111 1111 1111", "order [phone] [card]", "order 10045678 [card]"),
        # A security code, an expiry date, a year or the code of a country beside a card stays.
        ("4111 1111 1111 1111 123", "[card] 123", "[card] 123"),
        ("4111 1111 1111 1111 12 27", "[card] 12 27", "[card] 12 27"),
        ("2026 4111 1111 1111 1111", "2026 [card]", "2026 [card]"),
        ("+353 4111 1111 1111 1111", "+353 [card]", "+353 [card]"),
        # Two cards side by side are two.
        ("4111 1111 1111 1111 5555 5555 5555 4444", "[card] [card]", "[card] [card]"),
        # A date splits what the phone finder looks at, and a time is none of its number: a card's last group before
        # one is not a number to it.
        ("1004 4111 1111 1111 1111 2027-01-31", "[card] 2027-01-31", "[card] 2027-01-31"),
        # A window that passes with a part of a date too is marked with it: more under a mark is the cheap side.
        ("1004 4111 1111 1111 1111 2026-12-25", "[card]-25", "[card]-25"),
        ("1004 4111 1111 1111 1111 12:30", "[card] 12:30", "[card] 12:30"),
    ],
)
def test_no_part_of_a_card_or_of_a_phone_number_is_left_because_a_number_stands_beside_it(
    text: str, expected: str, cards_alone: str
) -> None:
    assert redact(text).text == expected
    assert only(RedactionKind.CARD, text) == cards_alone


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A plus number ends at fifteen digits, which can be inside the number after it: that goes with it.
        ("+44 20 1974 0497 020 8544 4152", "[phone]"),
        ("+1 202 555 0100 202 555 0101", "[phone]"),
        ("+44 20 7946 0958 030/1234567", "[phone]"),
        ("+353 1 555 0987/0808 157 0737/12", "[phone]/12"),
        # An area code in parentheses starts the next number.
        ("+44 20 7946 0958 (202) 555 0100", "[phone] [phone]"),
        ("+44 20 7946 0125-(202)-555-0141-(202) 555 0127", "[phone]-[phone]-[phone]"),
        ("+44 20 7946 0958 020 7946 0959 (202) 555 0100", "[phone] [phone]"),
        # A number before an at sign that is written in groups is one with the address.
        ("020 7946 0958@example.com", "[email]"),
        ("4111 1111 1111 1111@example.com", "[email]"),
        # A name joined to a number by a dash makes its last group a part of an address.
        ("+1 202 555 0100-ada@example.com", "[phone] [email]"),
        ("04882 057892-ada@example.com", "[phone] [email]"),
        # What fifteen digits cut off is asked of the finder that takes it: a date splits it, and is no part of it.
        ("+1 202 555 0153 030/23125393-2026-12-25", "[phone]-2026-12-25"),
        ("+1 202 555 0138.2026-12-25 030/23125851", "[phone].2026-12-25 [phone]"),
        # A run that ends in an area code again after it was taken whole for one.
        ("34-030/23125650 030/23125492", "[phone] [phone]"),
        ("4512664784725-030/23125650 030/23125492", "[card]-[phone] [phone]"),
    ],
)
def test_a_number_that_another_takes_a_part_of_is_marked_whole(text: str, expected: str) -> None:
    assert redact(text).text == expected


def test_an_iban_is_whole_though_a_country_and_digits_before_it_pass_the_checksum_with_a_part_of_it() -> None:
    assert only(RedactionKind.IBAN, "AT48 DE89 3704 0044 0532 0130 00 today") == "[iban] today"
    assert only(RedactionKind.IBAN, "DE89 3704 0044 0532 0130 00") == "[iban]"


# -- IBANs -----------------------------------------------------------------------------------------------------------

IBANS = [
    "GB29 NWBK 6016 1331 9268 19",
    "DE89 3704 0044 0532 0130 00",
    "FR14 2004 1010 0505 0001 3M02 606",
    "NL91 ABNA 0417 1643 00",
    "ES91 2100 0418 4502 0005 1332",
    "IT60 X054 2811 1010 0000 0123 456",
    "CH93 0076 2011 6238 5295 7",
    "BE68 5390 0754 7034",
    "NO93 8601 1117 947",
    "MT84 MALT 0110 0001 2345 MTLC AST0 01S",
    "SE45 5000 0000 0583 9825 7466",
    "PL61 1090 1014 0000 0712 1981 2874",
    "HN88 CABF 0000 0000 0002 5000 5469",
]


@pytest.mark.parametrize("iban", IBANS)
def test_an_iban_of_the_registry_is_found_with_and_without_spaces(iban: str) -> None:
    for written in (iban, iban.replace(" ", ""), iban.lower()):
        result = redact(f"Please pay to {written}.")
        assert result.text == "Please pay to [iban]."
        assert result.counts == counts(iban=1)


@pytest.mark.parametrize(
    "text",
    [
        "GB28 NWBK 6016 1331 9268 19",  # a wrong check digit
        "DE89 3704 0044 0532 0130 01",  # a wrong last digit
        "DE89 3704 0044 0532 0130",  # too short for Germany
        "ZZ89 3704 0044 0532 0130 00",  # no country of the registry
        "XDE89370400440532013000",  # it starts inside a run of letters and digits
        "1DE89370400440532013000",
        "DE89   3704   0044   0532   0130   00",  # three spaces between groups
        "DE89.3704.0044.0532.0130.00",
        "DE89 3704 0044\n\n\n0532 0130 00",  # more than a line end or two between its groups
        "D E 8 9 3704 0044 0532 0130 00",  # a country and check digits that are spelled out
    ],
)
def test_what_is_no_iban_is_left_alone(text: str) -> None:
    assert only(RedactionKind.IBAN, f"Account {text} today") == f"Account {text} today"


@pytest.mark.parametrize(
    "written",
    [
        "DE89-3704-0044-0532-0130-00",  # dashes between the groups
        "DE89  3704  0044  0532  0130  00",  # two spaces, as a page set in columns has them
        "DE89 3704 0044\n0532 0130 00",  # the line ends inside it
        "DE89 3704 0044 \n0532 0130 00",
        "DE89 37040044 0532013000",
        "DE89 3 7 0 4 0 0 4 4 0 5 3 2 0 1 3 0 0 0",
    ],
)
def test_an_iban_is_found_however_its_groups_are_written(written: str) -> None:
    assert redact(f"Pay to {written} today") == Redacted("Pay to [iban] today", counts(iban=1))


def test_an_iban_is_found_directly_after_its_label() -> None:
    """A page whose columns were joined writes the label and the number as one word."""
    assert redact("IBANDE89370400440532013000") == Redacted("IBAN[iban]", counts(iban=1))
    assert redact("ibanDE89 3704 0044 0532 0130 00.").text == "iban[iban]."
    assert redact("IBAN:DE89370400440532013000, iban_DE89370400440532013000").text == "IBAN:[iban], iban_[iban]"


def test_an_iban_ends_where_its_countrys_length_ends_whatever_follows() -> None:
    """The checksum is the evidence. What stands after it stays: it is not refused for it."""
    assert redact("DE89370400440532013000X").text == "[iban]X"
    assert redact("DE89 3704 0044 0532 0130 0000").text == "[iban]00"
    assert redact("IBAN:DE89370400440532013000;BIC").text == "IBAN:[iban];BIC"


def test_an_iban_wins_over_the_card_and_the_phone_number_its_digits_could_be() -> None:
    """The digits of the registry's Polish example pass the card checksum in part, and those of the Norwegian one
    have the form of a phone number: taken first, either would leave half an IBAN in the text under a wrong mark."""
    polish, norwegian = "PL61 1090 1014 0000 0712 1981 2874", "NO93 8601 1117 947"
    assert "[card]" in only(RedactionKind.CARD, polish)
    assert "[phone]" in only(RedactionKind.PHONE, norwegian)
    assert redact(polish) == Redacted("[iban]", counts(iban=1))
    assert redact(norwegian) == Redacted("[iban]", counts(iban=1))


@pytest.mark.parametrize(
    "text",
    [
        # A country and two digits before a card pass an IBAN's checksum with its first groups, by chance.
        "DE80 3704 0044 4111 1111 1111 1111",  # the IBAN ends inside a group of the card
        "DE80 3704 0044 4111111111111111",
        "BE19 3704 0044 4111 1111 1111 1111",  # and here between two groups of it
    ],
)
def test_no_digit_of_a_card_is_left_where_an_iban_takes_its_start(text: str) -> None:
    answer = redact(text)
    assert not any(map(str.isdigit, answer.text)), answer.text
    assert (answer.counts[RedactionKind.IBAN], answer.counts[RedactionKind.CARD]) == (1, 1)


# -- Emails ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "ada@example.com",
        "ada.lovelace+news@example.co.uk",
        "ADA_L%x-1@mail.example.org",
        "ada@b\u00fccher.example",  # an internationalized domain, as written
        "ada@xn--bcher-kva.example",  # and in its ASCII form
        "\u7528\u6237@\u4f8b\u5b50.\u6d4b\u8bd5",
        "ada@example.xn--p1ai",
    ],
)
def test_an_email_address_is_found(address: str) -> None:
    result = redact(f"Write to <{address}>, or to {address}.")
    assert result.text == "Write to <[email]>, or to [email]."
    assert result.counts == counts(email=2)


@pytest.mark.parametrize(
    "text",
    [
        "@example.com",
        "ada@localhost",  # a host without a dot
        "ada@example",
        "ada@example.c",
        "ada@-example.com",
        "ada@.example.com",
        "ada @example.com",
        "a@b.c",
        '"ada lovelace"@example.com',  # a quoted local part is not supported
        "ada@[192.0.2.1]",  # nor an address literal
    ],
)
def test_what_is_no_email_address_is_left_alone(text: str) -> None:
    assert only(RedactionKind.EMAIL, f"See {text} here") == f"See {text} here"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Chinese, Japanese and Thai put no space between words, and a particle of Korean is written against one.
        (
            "\u90ae\u7bb1\u662fada@example.com\u3002\u8bf7\u5c3d\u5feb\u56de\u590d",
            "\u90ae\u7bb1\u662f[email]\u3002\u8bf7\u5c3d\u5feb\u56de\u590d",
        ),
        ("\u8a73\u3057\u304f\u306fada@example.com\u307e\u3067", "\u8a73\u3057\u304f\u306f[email]\u307e\u3067"),
        ("\ubb38\uc758 ada@example.com\uc73c\ub85c", "\ubb38\uc758 [email]\uc73c\ub85c"),
        ("\u0e2a\u0e48\u0e07ada@example.com\u0e19\u0e30", "\u0e2a\u0e48\u0e07[email]\u0e19\u0e30"),
        ("\u90ae\u7bb1\uff41\uff44\uff41@example.com", "\u90ae\u7bb1[email]"),  # full-width letters
        # The full stop of a sentence is a dot of a host name only where a letter of one follows it.
        ("ada@example.com\u3002\u8bf7", "[email]\u3002\u8bf7"),
        ("ada@example.com\uff0e\u3088\u308d\u3057\u304f", "[email]\uff0e\u3088\u308d\u3057\u304f"),
        ("ada@example\u3002com", "[email]"),
    ],
)
def test_an_address_ends_where_ascii_meets_a_script_written_without_spaces(text: str, expected: str) -> None:
    assert redact(text).text == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A local part that ends in such a script has the ASCII before it too, and the words before that are left.
        ("zhang\u5f20\u4f1f@example.com", "[email]"),
        ("\u90ae\u7bb1\u662fzhang\u5f20\u4f1f@example.com\u3002", "\u90ae\u7bb1\u662f[email]\u3002"),
        # A host goes on in another script until it is whole, and where a further label follows.
        ("user@abc\u4e2d\u6587.com", "[email]"),
        ("ivan@\u4f8b\u5b50abc.com", "[email]"),
        ("wang.xiao@mail\u90ae\u4ef6.example.cn", "[email]"),
        ("ada@mail.abc\u4e2d\u6587.cn", "[email]"),
        ("ada@\u516c\u53f8.\u4e2d\u56fdabc", "[email]abc"),
        ("ada@example.xn--p1ai\u7684", "[email]\u7684"),
        ("\u53d1\u7ed9ada@example.com\u548cbob@example.org\u3002", "\u53d1\u7ed9[email]\u548c[email]\u3002"),
        # An address that starts where another ends.
        ("ada@example.com-bob@example.com", "[email]-[email]"),
        ("ada@example.com%20bob@example.com", "[email]%[email]"),
        # The full stop of Chinese and Japanese in a host: after an at sign while there is no point yet, and before an
        # ASCII letter, whatever stands hidden before it.
        ("\u7528\u6237@\u4f8b\u5b50\u3002\u4e2d\u56fd", "[email]"),
        ("ada@example\u3002\u200ccom", "[email]"),
        ("ada@example\uff61com", "[email]"),
    ],
)
def test_an_address_in_a_text_of_another_script_is_whole(text: str, expected: str) -> None:
    assert redact(text).text == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A full stop between two digits ends a sentence for a number: a number after a point reads as a fraction.
        ("\u89c13\u3002138-0013-8000", "\u89c13\u3002[phone]"),
        ("\u8ba2\u535512\u30024111111111111111", "\u8ba2\u535512\u3002[card]"),
        ("ada@example123\u300213800138000", "ada@example123\u300213800138000"),  # no letter follows: no host
        # An IP address is looked for with the stop read both ways, as the end of a sentence and as a point.
        ("80\u3002192.0.2.1", "80\u3002[ip]"),
        ("80\uff0e192.0.2.1", "80\uff0e[ip]"),
        ("192.0.2.1\u3002198.51.100.7", "[ip]\u3002[ip]"),
        ("\u670d\u52a1\u566810.0.0.1\u3002192.168.1.1", "\u670d\u52a1\u5668[ip]\u3002[ip]"),
        ("\u7b2c3\u3002192.0.2.1", "\u7b2c3\u3002[ip]"),
        ("2001:db8::1\u30025", "[ip]\u30025"),
        ("::ffff:192\u30020\u30022\u30021", "[ip]"),
        ("192\u30020\u30022\u30021", "[ip]"),
        ("192\u30020\u30022\u30021\u3002198\u300251\u3002100\u30027", "[ip]"),  # each stop either way
        # A card and a phone number as well: neither reading hides what the other finds.
        ("3\uff0e4111111111111111", "3\uff0e[card]"),
        ("3\uff0e07700900123", "3\uff0e[phone]"),
        ("+44\u300220\u30027946\u30020958", "[phone]"),
        ("+44\u300220\u30027946\u30020958-ada@example.com", "[phone]\u3002[email]"),
    ],
)
def test_a_full_stop_between_numbers_ends_a_sentence(text: str, expected: str) -> None:
    assert redact(text).text == expected


@pytest.mark.parametrize("stop", ["\u3002", "\uff0e", "\uff61"])
def test_a_full_stop_of_chinese_or_japanese_beside_a_number_hides_nothing_of_it(stop: str) -> None:
    point = stop.join
    values = [
        "192.0.2.1",
        point(["192", "0", "2", "1"]),
        "2001:db8::1",
        "4111111111111111",
        "4012 8888 8888 1881",
        "07700900123",
        "+44 20 7946 0958",
        point(["+44", "20", "7946", "0958"]),
    ]
    left = []
    for value in values:
        for neighbour in ["3", "80", "12345", "10.0.0.1", "2001:db8::2", "4111111111111111", "+44 20 7946 0959"]:
            for before, after in ((neighbour + stop, ""), ("", stop + neighbour), (neighbour + stop, stop + neighbour)):
                if not hidden(before, value, after):
                    left.append(f"{before}{value}{after} -> {redact(before + value + after).text}")
    assert left[:10] == []


@pytest.mark.parametrize(
    ("text", "kinds", "expected"),
    [
        # A name joined to a card's last group makes it a part of an address: what is left of the card is marked.
        ("4111 1111 1111 1111-ada@example.com", (RedactionKind.EMAIL, RedactionKind.CARD), "[card] [email]"),
        ("4111 1111 1111 1111.ada@example.com", (RedactionKind.EMAIL, RedactionKind.CARD), "[card] [email]"),
        ("4111 1111 1111 1111.ada@example.com", ALL_KINDS, "[card] [email]"),
        ("4222 2222 2222 2.1.1.1", (RedactionKind.IP, RedactionKind.CARD), "[card] [ip]"),
        ("4222 2222 2222 2::1", (RedactionKind.IP, RedactionKind.CARD), "[card] [ip]"),
        ("4111 1111 1111 1111-ada@example.com", (RedactionKind.EMAIL,), "4111 1111 1111 [email]"),
    ],
)
def test_a_card_that_an_address_takes_a_part_of_is_marked(
    text: str, kinds: tuple[RedactionKind, ...], expected: str
) -> None:
    assert redact(text, kinds).text == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mail ada@example.com. Then wait.", "Mail [email]. Then wait."),
        ("mailto:ada@example.com?subject=x", "mailto:[email]?subject=x"),
        ("<ada@example.com>", "<[email]>"),
        ("(ada@example.com)", "([email])"),
        ("_ada@example.com_", "[email]_"),  # Markdown's emphasis
        ("ada@example.com-", "[email]-"),
        ("ada@example.com_x", "[email]_x"),
        ("ada@example.com2", "[email]2"),
        ("ada@example.com:25", "[email]:25"),
        ("ada@example.xn--p1ai-", "[email]-"),
        ("ada@example.xn--p1ai_x", "[email]_x"),
        ("ada@mail2.example.com", "[email]"),
        ("ada@example.com.au", "[email]"),
        # More than 64 characters before the at sign: the last 64 are the local part.
        ("x" * 70 + "@example.com", "xxxxxx[email]"),
        # A label longer than a host name allows is still what a reader takes for an address.
        ("ada@" + "a" * 70 + ".example", "[email]"),
    ],
)
def test_an_email_address_ends_at_its_last_label_whatever_follows(text: str, expected: str) -> None:
    """What stands after an address ends it and does not refuse it: an underscore, a dash, a digit."""
    assert only(RedactionKind.EMAIL, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("o'brien@example.com", "[email]"),  # an apostrophe is a part of a name
        ("o\u2019brien@example.com", "[email]"),  # and so is the one a word processor makes of it
        ("'ada@example.com'", "'[email]'"),  # at the start it is a quotation mark
        ("''ada@example.com", "''[email]"),
        ("d'@example.com", "[email]"),
        # A letter and its accent as two characters, as a file name on a Mac has them.
        ("rene\u0301e@example.com", "[email]"),
        ("ada@bu\u0308cher.example", "[email]"),
        # Scripts whose vowels are signs on the letter before: Thai and Devanagari.
        (
            "\u0e1c\u0e39\u0e49\u0e43\u0e0a\u0e49@\u0e15\u0e31\u0e27\u0e2d\u0e22\u0e48\u0e32\u0e07.\u0e44\u0e17\u0e22",
            "[email]",
        ),
        (
            "\u0938\u0902\u092a\u0930\u094d\u0915@\u0921\u093e\u091f\u093e\u092e\u0947\u0932.\u092d\u093e\u0930\u0924",
            "[email]",
        ),
        # The letters of a mathematical alphabet, which a page of "fancy text" writes.
        ("\U0001d41a\U0001d41d\U0001d41a@example.com", "[email]"),
    ],
)
def test_an_email_address_is_whole_under_its_mark(text: str, expected: str) -> None:
    """No half of a name stays before the mark because a character of it is none of a pattern's letters."""
    result = redact(f"to {text} now")
    assert result.text == f"to {expected} now"
    assert result.counts == counts(email=1)


# -- Phones ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "number",
    [
        "+44 20 7946 0958",
        "+442079460958",
        "+1 (202) 555-0100",
        "+1-202-555-0100",
        "+1.202.555.0100",
        "+33 1 99 00 12 34",
        "+44 (0)20 7946 0958",
        "+49 30/1234567",  # the slash a German number has after its area code
        "+49 30 / 1234567",
        "+49 (0) 30 1234567",
        "+44 20 7946 0958/59",
        "020 7946 0958",
        "(202) 555-0100",
        "(202)-555-0100",
        "(202)\u2013555\u20130100",
        "+1 (202)-555-0100",
        "+1(202)-555-0100",
        "+1-(202)-555-0100",
        "+1.(202).555.0100",
        "+49 (30)-1234567",
        "202-555-0100",
        "01 99 00 12 34",
        "030/1234567",
        "030 / 12 34 56 78",
        "0171/1234567",
        "07700900123",  # unbroken, with the 0 a number has within its country
        "0301234567",
        "090-1234-5678",
        "\uff10\uff19\uff10\u30fc\uff11\uff12\uff13\uff14\u30fc\uff15\uff16\uff17\uff18",  # as typed in Japanese
    ],
)
def test_a_phone_number_is_found(number: str) -> None:
    result = redact(f"Call {number} now.")
    assert result.text == "Call [phone] now."
    assert result.counts == counts(phone=1)


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-25",  # dates
        "2026-12-25 10:30",
        "2026-12-25 10:30:00",
        "from 2026-12-25 to 2027-01-06",
        "25.12.2026",
        "12/25/2026",
        "version 10.15.7",  # version numbers
        "2.0.0-beta.1",
        "build 2024.12.25.1234",
        "order 123456789012",  # an unbroken number without a plus
        "ORD-2024-000123456",  # order numbers
        "#12345-678901",
        "invoice INV-0012-345678",
        "+1234567",  # seven digits after the plus
        "1+2025550100",
        "555-0100",  # seven digits
        "1 000 000 and 2 500",
        "10:30 12:45 18:00",
        "2025550100",  # unbroken and without a 0 before it: any number of ten digits
        "0012345678",  # an identifier filled up with zeros
        "012345678",  # nine digits
        "0123456789012",  # thirteen
        "0.0123456789",  # the fraction of a decimal number
        "1.07700900123",
        "202.555.0100",  # groups with points between them, and no plus
        "cell-202-555-0100",  # joined to a word before it, without a space in it: the form of a name
        "Fax/07700900123",
        "x202-555-0100",
        "Tel07700900123",
        "SKU12345-678901",
        "550e8400-e29b-41d4-a716-446655440000",
        "ref T-2024-000123456",
        "05/12/2026",
        "https://example.com/2024/0123456789/",
    ],
)
def test_what_is_no_phone_number_is_left_alone(text: str) -> None:
    assert only(RedactionKind.PHONE, f"It was {text} then") == f"It was {text} then"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-25 020 7946 0958", "2026-12-25 [phone]"),  # a date before it
        ("020 7946 0958 2026-12-25", "[phone] 2026-12-25"),
        ("10:30 020 7946 0958", "10:30 [phone]"),  # a time before it, and after it
        ("020 7946 0958 10:30", "[phone] 10:30"),
        ("+44 20 7946 0958 10:30", "[phone] 10:30"),
        ("10:30:15 020 7946 0958", "10:30:15 [phone]"),
        ("2026-12-25T10:30 020 7946 0958", "2026-12-25T10:30 [phone]"),
        ("020 7946 0958 9-10:30", "[phone] 9-10:30"),  # the hours of a time
        ("+44 20 7946 0958 9-10:30", "[phone] 9-10:30"),
        ("020 7946 0958 23:59", "[phone] 23:59"),
        ("+44 20 7946 0958 25.12.2026", "[phone] 25.12.2026"),  # a date written with dots
        ("+1 202 555 0100 2026-12-25", "[phone] 2026-12-25"),
        ("+12025550100 12/25/2026", "[phone] 12/25/2026"),
        ("+44 20 7946 0958 20261225", "[phone] 20261225"),  # more digits than a number has
        ("+44 20 7946 0958-0959", "[phone]-0959"),
        ("(020 7946 0958)", "([phone])"),  # parentheses around the whole number
        ("Tel.020 7946 0958", "Tel.[phone]"),  # the full stop of an abbreviation
        ("Tel:020 7946 0958", "Tel:[phone]"),
        ("020 7946 0958.Then", "[phone].Then"),  # what follows it ends it
        ("020 7946 0958x12", "[phone]x12"),
        ("020 7946 0958/59", "[phone]/59"),
        ("020 7946 0958-", "[phone]-"),
        ("07700900123.", "[phone]."),
    ],
)
def test_what_stands_beside_a_phone_number_is_not_a_part_of_it_and_does_not_hide_it(text: str, expected: str) -> None:
    assert only(RedactionKind.PHONE, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "020 7946 0958 020 7946 0959",  # two numbers
        "1001 020 7946 0958 53111",  # a row of a table: a customer, a number, a postcode
        "020 7946 0958 20261225",
        "12-25-2026 020 7946 0958",
    ],
)
def test_a_run_of_digits_that_holds_a_phone_number_and_more_is_taken_whole(text: str) -> None:
    """Without a plus nothing says where a number starts or ends in such a run, and a part of one left in the text
    would be worse than a postcode under the mark."""
    assert redact(f"see {text} there", [RedactionKind.PHONE]) == Redacted("see [phone] there", counts(phone=1))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A row of a table has its numbers between commas: a comma ends a number and takes nothing from it.
        ("Ann Lee,202-555-0100,45", "Ann Lee,[phone],45"),
        ("Ann Lee,020 7946 0958,45", "Ann Lee,[phone],45"),
        ("Jan,123 456 789,34", "Jan,[phone],34"),
        ("(202) 555-0100,45", "[phone],45"),
        ("202-555-0100,2024", "[phone],2024"),
        ("020 7946 0958,020 7946 0959", "[phone],[phone]"),
        ("0044 20 7946 0958,45", "[phone],45"),
        ("0049 151 2345 6789,3", "[phone],3"),
        # A point: nothing tells a number and a decimal from a number whose last group has a fraction after it.
        ("202-555-0100.5", "[phone].5"),
        ("0044 20 7946 0958.5", "[phone].5"),
        ("020 7946 0958 3.5", "[phone].5"),
        ("+44 20 7946 0958.5", "[phone]"),
        ("+44 20 7946 0958 9.30", "[phone]"),
        # A colon: a group of three digits or more is no hour, and neither is one above 23.
        ("202-555-0100:30", "[phone]:30"),
        ("06 12 34 56 78:30", "[phone]:30"),
        ("+44 20 7946 0958:30", "[phone]:30"),
        ("020 7946 0958 10:300", "[phone]:300"),  # and three digits after it are no minutes
        ("020 7946 0958-10:30", "[phone]:30"),  # an hour stands apart from the number
    ],
)
def test_what_follows_a_phone_number_ends_it_and_takes_nothing_from_it(text: str, expected: str) -> None:
    assert redact(text).text == expected
    assert only(RedactionKind.PHONE, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Without its last group, which has the form of an hour, the rest is no number: so the run is one.
        ("06 12 34 56 18:30", "[phone]:30"),
        ("+1 202 555 18:30", "[phone]:30"),
        ("01-02-03-04-05:30", "[phone]:30"),
        # A date and a time written with spaces have the form of such a number, and nothing tells them from one.
        ("2024 12 31 23:59", "[phone]:59"),
        # Without the minutes of the time before it, the rest is no number.
        ("10:30 12 34 56 78", "10:[phone]"),
    ],
)
def test_what_is_taken_off_a_run_is_never_the_reason_that_nothing_is_found(text: str, expected: str) -> None:
    """The hour of a time after a number and the minutes before one make a match shorter. Where the rest is no
    number and the whole run is one, the whole run is taken: when the form does not settle it, the number is not left
    in clear."""
    assert only(RedactionKind.PHONE, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A name has no space in it, so a run that goes on after one is a number after a label.
        ("T-020 7946 0958", "T-[phone]"),
        ("Fax/020 7946 0958", "Fax/[phone]"),
        ("Mob-98765 43210", "Mob-[phone]"),
        ("T-0044 20 7946 0958", "T-[phone]"),
        ("T-(202) 555-0100", "T-[phone]"),
        ("Fax/030 / 12 34 56 78", "Fax/[phone]"),
        # And neither has a decimal number: this is a number after the number of a list item.
        ("1.020 7946 0958", "1.[phone]"),
        ("1.0044 20 7946 0958", "1.[phone]"),
        ("3.5 020 7946 0958", "3.[phone]"),
        # Minutes are two digits after an hour that starts a word: these are no times.
        ("Tel1:020 7946 0958", "Tel1:[phone]"),
        ("Tel1:07700900123", "Tel1:[phone]"),
        ("Tel1:01 99 00 12 34", "Tel1:[phone]"),
        ("12:020 7946 0958", "12:[phone]"),
        # The cost of it: a name with numbers that goes on after a space is taken with what follows it.
        ("#12345-678 2 items", "#[phone] items"),
        ("ORD-2024-000123456 12 34", "ORD-[phone]"),
        # A time after a name is not what follows it, and the name stays one.
        ("ORD-2024-000123456 10:30", "ORD-2024-000123456 10:30"),
        ("cell-202-555-0100 9-10:30", "cell-202-555-0100 9-10:30"),
        ("T-020 7946 0958 10:30", "T-[phone] 10:30"),
    ],
)
def test_what_stands_before_a_phone_number_takes_nothing_from_it(text: str, expected: str) -> None:
    assert only(RedactionKind.PHONE, text) == expected
    assert redact(text).text == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A label written without a space before the number, and a second plus.
        ("Tel020 7946 0958", "Tel[phone]"),
        ("x0044 20 7946 0958", "x[phone]"),
        ("Tel+44 20 7946 0958", "Tel[phone]"),
        ("Tel+442079460958", "Tel[phone]"),
        ("++44 20 7946 0958", "+[phone]"),
        # An area code in parentheses starts a number whatever stands before it.
        ("1(202) 555-0100", "1[phone]"),
        ("Tel(202) 555-0100", "Tel[phone]"),
        ("1-(800)-555-0100", "1-[phone]"),
        ("10:30(202) 555-0100", "10:30[phone]"),
        # An area code before a slash starts a number after other groups too.
        ("Ann 34 030/1234567", "Ann [phone]"),
        ("1 030/1234567", "[phone]"),
        ("020 7946 0958 030/1234567", "[phone] [phone]"),
        ("10:30 020 7946 0958 030 / 12 34 56 78", "10:30 [phone] [phone]"),
        ("10:30 030/1234567", "10:30 [phone]"),
        ("020 7946 0958/1234567", "[phone]"),
    ],
)
def test_a_phone_number_is_found_where_it_is_written_against_what_stands_before_it(text: str, expected: str) -> None:
    assert only(RedactionKind.PHONE, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "\u96fb\u8a71\u756a\u53f7\u306f090-1234-5678\u3067\u3059",
            "\u96fb\u8a71\u756a\u53f7\u306f[phone]\u3067\u3059",
        ),
        ("\u7535\u8bdd02079460958\u3002", "\u7535\u8bdd[phone]\u3002"),
        ("\u96fb\u8a71+81 90 1234 5678\u307e\u3067", "\u96fb\u8a71[phone]\u307e\u3067"),
        ("\uc804\ud654010-1234-5678\uc785\ub2c8\ub2e4", "\uc804\ud654[phone]\uc785\ub2c8\ub2e4"),
        ("\u53e3\u5ea7DE89 3704 0044 0532 0130 00\u3067\u3059", "\u53e3\u5ea7[iban]\u3067\u3059"),
        ("\u30ab\u30fc\u30c94111 1111 1111 1111\u3067\u3059", "\u30ab\u30fc\u30c9[card]\u3067\u3059"),
        ("IP\u306f192.0.2.1\u3067\u3059", "IP\u306f[ip]\u3067\u3059"),
        ("\u30a2\u30c9\u30ec\u30b9\u306f2001:db8::1\u3067\u3059", "\u30a2\u30c9\u30ec\u30b9\u306f[ip]\u3067\u3059"),
    ],
    ids=["ja-phone", "zh-phone", "ja-plus", "ko-phone", "ja-iban", "ja-card", "ja-ipv4", "ja-ipv6"],
)
def test_a_match_is_found_in_a_text_written_without_spaces_between_its_words(text: str, expected: str) -> None:
    """Chinese, Japanese and Korean put a letter directly before a number and directly after it. Only the letters
    that a name of a program or an order number is written with (ASCII) say that a run of digits belongs to a name."""
    assert redact(text).text == expected


def test_an_amount_written_with_spaces_is_taken_for_a_phone_number() -> None:
    """The cost of redacting when the form does not settle it: nine digits or more in groups are a number, with a
    decimal comma after them (it is the comma of a table too) and with a decimal point."""
    assert only(RedactionKind.PHONE, "It was 123 456 789,50 then") == "It was [phone],50 then"
    assert only(RedactionKind.PHONE, "It was 123 456 789.50 then") == "It was [phone].50 then"
    assert only(RedactionKind.PHONE, "It was 12 345,50 then") == "It was 12 345,50 then"


# -- IP addresses ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("from 192.0.2.1 to 198.51.100.255", "from [ip] to [ip]"),
        ("host 203.0.113.7:8080", "host [ip]:8080"),
        ("net 192.0.2.0/24", "net [ip]/24"),
        ("It came from 192.0.2.1.", "It came from [ip]."),
        ("at 2001:db8::1 today", "at [ip] today"),
        ("at 2001:0db8:0000:0000:0000:0000:0000:0001 today", "at [ip] today"),
        ("http://[2001:db8::1]:443/x", "http://[[ip]]:443/x"),
        ("link fe80::1%eth0 up", "link [ip] up"),
        ("loopback ::1 answers", "loopback [ip] answers"),
        ("mapped ::ffff:192.0.2.1 here", "mapped [ip] here"),
        ("It came from 2001:db8::1.", "It came from [ip]."),
        ("addr:2001:db8::1", "addr:[ip]"),
        ("Source:2001:db8::1", "Source:[ip]"),
        ("Device:fe80::1", "Device:[ip]"),
        ("Node:2001:db8:0:0:0:0:0:1", "Node:[ip]"),
        ("remote:2001:db8::1", "remote:[ip]"),
        ("from mail ([IPv6:2001:db8::1]) by mx", "from mail ([IPv6:[ip]]) by mx"),
        ("[IPv6:::1]", "[IPv6:[ip]]"),
        ("SRC=2001:db8::1", "SRC=[ip]"),
        ("src_2001:db8::1", "src_[ip]"),
        ("host.2001:db8::1", "host.[ip]"),
        ("Facade:2001:db8::1", "Facade:[ip]"),  # a word of the letters a to f alone, longer than a group
        ("net 2001:db8::/32", "net [ip]/32"),
        ("from 192.0.2.1via a proxy", "from [ip]via a proxy"),  # a letter after it ends it
        ("padded 192.000.002.001 so", "padded [ip] so"),  # parts filled up with zeros, as some tools print them
        ("+192.0.2.1 gateway", "+[ip] gateway"),  # a line a diff added
        ("host1234:2001:db8::1", "host1234:[ip]"),  # a label that ends in digits
        ("srv100:2001:db8::1", "srv100:[ip]"),
        ("v100:2001:db8::1", "v100:[ip]"),
        ("x2001:db8::1", "x2001:[ip]"),  # what follows the first colon: more under a mark is the cheap side
        ("addr2001:db8:1:2:3:4:5:6", "addr[ip]"),  # written out in full, joined to a word
        # After a colon that no ASCII letter stands before: the run of the address starts at the colon.
        ("\u8bf7\u8054\u7cfb\uff1a2001:db8::5991:f542", "\u8bf7\u8054\u7cfb\uff1a[ip]"),
        ("\u5730\u5740:2001:db8::1", "\u5730\u5740:[ip]"),
        ("\u201c:2001:db8::1", "\u201c:[ip]"),
        ("\u8bf7\u8054\u7cfb::2001:db8::1", "\u8bf7\u8054\u7cfb[ip]"),  # "::2001:db8" is an address too
        ("::ffff:192.000.002.001", "[ip]:[ip]"),  # zeros that make it no IPv6 address: its IPv4 address is whole
        ("2001:db8::1.192.0.2.1", "[ip].192.0.2.1"),  # five numbers are no IPv4 address
        # With a colon and more after it, which the run holds too.
        ("2001:db8::1\uff1aIP", "[ip]\uff1aIP"),
        ("2001:db8::1:x", "[ip]:x"),
        ("2001:db8::1\uff1a05222551395", "[ip]\uff1a05222551395"),
        ("2001:db8:1:2:3:4:5:6:x", "[ip]:x"),
        ("from 2001:db8::abcd:1x there", "from [ip]:1x there"),  # the longest part that no letter follows
        ("2001:db8::1.443", "[ip].443"),  # a port written after a point
        ("192.0.2.1:2001:db8::5991:f542", "[ip]:[ip]"),  # the IPv4 address keeps its last number
        ("2001:db8::1::2", "[ip]"),  # two that share a group are one mark
        # The full stops of Chinese and Japanese, ideographic and full-width, as the points of an address.
        ("from 192\u30020\u30022\u30021 to", "from [ip] to"),
        ("from 192\uff0e0\uff0e2\uff0e1 to", "from [ip] to"),
    ],
)
def test_an_ip_address_is_found(text: str, expected: str) -> None:
    assert only(RedactionKind.IP, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "1.2.3.4.5",  # a longer dotted number
        "0.192.0.2.1",
        "192.0.2.256",  # a part above 255
        "192.0.2",
        "192.0.2.0001",  # a part of four digits
        "v1.2.3.4",  # a version
        "Chrome/120.0.6099.109",
        "2001:db8::1x",  # a letter after an IPv6 address: a name of a program looks the same (fd::File)
        "10:30:45",  # a time
        "00:1A:2B:3C:4D:5E",  # a hardware address
        "std::abs and a::b::c::d",
        "::",
        "12345::1",
        "x86::add",
        "Source:10:30:45",  # a time after a label
        "Node::Add",  # a name of a program
        # Names of a program, of which a part has the form of an address: letters alone, beside two more colons.
        "std::fs::File",
        "dead::beef::cafe",
        "Class::add::beef",
        "::abc::def",
    ],
)
def test_what_is_no_ip_address_is_left_alone(text: str) -> None:
    assert only(RedactionKind.IP, f"see {text} there") == f"see {text} there"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # An address takes the last group of an IPv6 address written out in full, which is none without it.
        ("2001:db8:1:2:3:4:5:6\u3002ada@example.com", "[ip][email]"),
        ("2001:db8:1:2:3:4:5:6\uff0eada@example.com", "[ip][email]"),
        ("2001:db8:1:2:3:4:5:6-ada@example.com", "[ip][email]"),
        ("ada@example.com.face:1:2:3:4:5:6:7", "[email][ip]"),  # or its first one, as the end of a host
    ],
)
def test_no_part_of_an_ip_address_is_left_where_an_email_address_takes_one_of_its_groups(
    text: str, expected: str
) -> None:
    assert redact(text).text == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a@x.com\u3002bbbbbb@y.com", "[email]"),
        ("a@x.com\uff0ebbbbbb@y.com", "[email]"),
        ("\u5f20\u4f1f@\u4f8b\u5b50.\u4e2d\u56fd\u3002ada@example.com", "[email]"),
        ("2001:db8::1\uff1a05222551395", "[ip]\uff1a[phone]"),
    ],
)
def test_a_stop_or_a_colon_between_two_matches_hides_neither(text: str, expected: str) -> None:
    """A stop of Chinese or Japanese before an ASCII letter may be a point of the address before it, or end it: an
    email address is looked for with it read both ways, and what either reading finds is taken."""
    assert redact(text).text == expected


# -- Together --------------------------------------------------------------------------------------------------------


def test_every_kind_is_found_in_one_text_and_counted() -> None:
    text = (
        "Ada (ada@example.com, +44 20 7946 0958) paid with 4111 1111 1111 1111 from "
        "GB29 NWBK 6016 1331 9268 19; seen from 192.0.2.1 and 2001:db8::1, and again from ada@example.com."
    )
    result = redact(text)
    assert result.text == (
        "Ada ([email], [phone]) paid with [card] from [iban]; seen from [ip] and [ip], and again from [email]."
    )
    assert result.counts == counts(email=2, phone=1, card=1, iban=1, ip=2)
    assert result.total == 7


def test_only_the_kinds_asked_for_are_taken_out() -> None:
    text = "ada@example.com at 192.0.2.1 with 4111111111111111"
    assert redact(text, [RedactionKind.EMAIL]).text == "[email] at 192.0.2.1 with 4111111111111111"
    assert redact(text, [RedactionKind.IP, RedactionKind.CARD]).counts == counts(ip=1, card=1)
    assert redact(text, []) == Redacted(text, counts())


def test_where_two_kinds_could_claim_the_same_text_the_form_that_proves_more_wins() -> None:
    """IBANs, email addresses, IP addresses, card numbers, phone numbers, in that order. A match never overlaps
    another, so every character of the text is in the answer once or under one mark."""
    assert (
        ALL_KINDS
        == tuple(RedactionKind)
        == (RedactionKind.IBAN, RedactionKind.EMAIL, RedactionKind.IP, RedactionKind.CARD, RedactionKind.PHONE)
    )
    # Fifteen digits in groups pass the card checksum; with a plus before them they are a phone number.
    assert redact("3782 822463 10005") == Redacted("[card]", counts(card=1))
    assert redact("+3782 822463 10005") == Redacted("[phone]", counts(phone=1))
    assert redact("3782 822463 10005", [RedactionKind.PHONE]) == Redacted("[phone]", counts(phone=1))
    # A number before an at sign is the local part of an address, whatever else it could be.
    assert redact("+442079460958@sms.example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com", [RedactionKind.CARD]).text == "x.[card]@example.com"


@pytest.mark.parametrize(
    ("text", "expected", "found"),
    [
        ("020 7946 0958 4111 1111 1111 1111", "[phone] [card]", {"phone": 1, "card": 1}),
        ("4111 1111 1111 1111 020 7946 0958", "[card] [phone]", {"phone": 1, "card": 1}),
        ("+44 20 7946 0958 4111 1111 1111 1111", "[phone] [card]", {"phone": 1, "card": 1}),
        ("4111 1111 1111 1111 +44 20 7946 0958", "[card] [phone]", {"phone": 1, "card": 1}),
        ("4111-1111-1111-1111-020-7946-0958", "[card]-[phone]", {"phone": 1, "card": 1}),
        ("+44 20 7946 0958 DE89 3704 0044 0532 0130 00", "[phone] [iban]", {"phone": 1, "iban": 1}),
        ("DE89 3704 0044 0532 0130 00 +44 20 7946 0958", "[iban] [phone]", {"phone": 1, "iban": 1}),
        ("DE89 3704 0044 0532 0130 00 020 7946 0958", "[iban] [phone]", {"phone": 1, "iban": 1}),
        ("020 7946 0958 DE89 3704 0044 0532 0130 00", "[phone] [iban]", {"phone": 1, "iban": 1}),
        ("DE89 3704 0044 0532 0130 00 ada@example.com", "[iban] [email]", {"email": 1, "iban": 1}),
        ("DE89 3704 0044 0532 0130 00ada@example.com", "[iban][email]", {"email": 1, "iban": 1}),
        ("ada@example.com 020 7946 0958 192.0.2.1", "[email] [phone] [ip]", {"email": 1, "phone": 1, "ip": 1}),
        ("+44 20 7946 0958 192.0.2.1", "[phone] [ip]", {"phone": 1, "ip": 1}),
        ("192.0.2.1 +44 20 7946 0958", "[ip] [phone]", {"phone": 1, "ip": 1}),
        ("2001:db8::1 020 7946 0958", "[ip] [phone]", {"phone": 1, "ip": 1}),
        ("ada@example.com4111 1111 1111 1111", "[email][card]", {"email": 1, "card": 1}),
        ("DE89 3704 0044 0532 0130 00 4111 1111 1111 1111 020 7946 0958", "[iban] [card] [phone]", None),
    ],
)
def test_a_match_beside_another_kinds_match_is_still_found(
    text: str, expected: str, found: dict[str, int] | None
) -> None:
    """Each kind looks only at what the kinds before it left, so a number that another kind took a part of the run
    of cannot hide the rest: the phone number beside a card is the whole of what is left of its run."""
    result = redact(text)
    assert result.text == expected
    assert result.counts == counts(**(found or {"iban": 1, "card": 1, "phone": 1}))


def test_a_mark_already_in_the_text_is_not_counted() -> None:
    result = redact("He wrote [email] and [card] himself.")
    assert result.text == "He wrote [email] and [card] himself."
    assert result.total == 0


def test_characters_the_kernel_takes_out_do_not_hide_a_number() -> None:
    """A zero-width space inside a number splits it for a pattern and not for a reader: the text is cleaned of such
    characters first (the kernel's ``visible``), and comes back without them."""
    assert redact("card 4111\u200b1111\u200b1111\u200b1111 ok").text == "card [card] ok"
    assert redact("ada\u200b@example.com").text == "[email]"
    assert redact("a\u200bb").text == "ab"


# -- What a reader sees and a pattern would not -----------------------------------------------------------------------

# The kernel keeps one of each of these between two characters, since a script or an emoji may need it: the
# zero-width non-joiner and joiner, the left-to-right mark, and after a digit the selector that starts a keycap.
KEPT = ["\u200c", "\u200d", "\u200e", "\ufe0f"]


@pytest.mark.parametrize("hidden", KEPT, ids=lambda character: f"U+{ord(character):04X}")
@pytest.mark.parametrize(
    ("kind", "before", "after"),
    [
        (RedactionKind.CARD, "4111 1111 1", "111 1111"),
        (RedactionKind.IBAN, "DE89 3704 0044 0", "532 0130 00"),
        (RedactionKind.EMAIL, "ada1", "@example.com"),
        (RedactionKind.PHONE, "+44 20 7", "946 0958"),
        (RedactionKind.PHONE, "020 7", "946 0958"),
        (RedactionKind.IP, "192.0", ".2.1"),
        (RedactionKind.IP, "2001", ":db8::1"),
    ],
)
def test_a_character_that_shows_nothing_inside_a_match_does_not_hide_it(
    hidden: str, kind: RedactionKind, before: str, after: str
) -> None:
    text = f"see {before}{hidden}{after} there"
    assert visible(text) == text  # so it is the pattern's to deal with
    assert redact(text) == Redacted(f"see [{kind.value}] there", counts(**{kind.value: 1}))


def test_the_span_of_a_match_covers_the_hidden_characters_inside_it() -> None:
    """Nothing of the number is left behind, and the text around it keeps what it had."""
    text = "x 4111\u200d1111 11\u200c11 1111\ufe0f y, a\u200db"
    assert visible(text) == text
    assert redact(text).text == "x [card] y, a\u200db"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Full-width digits, as an input method for Chinese or Japanese writes them, and Arabic-Indic ones.
        (
            "\uff14\uff11\uff11\uff11 \uff11\uff11\uff11\uff11 \uff11\uff11\uff11\uff11 \uff11\uff11\uff11\uff11",
            "[card]",
        ),
        ("\uff0b\uff14\uff14 \uff12\uff10 \uff17\uff19\uff14\uff16 \uff10\uff19\uff15\uff18", "[phone]"),
        (
            "\u0664\u0661\u0661\u0661 \u0661\u0661\u0661\u0661 \u0661\u0661\u0661\u0661 \u0661\u0661\u0661\u0661",
            "[card]",
        ),
        ("+\u0664\u0664 \u0662\u0660 \u0667\u0669\u0664\u0666 \u0660\u0669\u0665\u0668", "[phone]"),
        ("\u0660\u0662\u0660 \u0667\u0669\u0664\u0666 \u0660\u0669\u0665\u0668", "[phone]"),
        # A non-breaking hyphen, an en dash and a minus sign between groups.
        ("4111\u20111111\u20111111\u20111111", "[card]"),
        ("4111\u20131111\u20131111\u20131111", "[card]"),
        ("202\u2212555\u22120100", "[phone]"),
        # A thin space, a no-break space and an ideographic space.
        ("4111\u20091111\u20091111\u20091111", "[card]"),
        ("4111\u00a01111\u00a01111\u00a01111", "[card]"),
        ("020\u30007946\u30000958", "[phone]"),
        ("DE89\u20093704\u20090044\u20090532\u20090130\u200900", "[iban]"),
        # Full-width letters and signs.
        ("\uff24\uff25\uff18\uff19 3704 0044 0532 0130 00", "[iban]"),
        ("ada\uff20example\uff0ecom", "[email]"),
        ("\uff11\uff19\uff12\uff0e\uff10\uff0e\uff12\uff0e\uff11", "[ip]"),
        ("\uff12\uff10\uff10\uff11\uff1adb8\uff1a\uff1a\uff11", "[ip]"),
        # The digits and letters of a mathematical alphabet, which a page of "fancy text" writes.
        ("\U0001d7d2\U0001d7cf\U0001d7cf\U0001d7cf 1111 1111 1111", "[card]"),
        ("\U0001d403\U0001d404\U0001d7d6\U0001d7d7 3704 0044 0532 0130 00", "[iban]"),
        # Digits as keys, each with its selector and its frame, and digits with a line under or through each.
        ("".join(f"{digit}\ufe0f\u20e3" for digit in "4111111111111111"), "[card]"),
        ("".join(f"{digit}\u0332" for digit in "4111111111111111"), "[card]"),
        ("".join(f"{character}\u0336" for character in "+44 20 7946 0958"), "[phone]"),
        # Small forms of the signs, and the full stop a host name is written with in Chinese or Japanese.
        ("ada\ufe6bexample\u3002com", "[email]"),
        ("192\u20240\u20242\u20241", "[ip]"),
    ],
)
def test_the_forms_a_formatted_document_writes_are_read_as_a_person_reads_them(text: str, expected: str) -> None:
    assert redact(f"see {text} there").text == f"see {expected} there"


def test_the_text_keeps_its_own_characters_where_nothing_is_taken_out() -> None:
    """The patterns read a copy in which such forms are folded; the answer is made of the text itself."""
    text = "caf\u00e9\u3000\uff11\uff12\uff13 \u2013 a\u200db \u0664\u0661"
    assert redact(text) == Redacted(text, counts())


def test_the_same_text_gives_the_same_answer() -> None:
    text = "ada@example.com 4111 1111 1111 1111 192.0.2.1 " * 50
    assert redact(text) == redact(text)
    assert redact(text).counts == counts(email=50, card=50, ip=50)


# -- Whatever stands directly before and after a number --------------------------------------------------------------

BEFORE = ["", "Ann,", "34,", "1.", "Tel1:", "T-", "10:30 ", "Tel", "\u96fb\u8a71"]
AFTER = ["", ",45", ",2024", ";", ".5", ":30", " 10:30", ","]
MARK = re.compile(r"\[(?:iban|email|ip|card|phone)\]")
# The last groups of a number when they have the form of hours and stand apart from it: 0958 10, 0958 9-10.
HOURS_APART = re.compile(r" (?:[01]?[0-9]|2[0-3])(?:-(?:[01]?[0-9]|2[0-3]))*\Z")
SPACES, DASHES, BOTH = (" ",), ("-",), (" ", "-")


def groupings(digits: str, least: int = 1, most: int | None = None) -> Iterator[list[str]]:
    """Every way to cut ``digits`` into groups (``most`` of them at most), each of ``least`` digits or more but for
    the last one."""
    yield [digits]
    if most == 1:
        return
    for size in range(least, len(digits)):
        for rest in groupings(digits[size:], least, most and most - 1):
            yield [digits[:size], *rest]


def written(groups: list[str], between: tuple[str, ...]) -> str:
    """The groups with the signs of ``between`` in turn."""
    pieces = [groups[0]]
    for index, group in enumerate(groups[1:]):
        pieces += (between[index % len(between)], group)
    return "".join(pieces)


def beside(after: list[str], before_it: list[str] = BEFORE) -> list[tuple[str, str]]:
    """Each thing before a number and each thing after it, one at a time."""
    return [(before, "") for before in before_it] + [("", then) for then in after if then]


def around(after: list[str], before_it: list[str] = BEFORE) -> list[tuple[str, str]]:
    """Each thing before a number with each thing after it."""
    return [(before, then) for before in before_it for then in after]


def hidden(before: str, number: str, after: str, kinds: Collection[RedactionKind] = ALL_KINDS) -> bool:
    """Whether no digit of ``number`` is left in the answer for ``before + number + after``.

    The answer is the text with marks where matches stood. So what is before its first mark is the start of the
    text, and what of it is longer than ``before`` is of the number; what is after its last mark is the end of the
    text, and what of it is longer than ``after`` is of the number; and between two marks only the comma before a
    second number can stand.
    """
    pieces = MARK.split(redact(before + number + after, kinds).text)
    if len(pieces) == 1:  # no mark at all
        return False
    head, *between, tail = pieces
    of_the_number = head[len(before) :] + "".join(between) + tail[: max(0, len(tail) - len(after))]
    return not any(map(str.isdigit, of_the_number))


def ends_with_the_hour_of_a_time(number: str, after: str) -> bool:
    """``020 7946 0958 10:30`` is a number and a time. So the last groups of a number, when they have the form of
    hours, stand apart from it and are followed by a colon and two digits, are read as a time wherever the groups
    before them are a number without them: those digits stay, and no form tells the two readings apart."""
    hours = HOURS_APART.search(number)
    if not after.startswith(":30") or hours is None:
        return False
    rest = re.findall("[0-9]+", number[: hours.start()])
    digits = sum(map(len, rest))
    if number.startswith("+"):
        return digits in range(8, 16)
    if len(rest) == 1:  # unbroken: ten to twelve digits after one 0
        return digits in range(10, 13) and re.match("0[1-9]", number) is not None
    return digits >= 9


def is_the_end_of_what_stands_before(before: str, number: str) -> bool:
    """A run of digits without a space in it that is joined to a word (``T-202-555-0100``, ``Tel202-555-0100``) is
    the end of a name, as ``ORD-2024-000123456`` is, and directly after a digit and a point (``1.202-555-0100``,
    ``1.07700900123``) it is the fraction of a decimal number or the rest of a version. A plus says that a number
    starts, whatever stands before it, and so does a parenthesis."""
    return before in ("T-", "1.", "Tel") and " " not in number and number[0] not in "+("


PHONES_AFTER = [*AFTER, ",020 7946 0959", ",+44 20 7946 0959"]
PHONES_AS_WRITTEN = [
    "202-555-0100",
    "202 555 0100",
    "020 7946 0958",
    "0044 20 7946 0958",
    "0049 151 2345 6789",
    "06 12 34 56 78",
    "01 99 00 12 34",
    "98765 43210",
    "123 456 789",
    "090-1234-5678",
    "07700900123",  # unbroken, with the 0 a number has within its country
    "0301234567",
    "(202) 555-0100",  # an area code as it is written apart
    "(202) 555 0100",
    "(020) 7946 0958",
    "030/1234567",
    "030 / 12 34 56 78",
    "0171/1234567",
    "+44 20 7946 0958",
    "+442079460958",
    "+1 (202) 555-0100",
    "+1-202-555-0100",
    "+1.202.555.0100",
    "+33 1 99 00 12 34",
    "+44 (0)20 7946 0958",
    "+49 30/1234567",
    "+49 30 / 1234567",
    "+49 (0) 30 1234567",
    "+44 20 7946 0958/59",
]


def phone_cases() -> Iterator[tuple[str, str, str]]:
    """A number in every grouping the two finders take, and what stands before and after it.

    Without a plus: every way to cut ten digits into two groups or more, with spaces and with dashes, and with both
    in turn for four groups at most. With a plus: every way to cut eleven digits into four groups at most, with
    spaces, with dashes and with points. Each of these with each thing before it and each thing after it, one at a
    time. And the forms a number is written in, with each thing before and each thing after at once.
    """
    one_at_a_time = beside(PHONES_AFTER)
    for groups in groupings("2025550100"):
        if len(groups) > 1:
            for between in (SPACES, DASHES, BOTH) if len(groups) <= 4 else (SPACES, DASHES):
                yield from ((before, written(groups, between), after) for before, after in one_at_a_time)
    for groups in groupings("12025550100", most=4):
        for between in (SPACES, DASHES, (".",)):
            yield from ((before, "+" + written(groups, between), after) for before, after in one_at_a_time)
    for number in PHONES_AS_WRITTEN:
        yield from ((before, number, after) for before, after in around(PHONES_AFTER))


# How many cases there are, and how many of them are left out for each of the two readings named above: a change
# of the finders that makes a reading wider shows here.
PHONE_CASES = (32832, 366, 1713)


def test_no_digit_of_a_phone_number_is_left_whatever_stands_directly_before_and_after_it() -> None:
    left = []
    as_a_time = as_a_name = cases = 0
    for before, number, after in phone_cases():
        cases += 1
        if ends_with_the_hour_of_a_time(number, after):
            as_a_time += 1
        elif is_the_end_of_what_stands_before(before, number):
            as_a_name += 1
        elif not hidden(before, number, after):
            left.append(f"{before}{number}{after} -> {redact(before + number + after).text}")
    assert left == []
    assert (cases, as_a_time, as_a_name) == PHONE_CASES


# Numbers one space apart: a group of digits and phone numbers, before a card and after one.
CARDS_BEFORE = [*BEFORE, "10045678 ", "2026 ", "14789046 ", "020 4205 5526 ", "+44 20 7946 0958 "]
CARDS_AFTER = [*AFTER, ",5555 5555 5555 4444", " 10045678", " 2026", " 020 7946 0958", " 030/1234567"]
CARDS_AS_WRITTEN = [
    "4012888888881881",
    "4012 8888 8888 1881",
    "4012-8888-8888-1881",
    "378282246310005",
    "3782 822463 10005",
    "4222222222222",
    "3056 9309 0259 04",
    "6205500000000000004",
]


def card_cases() -> Iterator[tuple[str, str, str]]:
    """A card number in every grouping the finder takes, and what stands before and after it.

    Every way to cut sixteen digits into groups of three digits or more (the last one may be shorter), with spaces,
    with dashes and with both in turn, and the same with spaces for fifteen and for thirteen digits. Each of these
    with each thing before it and each thing after it, one at a time. And the forms a card number is written in,
    with each thing before and each thing after at once.
    """
    one_at_a_time = beside(CARDS_AFTER, CARDS_BEFORE)
    for groups in groupings("4012888888881881", least=3):
        for number in sorted({written(groups, between) for between in (SPACES, DASHES, BOTH)}):
            yield from ((before, number, after) for before, after in one_at_a_time)
    for digits in ("378282246310005", "4222222222222"):
        for groups in groupings(digits, least=3):
            yield from ((before, written(groups, SPACES), after) for before, after in one_at_a_time)
    for number in CARDS_AS_WRITTEN:
        yield from ((before, number, after) for before, after in around(CARDS_AFTER, CARDS_BEFORE))


def is_the_fraction_of_a_decimal_number(before: str, number: str) -> bool:
    """One unbroken number directly after a digit and a point: ``0.4012888888881881`` is a number printed in full,
    and one in ten of those passes the checksum."""
    return before == "1." and number.isdigit()


# How many cases there are, and how many of them are left out for the reading named above.
CARD_CASES = (20722, 55)


@pytest.mark.parametrize("kinds", [ALL_KINDS, (RedactionKind.CARD,)], ids=["all kinds", "cards alone"])
def test_no_digit_of_a_card_number_is_left_whatever_stands_directly_before_and_after_it(
    kinds: tuple[RedactionKind, ...],
) -> None:
    left = []
    as_a_fraction = cases = 0
    for before, number, after in card_cases():
        cases += 1
        if is_the_fraction_of_a_decimal_number(before, number):
            as_a_fraction += 1
        elif not hidden(before, number, after, kinds):
            left.append(f"{before}{number}{after} -> {redact(before + number + after, kinds).text}")
    assert left == []
    assert (cases, as_a_fraction) == CARD_CASES


# -- Numbers beside each other ---------------------------------------------------------------------------------------


def phone_numbers(random: Random) -> Iterator[str]:
    """Telephone numbers reserved for drama, in the forms a list of them has."""
    for _ in range(40):
        last = f"{random.randrange(1000):03d}"
        yield f"020 7946 0{last}"
        yield f"0808 157 0{last}"
        yield f"+44 20 7946 0{last}"
        yield f"+1 202 555 01{last[1:]}"
        yield f"(202) 555 01{last[1:]}"
        yield f"202 555 01{last[1:]}"
        yield f"030 23125 {last}"
        yield f"030/23125{last}"


def numbers(random: Random) -> Iterator[str]:
    """Groups of digits of every length up to twelve, and telephone numbers."""
    for length in range(1, 13):
        for _ in range(8):
            yield str(random.randrange(10 ** (length - 1), 10**length))
    yield from phone_numbers(random)


CARDS_BESIDE = ["4111 1111 1111 1111", "4012888888881881", "5555 5555 5555 4444", "3782 822463 10005"]


@pytest.mark.parametrize("kinds", [ALL_KINDS, (RedactionKind.CARD,)], ids=["all kinds", "cards alone"])
def test_no_digit_of_a_card_is_left_beside_any_number(kinds: tuple[RedactionKind, ...]) -> None:
    left = []
    for neighbour in numbers(Random(20261225)):
        for card in CARDS_BESIDE:
            for before, after in (("", f" {neighbour}"), (f"{neighbour} ", ""), (f"{neighbour} ", f" {neighbour}")):
                if not hidden(before, card, after, kinds):
                    left.append(f"{before}{card}{after} -> {redact(before + card + after, kinds).text}")
    assert left[:10] == []


def test_no_digit_of_a_phone_number_is_left_beside_a_card_or_another_number() -> None:
    left = []
    random = Random(20261225)
    for phone in phone_numbers(random):
        other = next(phone_numbers(random))
        for before, after in (("", " 4111 1111 1111 1111"), ("4111 1111 1111 1111 ", ""), ("5555555555554444 ", "")):
            if not hidden(before, phone, after):
                left.append(f"{before}{phone}{after} -> {redact(before + phone + after).text}")
        for both in (f"{phone} {other}", f"{other} {phone}"):
            if not hidden("", both, ""):
                left.append(f"{both} -> {redact(both).text}")
    assert left[:10] == []


# A value of every kind, some of them twice: an address written out in full and one that is compressed among them.
OF_EVERY_KIND = [
    "DE89 3704 0044 0532 0130 00",
    "GB29NWBK60161331926819",
    "ada@example.com",
    "\u5f20\u4f1f@\u4f8b\u5b50.\u4e2d\u56fd",
    "192.0.2.1",
    "2001:db8::5991:f542",
    "fe80::1",
    "2001:db8:1:2:3:4:5:6",
    "4111111111111111",
    "4012 8888 8888 1881",
    "3782-822463-10005",
    "+44 20 7946 0958",
    "020 7946 0958",
    "07700900123",
    "(202) 555-0153",
]
WORDS_BESIDE = ["", "x", "tel", "IP", "no", "\u7535\u8bdd", "12", "2024"]


def shown(text: str, answer: str) -> set[int]:
    """The places of ``text`` that ``answer`` still shows: the answer is the text with marks where matches stood."""
    pieces = MARK.split(answer)
    if len(pieces) == 1:
        return set(range(len(text)))
    places = set(range(len(pieces[0])))
    at = len(pieces[0])
    for piece in pieces[1:-1]:
        at = text.index(piece, at + 1)
        places |= set(range(at, at + len(piece)))
        at += len(piece)
    return places | set(range(len(text) - len(pieces[-1]), len(text)))


@pytest.mark.parametrize("separator", ["\uff1a", ":", "\u3002", "\uff0e"], ids=lambda c: f"U+{ord(c):04X}")
def test_no_letter_or_digit_of_a_value_is_left_beside_a_colon_or_a_stop(separator: str) -> None:
    left = []
    for value in OF_EVERY_KIND:
        for neighbour in [*WORDS_BESIDE, *OF_EVERY_KIND]:
            before, after = neighbour + separator, separator + neighbour
            for start, end in ((before, ""), ("", after), (before, after)):
                text = start + value + end
                answer = redact(text).text
                of_the_value = shown(text, answer) & set(range(len(start), len(start) + len(value)))
                if any(text[at].isalnum() for at in of_the_value):
                    left.append(f"{text} -> {answer}")
    assert left[:10] == []


def test_no_digit_of_an_iban_is_left_beside_any_number() -> None:
    left = []
    neighbours = [*numbers(Random(20261225))][::3] + CARDS_BESIDE
    for iban in IBANS:
        for neighbour in neighbours:
            for before, after in (("", f" {neighbour}"), (f"{neighbour} ", ""), (f"{neighbour} ", f" {neighbour}")):
                out = redact(before + iban + after).text
                if "[iban]" not in out or not hidden(before, iban, after):
                    left.append(f"{before}{iban}{after} -> {out}")
    assert left[:10] == []


# What a name, an address or a host joined to a number looks like.
JOINED = [
    "-ada@example.com",
    ".ada@example.com",
    "-x.y@example.com",
    "_ada@example.com",
    "@example.com",
    ".2.3.4",
    "::1",
]
AFTERWARDS = ["", " 2026-12-25", " 25.12.2026", " 10:30", " 12:30:00", *JOINED]


def subsets_with(kind: RedactionKind) -> list[tuple[RedactionKind, ...]]:
    others = [other for other in ALL_KINDS if other is not kind]
    return [(kind, *chosen) for size in range(len(others) + 1) for chosen in combinations(others, size)]


@pytest.mark.parametrize(
    "kinds", subsets_with(RedactionKind.CARD), ids=lambda kinds: "+".join(kind.value for kind in kinds)
)
def test_no_digit_of_a_card_is_left_whatever_is_joined_to_it_and_whatever_kinds_are_asked_for(
    kinds: tuple[RedactionKind, ...],
) -> None:
    left = []
    neighbours = [*numbers(Random(20261225))][::9]
    for card in [*CARDS_BESIDE, "4222 2222 2222 2"]:
        for neighbour in ["", *neighbours]:
            before = f"{neighbour} " if neighbour else ""
            for after in AFTERWARDS:
                if not hidden(before, card, after, kinds):
                    left.append(f"{before}{card}{after} -> {redact(before + card + after, kinds).text}")
    assert left[:10] == []


@pytest.mark.parametrize(
    "kinds", subsets_with(RedactionKind.PHONE), ids=lambda kinds: "+".join(kind.value for kind in kinds)
)
def test_no_digit_of_a_phone_number_is_left_whatever_is_joined_to_it_and_whatever_kinds_are_asked_for(
    kinds: tuple[RedactionKind, ...],
) -> None:
    left = []
    for phone in [*phone_numbers(Random(20261225))][::5]:
        for after in ["", *JOINED]:
            if not hidden("", phone, after, kinds):
                left.append(f"{phone}{after} -> {redact(phone + after, kinds).text}")
    assert left[:10] == []


# -- The work grows with the text ------------------------------------------------------------------------------------


def spent(text: str) -> float:
    started = time.thread_time()
    redact(text)
    return time.thread_time() - started


@pytest.mark.parametrize(
    "text",
    [
        "1" * 1_000_000,  # a megabyte of digits
        "4111 " * 40_000,  # groups of digits, as many as the longest text a request takes
        "1 " * 100_000,
        "111-" * 50_000,
        "DE89 " * 40_000,
        "+1 " * 66_000,
        "a@" * 100_000,
        "a" * 200_000 + "@example.com",
        "a@" + "b." * 100_000,
        "a@" + "b" * 200_000,
        "1." * 100_000,
        ":" * 200_000,
        "1:" * 100_000,
        "::1 " * 50_000,
        "(" * 200_000,
        "1\u200d" * 100_000,  # a joiner after every digit
        "a@b.cd " * 28_000,  # as many matches as fit, so as many pieces for the kinds after
        "a@b.cd-" * 28_000,  # each address starts where the one before ends
        "x-1-030/23125650-030/23125650 " * 6_000,  # an area code at the end of a run, and at the end of the next
        "DE89 3704 0044 0532 0130 00 " * 7_000,
        "".join(map(chr, range(0x20000, 0x20000 + 200_000))),  # no character twice
        "\uff11" * 200_000,
        "( 1" * 66_000,
        " " * 200_000,
        "o'" * 100_000,
        "'" * 200_000 + "@example.com",
        "01/" * 66_000,
        "0/1 " * 50_000,
        "+1" + "/2" * 100_000,
        "+1 2.3 " * 28_000,
        "IBAN" * 50_000,
        "DE89 -" * 33_000,
        "DE89" + " \n" * 100_000,
        "1\u0301" * 100_000,  # an accent on every digit
        "1\u30fc" * 100_000,
        "0123456789 " * 18_000,
        "+4111 1111 1111 1111 " * 9_000,  # a card after a plus: the phone finder is asked each time
        "+1 202 555 0100 4111 1111 1111 1111 " * 5_000,
        "12-" * 66_000 + "12:30",  # hours joined by dashes, to the start of the text
        "10:30 " * 33_000,
        "T-1 " * 50_000,
        "1.1 " * 50_000,
        "1 030/1234567 " * 15_000,  # an area code before a slash after another group, each time
        "01 " * 66_000 + "01/1234567",
        "01 02/" * 33_000,
        "1(" * 100_000,
        "x+1" * 66_000,
        "4111 1111 1111 1111 020 " * 8_000,  # a card and a number that passes with a part of it, each time
        "+44 20 7946 0958 020 7946 0959 " * 6_000,  # a plus number that ends inside the number after it
        "(202) 555 6284 4111 1111 1111 1111 " * 5_000,
        "1 1@a.bc " * 22_000,  # a number before each at sign
        "\u90ae\u7bb1a@b.cd" * 20_000,
        "ab:cd::1 " * 22_000,
        "@x." + "\u4e2da" * 100_000,  # a last label of many changes of script
        "@x." + "1\u4e2d" * 100_000,
        "@x." + "\u4e2d" * 100_000 + "1\u4e2d" * 50_000,
        "@" + "\u4e2d\u3002" * 100_000,  # full stops after an at sign, each one looked back from
        "\u3002" * 200_000,
        "@a\u4e2d" * 60_000,
        "4111 1111 1111 1111-a@b.cn " * 7_000,  # a card that an address cuts, each time
        "4111 1111 1111 1111 1004 " * 8_000,  # a card beside a number that passes with a part of it, each time
        "1\u3002" * 100_000,  # an address of four parts could start at every other place
        "3\uff0e4111111111111111\u3002" * 9_000,  # a card that only one reading of the stops finds, each time
        "DE80 3704 0044 4111 1111 1111 1111 " * 5_000,  # an IBAN that ends inside a card, each time
        "a::" * 66_000,  # names of a program, as many as fit
        "1:2:3:4:5:6:7:" * 14_000,  # an IPv6 address could start at every group
        "2001:db8::1:" * 16_000,
        "1:2:3:4:5:6:7:8-a@b.cd " * 8_000,  # an address that takes the last group of an IPv6 address, each time
        "::." * 66_000,
        "1.1::" * 40_000,
        "::ffff:" + "1." * 100_000,  # one dotted number after an address could start to end
        "a@b.cd\u3002" * 28_000,  # addresses that only one reading of the stops tells apart
    ],
    ids=lambda text: f"{text[:6]!r}x{len(text)}",
)
def test_a_text_built_to_be_slow_is_read_in_linear_time(text: str) -> None:
    """Each of these makes a pattern that starts again inside a run, or that tries every split of one, take seconds
    or minutes; here every pattern starts only where a run starts. The bound is processor time of this thread."""
    assert spent(text) < 3.0
