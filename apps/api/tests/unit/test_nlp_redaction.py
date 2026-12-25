"""Redaction (TXT-05): what each pattern finds and what it leaves alone, that matches never overlap, that the counts
are exact, and that the work grows with the text and no faster.

Every value here is documented test data: the card networks' published test numbers, the examples of the IBAN
registry, ``example.com`` and its relatives (RFC 2606), telephone numbers reserved for drama and tests, and the
address blocks reserved for documentation (RFC 5737, RFC 3849).
"""

from __future__ import annotations

import time

import pytest

from app.kernel.text import visible
from app.modules.nlp.domain.redaction import ALL_KINDS, Kind, Redacted, redact


def counts(**found: int) -> dict[Kind, int]:
    return {kind: found.get(kind.value, 0) for kind in Kind}


def only(kind: Kind, text: str) -> str:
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
        "0.4111111111111111",  # the digits after a decimal point
        "4111111111111111.5",
        "0000 0000 0000 0000",  # one digit repeated passes the checksum and is no card
        "0000 0000 0000 0018",  # passes it too, and no card number starts with 0
        "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1",  # groups of one digit
    ],
)
def test_what_is_no_card_number_is_left_alone(text: str) -> None:
    assert only(Kind.CARD, f"Reference {text} of the order") == f"Reference {text} of the order"


def test_a_card_number_is_found_beside_other_numbers() -> None:
    """An expiry date, a security code or an order number next to it does not hide it: a card is some whole groups
    of a run, the first that pass from the left, and the longest of those."""
    assert only(Kind.CARD, "4111 1111 1111 1111 12/27") == "[card] 12/27"
    assert only(Kind.CARD, "order 77 4111111111111111") == "order 77 [card]"
    assert only(Kind.CARD, "4111111111111111,5555555555554444") == "[card],[card]"
    assert only(Kind.CARD, "4111-1111-1111-1111 and 5555 5555 5555 4444") == "[card] and [card]"
    # 4111 1111 1111 1111 123 does not pass as nineteen digits, so the sixteen are the card and the code stays.
    assert only(Kind.CARD, "4111 1111 1111 1111 123") == "[card] 123"


def test_a_decimal_number_beside_a_card_number_does_not_hide_it() -> None:
    assert only(Kind.CARD, "3.14159 4111 1111 1111 1111") == "3.14159 [card]"


def test_what_follows_a_card_number_ends_it() -> None:
    assert only(Kind.CARD, "4111111111111111x") == "[card]x"
    assert only(Kind.CARD, "card4111111111111111_") == "card[card]_"
    assert only(Kind.CARD, "4111 1111 1111 1111.") == "[card]."
    assert only(Kind.CARD, "4111 1111 1111 1111.com") == "[card].com"
    # The mark of a footnote is no digit of the number before it, and stays.
    assert only(Kind.CARD, "4111 1111 1111 1111\u00b9") == "[card]\u00b9"
    assert only(Kind.CARD, "4111 1111 1111 111\u00b9") == "4111 1111 1111 111\u00b9"


