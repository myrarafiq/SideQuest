"""End-to-end room flow against a real Postgres (APP_DATABASE_URL) with a fake model and a controllable clock.

Skipped when APP_DATABASE_URL isn't set. Every test uses a fresh schema so it never touches real room data.
"""
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rooms import rules
from rooms.model_client import ModelServiceError
from rooms.service import ApiError, RoomService

URL = os.environ.get("APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="APP_DATABASE_URL not set")
IDS = [f"place-{i:03d}" for i in range(60)]


class FakeCatalog:
    def __init__(self):
        self.pool = IDS
        self.pool_for = None          # optional: preferences -> pool, to test loosening

    def eligible_ids(self, borough, when, needs_wheelchair, **preferences):
        self.last_preferences = preferences
        return list(self.pool_for(**preferences) if self.pool_for else self.pool)

    def card(self, activity_id, when):
        return {"id": activity_id, "name": activity_id}

    def one_per_name(self, eligible, shown):
        return list(eligible)

    def google_place_id(self, activity_id):
        return None if activity_id.endswith("9") else "g-" + activity_id


class FakeModel:
    def __init__(self):
        self.down = False
        self.feedback_calls = []
        self.decks = {}
        self.member_categories = {}

    def recommend(self, room_id, round_id, members, eligible, exclude, deck_size, threshold,
                  member_categories=None):
        if self.down:
            raise ModelServiceError("down")
        self.member_categories[round_id] = member_categories
        deck = [a for a in eligible if a not in set(exclude)][:deck_size]
        self.decks.setdefault(round_id, deck)
        assert self.decks[round_id] == deck            # retries must send the same pool
        return {"recommendations": [{"activity_id": a, "position": i} for i, a in enumerate(deck)],
                "mode": "cold_start", "ranker_version": "fake", "feature_schema_version": "x",
                "eligible_pool_size": len(eligible)}

    def feedback(self, payload):
        if self.down:
            raise ModelServiceError("down")
        self.feedback_calls.append(payload)
        return {"status": "ok"}


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)   # 10:00 in New York

    def __call__(self):
        return self.t


@pytest.fixture
def svc():
    schema = "t_" + uuid4().hex[:10]
    eng = create_engine(URL.replace("postgresql://", "postgresql+psycopg://", 1),
                        connect_args={"options": f"-csearch_path={schema}"})
    with eng.begin() as c:
        c.execute(text(f"CREATE SCHEMA {schema}"))
    clock = Clock()
    s = RoomService(eng, FakeCatalog(), FakeModel(), ["Brooklyn", "Manhattan"], ["Restaurants"], ["kids"], clock)
    s.init_schema()
    s.clock_obj = clock
    yield s
    with eng.begin() as c:
        c.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    eng.dispose()


def users(svc, *names):
    return [svc.claim(n, "1234", data_use_consent=True)["username"] for n in names]


