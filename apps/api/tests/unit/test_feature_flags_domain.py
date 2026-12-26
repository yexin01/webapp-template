"""Which rule answers for a caller, and which users a share admits (FLAG-02)."""

from __future__ import annotations

import hashlib
import itertools
import uuid
from uuid import UUID

import pytest

from app.kernel.feature_flags import FeatureFlag
from app.modules.feature_flags.domain import Rule, describe, place, resolve

ALICE = UUID("00000000-0000-4000-8000-00000000a11c")
BOB = UUID("00000000-0000-4000-8000-0000000000b0")
ACME = UUID("00000000-0000-4000-8000-0000000a0001")
GLOBEX = UUID("00000000-0000-4000-8000-0000000a0002")

KEY = "projects.new_board"
OFF_BY_DEFAULT = FeatureFlag(KEY, "A flag made for a test.")
ON_BY_DEFAULT = FeatureFlag(KEY, "A flag made for a test.", default=True)


def everyone(on: bool, share: int = 100, key: str = KEY) -> Rule:
    return Rule(key, None, None, on, share)


def org(org_id: UUID, on: bool, key: str = KEY) -> Rule:
    return Rule(key, org_id, None, on, None)


def user(user_id: UUID, on: bool, key: str = KEY) -> Rule:
    return Rule(key, None, user_id, on, None)


def answer(
    rules: list[Rule], *, org_id: UUID | None = None, who: UUID = ALICE, flag: FeatureFlag = OFF_BY_DEFAULT
) -> bool:
    return resolve(flag, rules, user_id=who, org_id=org_id)


@pytest.mark.parametrize(
    ("rules", "org_id", "flag", "expected"),
    [
        pytest.param([], None, OFF_BY_DEFAULT, False, id="no-rule-default-off"),
        pytest.param([], None, ON_BY_DEFAULT, True, id="no-rule-default-on"),
        pytest.param([everyone(True)], None, OFF_BY_DEFAULT, True, id="everyone-on"),
        pytest.param([everyone(False)], None, ON_BY_DEFAULT, False, id="everyone-off-beats-default"),
        pytest.param([everyone(True, share=0)], None, ON_BY_DEFAULT, False, id="share-0-admits-nobody"),
        pytest.param([everyone(False, share=100)], None, OFF_BY_DEFAULT, False, id="off-whatever-its-share"),
        pytest.param([everyone(False), org(ACME, True)], ACME, OFF_BY_DEFAULT, True, id="org-on-beats-everyone-off"),
        pytest.param([everyone(True), org(ACME, False)], ACME, OFF_BY_DEFAULT, False, id="org-off-beats-everyone-on"),
        pytest.param([everyone(False), org(ACME, True)], None, OFF_BY_DEFAULT, False, id="org-not-in-personal"),
        pytest.param([everyone(False), org(ACME, True)], GLOBEX, OFF_BY_DEFAULT, False, id="org-not-in-another-org"),
        pytest.param([org(ACME, False)], None, ON_BY_DEFAULT, True, id="org-off-not-in-personal"),
        pytest.param([org(ACME, False), user(ALICE, True)], ACME, OFF_BY_DEFAULT, True, id="user-on-beats-org-off"),
        pytest.param([org(ACME, True), user(ALICE, False)], ACME, OFF_BY_DEFAULT, False, id="user-off-beats-org-on"),
        pytest.param([everyone(False), user(ALICE, True)], None, OFF_BY_DEFAULT, True, id="user-on-beats-everyone"),
        pytest.param([everyone(True), user(ALICE, False)], GLOBEX, OFF_BY_DEFAULT, False, id="user-off-beats-everyone"),
        pytest.param([user(BOB, True)], None, OFF_BY_DEFAULT, False, id="another-users-rule"),
        pytest.param([user(BOB, False), everyone(True)], None, OFF_BY_DEFAULT, True, id="another-users-rule-off"),
        pytest.param([everyone(True, key="projects.old")], None, OFF_BY_DEFAULT, False, id="another-keys-rule"),
        pytest.param([user(ALICE, False, key="reports.gone")], None, ON_BY_DEFAULT, True, id="rule-of-no-flag"),
    ],
)
def test_the_most_specific_rule_that_is_the_callers_answers(
    rules: list[Rule], org_id: UUID | None, flag: FeatureFlag, expected: bool
) -> None:
    assert resolve(flag, rules, user_id=ALICE, org_id=org_id) is expected
    assert resolve(flag, reversed(rules), user_id=ALICE, org_id=org_id) is expected  # no rule wins by its place


