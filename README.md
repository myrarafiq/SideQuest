# Side Quest

**Next MVP plan:** see [the room-code, per-person constraints, 75% voting, and model-integration plan](docs/mvp_room_voting_plan.md). That plan records the newer owner decisions; this README below describes the current prototype.

One page: set up an outing (borough, group size, time), add what each person wants (budget, activities,
optional extras), and get **one deck of NYC places that fits the whole group**.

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

Guests claim a username, the host creates a room and shares its code or `/join/<code>` link, everyone adds
their free time windows and wheelchair answer (the v1 preference form is optional and logged only), and
the host starts voting. Everyone sees the same card for up to 30 seconds and votes Yes/No once. A card
wins as soon as 75% of the group (2/2, 3/3, 3/4, 4/5) say Yes, and skips as soon as that's impossible.
Each round is 8 cards, up to 5 rounds; then the host can keep going or revise the borough and times.

- `rooms/service.py`: rooms, rounds, votes, and the 75% rule, on Postgres. There's no background worker:
  every poll closes an expired card.
- `rooms/catalog.py`: the hard filters (borough; open at the start of the shared window and not closing
  within 30 min, unknown hours allowed but labelled; confirmed wheelchair access if anyone needs it).
- `rooms/model_client.py`: Flask calls the recommender service (`SideQuest-ML/backend/recommender_api`)
  server-to-server for each round's deck, and forwards every vote through an outbox so an outage loses nothing.
- `frontend/src/App.jsx`: the screens (username, create/join, lobby, voting, match / no match).

Local setup (once): start a Postgres for the room tables, then add `APP_DATABASE_URL`,
`RECOMMENDER_BASE_URL`, `RECOMMENDER_SERVICE_TOKEN` and `MODEL_USER_PREFIX=dev-` to `.env`
(see `.env.example`). The tables are created on start.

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
2. **Each person:** max spend, activities, optional extras (kid-friendly, outdoors, late night & drinks) and wheelchair access.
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
