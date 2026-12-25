"""Redaction (TXT-05): what each pattern finds and what it leaves alone, that matches never overlap, that the counts
are exact, and that the work grows with the text and no faster.

Every value here is documented test data: the card networks' published test numbers, the examples of the IBAN
registry, ``example.com`` and its relatives (RFC 2606), telephone numbers reserved for drama and tests, and the
address blocks reserved for documentation (RFC 5737, RFC 3849).
"""

from __future__ import annotations

import time

import pytest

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
        "DE89 3704 0044 0532 0130 0000",  # too long for Germany
        "ZZ89 3704 0044 0532 0130 00",  # no country of the registry
        "XDE89370400440532013000",  # inside a longer run of letters and digits
        "DE89370400440532013000X",
        "DE89  3704  0044  0532  0130  00",  # two spaces between groups
    ],
)
def test_what_is_no_iban_is_left_alone(text: str) -> None:
    assert only(Kind.IBAN, f"Account {text} today") == f"Account {text} today"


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
        '"ada lovelace"@example.com',  # a quoted local part is not supported
        "ada@[192.0.2.1]",  # nor an address literal
        "x" * 65 + "@example.com",  # a local part longer than 64 characters
    ],
)
def test_what_is_no_email_address_is_left_alone(text: str) -> None:
    assert only(Kind.EMAIL, f"See {text} here") == f"See {text} here"


def test_an_email_address_ends_before_the_sentence_does() -> None:
    assert redact("Mail ada@example.com. Then wait.").text == "Mail [email]. Then wait."
    assert redact("mailto:ada@example.com?subject=x").text == "mailto:[email]?subject=x"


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
        "020 7946 0958",
        "(202) 555-0100",
        "202-555-0100",
        "01 99 00 12 34",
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
    ],
)
def test_what_is_no_phone_number_is_left_alone(text: str) -> None:
    assert only(Kind.PHONE, f"It was {text} then") == f"It was {text} then"


def test_a_phone_number_after_a_date_is_still_found() -> None:
    assert only(Kind.PHONE, "2026-12-25 020 7946 0958") == "2026-12-25 [phone]"


def test_a_number_with_a_plus_ends_where_fifteen_digits_would_be_passed() -> None:
    assert only(Kind.PHONE, "+44 20 7946 0958 20261225") == "[phone] 20261225"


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
        "192.0.2.01",  # a leading zero
        "v1.2.3.4",  # a version
        "Chrome/120.0.6099.109",
        "192.0.2.1a",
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


def test_where_two_kinds_could_claim_the_same_text_the_earlier_kind_wins() -> None:
    """IBANs, emails, cards, phones, IP addresses, in that order: the more a form proves, the earlier. A match never
    overlaps another, so every character of the text is in the answer once or under one mark."""
    assert ALL_KINDS == (Kind.IBAN, Kind.EMAIL, Kind.CARD, Kind.PHONE, Kind.IP)
    # Fifteen digits in groups with a plus: a phone number by its form, a card by its checksum.
    assert redact("+3782 822463 10005") == Redacted("+[card]", counts(card=1))
    assert redact("3782 822463 10005", [Kind.PHONE]).counts == counts(phone=1)
    # A number before an at sign is the local part of an address, whatever else it could be.
    assert redact("+442079460958@sms.example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com") == Redacted("[email]", counts(email=1))
    assert redact("x.4111111111111111@example.com", [Kind.CARD]).text == "x.[card]@example.com"


def test_a_mark_already_in_the_text_is_not_counted() -> None:
    result = redact("He wrote [email] and [card] himself.")
    assert result.text == "He wrote [email] and [card] himself."
    assert result.total == 0


def test_characters_that_show_nothing_do_not_hide_a_number() -> None:
    """A zero-width space inside a number splits it for a pattern and not for a reader: the text is cleaned of such
    characters first (the kernel's ``visible``), and comes back without them."""
    assert redact("card 4111\u200b1111\u200b1111\u200b1111 ok").text == "card [card] ok"
    assert redact("ada\u200b@example.com").text == "[email]"
    assert redact("a\u200bb").text == "ab"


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
        "( 1" * 66_000,
        " " * 200_000,
    ],
    ids=lambda text: f"{text[:6]!r}x{len(text)}",
)
def test_a_text_built_to_be_slow_is_read_in_linear_time(text: str) -> None:
    """Each of these makes a pattern that starts again inside a run, or that tries every split of one, take seconds
    or minutes; here every pattern starts only where a run starts. The bound is processor time of this thread."""
    assert spent(text) < 3.0
