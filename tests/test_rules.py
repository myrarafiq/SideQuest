import pytest

from rooms import rules
from rooms.service import RoomService


def test_required_yes_at_75_percent():
    assert [rules.required_yes(n) for n in (2, 3, 4, 5)] == [2, 3, 3, 4]
    assert [rules.default_required_yes(n) for n in (1, 2, 3, 4, 5)] == [1, 2, 3, 3, 4]


def test_username_normalized_and_validated():
    assert rules.normalize_username("  Ali_99 ") == ("ali_99", "Ali_99")
    for bad in ("ab", "x" * 21, "has space", "émoji", ""):
        with pytest.raises(ValueError):
            rules.normalize_username(bad)


def test_room_code_has_no_lookalikes():
    for _ in range(200):
        code = rules.new_room_code()
        assert len(code) == 6 and not set(code) & set("01OIL")
    assert rules.normalize_code(" k7p-2qx ") == "K7P2QX"


def test_windows_are_validated_and_merged():
    assert rules.parse_windows([{"start": "18:00", "end": "20:00"}, {"start": "14:00", "end": "18:30"}]) == \
        [{"start": "14:00", "end": "20:00"}]
    with pytest.raises(ValueError):
        rules.parse_windows([{"start": "20:00", "end": "19:00"}])
    with pytest.raises(ValueError):
        rules.parse_windows([])


def test_common_window_is_earliest_overlap_of_at_least_30_minutes():
    a = [{"start": "12:00", "end": "12:20"}, {"start": "14:00", "end": "19:00"}]
    b = [{"start": "12:00", "end": "13:00"}, {"start": "17:00", "end": "22:00"}]
    assert rules.common_window([a, b]) == (17 * 60, 19 * 60)     # 12:00–12:20 is too short
    assert rules.common_window([a, [{"start": "20:00", "end": "21:00"}]]) is None
    assert rules.common_window([b], not_before=18 * 60) == (18 * 60, 22 * 60)   # today: nothing in the past


def test_card_decisions():
    # Results are resolved only after the whole group votes on a card.
    # decide_card(yes, no, still_to_vote, needed, finished_early)
    assert rules.decide_card(3, 0, 1, 3) is None                 # someone still in the room hasn't voted
    assert rules.decide_card(3, 1, 0, 3) == "approved"
    assert rules.decide_card(1, 3, 0, 3) == "not_approved"
    assert rules.decide_card(0, 0, 2, 1) is None
    assert rules.decide_card(3, 0, 0, 3) == "approved"           # the 4th person left: 3 of 4 still wins
    assert rules.decide_card(2, 0, 1, 3, finished_early=True) == "not_approved"   # missing vote is not a Yes
    assert rules.decide_card(3, 0, 1, 3, finished_early=True) == "approved"


@pytest.mark.parametrize(
    ("budgets", "expected"),
    [([0, 2], 1), ([1, 3], 2), ([3, 3], 4), ([4, 4], 4)],
)
def test_group_budget_allows_one_tier_above_the_lowest_choice(budgets, expected):
    members = [
        {"username": f"u{i}", "form": {"categories": ["Restaurants"], "max_price": price, "toggles": []}}
        for i, price in enumerate(budgets)
    ]
    categories, max_price, toggles = RoomService._group_preferences(
        None, members, [member["username"] for member in members]
    )
    assert categories == ["Restaurants"]
    assert max_price == expected
    assert toggles == []
