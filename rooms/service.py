"""Room, voting and session logic on Postgres.

State machine (one row per room, locked with SELECT ... FOR UPDATE for every change):

  lobby ──Start──▶ voting ──full deck contains approved card──▶ matched
    ▲                 │
    │                 └─5 rounds with no match / out of places──▶ no_match ──keep going──▶ voting
    └──────────────────────────────────── revise ◀──────────────────────────┘

Everyone votes through the same deck at their own pace, so one person's vote never makes them wait on
another person before seeing the next card. Card results resolve once the full cohort has voted on that
card. Agreement is checked after every member finishes the deck. There is no background worker: votes and
polls resolve completed cards and finish the deck.

Nobody can hold a room hostage: someone who leaves stops counting as "still to vote" (their votes so far
still count, and the Yes count needed stays the same). If someone just goes quiet, the host (or anyone still
voting, if the host has left) can finish the deck once they've finished it themselves; missing votes are then
no vote. If too few people are left to ever reach the Yes count, the room stops with a clear reason.

Each round's deck comes from the recommender service. A round is first saved as `pending` with its exact
eligible pool, then the service is called outside the lock; a retry re-sends the same round id and pool,
which the service answers with the same deck.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from rooms import rules
from rooms.model_client import ModelServiceError

NYC = ZoneInfo("America/New_York")
ROOM_IDLE = timedelta(hours=6)      # an untouched room stops counting as your "active room"
FORM_VERSION = "v2_preference_filters"
DATA_USE_CONSENT_VERSION = "2026-12-09-v1"
ACTIVE = ("lobby", "voting", "no_match")
SCHEMA = Path(__file__).with_name("schema.sql")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


PIN_ITERATIONS = 200_000


def _hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, PIN_ITERATIONS)
    return f"pbkdf2_sha256${PIN_ITERATIONS}${salt.hex()}${digest.hex()}"


def _pin_matches(pin: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


def _username(raw) -> tuple[str, str]:
    try:
        return rules.normalize_username(raw)
    except ValueError as e:
        raise ApiError(400, str(e))


def _pin(raw) -> str:
    try:
        return rules.normalize_pin(raw)
    except ValueError as e:
        raise ApiError(400, str(e))


def _j(value) -> str:
    return json.dumps(value)


LOOSENED_NOTICES = {
    ("extra_filters",): "Only a few places matched everyone's extra filters, so this deck also has places "
                        "without them.",
    ("budget",): "Only a few places fit everyone's budget, so this deck goes one price step higher.",
    ("extra_filters", "budget"): "Only a few places matched everyone's answers, so this deck also has places "
                                 "without the extra filters, up to one price step higher.",
}


class RoomService:
    def __init__(self, engine, catalog, model, boroughs, categories, toggles, clock=None):
        self.db = engine
        self.catalog = catalog
        self.model = model
        self.boroughs = list(boroughs)
        self.categories = list(categories)
        self.toggles = list(toggles)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._fill_attempts: dict[str, float] = {}
        self.photos = None   # optional rooms.photos.PhotoService; without it cards use category artwork
        self._last_flush = 0.0
        self._flush_lock = threading.Lock()

    def init_schema(self):
        with self.db.begin() as c:
            c.exec_driver_sql(SCHEMA.read_text())

    def now(self) -> datetime:
        return self.clock()

    def today_nyc(self) -> date:
        return self.now().astimezone(NYC).date()

    # -- sessions -------------------------------------------------------------------------------
    def claim(self, raw_username: str, raw_pin=None, data_use_consent: bool = False) -> dict:
        """Create a username with a PIN, or sign its owner back in (any device) with that PIN.

        Usernames are permanent: once taken, only the matching PIN opens them, so a person's votes and
        form answers stay linked to one profile. Signing in replaces the session token, so an older
        device is signed out. Wrong PINs lock the name for a while after MAX_PIN_FAILURES in a row.
        """
        if data_use_consent is not True:
            raise ApiError(400, "Review and accept the data-use notice to continue.")
        key, display = _username(raw_username)
        pin = _pin(raw_pin)
        token = secrets.token_urlsafe(32)
        now = self.now()
        error = None
        with self.db.begin() as c:   # failures must commit, so errors are raised after the block
            row = c.execute(text("SELECT display_name, pin_hash, pin_failures, pin_locked_until FROM app_users "
                                 "WHERE username=:u FOR UPDATE"), {"u": key}).mappings().first()
            if row is None:
                try:
                    with c.begin_nested():
                        c.execute(text("INSERT INTO app_users (username, display_name, token_hash, last_seen, "
                                       "data_use_consent_version, data_use_consent_at, pin_hash) "
                                       "VALUES (:u, :d, :h, :n, :cv, :ca, :p)"),
                                  {"u": key, "d": display, "h": _hash(token), "n": now,
                                   "cv": DATA_USE_CONSENT_VERSION, "ca": now, "p": _hash_pin(pin)})
                except IntegrityError:
                    error = (409, "That username was just taken. Try again.")
                else:
                    self._event(c, None, key, "username_claimed", {
                        "data_use_consent_version": DATA_USE_CONSENT_VERSION,
                    })
            elif row["pin_hash"] is None:
                error = (409, "That username is taken. Pick another one.")
            elif row["pin_locked_until"] is not None and row["pin_locked_until"] > now:
                minutes = math.ceil((row["pin_locked_until"] - now).total_seconds() / 60)
                error = (429, f"Too many wrong PINs. Try again in {minutes} min.")
            elif not _pin_matches(pin, row["pin_hash"]):
                failures = row["pin_failures"] + 1
                locked = failures >= rules.MAX_PIN_FAILURES
                c.execute(text("UPDATE app_users SET pin_failures=:f, pin_locked_until=:l WHERE username=:u"),
                          {"f": 0 if locked else failures,
                           "l": now + timedelta(minutes=rules.PIN_LOCK_MINUTES) if locked else None, "u": key})
                self._event(c, None, key, "sign_in_failed", {"locked": locked})
                error = ((429, f"Too many wrong PINs. Try again in {rules.PIN_LOCK_MINUTES} min.") if locked else
                         (403, "That username is taken, or the PIN is wrong."))
            else:
                display = row["display_name"]
                c.execute(text("UPDATE app_users SET token_hash=:h, last_seen=:n, pin_failures=0, "
                               "pin_locked_until=NULL, data_use_consent_version=:cv, data_use_consent_at=:ca "
                               "WHERE username=:u"),
                          {"h": _hash(token), "n": now, "cv": DATA_USE_CONSENT_VERSION, "ca": now, "u": key})
                self._event(c, None, key, "signed_in", {
                    "data_use_consent_version": DATA_USE_CONSENT_VERSION,
                })
        if error:
            raise ApiError(*error)
        return {"token": token, "username": key, "display_name": display}

    def set_pin(self, username: str, raw_pin) -> dict:
        """Give a username from before PINs its PIN (only once; it can't be changed this way)."""
        pin = _pin(raw_pin)
        with self.db.begin() as c:
            done = c.execute(text("UPDATE app_users SET pin_hash=:p WHERE username=:u AND pin_hash IS NULL"),
                             {"p": _hash_pin(pin), "u": username}).rowcount
            if done:
                self._event(c, None, username, "pin_set", {})
        if not done:
            raise ApiError(409, "You already have a PIN.")
        return {"ok": True}

    def auth(self, token: str | None) -> str:
        if not token:
            raise ApiError(401, "Pick a username first.")
        now = self.now()
        with self.db.begin() as c:
            row = c.execute(text("SELECT username, last_seen FROM app_users WHERE token_hash=:h"),
                            {"h": _hash(token)}).mappings().first()
            if not row:
                raise ApiError(401, "Your session ended. Pick a username to continue.")
            if row["last_seen"] < now - timedelta(seconds=30):
                c.execute(text("UPDATE app_users SET last_seen=:n WHERE username=:u"), {"n": now, "u": row["username"]})
        return row["username"]

    def me(self, username: str) -> dict:
        with self.db.begin() as c:
            u = c.execute(text("SELECT display_name, data_use_consent_version, pin_hash IS NOT NULL AS has_pin "
                               "FROM app_users WHERE username=:u"), {"u": username}).mappings().first()
            room = self._active_room_code(c, username)
        return {"username": username, "display_name": u["display_name"] if u else username,
                "data_use_consent_version": u["data_use_consent_version"] if u else None,
                "has_pin": bool(u["has_pin"]) if u else False,
                "active_room": room}

    def has_current_data_use_consent(self, username: str) -> bool:
        with self.db.begin() as c:
            version = c.execute(text("SELECT data_use_consent_version FROM app_users WHERE username=:u"),
                                {"u": username}).scalar()
        return version == DATA_USE_CONSENT_VERSION

    def record_data_use_consent(self, username: str) -> dict:
        now = self.now()
        with self.db.begin() as c:
            c.execute(text("UPDATE app_users SET data_use_consent_version=:v, data_use_consent_at=:n "
                           "WHERE username=:u"),
                      {"v": DATA_USE_CONSENT_VERSION, "n": now, "u": username})
            self._event(c, None, username, "data_use_consent_granted", {
                "data_use_consent_version": DATA_USE_CONSENT_VERSION,
            })
        return {"ok": True}

    def _active_room_code(self, c, username: str) -> str | None:
        """The room this user is still in (a matched room counts until they tap Done, so a refresh keeps the result)."""
        return c.execute(text(
            "SELECT r.code FROM app_room_members m JOIN app_rooms r ON r.id = m.room_id "
            "WHERE m.username=:u AND m.left_at IS NULL AND r.status IN ('lobby','voting','no_match','matched') "
            "AND r.updated_at > :since ORDER BY m.joined_at DESC LIMIT 1"),
            {"u": username, "since": self.now() - ROOM_IDLE}).scalar()

    # -- rooms -----------------------------------------------------------------------------------
    def create_room(self, username: str) -> dict:
        with self.db.begin() as c:
            existing = self._active_room_code(c, username)
            if existing:
                raise ApiError(409, f"You're already in room {existing}. Leave it first.")
            for _ in range(8):
                code = rules.new_room_code()
                room_id = str(uuid4())
                try:
                    with c.begin_nested():
                        c.execute(text("INSERT INTO app_rooms (id, code, creator, outing_date, updated_at) "
                                       "VALUES (:id, :code, :u, :d, :n)"),
                                  {"id": room_id, "code": code, "u": username, "d": self.today_nyc(), "n": self.now()})
                    break
                except IntegrityError:
                    continue
            else:
                raise ApiError(503, "Couldn't make a room code. Try again.")
            c.execute(text("INSERT INTO app_room_members (room_id, username) VALUES (:r, :u)"),
                      {"r": room_id, "u": username})
            self._event(c, room_id, username, "room_created", {"code": code})
        return {"code": code}

    def join_room(self, username: str, raw_code: str) -> dict:
        code = rules.normalize_code(raw_code)
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            member = c.execute(text("SELECT left_at FROM app_room_members WHERE room_id=:r AND username=:u"),
                               {"r": room["id"], "u": username}).mappings().first()
            if member and member["left_at"] is None and room["status"] in ACTIVE:
                return {"code": code}                       # already in: joining again is harmless
            if room["status"] in ("matched", "closed"):
                raise ApiError(410, "This room has ended.")
            if room["started"]:
                raise ApiError(409, "Voting has already started in this room.")
            existing = self._active_room_code(c, username)
            if existing and existing != code:
                raise ApiError(409, f"You're already in room {existing}. Leave it first.")
            n = c.execute(text("SELECT count(*) FROM app_room_members WHERE room_id=:r AND left_at IS NULL"),
                          {"r": room["id"]}).scalar()
            if n >= rules.MAX_MEMBERS:
                raise ApiError(409, f"This room is full ({rules.MAX_MEMBERS} people max).")
            if member:
                c.execute(text("UPDATE app_room_members SET left_at=NULL, ready=FALSE, joined_at=:n "
                               "WHERE room_id=:r AND username=:u"), {"r": room["id"], "u": username, "n": self.now()})
            else:
                c.execute(text("INSERT INTO app_room_members (room_id, username) VALUES (:r, :u)"),
                          {"r": room["id"], "u": username})
            self._touch(c, room["id"])
            self._event(c, room["id"], username, "joined", {})
        return {"code": code}

    def leave(self, username: str, code: str) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._member(c, room, username)
            if room["status"] == "lobby" and not room["started"] and username == room["creator"]:
                c.execute(text("UPDATE app_rooms SET status='closed', updated_at=:n WHERE id=:r"),
                          {"r": room["id"], "n": self.now()})
            c.execute(text("UPDATE app_room_members SET left_at=:n, ready=FALSE WHERE room_id=:r AND username=:u"),
                      {"r": room["id"], "u": username, "n": self.now()})
            self._touch(c, room["id"])
            self._event(c, room["id"], username, "left", {"status": room["status"]})
            if room["status"] == "voting":   # cards that were only waiting on this person can settle now
                self._tick(c, room)
        return {"ok": True}

    def update_settings(self, username: str, code: str, body: dict) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._creator_only(room, username)
            if room["status"] != "lobby":
                raise ApiError(409, "Settings can only change in the lobby.")
            borough = body.get("borough", room["borough"])
            if borough is not None and borough not in self.boroughs:
                raise ApiError(400, "Pick a borough.")
            d = self._parse_date(body["date"]) if "date" in body else room["outing_date"]
            required_yes = room["required_yes"]
            if "required_yes" in body:
                raw_required_yes = body["required_yes"]
                if isinstance(raw_required_yes, bool) or not isinstance(raw_required_yes, int):
                    raise ApiError(400, "Choose a whole number of Yes votes.")
                members = self._members(c, room["id"])
                voter_count = (len(room["cohort"] or []) if room["started"] else
                               sum(m["left_at"] is None for m in members))
                if not 1 <= raw_required_yes <= voter_count:
                    raise ApiError(400, "The required Yes count must be between 1 and the number of people voting.")
                required_yes = raw_required_yes
            changed = borough != room["borough"] or d != room["outing_date"]
            quorum_changed = required_yes != room["required_yes"]
            c.execute(text("UPDATE app_rooms SET borough=:b, outing_date=:d, required_yes=:k WHERE id=:r"),
                      {"b": borough, "d": d, "k": required_yes, "r": room["id"]})
            if changed:   # everyone re-confirms against the new borough/date
                c.execute(text("UPDATE app_room_members SET ready=FALSE WHERE room_id=:r"), {"r": room["id"]})
            self._touch(c, room["id"])
            if changed or quorum_changed:
                self._event(c, room["id"], username, "room_settings_updated",
                            {"borough": borough, "date": d.isoformat() if d else None,
                             "required_yes": required_yes})
        return {"ok": True}

    def _parse_date(self, raw) -> date:
        try:
            d = date.fromisoformat(str(raw))
        except ValueError:
            raise ApiError(400, "Pick a date.")
        today = self.today_nyc()
        if not today <= d <= today + timedelta(days=rules.MAX_DAYS_AHEAD):
            raise ApiError(400, f"Pick a date from today to {rules.MAX_DAYS_AHEAD} days ahead.")
        return d

    def update_intake(self, username: str, code: str, body: dict) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            m = self._member(c, room, username)
            if room["status"] != "lobby":
                raise ApiError(409, "You can only change this in the lobby.")
            windows = m["windows"]
            if "windows" in body:
                try:
                    windows = rules.parse_windows(body["windows"])
                except ValueError as e:
                    raise ApiError(400, str(e))
            wheelchair = m["needs_wheelchair"]
            if "needs_wheelchair" in body:
                if not isinstance(body["needs_wheelchair"], bool):
                    raise ApiError(400, "Answer the wheelchair question with yes or no.")
                wheelchair = body["needs_wheelchair"]
            form = self._parse_form(body["form"]) if "form" in body else m["form"]
            ready = bool(body.get("ready", False))
            if ready and (not windows or wheelchair is None):
                raise ApiError(400, "Add your time windows and answer the wheelchair question first.")
            if ready and (not form or not form["categories"] or form["max_price"] is None
                          or form["toggles"] is None):
                raise ApiError(400, "Choose at least one activity, a budget, and your extras preference first.")
            c.execute(text("UPDATE app_room_members SET windows=CAST(:w AS JSONB), needs_wheelchair=:wc, "
                           "form=CAST(:f AS JSONB), form_version=:fv, ready=:ready WHERE room_id=:r AND username=:u"),
                      {"w": _j(windows), "wc": wheelchair, "f": _j(form), "fv": FORM_VERSION if form else None,
                       "ready": ready, "r": room["id"], "u": username})
            self._touch(c, room["id"])
            if (windows != m["windows"] or wheelchair != m["needs_wheelchair"] or form != m["form"]
                    or ready != m["ready"]):
                self._event(c, room["id"], username, "participant_intake_updated", {
                    "windows": windows, "needs_wheelchair": wheelchair, "form": form,
                    "form_version": FORM_VERSION, "ready": ready,
                })
        return {"ok": True}

    def _parse_form(self, raw) -> dict | None:
        """Validate required activity, budget, and extras preferences."""
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ApiError(400, "Bad form answers.")
        out = {}
        cats = raw.get("categories")
        if cats is not None and not isinstance(cats, list):
            raise ApiError(400, "Activity preferences must be a list.")
        out["categories"] = None if cats is None else list(dict.fromkeys(x for x in cats if x in self.categories))
        price = raw.get("max_price")
        if price is not None and price not in (0, 1, 2, 3, 4):
            raise ApiError(400, "Max price must be 0 to 4.")
        out["max_price"] = price
        tog = raw.get("toggles")
        if tog is not None and not isinstance(tog, list):
            raise ApiError(400, "Extras preferences must be a list.")
        out["toggles"] = None if tog is None else list(dict.fromkeys(x for x in tog if x in self.toggles))
        return out

    # -- start / continue ------------------------------------------------------------------------
    def start(self, username: str, code: str) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._creator_only(room, username)
            if room["status"] != "lobby":
                raise ApiError(409, "Voting has already started.")
            members = self._members(c, room["id"])
            blockers = self._start_blockers(room, members)
            if blockers:
                raise ApiError(409, blockers[0])
            if room["started"]:   # restarting after "revise": the cohort stays locked
                cohort = room["cohort"]
                present = {m["username"] for m in members}
                windows = [m["windows"] for m in members if m["username"] in cohort and m["username"] in present]
                wheelchair = any(m["needs_wheelchair"] for m in members if m["username"] in cohort)
            else:
                cohort = [m["username"] for m in members]
                windows = [m["windows"] for m in members]
                wheelchair = any(m["needs_wheelchair"] for m in members)
            default_yes = rules.default_required_yes(len(cohort))
            configured_yes = room["required_yes"]
            required_yes = (configured_yes if configured_yes is not None and
                            1 <= configured_yes <= len(cohort) else default_yes)
            start_dt, end_dt = self._common_window(room["outing_date"], windows)
            # after a revise the cohort can include people who left; their saved answers still apply (as in _new_round)
            all_members = self._members(c, room["id"], include_left=True)
            group_categories, group_price, group_toggles = self._group_preferences(all_members, cohort)
            member_preferences = {m["username"]: {"form": m["form"], "windows": m["windows"],
                                                  "needs_wheelchair": m["needs_wheelchair"]}
                                  for m in all_members if m["username"] in cohort}
            eligible, loosened = self._deck_pool(c, room["id"], room["borough"], start_dt, wheelchair,
                                                 group_categories, group_price, group_toggles)
            if not eligible:
                raise ApiError(409, f"Nothing in {room['borough']} fits everyone's limits at "
                                    f"{start_dt.strftime('%-I:%M %p')}. Try another borough or time.")
            c.execute(text("UPDATE app_rooms SET status='voting', started=TRUE, cohort=CAST(:co AS JSONB), "
                           "required_yes=:k, rounds_left=:rl, start_time=:st, window_end=:we, needs_wheelchair=:wc, "
                           "no_match_reason=NULL, model_error=NULL WHERE id=:r"),
                      {"co": _j(cohort), "k": required_yes, "rl": rules.MAX_ROUNDS,
                       "st": start_dt, "we": end_dt, "wc": wheelchair, "r": room["id"]})
            self._event(c, room["id"], username, "started",
                        {"cohort": cohort, "start_time": start_dt.isoformat(), "window_end": end_dt.isoformat(),
                         "borough": room["borough"], "needs_wheelchair": wheelchair,
                         "preference_filters": {"categories": group_categories, "max_price": group_price,
                                                "toggles": group_toggles},
                         "member_preferences": member_preferences, "form_version": FORM_VERSION,
                         "eligible": len(eligible), "loosened": loosened})
            room = self._lock_room(c, code)
            self._new_round(c, room)
            self._touch(c, room["id"])
        self._fill_pending(code, force=True)
        return {"ok": True}

    def _common_window(self, d: date, windows: list) -> tuple[datetime, datetime]:
        not_before = 0
        if d == self.today_nyc():
            now = self.now().astimezone(NYC)
            not_before = min(1440, now.hour * 60 + now.minute + (5 - now.minute % 5))
        span = rules.common_window(windows, not_before=not_before)
        if span is None:
            raise ApiError(409, "Your time windows don't overlap by at least 30 minutes"
                                + (" (from now on)" if not_before else "") + ". Adjust them and try again.")
        base = datetime(d.year, d.month, d.day)
        return base + timedelta(minutes=span[0]), base + timedelta(minutes=span[1])

    def _group_preferences(self, members, cohort: list[str]) -> tuple[list[str], int, list[str]]:
        by_name = {m["username"]: m["form"] for m in members}
        prefs = [by_name.get(username) for username in cohort]
        if any(not p or not p.get("categories") or p.get("max_price") is None or p.get("toggles") is None
               for p in prefs):
            raise ApiError(409, "Everyone must complete their activity and budget preferences first.")
        categories = sorted({cat for p in prefs for cat in p["categories"]})
        # Give the group one price tier of flexibility above its lowest stated budget.
        # Tier 4 is the "Any" option, so relaxing a tier-3 budget reaches Any.
        max_price = min(min(p["max_price"] for p in prefs) + 1, 4)
        toggles = sorted({tag for p in prefs for tag in p["toggles"]})
        return categories, max_price, toggles

    def _start_blockers(self, room, members) -> list[str]:
        out = []
        if not room["borough"]:
            out.append("The host needs to pick a borough.")
        if room["outing_date"] is None or room["outing_date"] < self.today_nyc():
            out.append("The host needs to pick a date from today on.")
        if len(members) < rules.MIN_MEMBERS:
            out.append(f"You need at least {rules.MIN_MEMBERS} people to start.")
        waiting = [m["display_name"] for m in members if not m["ready"]]
        if waiting:
            out.append("Waiting for " + ", ".join(waiting) + " to be ready.")
        missing_preferences = [m["display_name"] for m in members
                               if not m["form"] or not m["form"].get("categories")
                               or m["form"].get("max_price") is None or m["form"].get("toggles") is None]
        if missing_preferences:
            out.append("Waiting for " + ", ".join(missing_preferences) +
                       " to choose activities, a budget, and extra filters.")
        return out

    def continue_room(self, username: str, code: str, action: str) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._creator_only(room, username)
            if room["status"] != "no_match":
                raise ApiError(409, "There's nothing to continue.")
            if action == "keep_going":
                if room["no_match_reason"] == "out_of_places":
                    raise ApiError(409, "There are no more places that fit. Revise the borough or times.")
                if room["no_match_reason"] == "not_enough_people":
                    raise ApiError(409, "Too few people are left for that Yes count. Lower it to keep going.")
                c.execute(text("UPDATE app_rooms SET status='voting', rounds_left=:rl, no_match_reason=NULL "
                               "WHERE id=:r"), {"rl": rules.MAX_ROUNDS, "r": room["id"]})
                room = self._lock_room(c, code)
                self._new_round(c, room)
            elif action == "revise":
                c.execute(text("UPDATE app_rooms SET status='lobby', no_match_reason=NULL WHERE id=:r"),
                          {"r": room["id"]})
                c.execute(text("UPDATE app_room_members SET ready=FALSE WHERE room_id=:r"), {"r": room["id"]})
            else:
                raise ApiError(400, "Unknown action.")
            self._touch(c, room["id"])
            self._event(c, room["id"], username, action, {})
        if action == "keep_going":
            self._fill_pending(code, force=True)
        return {"ok": True}

    # -- rounds ----------------------------------------------------------------------------------
    def _shown_ids(self, c, room_id: str) -> list[str]:
        decks = c.execute(text("SELECT deck FROM app_rounds WHERE room_id=:r AND deck IS NOT NULL"),
                          {"r": room_id}).scalars().all()
        return sorted({a for d in decks for a in d})

    def _new_round(self, c, room) -> None:
        """Save the next round as pending (exact pool + exclusions), or end the room if nothing is left."""
        if room["rounds_left"] <= 0:
            self._no_match(c, room, "rounds")
            return
        members = self._members(c, room["id"], include_left=True)
        categories, max_price, toggles = self._group_preferences(members, room["cohort"] or [])
        eligible, loosened = self._deck_pool(c, room["id"], room["borough"], room["start_time"],
                                             bool(room["needs_wheelchair"]), categories, max_price, toggles)
        if not eligible:
            self._no_match(c, room, "out_of_places")
            return
        shown = self._shown_ids(c, room["id"])
        round_no = (c.execute(text("SELECT coalesce(max(round_no), 0) FROM app_rounds WHERE room_id=:r"),
                              {"r": room["id"]}).scalar() or 0) + 1
        rid = str(uuid4())
        c.execute(text("INSERT INTO app_rounds (id, room_id, round_no, status, start_time, cohort, required_yes, "
                       "eligible_ids, exclude_ids, loosened) VALUES (:id, :r, :no, 'pending', :st, "
                       "CAST(:co AS JSONB), :k, CAST(:el AS JSONB), CAST(:ex AS JSONB), CAST(:lo AS JSONB))"),
                  {"id": rid, "r": room["id"], "no": round_no, "st": room["start_time"], "co": _j(room["cohort"]),
                   "k": room["required_yes"], "el": _j(eligible), "ex": _j(shown), "lo": _j(loosened)})
        c.execute(text("UPDATE app_rooms SET rounds_left=rounds_left-1 WHERE id=:r"), {"r": room["id"]})
        self._event(c, room["id"], None, "round_created",
                    {"round_id": rid, "round_no": round_no, "eligible": len(eligible), "excluded": len(shown),
                     "loosened": loosened})

    def _deck_pool(self, c, room_id: str, borough: str, when, wheelchair: bool,
                   categories: list[str], max_price: int, toggles: list[str]) -> tuple[list[str], list[str]]:
        """Unseen places for the next deck, one per name. If fewer than a full deck fit everyone's answers,
        loosen step by step (extra filters first, then one more price step) and say what was loosened.
        Borough, times, wheelchair access and activities are never loosened."""
        shown = self._shown_ids(c, room_id)

        def pool(price, togs):
            eligible = self.catalog.eligible_ids(borough, when, wheelchair, categories=categories,
                                                 max_price=price, toggles=togs)
            return self.catalog.one_per_name(eligible, shown)

        steps = [([], max_price, toggles)]
        if toggles:
            steps.append((["extra_filters"], max_price, []))
        if max_price < 4:
            steps.append((steps[-1][0] + ["budget"], max_price + 1, []))
        best, best_loosened = [], []
        for loosened, price, togs in steps:
            ids = pool(price, togs)
            if len(ids) > len(best):
                best, best_loosened = ids, loosened
            if len(ids) >= rules.DECK_SIZE:
                break
        return best, best_loosened

    def _no_match(self, c, room, reason: str) -> None:
        c.execute(text("UPDATE app_rooms SET status='no_match', no_match_reason=:why WHERE id=:r"),
                  {"why": reason, "r": room["id"]})
        self._event(c, room["id"], None, "no_match", {"reason": reason})

    def _fill_pending(self, code: str, force: bool = False) -> None:
        """Ask the model for the pending round's deck (outside the room lock), then open its first card."""
        with self.db.begin() as c:
            row = c.execute(text(
                "SELECT r.id AS room_id, r.status, d.id AS round_id, d.cohort, d.eligible_ids, d.exclude_ids "
                "FROM app_rooms r JOIN app_rounds d ON d.room_id = r.id "
                "WHERE r.code=:code AND d.status='pending' ORDER BY d.round_no DESC LIMIT 1"),
                {"code": code}).mappings().first()
            member_categories = {}
            if row:
                forms = {m["username"]: m["form"] or {}
                         for m in self._members(c, row["room_id"], include_left=True)}
                member_categories = {u: sorted(forms.get(u, {}).get("categories") or [])
                                     for u in row["cohort"] or []}
                member_categories = {u: cats for u, cats in member_categories.items() if cats}
        if not row or row["status"] != "voting":
            return
        last = self._fill_attempts.get(row["round_id"], 0.0)
        if not force and time.monotonic() - last < 3:
            return
        self._fill_attempts[row["round_id"]] = time.monotonic()
        try:
            resp = self.model.recommend(row["room_id"], row["round_id"], row["cohort"], row["eligible_ids"],
                                        row["exclude_ids"], rules.DECK_SIZE, rules.THRESHOLD,
                                        member_categories=member_categories)
            error = None
        except ModelServiceError as e:
            resp, error = None, str(e)
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            rnd = c.execute(text("SELECT status FROM app_rounds WHERE id=:id FOR UPDATE"),
                            {"id": row["round_id"]}).scalar()
            if rnd != "pending":
                return
            if resp is None:
                c.execute(text("UPDATE app_rooms SET model_error=:e WHERE id=:r"), {"e": error, "r": room["id"]})
                self._event(c, room["id"], None, "model_error", {"round_id": row["round_id"], "error": error})
                return
            deck = [x["activity_id"] for x in sorted(resp["recommendations"], key=lambda x: x["position"])]
            if not deck:
                c.execute(text("UPDATE app_rounds SET status='closed', deck='[]'::jsonb WHERE id=:id"),
                          {"id": row["round_id"]})
                self._no_match(c, room, "out_of_places")
                return
            c.execute(text("UPDATE app_rounds SET status='open', deck=CAST(:d AS JSONB), mode=:m, ranker_version=:rv, "
                           "feature_schema_version=:fs, current_position=0, card_deadline=NULL WHERE id=:id"),
                      {"d": _j(deck), "m": resp.get("mode"), "rv": resp.get("ranker_version"),
                       "fs": resp.get("feature_schema_version"), "id": row["round_id"]})
            c.execute(text("UPDATE app_rooms SET model_error=NULL WHERE id=:r"), {"r": room["id"]})
            self._event(c, room["id"], None, "deck_shown",
                        {"round_id": row["round_id"], "deck": deck, "mode": resp.get("mode"),
                         "ranker_version": resp.get("ranker_version"),
                         "eligible_pool_size": resp.get("eligible_pool_size")})
        if self.photos is not None:   # warm photo lookups for the whole deck in the background
            self.photos.prefetch(self.catalog.google_place_id(a) for a in deck)

    def _current_round(self, c, room_id: str):
        return c.execute(text("SELECT * FROM app_rounds WHERE room_id=:r ORDER BY round_no DESC LIMIT 1"),
                         {"r": room_id}).mappings().first()

    def _tick(self, c, room) -> None:
        """Resolve each card after all votes arrive; finish only after the full cohort deck is done."""
        if room["status"] != "voting":
            return
        rnd = self._current_round(c, room["id"])
        if not rnd or rnd["status"] != "open":
            return
        deck = rnd["deck"] or []
        present = self._present_voters(c, room["id"], rnd["cohort"] or [])
        finished_early = rnd["finished_early_at"] is not None
        for pos, activity in enumerate(deck):
            exists = c.execute(text("SELECT 1 FROM app_card_results WHERE round_id=:id AND position=:p"),
                               {"id": rnd["id"], "p": pos}).first()
            if exists:
                continue
            rows = c.execute(text("SELECT username, vote FROM app_votes WHERE round_id=:id AND position=:p"),
                             {"id": rnd["id"], "p": pos}).mappings().all()
            yes = sum(1 for v in rows if v["vote"])
            no = len(rows) - yes
            still_to_vote = len(present - {v["username"] for v in rows})
            outcome = rules.decide_card(yes, no, still_to_vote, rnd["required_yes"], finished_early)
            if outcome is None:
                continue
            c.execute(text("INSERT INTO app_card_results (round_id, position, activity_id, outcome, yes_count, no_count) "
                           "VALUES (:id, :p, :a, :o, :y, :n) ON CONFLICT DO NOTHING"),
                      {"id": rnd["id"], "p": pos, "a": activity, "o": outcome, "y": yes, "n": no})
            self._event(c, room["id"], None, "card_resolved", {
                "round_id": rnd["id"], "position": pos, "activity_id": activity,
                "outcome": outcome, "yes_count": yes, "no_count": no,
            })

        resolved = c.execute(text("SELECT position FROM app_card_results WHERE round_id=:id ORDER BY position"),
                             {"id": rnd["id"]}).scalars().all()
        resolved_positions = set(resolved)
        unresolved = next((pos for pos in range(len(deck)) if pos not in resolved_positions), len(deck))
        c.execute(text("UPDATE app_rounds SET current_position=:p WHERE id=:id"),
                  {"p": unresolved, "id": rnd["id"]})
        if unresolved < len(deck):
            return

        approved = c.execute(text(
            "SELECT activity_id, yes_count, position FROM app_card_results "
            "WHERE round_id=:id AND outcome='approved' ORDER BY yes_count DESC, position ASC LIMIT 1"),
            {"id": rnd["id"]}).mappings().first()
        if approved:
            c.execute(text("INSERT INTO app_matches (room_id, round_id, activity_id, yes_count, required_yes, "
                           "cohort_size) VALUES (:r, :id, :a, :y, :k, :n) ON CONFLICT DO NOTHING"),
                      {"r": room["id"], "id": rnd["id"], "a": approved["activity_id"],
                       "y": approved["yes_count"], "k": rnd["required_yes"],
                       "n": len(rnd["cohort"])})
            c.execute(text("UPDATE app_rounds SET status='closed' WHERE id=:id"), {"id": rnd["id"]})
            c.execute(text("UPDATE app_rooms SET status='matched' WHERE id=:r"), {"r": room["id"]})
            self._event(c, room["id"], None, "match", {
                "round_id": rnd["id"], "activity_id": approved["activity_id"],
                "yes": approved["yes_count"], "required_yes": rnd["required_yes"],
                "deck_complete": True,
            })
            return
        c.execute(text("UPDATE app_rounds SET status='closed' WHERE id=:id"), {"id": rnd["id"]})
        fresh = c.execute(text("SELECT * FROM app_rooms WHERE id=:r"), {"r": room["id"]}).mappings().first()
        if len(present) < (rnd["required_yes"] or 1):   # another deck can't reach the Yes count
            self._no_match(c, fresh, "not_enough_people")
            return
        self._new_round(c, fresh)

    def _present_voters(self, c, room_id: str, cohort: list[str]) -> set[str]:
        """Cohort members who are still in the room (people who left no longer hold cards open)."""
        if not cohort:
            return set()
        here = c.execute(text("SELECT username FROM app_room_members WHERE room_id=:r AND left_at IS NULL"),
                         {"r": room_id}).scalars().all()
        return set(cohort) & set(here)

    def _deck_status(self, c, rnd, present: set[str]) -> tuple[int, set[str]]:
        """(how many present voters haven't finished the deck, the set who have)."""
        deck_length = len(rnd["deck"] or [])
        counts = dict(c.execute(text("SELECT username, count(*) FROM app_votes WHERE round_id=:id GROUP BY username"),
                                {"id": rnd["id"]}).all())
        done = {u for u in present if counts.get(u, 0) >= deck_length}
        return len(present - done), done

    def _can_finish_deck(self, room, username: str, present: set[str], done: set[str]) -> bool:
        """The host can finish once they're done; if the host left, anyone still voting who is done can."""
        if username not in done:
            return False
        return username == room["creator"] or room["creator"] not in present

    def finish_deck(self, username: str, code: str, body: dict) -> dict:
        """Stop waiting for people who went quiet: settle every card with the votes cast so far."""
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._member(c, room, username)
            self._tick(c, room)
            room = self._lock_room(c, code)
            if room["status"] != "voting":
                return {"ok": True}            # already finished (someone else's tap or the last vote got there)
            rnd = self._current_round(c, room["id"])
            if not rnd or rnd["status"] != "open" or rnd["id"] != body.get("round_id"):
                raise ApiError(409, "That deck has already finished.")
            present = self._present_voters(c, room["id"], rnd["cohort"] or [])
            waiting, done = self._deck_status(c, rnd, present)
            if not self._can_finish_deck(room, username, present, done):
                raise ApiError(403, "Only the host can finish the deck, after voting on every card.")
            c.execute(text("UPDATE app_rounds SET finished_early_at=:n WHERE id=:id"),
                      {"n": self.now(), "id": rnd["id"]})
            self._event(c, room["id"], username, "deck_finished_early",
                        {"round_id": rnd["id"], "still_voting": waiting})
            self._tick(c, room)
            self._touch(c, room["id"])
        return {"ok": True}

    # -- voting ----------------------------------------------------------------------------------
    def vote(self, username: str, code: str, body: dict) -> dict:
        vote = body.get("vote")
        if not isinstance(vote, bool):
            raise ApiError(400, "Vote must be yes or no.")
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._tick(c, room)
            room = self._lock_room(c, code)
            if room["status"] != "voting":
                raise ApiError(409, "Voting on this card is over.")
            if username not in (room["cohort"] or []):
                raise ApiError(403, "You joined after voting started, so you can't vote in this round.")
            rnd = self._current_round(c, room["id"])
            if not rnd or rnd["status"] != "open" or rnd["id"] != body.get("round_id"):
                raise ApiError(409, "That card has closed. Here's the next one.")
            voted_positions = set(c.execute(text(
                "SELECT position FROM app_votes WHERE round_id=:id AND username=:u ORDER BY position"),
                {"id": rnd["id"], "u": username}).scalars().all())
            next_position = next((p for p in range(len(rnd["deck"])) if p not in voted_positions), len(rnd["deck"]))
            if next_position >= len(rnd["deck"]) or next_position != body.get("position"):
                raise ApiError(409, "You already voted on that card. Loading your next card.")
            activity = rnd["deck"][next_position]
            inserted = c.execute(text(
                "INSERT INTO app_votes (round_id, username, position, activity_id, vote) "
                "VALUES (:id, :u, :p, :a, :v) ON CONFLICT DO NOTHING"),
                {"id": rnd["id"], "u": username, "p": next_position, "a": activity, "v": vote}).rowcount
            if inserted:   # forward to the model later from the outbox (same transaction as the vote)
                c.execute(text("INSERT INTO app_feedback_outbox (payload) VALUES (CAST(:p AS JSONB))"),
                          {"p": _j({"room_id": room["id"], "round_id": rnd["id"], "username": username,
                                    "activity_id": activity, "vote": vote})})
                self._event(c, room["id"], username, "vote_submitted", {
                    "round_id": rnd["id"], "position": next_position,
                    "activity_id": activity, "vote": vote,
                })
            self._tick(c, room)
            self._touch(c, room["id"])
        self.flush_outbox(force=True)
        return {"ok": True, "recorded": bool(inserted)}

    def flush_outbox(self, force: bool = False, limit: int = 50) -> int:
        """Send unsent votes to the model service. Safe to call often; the service is idempotent."""
        if not force and time.monotonic() - self._last_flush < 5:
            return 0
        if not self._flush_lock.acquire(blocking=False):
            return 0
        sent = 0
        try:
            self._last_flush = time.monotonic()
            with self.db.begin() as c:
                rows = c.execute(text("SELECT id, payload FROM app_feedback_outbox WHERE sent_at IS NULL "
                                      "AND attempts < 20 ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"),
                                 {"n": limit}).mappings().all()
                for row in rows:
                    try:
                        self.model.feedback(row["payload"])
                        c.execute(text("UPDATE app_feedback_outbox SET sent_at=now(), attempts=attempts+1, "
                                       "last_error=NULL WHERE id=:id"), {"id": row["id"]})
                        sent += 1
                    except ModelServiceError as e:
                        # a permanent error (4xx) stops retrying that row; outages retry on later flushes
                        c.execute(text("UPDATE app_feedback_outbox SET last_error=:e, attempts=CASE WHEN :perm "
                                       "THEN 99 ELSE attempts+1 END WHERE id=:id"),
                                  {"id": row["id"], "e": str(e)[:500], "perm": not e.retryable})
                        if e.retryable:
                            break   # service is down: try the rest later
        finally:
            self._flush_lock.release()
        return sent

    # -- state -----------------------------------------------------------------------------------
    def state(self, username: str, code: str) -> dict:
        with self.db.begin() as c:
            room = self._lock_room(c, code)
            self._member(c, room, username, allow_left=True)
            self._tick(c, room)
            pending = c.execute(text("SELECT 1 FROM app_rounds WHERE room_id=:r AND status='pending'"),
                                {"r": room["id"]}).first() is not None
        if pending:
            self._fill_pending(code)
        self.flush_outbox()
        with self.db.begin() as c:
            room = self._lock_room(c, code, lock=False)
            return self._build_state(c, room, username)

    def _build_state(self, c, room, username: str) -> dict:
        members = self._members(c, room["id"], include_left=True)
        me = next((m for m in members if m["username"] == username), None)
        cohort = room["cohort"] or []
        active = [m for m in members if m["left_at"] is None]
        state = {
            "code": room["code"], "status": room["status"], "started": room["started"],
            "is_creator": username == room["creator"],
            "me": {"username": username, "display_name": me["display_name"] if me else username,
                   "left": bool(me and me["left_at"]), "in_cohort": username in cohort},
            "settings": {"borough": room["borough"],
                         "date": room["outing_date"].isoformat() if room["outing_date"] else None,
                         "today": self.today_nyc().isoformat(),
                         "max_date": (self.today_nyc() + timedelta(days=rules.MAX_DAYS_AHEAD)).isoformat()},
            "members": [{"display_name": m["display_name"], "is_creator": m["username"] == room["creator"],
                         "is_me": m["username"] == username, "ready": m["ready"],
                         "in_cohort": m["username"] in cohort}
                        for m in (active if room["status"] == "lobby" else
                                  [m for m in members if m["username"] in cohort or m["left_at"] is None])],
            "my_intake": {"windows": me["windows"] or [], "needs_wheelchair": me["needs_wheelchair"],
                          "form": me["form"], "ready": me["ready"]} if me else None,
            "threshold": rules.THRESHOLD,
            "cohort_size": len(cohort) or len(active),
            "required_yes": (room["required_yes"] if room["required_yes"] is not None and
                             1 <= room["required_yes"] <= (len(cohort) if room["started"] and cohort else len(active))
                             else rules.default_required_yes(max(len(cohort) if room["started"] and cohort else len(active), 1))),
            "default_required_yes": rules.default_required_yes(
                max(len(cohort) if room["started"] and cohort else len(active), 1)),
            "max_rounds": rules.MAX_ROUNDS, "deck_size": rules.DECK_SIZE,
            "window": ({"start": room["start_time"].strftime("%-I:%M %p"),
                        "end": room["window_end"].strftime("%-I:%M %p"),
                        "date": room["start_time"].strftime("%a %b %-d")} if room["start_time"] else None),
            "model_error": room["model_error"],
        }
        if room["status"] == "lobby":
            state["start_blockers"] = self._start_blockers(room, active)
        rnd = self._current_round(c, room["id"])
        if room["status"] == "voting" and rnd:
            rounds_in_block = rules.MAX_ROUNDS - room["rounds_left"]
            info = {"id": rnd["id"], "round_no": rnd["round_no"], "round_in_block": rounds_in_block,
                    "status": rnd["status"], "notice": LOOSENED_NOTICES.get(tuple(rnd.get("loosened") or []))}
            if rnd["status"] == "open":
                deck_length = len(rnd["deck"] or [])
                if username in (rnd["cohort"] or []):
                    voted_positions = set(c.execute(text(
                        "SELECT position FROM app_votes WHERE round_id=:id AND username=:u ORDER BY position"),
                        {"id": rnd["id"], "u": username}).scalars().all())
                    pos = next((p for p in range(deck_length) if p not in voted_positions), deck_length)
                    if pos == deck_length:
                        present = self._present_voters(c, room["id"], rnd["cohort"] or [])
                        waiting, done = self._deck_status(c, rnd, present)
                        info.update({"status": "complete", "position": deck_length,
                                     "deck_length": deck_length, "waiting_count": waiting,
                                     "left_count": len(set(rnd["cohort"] or []) - present),
                                     "can_finish": waiting > 0 and self._can_finish_deck(room, username, present, done)})
                    else:
                        votes = c.execute(text("SELECT username, vote FROM app_votes WHERE round_id=:id AND position=:p"),
                                          {"id": rnd["id"], "p": pos}).mappings().all()
                        info.update({"position": pos, "deck_length": deck_length,
                                     "card": self._card(room["code"], rnd["deck"][pos], rnd["start_time"]),
                                     "voted_count": len(votes), "my_vote": None})
                else:
                    pos = min(rnd["current_position"], max(deck_length - 1, 0))
                    votes = c.execute(text("SELECT username, vote FROM app_votes WHERE round_id=:id AND position=:p"),
                                      {"id": rnd["id"], "p": pos}).mappings().all()
                    info.update({"position": pos, "deck_length": deck_length,
                                 "card": self._card(room["code"], rnd["deck"][pos], rnd["start_time"]),
                                 "voted_count": len(votes), "my_vote": None})
            state["round"] = info
        if room["status"] == "matched":
            m = c.execute(text("SELECT * FROM app_matches WHERE room_id=:r"), {"r": room["id"]}).mappings().first()
            if m:
                others = c.execute(text(
                    "SELECT activity_id, yes_count FROM app_card_results WHERE round_id=:id AND outcome='approved' "
                    "AND activity_id<>:a ORDER BY yes_count DESC, position ASC"),
                    {"id": m["round_id"], "a": m["activity_id"]}).mappings().all()
                state["match"] = {"card": self._card(room["code"], m["activity_id"], room["start_time"]),
                                  "yes_count": m["yes_count"], "required_yes": m["required_yes"],
                                  "cohort_size": m["cohort_size"],
                                  "also_approved": [{"card": self._card(room["code"], o["activity_id"],
                                                                        room["start_time"]),
                                                     "yes_count": o["yes_count"]} for o in others]}
        if room["status"] == "no_match":
            reason = room["no_match_reason"]
            messages = {
                "rounds": f"No card reached the vote after {rules.MAX_ROUNDS} rounds.",
                "out_of_places": "You've seen every place that fits your borough, times, activities and access "
                                 "needs. Try adding activities, or another borough or time.",
                "not_enough_people": (f"Too many people left to reach {room['required_yes']} Yes votes. "
                                      "The host can lower the Yes count to keep going."),
            }
            state["no_match"] = {
                "reason": reason,
                "can_keep_going": reason not in ("out_of_places", "not_enough_people"),
                "message": messages.get(reason, "No card reached the vote.")}
        return state

    # -- helpers ---------------------------------------------------------------------------------
    def _card(self, code: str, activity_id: str, when) -> dict:
        card = self.catalog.card(activity_id, when)
        if self.photos is not None and self.photos.enabled and self.catalog.google_place_id(activity_id):
            card["photo_path"] = f"/api/rooms/{rules.normalize_code(code)}/photos/{activity_id}"
        return card

    def photo(self, username: str, code: str, activity_id: str) -> dict:
        """The photo for a card dealt in this room, for a member of the room (None if there isn't one)."""
        if self.photos is None or not self.photos.enabled:
            return {"photo": None}
        with self.db.begin() as c:
            room = self._lock_room(c, code, lock=False)
            member = c.execute(text("SELECT 1 FROM app_room_members WHERE room_id=:r AND username=:u"),
                               {"r": room["id"], "u": username}).first()
            if not member:
                raise ApiError(403, "Join this room first.")
            dealt = c.execute(text("SELECT 1 FROM app_rounds WHERE room_id=:r AND deck @> CAST(:a AS JSONB) LIMIT 1"),
                              {"r": room["id"], "a": _j([activity_id])}).first()
        if not dealt:
            raise ApiError(404, "That place isn't in this room.")
        return {"photo": self.photos.photo(self.catalog.google_place_id(activity_id))}

    def _lock_room(self, c, code: str, lock: bool = True):
        code = rules.normalize_code(code)
        room = c.execute(text("SELECT * FROM app_rooms WHERE code=:code" + (" FOR UPDATE" if lock else "")),
                         {"code": code}).mappings().first()
        if not room:
            raise ApiError(404, "No room with that code. Check it and try again.")
        return room

    def _member(self, c, room, username: str, allow_left: bool = False):
        m = c.execute(text("SELECT * FROM app_room_members WHERE room_id=:r AND username=:u"),
                      {"r": room["id"], "u": username}).mappings().first()
        if not m or (m["left_at"] is not None and not allow_left):
            raise ApiError(403, "You're not in this room.")
        return m

    def _members(self, c, room_id: str, include_left: bool = False):
        return c.execute(text(
            "SELECT m.*, u.display_name FROM app_room_members m JOIN app_users u USING (username) "
            "WHERE m.room_id=:r" + ("" if include_left else " AND m.left_at IS NULL") + " ORDER BY m.joined_at"),
            {"r": room_id}).mappings().all()

    def _creator_only(self, room, username: str):
        if username != room["creator"]:
            raise ApiError(403, "Only the host can do that.")

    def _touch(self, c, room_id: str):
        c.execute(text("UPDATE app_rooms SET updated_at=:n WHERE id=:r"), {"n": self.now(), "r": room_id})

    def _event(self, c, room_id, username, event: str, data: dict):
        c.execute(text("INSERT INTO app_events (room_id, username, event, data) VALUES (:r, :u, :e, CAST(:d AS JSONB))"),
                  {"r": room_id, "u": username, "e": event, "d": _j(data)})