@pytest.mark.parametrize("context", [None, ACME], ids=["own", "organization"])
def test_every_combination_of_rules_is_answered_by_the_most_specific_one_that_is_the_callers(
    context: UUID | None,
) -> None:
    """FLAG-02, said again for each combination of the default, the caller's rule, their organization's and
    everyone's, among rules of other users, organizations and keys, which must not answer."""
    # Alice's place for the key is 3697: a share of 37 percent admits them, one of 36 does not.
    everyones = [None, (False, 100), (True, 0), (True, 36), (True, 37), (True, 100)]
    seen = 0
    for default, mine, ours, shared in itertools.product(
        (False, True), (None, False, True), (None, False, True), everyones
    ):
        flag = FeatureFlag(KEY, "A flag made for a test.", default=default)
        rules = [
            user(BOB, not default),
            org(GLOBEX, not default),
            everyone(not default, key="projects.old"),
            user(ALICE, not default, key="projects.old"),
        ]
        rules += [user(ALICE, mine)] if mine is not None else []
        rules += [org(ACME, ours)] if ours is not None else []
        rules += [everyone(shared[0], share=shared[1])] if shared is not None else []
        if mine is not None:
            expected = mine
        elif ours is not None and context == ACME:
            expected = ours
        elif shared is not None:
            expected = shared[0] and shared[1] >= 37
        else:
            expected = default
        for order in (rules, rules[::-1]):
            assert resolve(flag, order, user_id=ALICE, org_id=context) is expected, (default, mine, ours, shared)
        seen += 1
    assert seen == 108


def test_a_user_in_two_organizations_gets_each_ones_rule_there_and_neither_in_their_own_context() -> None:
    rules = [everyone(False), org(ACME, True), org(GLOBEX, False)]
    assert answer(rules, org_id=ACME) is True
    assert answer(rules, org_id=GLOBEX) is False
    assert answer(rules, org_id=None) is False
    reverse = [everyone(True), org(ACME, False), org(GLOBEX, True)]
    assert [answer(reverse, org_id=o) for o in (ACME, GLOBEX, None)] == [False, True, True]


def test_a_share_below_100_leaves_the_others_off_even_where_the_default_is_on() -> None:
    assert (place(KEY, ALICE), place(KEY, BOB)) == (3697, 8979)  # worked out as below
    rules = [everyone(True, share=37)]  # places below 3700 are in
    assert resolve(ON_BY_DEFAULT, rules, user_id=ALICE, org_id=None) is True
    assert resolve(ON_BY_DEFAULT, rules, user_id=BOB, org_id=None) is False


@pytest.mark.parametrize(
    ("key", "user_id", "expected"),
    [
        # Each worked out without this code: the first 16 hex digits of
        # ``printf '%s\000%s' KEY USER_ID | shasum -a 256``, as a number modulo 10000 (bc, ibase=16).
        ("feature_flags.example", "00000000-0000-4000-8000-00000000a11c", 823),  # 423ED0F6F6C45D97
        ("feature_flags.example", "00000000-0000-4000-8000-0000000000b0", 6169),  # 7DD2AA67D5823FB9
        ("projects.new_board", "00000000-0000-4000-8000-00000000a11c", 3697),  # ED33EED707F35F01
        ("reports.annual_view", "3f1c2a9e-5b7d-4e21-9c4a-0d8e6f2b1a37", 7195),  # 557E06EC69B99ACB
        ("projects.new_board", "ffffffff-ffff-4fff-bfff-ffffffffffff", 8187),  # F83FD3F541870FEB
    ],
)
def test_a_users_place_is_fixed_by_the_key_and_the_users_id(key: str, user_id: str, expected: int) -> None:
    """A change of the function would move users into and out of every share that is in place."""
    assert place(key, UUID(user_id)) == expected


