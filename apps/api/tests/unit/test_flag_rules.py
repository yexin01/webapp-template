"""Who a flag is on for (FLAG-02, FLAG-03): the rules alone, with no database."""

from __future__ import annotations

from uuid import UUID, uuid5

import pytest

from app.kernel.flags import Flag
from app.modules.flags.domain import MAX_TARGETS, PREVIEW, Match, Rule, bucket, decide

OFF = Flag("tests.off", "Off by default.")
ON = Flag("tests.on", "On by default.", default=True)
USER = UUID("10000000-0000-4000-8000-000000000001")
ORG = UUID("20000000-0000-4000-8000-000000000002")
# A fixed set of subjects, so that each test below answers the same on every run.
SUBJECTS = [uuid5(UUID(int=0), f"subject-{n}") for n in range(2_000)]


def match(
    everyone: bool | None = None,
    percentage: int | None = None,
    *,
    user: bool = False,
    organization: bool = False,
) -> Match:
    return Match(everyone, percentage, targets_user=user, targets_organization=organization)


def on(flag: Flag, found: Match | None, *, org: UUID | None = None) -> bool:
    return decide(flag, found, user_id=USER, org_id=org)


@pytest.mark.parametrize("flag", [OFF, ON])
def test_a_flag_with_no_rule_or_one_that_says_nothing_answers_its_default(flag: Flag) -> None:
    assert on(flag, None) is flag.default
    assert on(flag, match()) is flag.default


def test_off_for_everyone_stops_a_rollout_and_its_targets_and_on_for_everyone_needs_none() -> None:
    for found in (match(False, 100), match(False, user=True), match(False, organization=True)):
        assert on(ON, found, org=ORG) is False
    assert on(OFF, match(True, 0)) is True


def test_a_target_gets_the_flag_whatever_the_percentage() -> None:
    assert on(OFF, match(percentage=0, user=True)) is True
    assert on(OFF, match(percentage=0, organization=True), org=ORG) is True
    assert on(OFF, match(percentage=0)) is False


def test_a_percentage_takes_the_place_of_the_default() -> None:
    assert on(ON, match(percentage=0)) is False
    assert on(OFF, match(percentage=100)) is True


def test_the_percentage_is_of_organizations_in_their_context_and_of_users_in_the_personal_one() -> None:
    user, org = bucket(OFF.key, USER), bucket(OFF.key, ORG)
    assert user != org, "choose IDs whose buckets differ"
    between = match(percentage=max(user, org))  # one of the two is below it, the other is not
    assert on(OFF, between) is (user < org)
    assert on(OFF, between, org=ORG) is (org < user)


def test_growing_a_percentage_never_takes_the_flag_from_anyone_who_had_it() -> None:
    had: set[UUID] = set()
    for percentage in range(101):
        has = {s for s in SUBJECTS if decide(OFF, match(percentage=percentage), user_id=s, org_id=None)}
        assert had <= has, percentage
        had = has
    assert had == set(SUBJECTS)


def test_about_that_share_of_subjects_has_it() -> None:
    for percentage in (1, 10, 50, 90):
        share = sum(bucket(OFF.key, s) < percentage for s in SUBJECTS) * 100 / len(SUBJECTS)
        assert abs(share - percentage) < 3, (percentage, share)


def test_two_flags_at_the_same_percentage_do_not_select_the_same_subjects() -> None:
    one = {s for s in SUBJECTS if bucket("tests.one", s) < 50}
    other = {s for s in SUBJECTS if bucket("tests.other", s) < 50}
    # Independent halves share about a quarter of all; the same half would share a half.
    assert 0.2 * len(SUBJECTS) < len(one & other) < 0.3 * len(SUBJECTS)
    assert 0.2 * len(SUBJECTS) < len(one - other) < 0.3 * len(SUBJECTS)


def test_the_buckets_never_change() -> None:
    """Changing how they are computed would deal every stored percentage anew: these are the numbers to keep. They
    are the first eight bytes of SHA-256("<key>:<subject>"), modulo 100."""
    found = [bucket(key, subject) for key in ("flags.preview", "tests.off") for subject in (USER, ORG)]
    assert found == [72, 81, 23, 61]


def test_a_rule_keeps_each_target_once_and_sorted() -> None:
    first, second = sorted([USER, ORG])
    rule = Rule(users=(second, first, second), organizations=(first, first))
    assert (rule.users, rule.organizations) == ((first, second), (first,))


def test_a_rule_that_says_nothing_is_one_with_nothing_set() -> None:
    assert Rule().says_nothing
    for rule in (Rule(everyone=False), Rule(percentage=0), Rule(users=(USER,)), Rule(organizations=(ORG,))):
        assert not rule.says_nothing, rule


@pytest.mark.parametrize("percentage", [-1, 101])
def test_a_percentage_outside_0_to_100_is_refused(percentage: int) -> None:
    with pytest.raises(ValueError, match="percentage"):
        Rule(percentage=percentage)


def test_a_rule_names_at_most_the_bound_of_each_target() -> None:
    assert len(Rule(users=tuple(SUBJECTS[:MAX_TARGETS])).users) == MAX_TARGETS
    for name in ("users", "organizations"):
        with pytest.raises(ValueError, match=name):
            Rule(**{name: tuple(SUBJECTS[: MAX_TARGETS + 1])})


def test_the_packs_own_flag_is_one_the_browser_may_see_and_off_by_default() -> None:
    assert (PREVIEW.key, PREVIEW.default, PREVIEW.browser_visible) == ("flags.preview", False, True)