def test_after_a_plus_a_number_is_a_card_only_when_it_is_too_long_for_a_phone_number() -> None:
    """A phone number has fifteen digits at most. A line of a diff starts with a plus too."""
    assert redact("+4111 1111 1111 1111") == Redacted("+[card]", counts(card=1))
    assert redact("+4111111111111111") == Redacted("+[card]", counts(card=1))
    assert redact("+3782 822463 10005") == Redacted("[phone]", counts(phone=1))  # fifteen digits that pass
    assert redact("+4222222222222") == Redacted("[phone]", counts(phone=1))  # thirteen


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
    assert only(Kind.IBAN, f"Account {text} today") == f"Account {text} today"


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
    assert "[card]" in only(Kind.CARD, polish)
    assert "[phone]" in only(Kind.PHONE, norwegian)
    assert redact(polish) == Redacted("[iban]", counts(iban=1))
    assert redact(norwegian) == Redacted("[iban]", counts(iban=1))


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
    assert only(Kind.EMAIL, f"See {text} here") == f"See {text} here"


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
    assert only(Kind.EMAIL, text) == expected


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
        "0.0123456789",  # the digits after a decimal point
        "123 456 789.50",  # amounts, with a decimal point and with a decimal comma
        "123 456 789,50",
        "05/12/2026",
        "https://example.com/2024/0123456789/",
    ],
)
def test_what_is_no_phone_number_is_left_alone(text: str) -> None:
    assert only(Kind.PHONE, f"It was {text} then") == f"It was {text} then"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-25 020 7946 0958", "2026-12-25 [phone]"),  # a date before it
        ("020 7946 0958 2026-12-25", "[phone] 2026-12-25"),
        ("10:30 020 7946 0958", "10:30 [phone]"),  # a time before it, and after it
        ("020 7946 0958 10:30", "[phone] 10:30"),
        ("+44 20 7946 0958 10:30", "[phone] 10:30"),
        ("3.5 020 7946 0958", "3.5 [phone]"),  # a decimal number
        ("020 7946 0958 3.5", "[phone] 3.5"),
        ("+44 20 7946 0958 9.30", "[phone] 9.30"),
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
    assert only(Kind.PHONE, text) == expected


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
    assert redact(f"see {text} there", [Kind.PHONE]) == Redacted("see [phone] there", counts(phone=1))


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
        ("net 2001:db8::/32", "net [ip]/32"),
        ("from 192.0.2.1via a proxy", "from [ip]via a proxy"),  # a letter after it ends it
        ("padded 192.000.002.001 so", "padded [ip] so"),  # parts filled up with zeros, as some tools print them
        ("+192.0.2.1 gateway", "+[ip] gateway"),  # a line a diff added
    ],
)
def test_an_ip_address_is_found(text: str, expected: str) -> None:
    assert only(Kind.IP, text) == expected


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
        "2001:db8::1::2",
        "12345::1",
        "x2001:db8::1",
    ],
)
def test_what_is_no_ip_address_is_left_alone(text: str) -> None:
    assert only(Kind.IP, f"see {text} there") == f"see {text} there"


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
    assert redact(text, [Kind.EMAIL]).text == "[email] at 192.0.2.1 with 4111111111111111"
    assert redact(text, [Kind.IP, Kind.CARD]).counts == counts(ip=1, card=1)
    assert redact(text, []) == Redacted(text, counts())


def test_where_two_kinds_could_claim_the_same_text_the_form_that_proves_more_wins() -> None:
    """IBANs, email addresses, IP addresses, card numbers, phone numbers, in that order. A match never overlaps
    another, so every character of the text is in the answer once or under one mark."""
    assert ALL_KINDS == tuple(Kind) == (Kind.IBAN, Kind.EMAIL, Kind.IP, Kind.CARD, Kind.PHONE)
    # Fifteen digits in groups pass the card checksum; with a plus before them they are a phone number.
    assert redact("3782 822463 10005") == Redacted("[card]", counts(card=1))
    assert redact("+3782 822463 10005") == Redacted("[phone]", counts(phone=1))
    assert redact("3782 822463 10005", [Kind.PHONE]) == Redacted("[phone]", counts(phone=1))
    # A number before an at sign is the local part of an address, whatever else it could be.
    assert redact("+442079460958@sms.example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com", [Kind.CARD]).text == "x.[card]@example.com"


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
        (Kind.CARD, "4111 1111 1", "111 1111"),
        (Kind.IBAN, "DE89 3704 0044 0", "532 0130 00"),
        (Kind.EMAIL, "ada1", "@example.com"),
        (Kind.PHONE, "+44 20 7", "946 0958"),
        (Kind.PHONE, "020 7", "946 0958"),
        (Kind.IP, "192.0", ".2.1"),
        (Kind.IP, "2001", ":db8::1"),
    ],
)
def test_a_character_that_shows_nothing_inside_a_match_does_not_hide_it(
    hidden: str, kind: Kind, before: str, after: str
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
    ],
    ids=lambda text: f"{text[:6]!r}x{len(text)}",
)
def test_a_text_built_to_be_slow_is_read_in_linear_time(text: str) -> None:
    """Each of these makes a pattern that starts again inside a run, or that tries every split of one, take seconds
    or minutes; here every pattern starts only where a run starts. The bound is processor time of this thread."""
    assert spent(text) < 3.0
