"""SideQuest v1: one page that takes a group's inputs and shows the model's recommended deck.

The app holds only the fitted model (model/model_v1.json: k-means centroids) and the decision logic (engine/).
Fitting and evaluation live in the SideQuest-ML repo. The place catalog (Google Places content) is NOT in this
repo: locally it is read from your SideQuest-ML clone (set SIDEQUEST_CATALOG in .env if it isn't in the default
spot); when DATABASE_URL is set (Railway) it is read from the places_catalog table in Postgres.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent
DEFAULT_CATALOG = ROOT.parent / "SideQuest-ML" / "data" / "places_v1.parquet"


def load_dotenv(path):
    """Load KEY=value pairs from a .env file without overriding existing vars."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv(ROOT / ".env")
CATALOG = Path(os.environ.get("SIDEQUEST_CATALOG", DEFAULT_CATALOG)).expanduser()
# The catalog comes from the local parquet when it exists (local dev), otherwise from Postgres (Railway).
DATABASE_URL = None if CATALOG.exists() else os.environ.get("DATABASE_URL")
# Room/vote tables: APP_DATABASE_URL (local Docker Postgres) if set, else the main DATABASE_URL.
APP_DATABASE_URL = os.environ.get("APP_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not DATABASE_URL and not CATALOG.exists():
    sys.exit(f"Place catalog not found at {CATALOG}.\n"
             "Clone SideQuest-ML next to this repo, or set SIDEQUEST_CATALOG in .env (see README).")

# The engine reads these two settings when it is imported.
os.environ["SIDEQUEST_PLACES"] = str(CATALOG)
os.environ["SIDEQUEST_MODEL_DIR"] = str(ROOT / "model")
sys.path.insert(0, str(ROOT / "engine"))

from features import BOROUGHS, CATEGORIES  # noqa: E402
from group import GroupRecommender, Member, Room  # noqa: E402
from recommend import Recommender  # noqa: E402


def sqlalchemy_url(url):
    return url.replace("postgres://", "postgresql+psycopg://", 1).replace("postgresql://", "postgresql+psycopg://", 1)


def load_catalog_from_db(url):
    """Read the places_catalog table (loaded by scripts/load_catalog.py) into the same shape as the parquet."""
    import pandas as pd
    from sqlalchemy import create_engine
    df = pd.read_sql_table("places_catalog", create_engine(sqlalchemy_url(url)))
    df = df[df["activity_category"].isin(CATEGORIES) & df["price_final"].notna()]
    return df.reset_index(drop=True)


places = load_catalog_from_db(DATABASE_URL) if DATABASE_URL else None
engine = GroupRecommender(Recommender.load(places=places))   # loads the fitted model + catalog once

app = Flask(__name__)
app.json.sort_keys = False      # keep each card's fields in their per-category order
TOGGLES = ["kids", "outdoors", "nightlife"]
DIST = ROOT / "frontend" / "dist"   # production build of the React app (Vite)

# -- rooms: guest sessions, lobby, in-sync voting (see rooms/service.py) ---------------------------------
sys.path.insert(0, str(ROOT))
from sqlalchemy import create_engine  # noqa: E402

from rooms.catalog import RoomCatalog  # noqa: E402
from rooms.model_client import ModelClient  # noqa: E402
from rooms.photos import PhotoService  # noqa: E402
from rooms.service import ApiError, RoomService  # noqa: E402

rooms = None
if APP_DATABASE_URL:
    rooms = RoomService(create_engine(sqlalchemy_url(APP_DATABASE_URL), pool_pre_ping=True),
                        RoomCatalog(engine), ModelClient(), BOROUGHS, CATEGORIES, TOGGLES)
    rooms.init_schema()
    rooms.photos = PhotoService()   # needs GOOGLE_PLACES_API_KEY; otherwise cards keep the category artwork


def parse_room(body):
    room = body.get("room") or {}
    boroughs = [b for b in room.get("boroughs") or [] if b in BOROUGHS]
    if not boroughs:
        raise ValueError("Pick at least one borough.")
    try:
        size = int(room.get("group_size"))
    except (TypeError, ValueError):
        raise ValueError("Group size must be a number.")
    if not 2 <= size <= 5:
        raise ValueError("Group size must be 2 to 5.")
    try:
        when = datetime.fromisoformat(str(room.get("when")))
    except ValueError:
        raise ValueError("Pick a date and time.")
    return Room(boroughs, size, when)


def parse_members(body, size):
    raw = body.get("members") or []
    if len(raw) != size:
        raise ValueError(f"Fill in preferences for all {size} people.")
    members = []
    for n, m in enumerate(raw, 1):
        name = " ".join(str(m.get("name") or f"Person {n}").split())[:40] or f"Person {n}"
        try:
            price = int(m.get("max_price"))
        except (TypeError, ValueError):
            raise ValueError(f"{name}: pick a max price.")
        if not 0 <= price <= 4:
            raise ValueError(f"{name}: max price must be 0 to 4.")
        cats = [c for c in m.get("categories") or [] if c in CATEGORIES]
        if not cats:
            raise ValueError(f"{name}: pick at least one activity.")
        toggles = [t for t in m.get("toggles") or [] if t in TOGGLES]
        members.append(Member(name, price, cats, toggles, needs_wheelchair=bool(m.get("needs_wheelchair"))))
    if len({m.name for m in members}) != len(members):
        raise ValueError("Give each person a different name.")
    return members


@app.get("/")
def home():
    """Serve the built React app. In development, use the Vite server instead (it proxies /api here)."""
    if not (DIST / "index.html").is_file():
        return ("Frontend build not found. For local development run: "
                "cd frontend && npm install && npm run dev", 503)
    return send_from_directory(DIST, "index.html")


@app.get("/api/options")
def options():
    """What the form offers: the room settings and the v1 per-person settings."""
    return jsonify({"boroughs": BOROUGHS, "categories": CATEGORIES,
                    "prices": [{"value": 0, "label": "Free only"}, {"value": 1, "label": "Up to $ (about $10–20)"},
                               {"value": 2, "label": "Up to $$ (about $20–30)"},
                               {"value": 3, "label": "Up to $$$ (about $40–90)"},
                               {"value": 4, "label": "Any ($$$$ is $100+)"}],
                    "toggles": [{"id": "kids", "label": "Kid-friendly"}, {"id": "outdoors", "label": "Outdoors"},
                                {"id": "nightlife", "label": "Late night & drinks"}]})


@app.post("/api/recommend")
def recommend():
    body = request.get_json(silent=True) or {}
    try:
        room = parse_room(body)
        members = parse_members(body, room.group_size)
        result = engine.recommend_room(room, members)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(result)


# -- room API --------------------------------------------------------------------------------------------
# The browser sends its guest session token as "Authorization: Bearer <token>". Flask resolves the username
# from it; the browser never names the user it acts as, and never talks to the model service.
def _room_call(fn):
    if rooms is None:
        return jsonify({"error": "Rooms need a database: set APP_DATABASE_URL or DATABASE_URL."}), 503
    try:
        return jsonify(fn())
    except ApiError as exc:
        return jsonify({"error": exc.message}), exc.status


def _user(require_data_use_consent=True):
    header = request.headers.get("Authorization", "")
    username = rooms.auth(header[7:] if header.startswith("Bearer ") else None)
    if require_data_use_consent and not rooms.has_current_data_use_consent(username):
        raise ApiError(428, "Review the data-use notice before continuing.")
    return username


def _body():
    return request.get_json(silent=True) or {}


@app.post("/api/session/claim")
def session_claim():
    body = _body()
    return _room_call(lambda: rooms.claim(body.get("username"), body.get("pin"),
                                          data_use_consent=body.get("data_use_consent") is True))


@app.get("/api/rooms/<code>/photos/<activity_id>")
def room_photo(code, activity_id):
    return _room_call(lambda: rooms.photo(_user(), code, activity_id))


@app.put("/api/session/pin")
def session_pin():
    return _room_call(lambda: rooms.set_pin(_user(require_data_use_consent=False), _body().get("pin")))


@app.get("/api/session/me")
def session_me():
    return _room_call(lambda: rooms.me(_user(require_data_use_consent=False)))


@app.put("/api/session/consent")
def session_consent():
    def accept():
        if _body().get("data_use_consent") is not True:
            raise ApiError(400, "Accept the data-use notice to continue.")
        return rooms.record_data_use_consent(_user(require_data_use_consent=False))
    return _room_call(accept)


@app.post("/api/rooms")
def room_create():
    return _room_call(lambda: rooms.create_room(_user()))


@app.post("/api/rooms/join")
def room_join():
    return _room_call(lambda: rooms.join_room(_user(), _body().get("code")))


@app.get("/api/rooms/<code>")
def room_state(code):
    return _room_call(lambda: rooms.state(_user(), code))


@app.put("/api/rooms/<code>/settings")
def room_settings(code):
    return _room_call(lambda: rooms.update_settings(_user(), code, _body()))


@app.put("/api/rooms/<code>/me/intake")
def room_intake(code):
    return _room_call(lambda: rooms.update_intake(_user(), code, _body()))


@app.post("/api/rooms/<code>/start")
def room_start(code):
    return _room_call(lambda: rooms.start(_user(), code))


@app.post("/api/rooms/<code>/vote")
def room_vote(code):
    return _room_call(lambda: rooms.vote(_user(), code, _body()))


@app.post("/api/rooms/<code>/finish-deck")
def room_finish_deck(code):
    return _room_call(lambda: rooms.finish_deck(_user(), code, _body()))


@app.post("/api/rooms/<code>/continue")
def room_continue(code):
    return _room_call(lambda: rooms.continue_room(_user(), code, _body().get("action")))


@app.post("/api/rooms/<code>/leave")
def room_leave(code):
    return _room_call(lambda: rooms.leave(_user(), code))


@app.get("/<path:filename>")
def frontend_asset(filename):
    """JS, CSS, and other files emitted by `npm run build`; /join/<code> links open the app."""
    if (DIST / filename).is_file():
        return send_from_directory(DIST, filename)
    if filename.startswith("join/"):
        return home()
    return ("Not found", 404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5001"))   # 5000 is taken by AirPlay on macOS
    app.run(host="127.0.0.1", port=port, debug=False)
