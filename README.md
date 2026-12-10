# Side Quest

**Next MVP plan:** see [the room-code, per-person constraints, 75% voting, and model-integration plan](docs/mvp_room_voting_plan.md). That plan records the newer owner decisions; this README below describes the current prototype.

Set up an outing (borough, group size, time), collect each person's activities, budget, and extra filters,
and get **one deck of NYC places that fits the group**.

This repo holds the **app only**: the fitted model and the decision logic that turns inputs into a deck.
Fitting and evaluation live in the [SideQuest-ML](https://github.com/SherryKhanW/SideQuest-ML) model repo.
The product brief is in [docs/product_brief.md](docs/product_brief.md).

**Live:** https://web-production-daaad8cc.up.railway.app (Railway project `sidequest`: a `web` service plus Postgres).
On Railway the app reads the place catalog from the `places_catalog` table, using `DATABASE_URL`. To reload that
table, run `DATABASE_URL=<postgres url> python scripts/load_catalog.py`.

## Run it locally

You need **both repos cloned side by side** in the same folder, Python 3.10+, and Node.js:

```
your-folder/
├── SideQuest/        <- this repo
└── SideQuest-ML/     <- model repo
```

```bash
git clone https://github.com/SherryKhanW/SideQuest-ML.git
git clone https://github.com/myrarafiq/SideQuest.git
cd SideQuest
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Use three terminals from the parent folder containing both repos. The local
ignored `.env` files are already configured in this workspace. On a fresh
clone, copy each repo's `.env.example` to `.env`, fill in the Railway
`DATABASE_URL`, and put the same private `RECOMMENDER_SERVICE_TOKEN` in both.

Terminal 1 (FastAPI recommender):

```bash
cd SideQuest-ML/backend/recommender_api
.venv/bin/uvicorn app.main:app --reload --env-file .env --port 8000
```

Terminal 2 (Flask app API):

```bash
cd SideQuest
source venv/bin/activate          # Windows: venv\Scripts\activate
python app.py
```

Terminal 3 (page):

```bash
cd SideQuest
cd frontend && npm install && npm run dev
```

Open the Vite URL, http://127.0.0.1:5173. The dev server proxies `/api` to Flask on port 5001.

FastAPI health is at http://127.0.0.1:8000/health and catalog cache status is
at http://127.0.0.1:8000/v1/catalog/status. The model storage migration is
already applied. The production-matching source is on
`feature/group-personal-recommender-mvp`; the current Railway deployment must
be updated from GitHub after that branch is merged before Flask sends traffic.

If SideQuest-ML is somewhere else, copy `.env.example` to `.env` and set `SIDEQUEST_CATALOG` to the full path of
`SideQuest-ML/data/places_v1.parquet`.

## Rooms and voting

Guests claim a username, review the data-use notice, and the host creates a room and shares its code or
`/join/<code>` link. Each person enters availability, wheelchair needs, at least one activity category,
a max price, and an extras choice. Categories from the group are combined, the lowest budget applies, and
selected extras filter the candidate pool. Everyone votes Yes/No on each card in the same deck at their
own pace; each person can move on immediately after voting. The group finishes the full deck before a match is chosen. A
match uses the host's required Yes count, which defaults to 75% rounded up (2/2, 3/3, 3/4, 4/5).
The host can choose any count from one through the full group, including unanimity; if no card reaches
that count, the host can continue to another deck.
Each round is 8 cards, up to 5 rounds; then the host can keep going or revise the borough and times.

- `rooms/service.py`: rooms, consent acknowledgments, intake versions, rounds, votes, and the configurable
  Yes count are stored in Postgres. `app_events` records important room, preference, vote, and result events.
  There's no background worker: votes and polls advance a card once everyone has voted.
- `rooms/catalog.py`: filters by borough, group category choices, lowest member budget, selected extras,
  shared-window opening hours, and confirmed wheelchair access when anyone needs it.
- `rooms/model_client.py`: Flask calls the recommender service (`SideQuest-ML/backend/recommender_api`)
  server-to-server for each round's deck, and forwards every vote through an outbox so an outage loses nothing.
- `frontend/src/App.jsx`: the screens (username, create/join, lobby, voting, match / no match).

The onboarding notice explains that availability, access needs, preferences, places shown, and votes are
stored under the participant's username. Participants acknowledge this before entering a room; votes update
their individual recommender profile. The app stores structured participation events rather than raw
keystrokes or background polling requests.

Local setup (once): start a Postgres for the room tables, then add `APP_DATABASE_URL`,
`RECOMMENDER_BASE_URL`, `RECOMMENDER_SERVICE_TOKEN` and `MODEL_USER_PREFIX=dev-` to `.env`
(see `.env.example`). The tables are created on start.
On Railway, set `RECOMMENDER_BASE_URL` to the recommender's `https://` public URL; the client upgrades
Railway public `http://*.up.railway.app` URLs automatically so redirects cannot change API methods.

```bash
docker run -d --name sidequest-pg -e POSTGRES_PASSWORD=<pick one> -e POSTGRES_DB=sidequest -p 127.0.0.1:55433:5432 postgres:16
```

Tests: `pip install pytest && pytest tests` (the room-flow tests need `APP_DATABASE_URL`; each uses a
throwaway schema).

## What's here

| Path | What |
|---|---|
| `app.py` | Flask: `GET /api/options` (form choices), `POST /api/recommend` (the deck). `GET /` serves the built React app |
| `model/model_v1.json` | **Fitted model:** K-means with 25 centroids over category, price and 8 vibe features |
| `model/feature_spec.json` | Feature order and the per-category means used for missing values |
| `engine/` | **Decision logic:** `group.py` builds the shared deck (`recommend_room`); the others turn preferences into vectors and rank places |
| `frontend/` | React + Vite page. `npm run dev` for development; `npm run build` writes `frontend/dist/`, which Flask serves |

`model/` holds only fitted output, written into this repo by SideQuest-ML's `export_for_app.py`; don't edit it by hand.
`engine/` is inference only: it applies the fitted centroids and the decision rules, and never fits or evaluates.

The place catalog (46,195 places, including Google Places content) is **not** in this repo. It's read from your
SideQuest-ML clone and is gitignored here.

## How a deck is made

1. **Room:** borough(s), group size and time.
2. **Each person:** max spend, activities, selected extras (kid-friendly, outdoors, late night & drinks) and wheelchair access.
3. **Hard limits** are never broken:
   - the chosen boroughs,
   - the **lowest** budget in the group,
   - open for at least 90 minutes from the chosen time,
   - an accessible entrance if anyone needs one.
4. The model finds the **clusters of similar places** that fit the whole group best: the average person plus the worst-off person. It ranks places by fit and rating, and fills the deck so **every person gets cards that suit them**.
5. Each card shows fields for its category (restaurants: cuisine, price range, hours, health grade; parks: type, size, nearest subway) and who it's good for.

## API

`POST /api/recommend`

```json
{"room": {"boroughs": ["Manhattan"], "group_size": 2, "when": "2026-12-04T20:00"},
 "members": [{"name": "Ana", "max_price": 3, "categories": ["Bars & Nightlife"], "toggles": ["nightlife"]},
             {"name": "Ben", "max_price": 2, "categories": ["Restaurants"], "needs_wheelchair": false}]}
```

`max_price` is 0 Free, 1 ≈ $20, 2 ≈ $30, 3 ≈ $90, 4 no limit. The response has `room_limits`, `deck` (10 cards:
`name`, `category`, `fields`, `for`, `maps_uri`), `cards_per_member` and `unserved_members`.