@pytest.mark.parametrize(("share", "admitted"), [(8, False), (9, True)])
def test_a_user_is_in_while_their_place_is_below_the_share_times_100(share: int, admitted: bool) -> None:
    # Alice's place for the example flag is 823: below 900, not below 800.
    rules = [Rule("feature_flags.example", None, None, True, share)]
    flag = FeatureFlag("feature_flags.example", "A flag made for a test.")
    assert resolve(flag, rules, user_id=ALICE, org_id=None) is admitted


def test_a_share_of_0_admits_not_even_the_user_in_the_first_place() -> None:
    first = UUID("00000000-0000-0000-0000-00000000698d")  # found by counting up: its place for the example flag is 0
    flag = FeatureFlag("feature_flags.example", "A flag made for a test.")
    admitted = [
        resolve(flag, [Rule(flag.key, None, None, True, share)], user_id=first, org_id=None) for share in (0, 1)
    ]

    assert (place(flag.key, first), admitted) == (0, [False, True])


USERS = [uuid.uuid5(uuid.NAMESPACE_URL, f"https://example.com/users/{n}") for n in range(10_000)]


def admitted_by(flag: FeatureFlag, share: int) -> set[UUID]:
    rules = [Rule(flag.key, None, None, True, share)]
    return {who for who in USERS if resolve(flag, rules, user_id=who, org_id=None)}


def test_a_share_of_10_percent_admits_10_percent_of_10000_users() -> None:
    admitted = admitted_by(OFF_BY_DEFAULT, 10)
    assert 900 <= len(admitted) <= 1100, len(admitted)


def test_the_users_in_at_10_percent_stay_in_as_the_share_grows() -> None:
    at_10, at_50 = admitted_by(OFF_BY_DEFAULT, 10), admitted_by(OFF_BY_DEFAULT, 50)
    assert at_10 < at_50
    assert admitted_by(OFF_BY_DEFAULT, 0) == set()
    assert admitted_by(OFF_BY_DEFAULT, 100) == set(USERS)


def test_two_flags_do_not_admit_the_same_tenth() -> None:
    first = admitted_by(FeatureFlag("projects.first", "A flag made for a test."), 10)
    second = admitted_by(FeatureFlag("projects.second", "A flag made for a test."), 10)
    assert 50 <= len(first & second) <= 150, len(first & second)  # near 1%, and far from 10%


def test_a_place_is_the_first_eight_bytes_of_sha_256_over_the_key_a_zero_byte_and_the_id() -> None:
    digest = hashlib.sha256(b"projects.new_board\x00" + str(BOB).encode()).digest()
    assert place(KEY, BOB) == int.from_bytes(digest[:8], "big") % 10_000


@pytest.mark.parametrize(
    "made",
    [
        lambda: Rule(KEY, ACME, ALICE, True, None),  # two subjects
        lambda: Rule(KEY, None, None, True, None),  # everyone's rule without a share
        lambda: Rule(KEY, ACME, None, True, 50),  # an organization's rule with a share
        lambda: Rule(KEY, None, ALICE, True, 50),  # a user's rule with a share
        lambda: Rule(KEY, None, None, True, 101),
        lambda: Rule(KEY, None, None, True, -1),
    ],
)
def test_a_rule_that_the_table_would_refuse_cannot_be_made(made: object) -> None:
    with pytest.raises(ValueError, match="rule"):
        made()  # type: ignore[operator]


@pytest.mark.parametrize(
    ("rule", "told"),
    [
        (None, "none"),
        (everyone(True), "on percent=100"),
        (everyone(True, share=25), "on percent=25"),
        (everyone(False, share=25), "off"),
        (org(ACME, True), "on"),
        (user(ALICE, False), "off"),
    ],
)
def test_a_rule_is_told_as_the_command_prints_it(rule: Rule | None, told: str) -> None:
    assert describe(rule) == told