def ready_room(svc, names, windows=None):
    us = users(svc, *names)
    code = svc.create_room(us[0])["code"]
    for u in us[1:]:
        svc.join_room(u, code)
    svc.update_settings(us[0], code, {"borough": "Brooklyn", "date": "2026-12-10"})
    for u in us:
        svc.update_intake(u, code, {"windows": windows or [{"start": "18:00", "end": "22:00"}],
                                    "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    return us, code


def vote_one(svc, code, user, vote):
    rnd = svc.state(user, code)["round"]
    assert rnd["status"] == "open"
    svc.vote(user, code, {"round_id": rnd["id"], "position": rnd["position"], "vote": vote})
    return svc.state(user, code)


def vote_card(svc, code, us, votes):
    positions = [svc.state(user, code)["round"]["position"] for user in us]
    assert len(set(positions)) == 1
    for user, vote, position in zip(us, votes, positions):
        svc.vote(user, code, {"round_id": svc.state(user, code)["round"]["id"],
                              "position": position, "vote": vote})
    return svc.state(us[0], code)


def vote_deck(svc, code, us, first_card=None):
    while svc.state(us[0], code)["status"] == "voting":
        rnd = svc.state(us[0], code)["round"]
        if rnd["status"] != "open":
            break
        deck_length = rnd["deck_length"]
        start_position = rnd["position"]
        for position in range(start_position, deck_length):
            current = svc.state(us[0], code)
            if current["status"] != "voting" or current["round"]["id"] != rnd["id"]:
                return current
            votes = first_card if position == 0 and first_card is not None else [False] * len(us)
            vote_card(svc, code, us, votes)
        return svc.state(us[0], code)
    return svc.state(us[0], code)


def test_username_is_permanent_and_its_pin_signs_back_in(svc):
    first = svc.claim("Ali", "1234", data_use_consent=True)
    with pytest.raises(ApiError) as e:
        svc.claim("ali", "9999", data_use_consent=True)
    assert e.value.status == 403
    svc.clock_obj.t += timedelta(days=3)                       # no more 2-hour hold: still taken
    with pytest.raises(ApiError) as e:
        svc.claim("ali", "9999", data_use_consent=True)
    assert e.value.status == 403
    again = svc.claim("ALI", "1234", data_use_consent=True)     # the owner, on a new device
    assert again["username"] == "ali" and again["display_name"] == "Ali"
    assert svc.auth(again["token"]) == "ali"
    with pytest.raises(ApiError) as e:                         # the older device is signed out
        svc.auth(first["token"])
    assert e.value.status == 401


def test_pin_and_username_are_validated(svc):
    for bad in ("123", "12a4", "", None, "12345"):
        with pytest.raises(ApiError) as e:
            svc.claim("bea", bad, data_use_consent=True)
        assert e.value.status == 400
    with pytest.raises(ApiError) as e:
        svc.claim("no spaces allowed", "1234", data_use_consent=True)
    assert e.value.status == 400
    with pytest.raises(ApiError) as e:
        svc.claim("bea", "1234", data_use_consent=False)
    assert e.value.status == 400


def test_wrong_pins_lock_the_name_for_a_while(svc):
    svc.claim("cam", "4321", data_use_consent=True)
    for _ in range(4):
        with pytest.raises(ApiError) as e:
            svc.claim("cam", "0000", data_use_consent=True)
        assert e.value.status == 403
    with pytest.raises(ApiError) as e:                         # 5th wrong PIN locks it
        svc.claim("cam", "0000", data_use_consent=True)
    assert e.value.status == 429
    with pytest.raises(ApiError) as e:                         # even the right PIN waits out the lock
        svc.claim("cam", "4321", data_use_consent=True)
    assert e.value.status == 429
    svc.clock_obj.t += timedelta(minutes=16)
    assert svc.claim("cam", "4321", data_use_consent=True)["username"] == "cam"
    with pytest.raises(ApiError) as e:                         # the count starts over after a success
        svc.claim("cam", "0000", data_use_consent=True)
    assert e.value.status == 403


def test_username_from_before_pins_sets_one_and_is_never_taken_over(svc):
    tok = svc.claim("dee", "1111", data_use_consent=True)["token"]
    with svc.db.begin() as c:                                  # simulate a pre-PIN account
        c.execute(text("UPDATE app_users SET pin_hash=NULL WHERE username='dee'"))
    assert svc.me("dee")["has_pin"] is False
    svc.clock_obj.t += timedelta(days=1)
    with pytest.raises(ApiError) as e:
        svc.claim("dee", "1111", data_use_consent=True)
    assert e.value.status == 409
    assert svc.auth(tok) == "dee"                              # the owner's browser still works
    svc.set_pin("dee", "2468")
    assert svc.me("dee")["has_pin"] is True
    with pytest.raises(ApiError) as e:
        svc.set_pin("dee", "1357")
    assert e.value.status == 409
    assert svc.claim("dee", "2468", data_use_consent=True)["username"] == "dee"


def test_signing_in_on_another_device_keeps_you_in_your_room(svc):
    us, code = ready_room(svc, ["eve", "fay"])
    tok = svc.claim("fay", "1234", data_use_consent=True)["token"]
    assert svc.auth(tok) == "fay"
    assert svc.me("fay")["active_room"] == code
    assert {m["display_name"] for m in svc.state("fay", code)["members"]} == {"eve", "fay"}


def test_deck_request_sends_each_members_categories_and_start_logs_them(svc):
    us = users(svc, "gus", "hal")
    code = svc.create_room(us[0])["code"]
    svc.join_room(us[1], code)
    svc.update_settings(us[0], code, {"borough": "Brooklyn", "date": "2026-12-10"})
    for u, cats in zip(us, (["Restaurants"], ["Restaurants"])):
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": {"categories": cats, "max_price": 4, "toggles": []}, "ready": True})
    svc.start(us[0], code)
    rid = svc.state(us[0], code)["round"]["id"]
    assert svc.model.member_categories[rid] == {"gus": ["Restaurants"], "hal": ["Restaurants"]}
    with svc.db.begin() as c:
        started = c.execute(text("SELECT data FROM app_events WHERE event='started'")).scalar()
    assert set(started["member_preferences"]) == {"gus", "hal"}
    assert started["member_preferences"]["gus"]["form"]["categories"] == ["Restaurants"]


def test_match_waits_until_full_deck_and_picks_approved_card(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai", "dee"])
    svc.start(us[0], code)
    st = svc.state(us[1], code)
    assert st["status"] == "voting" and st["required_yes"] == 3 and st["round"]["position"] == 0
    st = vote_card(svc, code, us, [True, True, True, False])
    assert st["status"] == "voting" and st["round"]["position"] == 1
    with svc.db.begin() as c:
        result = c.execute(text("SELECT outcome, yes_count, no_count FROM app_card_results")).one()
    assert tuple(result) == ("approved", 3, 1)
    for position in range(1, st["round"]["deck_length"]):
        st = vote_card(svc, code, us, [False] * len(us))
    assert st["status"] == "matched"
    assert st["match"]["yes_count"] == 3 and st["match"]["card"]["id"] == "place-000"
    assert len(svc.model.feedback_calls) == len(us) * rules.DECK_SIZE


def test_each_person_moves_on_independently_and_votes_all_cards(svc):
    us, code = ready_room(svc, ["ana", "ben"])
    svc.update_settings(us[0], code, {"required_yes": 1})
    svc.start(us[0], code)
    first = svc.state(us[0], code)["round"]
    vote_one(svc, code, us[0], True)
    assert svc.state(us[0], code)["round"]["position"] == 1
    assert svc.state(us[1], code)["round"]["position"] == 0
    vote_one(svc, code, us[0], False)
    assert svc.state(us[0], code)["round"]["position"] == 2
    # The second person is still on card zero, and their vote resolves only that card.
    vote_one(svc, code, us[1], False)
    assert svc.state(us[1], code)["round"]["position"] == 1
    with svc.db.begin() as c:
        results = c.execute(text("SELECT position, outcome, yes_count, no_count FROM app_card_results "
                                 "WHERE round_id=:r ORDER BY position"), {"r": first["id"]}).all()
    assert [tuple(row) for row in results] == [(0, "approved", 1, 1)]


def test_cards_resolve_after_all_people_vote_without_timeout(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    svc.start(us[0], code)
    svc.clock_obj.t += timedelta(seconds=31)
    st = svc.state(us[0], code)
    assert st["round"]["position"] == 0 and st["round"]["voted_count"] == 0
    vote_one(svc, code, us[0], True)
    vote_one(svc, code, us[1], False)
    st = svc.state(us[0], code)
    assert st["round"]["position"] == 1
    st = svc.state(us[2], code)
    assert st["round"]["position"] == 0 and st["round"]["voted_count"] == 2
    with svc.db.begin() as c:
        assert c.execute(text("SELECT count(*) FROM app_card_results")).scalar() == 0
    vote_one(svc, code, us[2], False)
    assert svc.state(us[0], code)["round"]["position"] == 1
    with svc.db.begin() as c:
        row = c.execute(text("SELECT outcome, yes_count, no_count FROM app_card_results")).one()
    assert tuple(row) == ("not_approved", 1, 2)


def test_vote_is_final_and_stale_card_rejected(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    svc.start(us[0], code)
    rnd = svc.state(us[0], code)["round"]
    body = {"round_id": rnd["id"], "position": 0, "vote": True}
    assert svc.vote(us[0], code, body)["recorded"] is True
    with pytest.raises(ApiError) as e:
        svc.vote(us[0], code, {**body, "vote": False})
    assert e.value.status == 409
    # Another member can still vote on that shared card while the first member moves on.
    assert svc.vote(us[1], code, body)["recorded"] is True
    assert svc.state(us[0], code)["round"]["position"] == 1


def test_five_rounds_then_keep_going_or_revise(svc):
    us, code = ready_room(svc, ["ana", "ben"])
    svc.start(us[0], code)
    while svc.state(us[0], code)["status"] == "voting":
        vote_deck(svc, code, us)
    st = svc.state(us[0], code)
    assert st["status"] == "no_match" and st["no_match"]["reason"] == "rounds"
    with pytest.raises(ApiError):
        svc.continue_room(us[1], code, "keep_going")              # host only
    svc.continue_room(us[0], code, "keep_going")
    st = svc.state(us[0], code)
    assert st["status"] == "voting" and st["round"]["round_no"] == 6 and st["round"]["card"]["id"] == "place-040"


def test_out_of_places_offers_only_revise(svc):
    svc.catalog.pool = IDS[:10]
    us, code = ready_room(svc, ["ana", "ben"])
    svc.start(us[0], code)
    while svc.state(us[0], code)["status"] == "voting":
        vote_deck(svc, code, us)
    st = svc.state(us[0], code)
    assert st["status"] == "no_match" and st["no_match"]["can_keep_going"] is False
    with pytest.raises(ApiError):
        svc.continue_room(us[0], code, "keep_going")
    svc.continue_room(us[0], code, "revise")
    assert svc.state(us[0], code)["status"] == "lobby"


def test_join_rules(svc):
    us, code = ready_room(svc, ["ana", "ben"])
    late, other = users(svc, "zed", "yan")
    svc.create_room(other)
    with pytest.raises(ApiError) as e:
        svc.join_room(other, code)
    assert "already in room" in e.value.message                  # one active room per username
    svc.start(us[0], code)
    with pytest.raises(ApiError) as e:
        svc.join_room(late, code)
    assert e.value.status == 409 and "started" in e.value.message


def test_start_blocked_until_ready_and_overlapping(svc):
    us = users(svc, "ana", "ben")
    code = svc.create_room(us[0])["code"]
    svc.join_room(us[1], code)
    svc.update_settings(us[0], code, {"borough": "Brooklyn", "date": "2026-12-10"})
    svc.update_intake(us[0], code, {"windows": [{"start": "18:00", "end": "19:00"}], "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    with pytest.raises(ApiError) as e:
        svc.start(us[0], code)
    assert "ben" in e.value.message
    svc.update_intake(us[1], code, {"windows": [{"start": "18:45", "end": "20:00"}], "needs_wheelchair": True,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    with pytest.raises(ApiError) as e:                         # only 15 minutes in common
        svc.start(us[0], code)
    assert "overlap" in e.value.message


def test_model_outage_keeps_round_pending_and_retries(svc):
    us, code = ready_room(svc, ["ana", "ben"])
    svc.model.down = True
    svc.start(us[0], code)
    st = svc.state(us[0], code)
    assert st["status"] == "voting" and st["round"]["status"] == "pending" and st["model_error"]
    svc.model.down = False
    svc._fill_pending(code, force=True)
    st = svc.state(us[0], code)
    assert st["round"]["status"] == "open" and st["model_error"] is None


def test_feedback_survives_model_outage(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    svc.start(us[0], code)
    svc.model.down = True
    vote_one(svc, code, us[0], True)
    assert svc.model.feedback_calls == []
    svc.model.down = False
    assert svc.flush_outbox(force=True) == 1
    assert svc.model.feedback_calls[0]["username"] == "ana"


def test_state_never_leaks_other_votes(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    svc.start(us[0], code)
    vote_one(svc, code, us[0], True)
    st = svc.state(us[1], code)
    assert st["round"]["voted_count"] == 1 and st["round"]["my_vote"] is None
    assert all(set(m) == {"display_name", "is_creator", "is_me", "ready", "in_cohort"} for m in st["members"])


def test_host_configures_yes_count_below_room_size(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    assert svc.state(us[0], code)["required_yes"] == 3  # 75% rounded up, including unanimity
    svc.update_settings(us[0], code, {"required_yes": 1})
    assert svc.state(us[0], code)["required_yes"] == 1
    svc.update_settings(us[0], code, {"required_yes": 3})
    assert svc.state(us[0], code)["required_yes"] == 3
    with pytest.raises(ApiError) as e:
        svc.update_settings(us[0], code, {"required_yes": 4})
    assert e.value.status == 400
    svc.start(us[0], code)
    assert svc.state(us[0], code)["required_yes"] == 3


# -- nobody can hold a room hostage ------------------------------------------------------------------------
def finish_my_deck(svc, code, user, vote=False):
    while True:
        rnd = svc.state(user, code).get("round") or {}
        if rnd.get("status") != "open":
            return rnd
        svc.vote(user, code, {"round_id": rnd["id"], "position": rnd["position"], "vote": vote})


def test_someone_leaving_mid_deck_does_not_freeze_the_room(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai", "dee"])          # 3 of 4 needed
    svc.start(us[0], code)
    first = svc.state(us[0], code)["round"]
    for u in us[:3]:                                                   # three people say Yes to card 1
        svc.vote(u, code, {"round_id": first["id"], "position": 0, "vote": True})
    svc.leave(us[3], code)                                             # dee leaves without voting
    for u in us[:3]:
        finish_my_deck(svc, code, u)
    st = svc.state(us[0], code)
    assert st["status"] == "matched"
    assert st["match"]["yes_count"] == 3 and st["match"]["cohort_size"] == 4


def test_leaving_after_others_finished_settles_the_deck_at_once(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])                 # 3 of 3 needed
    svc.update_settings(us[0], code, {"required_yes": 2})
    for u in us:
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    svc.start(us[0], code)
    finish_my_deck(svc, code, us[0], vote=True)
    finish_my_deck(svc, code, us[1], vote=True)
    assert svc.state(us[0], code)["round"]["waiting_count"] == 1
    svc.leave(us[2], code)                                            # cai never voted, then leaves
    assert svc.state(us[0], code)["status"] == "matched"


def test_host_can_finish_a_deck_when_someone_goes_quiet(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])                 # 3 of 3 needed
    svc.update_settings(us[0], code, {"required_yes": 2})
    for u in us:
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    svc.start(us[0], code)
    rid = svc.state(us[0], code)["round"]["id"]
    finish_my_deck(svc, code, us[1], vote=True)
    with pytest.raises(ApiError) as e:                                 # not the host
        svc.finish_deck(us[1], code, {"round_id": rid})
    assert e.value.status == 403
    with pytest.raises(ApiError):                                      # host hasn't finished their own deck yet
        svc.finish_deck(us[0], code, {"round_id": rid})
    finish_my_deck(svc, code, us[0], vote=True)
    rnd = svc.state(us[0], code)["round"]
    assert rnd["status"] == "complete" and rnd["waiting_count"] == 1 and rnd["can_finish"] is True
    assert svc.state(us[1], code)["round"]["can_finish"] is False
    svc.finish_deck(us[0], code, {"round_id": rid})                    # cai went quiet: their votes are missing
    st = svc.state(us[0], code)
    assert st["status"] == "matched" and st["match"]["yes_count"] == 2


def test_finishing_early_without_enough_yes_deals_the_next_deck(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])                 # 3 of 3 needed
    svc.start(us[0], code)
    rid = svc.state(us[0], code)["round"]["id"]
    finish_my_deck(svc, code, us[0], vote=True)
    finish_my_deck(svc, code, us[1], vote=True)                        # 2 Yes, cai silent: never a Yes
    svc.finish_deck(us[0], code, {"round_id": rid})
    st = svc.state(us[0], code)
    assert st["status"] == "voting" and st["round"]["id"] != rid


def test_host_left_lets_a_finished_voter_finish(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai"])
    svc.update_settings(us[0], code, {"required_yes": 1})
    for u in us:
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    svc.start(us[0], code)
    rid = svc.state(us[0], code)["round"]["id"]
    svc.leave(us[0], code)                                             # the host leaves
    finish_my_deck(svc, code, us[1], vote=False)
    assert svc.state(us[1], code)["round"]["can_finish"] is True
    svc.finish_deck(us[1], code, {"round_id": rid})
    assert svc.state(us[1], code)["round"]["id"] != rid                # nobody said Yes: next deck


def test_too_few_people_left_stops_with_a_reason(svc):
    us, code = ready_room(svc, ["ana", "ben", "cai", "dee"])          # 3 of 4 needed
    svc.start(us[0], code)
    svc.leave(us[2], code)
    svc.leave(us[3], code)                                             # only 2 left: 3 Yes is impossible
    finish_my_deck(svc, code, us[0], vote=True)
    finish_my_deck(svc, code, us[1], vote=True)
    st = svc.state(us[0], code)
    assert st["status"] == "no_match" and st["no_match"]["reason"] == "not_enough_people"
    assert st["no_match"]["can_keep_going"] is False
    with pytest.raises(ApiError):
        svc.continue_room(us[0], code, "keep_going")
    svc.continue_room(us[0], code, "revise")                           # back to the lobby, lower the count
    svc.update_settings(us[0], code, {"required_yes": 2})
    for u in us[:2]:
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": {"categories": ["Restaurants"], "max_price": 4, "toggles": []},
                                    "ready": True})
    svc.start(us[0], code)                                             # restarts even though dee and cai left
    finish_my_deck(svc, code, us[0], vote=True)
    finish_my_deck(svc, code, us[1], vote=True)
    assert svc.state(us[0], code)["status"] == "matched"


class FakePhotos:
    enabled = True

    def __init__(self):
        self.prefetched, self.looked_up = [], []

    def prefetch(self, place_ids):
        self.prefetched.extend(place_ids)

    def photo(self, place_id):
        self.looked_up.append(place_id)
        return {"url": f"https://img.example/{place_id}", "author": "A", "author_uri": None}


def test_photos_only_for_cards_dealt_to_your_room(svc):
    svc.photos = FakePhotos()
    us, code = ready_room(svc, ["ivy", "jon"])
    outsider = users(svc, "kim")[0]
    svc.start(us[0], code)
    card = svc.state(us[0], code)["round"]["card"]
    assert card["photo_path"] == f"/api/rooms/{code}/photos/{card['id']}"
    assert svc.photos.prefetched[:1] == ["g-" + card["id"]]          # the dealt deck was warmed
    assert svc.photo(us[1], code, card["id"])["photo"]["url"].endswith(card["id"])
    with pytest.raises(ApiError) as e:                               # not in the room
        svc.photo(outsider, code, card["id"])
    assert e.value.status == 403
    with pytest.raises(ApiError) as e:                               # never dealt here
        svc.photo(us[0], code, "place-059")
    assert e.value.status == 404
    assert svc.photos.looked_up == ["g-" + card["id"]]


def test_cards_have_no_photo_path_without_photos(svc):
    us, code = ready_room(svc, ["lea", "max"])
    svc.start(us[0], code)
    assert "photo_path" not in svc.state(us[0], code)["round"]["card"]
    assert svc.photo(us[0], code, "place-000") == {"photo": None}


def test_match_lists_every_other_approved_place(svc):
    us, code = ready_room(svc, ["nia", "oli"])
    svc.start(us[0], code)
    deck = None
    for pos in range(8):
        st = svc.state(us[0], code)
        deck = deck or st["round"]
        vote_card(svc, code, us, [True, True] if pos in (1, 4, 6) else [True, False] if pos == 2 else [False, False])
    st = svc.state(us[0], code)
    assert st["status"] == "matched"
    assert st["match"]["card"]["id"] == IDS[1]                     # ties go to the earlier card
    assert [o["card"]["id"] for o in st["match"]["also_approved"]] == [IDS[4], IDS[6]]
    assert all(o["yes_count"] == 2 for o in st["match"]["also_approved"])


def form_room(svc, names, forms):
    us = users(svc, *names)
    code = svc.create_room(us[0])["code"]
    for u in us[1:]:
        svc.join_room(u, code)
    svc.update_settings(us[0], code, {"borough": "Brooklyn", "date": "2026-12-10"})
    for u, form in zip(us, forms):
        svc.update_intake(u, code, {"windows": [{"start": "18:00", "end": "22:00"}], "needs_wheelchair": False,
                                    "form": form, "ready": True})
    return us, code


def test_a_short_pool_drops_the_extra_filters_and_says_so(svc):
    # with the Kid-friendly filter only 1 place fits; without it there are plenty
    svc.catalog.pool_for = lambda categories, max_price, toggles: IDS[:1] if toggles else IDS[:30]
    us, code = form_room(svc, ["ivy", "joe"], [
        {"categories": ["Restaurants"], "max_price": 0, "toggles": ["kids"]},
        {"categories": ["Restaurants"], "max_price": 2, "toggles": []}])
    svc.start(us[0], code)
    rnd = svc.state(us[0], code)["round"]
    assert rnd["deck_length"] == 8
    assert "extra filters" in rnd["notice"]
    assert svc.catalog.last_preferences["categories"] == ["Restaurants"]   # activities never loosened


def test_a_short_pool_without_extra_filters_goes_one_price_step_higher(svc):
    svc.catalog.pool_for = lambda categories, max_price, toggles: IDS[:3] if max_price <= 1 else IDS[:20]
    us, code = form_room(svc, ["kai", "luz"], [
        {"categories": ["Restaurants"], "max_price": 0, "toggles": []},
        {"categories": ["Restaurants"], "max_price": 3, "toggles": []}])
    svc.start(us[0], code)
    rnd = svc.state(us[0], code)["round"]
    assert rnd["deck_length"] == 8 and "price step" in rnd["notice"]
    assert svc.catalog.last_preferences["max_price"] == 2      # lowest budget 0 -> group cap 1 -> loosened to 2


def test_a_full_pool_is_never_loosened(svc):
    us, code = form_room(svc, ["max", "nell"], [
        {"categories": ["Restaurants"], "max_price": 1, "toggles": ["kids"]},
        {"categories": ["Restaurants"], "max_price": 1, "toggles": []}])
    svc.start(us[0], code)
    rnd = svc.state(us[0], code)["round"]
    assert rnd["deck_length"] == 8 and rnd["notice"] is None
    assert svc.catalog.last_preferences["toggles"] == ["kids"]


def test_when_even_loosening_leaves_a_few_places_they_are_still_dealt(svc):
    svc.catalog.pool_for = lambda categories, max_price, toggles: IDS[:1] if toggles else IDS[:3]
    us, code = form_room(svc, ["ora", "pip"], [
        {"categories": ["Restaurants"], "max_price": 4, "toggles": ["kids"]},
        {"categories": ["Restaurants"], "max_price": 4, "toggles": []}])
    svc.start(us[0], code)
    rnd = svc.state(us[0], code)["round"]
    assert rnd["deck_length"] == 3 and "extra filters" in rnd["notice"]
