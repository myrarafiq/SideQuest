-- SideQuest room-and-vote tables (app-owned). Additive and idempotent: safe to run on every start.
-- The model service owns its own tables (recommendation_decks, user_activity_exposures,
-- user_preference_models); nothing here touches them.

CREATE TABLE IF NOT EXISTS app_users (
    username      TEXT PRIMARY KEY,               -- normalized (lower-case) guest name; also the model's user key
    display_name  TEXT NOT NULL,
    token_hash    TEXT NOT NULL,                  -- sha256 of the browser's session token
    data_use_consent_version TEXT,
    data_use_consent_at TIMESTAMPTZ,
    last_seen     TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Additive migration for databases created before the data-use notice.
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS data_use_consent_version TEXT;
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS data_use_consent_at TIMESTAMPTZ;
-- Usernames are permanent: a 4-digit PIN (salted PBKDF2) signs the owner back in on any device.
-- NULL pin_hash = a username from before PINs; its owner sets one from the browser they're signed in on.
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS pin_hash TEXT;
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS pin_failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS pin_locked_until TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS app_rooms (
    id            TEXT PRIMARY KEY,               -- uuid, also sent to the model service as room_id
    code          TEXT NOT NULL UNIQUE,           -- 6-char share code
    creator       TEXT NOT NULL REFERENCES app_users(username),
    status        TEXT NOT NULL DEFAULT 'lobby',  -- lobby | voting | matched | no_match | closed
    borough       TEXT,
    outing_date   DATE,
    threshold     DOUBLE PRECISION NOT NULL DEFAULT 0.75,
    cohort        JSONB,                          -- usernames locked at Start
    required_yes  INTEGER,
    started       BOOLEAN NOT NULL DEFAULT FALSE, -- once true, nobody new can join
    rounds_left   INTEGER NOT NULL DEFAULT 0,     -- Start / "keep going" each allow MAX_ROUNDS more rounds
    start_time    TIMESTAMP,                      -- start of the common window (NYC local), set at Start
    window_end    TIMESTAMP,
    needs_wheelchair BOOLEAN,                     -- any cohort member needs it (set at Start)
    no_match_reason TEXT,                         -- rounds | out_of_places
    model_error   TEXT,                           -- last failure getting a deck (shown as "try again")
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app_room_members (
    room_id          TEXT NOT NULL REFERENCES app_rooms(id),
    username         TEXT NOT NULL REFERENCES app_users(username),
    joined_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    left_at          TIMESTAMPTZ,
    ready            BOOLEAN NOT NULL DEFAULT FALSE,
    windows          JSONB,                       -- [{"start": "14:00", "end": "19:00"}, ...] on the room's date
    needs_wheelchair BOOLEAN,                     -- NULL = not answered yet
    form             JSONB,                       -- versioned category, budget, and extra-filter preferences
    form_version     TEXT,
    PRIMARY KEY (room_id, username)
);

CREATE TABLE IF NOT EXISTS app_rounds (
    id               TEXT PRIMARY KEY,            -- uuid, sent to the model service as round_id
    room_id          TEXT NOT NULL REFERENCES app_rooms(id),
    round_no         INTEGER NOT NULL,            -- 1, 2, ... across the whole room
    status           TEXT NOT NULL,               -- pending (waiting for the model) | open | closed
    start_time       TIMESTAMP NOT NULL,          -- start of the group's common window (NYC local time)
    cohort           JSONB NOT NULL,
    required_yes     INTEGER NOT NULL,
    eligible_ids     JSONB NOT NULL,              -- exact pool sent to the model (kept for retries + evaluation)
    exclude_ids      JSONB NOT NULL,
    deck             JSONB,                       -- ordered activity ids returned by the model
    mode             TEXT,                        -- cold_start | personalized
    ranker_version   TEXT,
    feature_schema_version TEXT,
    current_position INTEGER NOT NULL DEFAULT 0,
    card_deadline    TIMESTAMPTZ,                -- legacy nullable field; deck votes no longer time out
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (room_id, round_no)
);

CREATE TABLE IF NOT EXISTS app_votes (
    round_id     TEXT NOT NULL REFERENCES app_rounds(id),
    username     TEXT NOT NULL REFERENCES app_users(username),
    position     INTEGER NOT NULL,
    activity_id  TEXT NOT NULL,
    vote         BOOLEAN NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (round_id, username, position)      -- one final vote per person per card
);

CREATE TABLE IF NOT EXISTS app_card_results (
    round_id     TEXT NOT NULL REFERENCES app_rounds(id),
    position     INTEGER NOT NULL,
    activity_id  TEXT NOT NULL,
    outcome      TEXT NOT NULL,                     -- approved | not_approved after a full cohort vote
    yes_count    INTEGER NOT NULL,
    no_count     INTEGER NOT NULL,
    closed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (round_id, position)
);

CREATE TABLE IF NOT EXISTS app_matches (
    room_id      TEXT PRIMARY KEY REFERENCES app_rooms(id),   -- at most one match per room
    round_id     TEXT NOT NULL REFERENCES app_rounds(id),
    activity_id  TEXT NOT NULL,
    yes_count    INTEGER NOT NULL,
    required_yes INTEGER NOT NULL,
    cohort_size  INTEGER NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Votes waiting to be forwarded to the model service (PUT /internal/v1/feedback). Written in the same
-- transaction as the vote, so a model outage never loses feedback.
CREATE TABLE IF NOT EXISTS app_feedback_outbox (
    id           BIGSERIAL PRIMARY KEY,
    payload      JSONB NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT,
    sent_at      TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_feedback_outbox_pending ON app_feedback_outbox (id) WHERE sent_at IS NULL;

CREATE TABLE IF NOT EXISTS app_events (
    id           BIGSERIAL PRIMARY KEY,
    room_id      TEXT,
    username     TEXT,
    event        TEXT NOT NULL,
    data         JSONB,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Set when the host finishes a deck early because someone stopped voting; missing votes then count as no vote.
ALTER TABLE app_rounds ADD COLUMN IF NOT EXISTS finished_early_at TIMESTAMPTZ;
-- limits relaxed to fill this deck: "extra_filters" and/or "budget" (see RoomService._deck_pool)
ALTER TABLE app_rounds ADD COLUMN IF NOT EXISTS loosened JSONB;
