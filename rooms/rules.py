"""Pure room rules (no database): usernames, the 75% threshold, time-window overlap, and card decisions.

Kept separate so the rules can be unit-tested without Postgres or the model service.
"""
from __future__ import annotations

import math
import re
import secrets

USERNAME_RE = re.compile(r"^[a-z0-9_-]{3,20}$")
PIN_RE = re.compile(r"^[0-9]{4}$")
MAX_PIN_FAILURES = 5            # wrong PINs in a row before a username is locked for PIN_LOCK_MINUTES
PIN_LOCK_MINUTES = 15
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no look-alikes: 0/O, 1/I/L
CODE_LENGTH = 6
THRESHOLD = 0.75
MIN_MEMBERS, MAX_MEMBERS = 2, 5
DECK_SIZE = 8
MAX_ROUNDS = 5                  # per block; "keep going" adds another block
MIN_OVERLAP_MINUTES = 30        # the common window must be at least this long
OPEN_MINUTES = 30               # a place must be open at the start and not close within this many minutes
MAX_WINDOWS = 4
MAX_DAYS_AHEAD = 7


def normalize_username(raw: str) -> tuple[str, str]:
    """Return (key, display). The key is case-insensitive and is what the model sees."""
    display = " ".join(str(raw or "").split())
    key = display.lower()
    if not USERNAME_RE.fullmatch(key):
        raise ValueError("Usernames are 3–20 characters: letters, numbers, _ or -.")
    return key, display


def normalize_pin(raw) -> str:
    pin = str(raw or "").strip()
    if not PIN_RE.fullmatch(pin):
        raise ValueError("Your PIN is 4 digits.")
    return pin


def new_room_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def required_yes(group_size: int, threshold: float = THRESHOLD) -> int:
    """ceil(threshold × size): 2→2, 3→3, 4→3, 5→4 at 75%."""
    if group_size < 1:
        raise ValueError("group_size must be positive")
    return min(group_size, math.ceil(threshold * group_size - 1e-12))


def default_required_yes(group_size: int, threshold: float = THRESHOLD) -> int:
    """Default to the 75% ceiling; unanimity is a valid default or host choice."""
    return required_yes(group_size, threshold)


# -- time windows --------------------------------------------------------------------------------
def _minutes(hhmm: str) -> int:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(hhmm or "").strip())
    if not m:
        raise ValueError("Times must look like 18:30.")
    h, mi = int(m.group(1)), int(m.group(2))
    if h == 24 and mi == 0:
        return 1440
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise ValueError("Times must be between 00:00 and 24:00.")
    return h * 60 + mi


def fmt_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_windows(raw) -> list[dict]:
    """Validate a member's windows; returns them sorted and merged as [{"start","end"}]."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one time window.")
    if len(raw) > MAX_WINDOWS:
        raise ValueError(f"At most {MAX_WINDOWS} time windows.")
    spans = []
    for w in raw:
        if not isinstance(w, dict):
            raise ValueError("Each window needs a start and an end.")
        a, b = _minutes(w.get("start")), _minutes(w.get("end"))
        if b <= a:
            raise ValueError("Each window must end after it starts (same day).")
        spans.append((a, b))
    return [{"start": fmt_hhmm(a), "end": fmt_hhmm(b)} for a, b in _merge(spans)]


def _merge(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def common_window(member_windows: list[list[dict]], not_before: int = 0,
                  min_minutes: int = MIN_OVERLAP_MINUTES) -> tuple[int, int] | None:
    """Earliest stretch (start, end) in minutes that is inside everyone's windows, at least min_minutes long
    and not starting before `not_before` (used for 'today': no windows in the past). None if there is none."""
    common = [(not_before, 1440)]
    for windows in member_windows:
        spans = _merge([(_minutes(w["start"]), _minutes(w["end"])) for w in windows])
        common = [(max(a, c), min(b, d)) for a, b in common for c, d in spans if max(a, c) < min(b, d)]
        if not common:
            return None
    for a, b in sorted(common):
        if b - a >= min_minutes:
            return a, b
    return None


# -- cards ---------------------------------------------------------------------------------------
def decide_card(yes: int, no: int, still_to_vote: int, needed: int, finished_early: bool = False) -> str | None:
    """Settle a card once nobody still in the room is left to vote on it (or the host finished the deck early).

    still_to_vote counts cohort members who are still in the room and haven't voted on this card. People who
    left don't hold the card open; their votes so far still count. A missing vote is never a Yes or a No.
    """
    if still_to_vote > 0 and not finished_early:
        return None
    return "approved" if yes >= needed else "not_approved"
