import pytest

from rooms import rules


def test_required_yes_at_75_percent():
    assert [rules.required_yes(n) for n in (2, 3, 4, 5)] == [2, 3, 3, 4]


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
    # 4 people, 3 needed
    assert rules.decide_card(3, 0, 4, 3, expired=False) == "match"
    assert rules.decide_card(1, 2, 4, 3, expired=False) == "no_chance"    # can't reach 3 any more
    assert rules.decide_card(2, 1, 4, 3, expired=False) is None           # last vote could still make it
    assert rules.decide_card(2, 1, 4, 3, expired=True) == "timeout"       # missing vote is not a No
    assert rules.decide_card(0, 0, 2, 2, expired=False) is None
    assert rules.decide_card(1, 1, 2, 2, expired=False) == "no_chance"
