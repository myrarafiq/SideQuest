# SideQuest room-and-vote MVP plan

**Status:** implementation plan for the next branch; not code-complete.  
**Primary owners:** You (model/backend) and Shehreyar (full stack).  
**Suggested branch:** `feature/room-code-voting-mvp` in `final/SideQuest`.

This plan records the current team decisions from the MVP discussion. For the
items below, it supersedes conflicting defaults in the older prototype and
`docs/product_brief.md`: guest usernames, a shared group borough, per-person
availability/accessibility, form answers logged but not used for ranking, and
a configurable agreement threshold defaulting to 75%.

## 1. MVP goal

A group creates a room, shares a code, completes required constraints and a
logging-only preference form, then votes Yes/No on activity cards. A room
finishes when one activity reaches the configured share of Yes votes. The
default is 75%; the result must say how many members approved it (for example,
“3 of 4 approved”), not imply unanimity.

This is a **room, voting, and data-collection MVP**. The current learned-person
model is a research prototype trained and evaluated on synthetic people and
votes. It should not be presented as a validated production model. The MVP
should preserve the individual model interface and collect real exposures and
votes so it can be evaluated later.

## 2. What exists and what changes

| Current repo/code | Current behavior | MVP implication |
| --- | --- | --- |
| `SideQuest/app.py` | Flask has `GET /api/options` and one-shot `POST /api/recommend`. | Add persistent room, join, readiness, deck, vote, and result endpoints. |
| `SideQuest/frontend/src/App.jsx` | One page collects all member preferences, then renders a static deck. | Rework into username, create/join, lobby/intake, voting, and result states. |
| `SideQuest/engine/group.py` | Builds a shared static deck from the current form and uses group borough/time, lowest member price, and any-member wheelchair need. | Keep the catalog/card foundation where useful; implement the new hard-rule contract. The preference form must stop affecting ranking/filtering. |
| `SideQuest/model/model_v1.json` | K-means centroids from the older SideQuest-ML v1. | This is a different model from the recent per-person logistic experiment. Don’t describe them as the same model. |
| `SideQuest-ML/models/places_kmeans_v1/` | Offline K-means fitting/evaluation and old form-driven group ranking. | Reference for catalog features and historical results, not the new voting engine. |
| `sq_form_embed/group_recommender_pipeline.py` | Per-person logistic model, simulated voting, hard filters, random comparison and metrics. | Research reference and future model interface; its simulated user vectors are not production user profiles. |

The catalog paths and feature contracts differ. SideQuest v1 describes 46,195
places and uses a 21-feature schema of 12 categories, price, and 8 vibes. The
recent experiment uses 47,077 activities and a different 21-feature schema of
13 category/attribute values plus 8 PCA aspects. Equal vector length does not
mean equal feature meaning. Before using the experimental scorer against the
SideQuest catalog, create and validate an explicit item-ID/feature adapter.

## 3. Proposed user flow

1. **Claim username.** A visitor enters a username. Normalize it (trim spaces
   and case-fold) and reject it with “That username is already in use” if an
   active session holds it. The server issues a random session token; this is
   guest session control, not authentication.
2. **Create or join.** A creator opens a room and receives a unique share code.
   Other participants enter that code. Show who has joined and who is ready.
3. **Set room borough.** The group selects its shared borough (or shared set
   of boroughs if that remains in the UI).
4. **Each person submits required hard constraints.** Each member enters
   availability windows and explicitly answers whether wheelchair access is
   required. A group member cannot silently edit another person's answers.
5. **Each person submits the existing preference form.** Store its answers
   with a form-version identifier for research. They do **not** influence
   candidate filtering, model scores, ranking, or voting thresholds in this
   MVP. Provide an explicit “skip/prefer not to answer” value where needed so
   a member is not forced to invent an answer.
6. **Start voting when everyone is ready.** The backend intersects member
   availability. If there is no common time, explain that and return to
   intake; do not invent an overlap. Build the eligible activity pool using
   the shared borough, common time, and accessibility requirements.
7. **Vote Yes/No.** Participants vote on the same versioned activity deck.
   Individual votes remain hidden; show aggregate progress only. Pending votes
   are not Yes votes. Once a card reaches the room threshold, finalize it.
8. **Finish or recover.** Show the winning activity and its approval count,
   then close the room. If no card reaches the threshold in the configured
   maximum rounds, show “No match yet” and offer a new round or constraint
   revision. Do not call a partial result a match.

Recommended deck default is eight activities per round to align with the
experiment reporting. Recommended safety cap is five rounds (40 cards), then
show recovery instead of looping forever. These are configurable defaults,
not a claim that five rounds is product-optimal.

## 4. Voting and hard-constraint rules

### Agreement threshold

Store `agreement_threshold` as a fraction; default `0.75`. Convert it to a
required Yes count using:

\[
k=\lceil \text{agreement\_threshold}\times N_{\text{locked cohort}}\rceil.
\]

For a 75% default, group sizes 2, 3, 4, and 5 require 2, 3, 3, and 4 Yes
votes respectively. Thus 75% still means unanimity for groups of two and
three. Show the exact count in the UI (for example, “3 of 4 needed”). The
cohort and threshold are locked when a round starts; late joins join the next
room/round rather than changing the current denominator.

For each activity, store one Yes/No vote per participant and round. Do not
count a missing vote as No or Yes. A match is created atomically when the Yes
count reaches `k`. If concurrent votes make more than one activity eligible,
use a deterministic tie-break (highest Yes count, then recommendation order,
then stable activity ID). Prevent retries from duplicating votes or matches.

### Hard constraints

- **Borough:** selected once for the group; every candidate must be in the
  selected area.
- **Availability:** each person supplies their own window(s); an activity
  must fit the group's common overlap. Store timezone-aware timestamps.
- **Wheelchair access:** if any participant requires it, require confirmed
  accessible entrance data. Unknown does not satisfy a hard requirement.
- **Price:** do not apply a price cutoff in this MVP. The preference form is
  logging-only; price can be displayed as catalog data if available.
- **Other preference-form fields:** logged only and excluded from the
  candidate eligibility and ranking code paths.

The group must complete required hard fields before starting. If candidate
facts are unknown, don’t claim they are verified. If no items satisfy the
hard constraints, return a clear empty state rather than relaxing a limit.

## 5. Model integration plan

### MVP live ranking

The learned model's reported **52.4% unanimous vs. 4.9% random** result came
from synthetic preferences generated from the same kind of 21D activity
features the logistic model uses. It is not a real-user result, and its
individual embeddings belong to simulated IDs. The 80 simulated training
votes/person, logistic `C=3`, and online learning rate `0.08` are not validated
production settings.

The new FastAPI service now has a real-catalog feature cache, per-person
profile storage design, an internal ranking endpoint, and a feedback endpoint.
It uses the current app's 21D content representation, not the synthetic
experiment's 13+8 representation. Therefore:

- Do not ship the synthetic vectors or call the reported score a production
  prediction.
- Do not feed the logging-only form fields into the live scorer.
- New users start with a neutral zero vector marked `cold_start`; that vector
  is stored per user but never used as a learned preference. If any group
  member is cold-start, the service uses a transparent catalog-quality plus
  category-diversity fallback for the group.
- After at least 20 explicit exposures per person with both Yes and No labels
  (a tentative, configurable threshold), the service refits that person's
  logistic model and can use the learned group scorer when every member is
  trained. Treat this as a monitored pilot policy, not a validated model claim.
- The app's normalized username is the temporary `user_id`. Because usernames
  are not authenticated, a later claimant could inherit the old profile; keep
  this limitation visible and migrate to a durable opaque identity when the
  product adds authentication.

### Correct group objective for 75%

The previous experiment ranked by the product \(\prod_u p_{u,j}\), which is
the probability all members accept activity \(j\). That aligns with unanimity,
not the new 75% rule. The FastAPI individual model keeps each member's
probability separate and ranks by the probability of reaching the configured
threshold:

\[
S(j)=P\!\left(\sum_{u=1}^{N}Y_{u,j}\ge k\right),
\quad Y_{u,j}\sim\operatorname{Bernoulli}(p_{u,j}),
\quad k=\lceil qN\rceil.
\]

This is a Poisson-binomial tail probability under conditional independence.
The FastAPI scorer computes it with a small dynamic program for the group size,
rather than using the unanimity product when `k < N`. No shared preference
embedding is introduced. The form answers remain log-only; model learning uses
actual per-person votes and the logged exposure context.

### Real feedback to collect

Persist at least:

- participant pseudonymous key, room, round, and cohort version;
- form payload and form-schema version (separate from hard constraints);
- exact eligible candidate IDs, displayed candidate IDs and rank/order;
- Yes/No vote per participant/activity, timestamp, and whether it was pending;
- threshold, resulting Yes count, match/no-match, and selected item;
- later, optional “did you go?” and satisfaction feedback.

An unseen activity is not a No. A group outcome is not an individual label.
Keep form data as logging data until a later experiment compares ranking with
and without it on real held-out trips. Never import synthetic experiment
vectors as real user history.

## 6. Backend contract and persistence

Use the existing Railway Postgres service as the MVP source of truth; do not
keep room state only in Flask process memory. A separate vector database is
not needed for this phase. Store votes/events in relational tables; if a
real per-user vector is added later, it is only 21 numbers and can be stored
in a Postgres row with a model version.

Suggested tables (names are flexible):

| Table | Main fields / constraints |
| --- | --- |
| `user_sessions` | normalized username, session-token hash, `last_seen`, `expires_at`; unique active username lease. |
| `rooms` | internal ID, unique join code, creator, status, shared borough(s), threshold, current round/version, timestamps. |
| `room_members` | room ID, username/user key, readiness, personal availability windows, wheelchair requirement, logging-only form JSON/version. |
| `rounds` | room, round number, locked cohort, candidate IDs/order, ranker version, opened/closed state. |
| `votes` | round, user key, activity ID, Yes/No, timestamp; unique `(round_id, user_key, activity_id)`. |
| `matches` | room/round, activity ID, threshold and Yes count, created timestamp; one final match per room. |
| `interaction_events` | pseudonymous event type plus safe room/round/activity metadata for analytics. |
| Recommender-owned tables (`SideQuest-ML/backend/recommender_api/migrations/001_preference_storage.sql`, applied) | `recommendation_decks`, `user_activity_exposures`, and `user_preference_models`; one separate feature-versioned vector per username. The app's vote table remains the room system's canonical vote record. |

The agreed MVP uses username as the user key. Normalize before checking
conflicts, enforce uniqueness in the database to handle simultaneous joins,
and release the active lease on explicit exit or stale-heartbeat expiry.
Because there is no authentication, a username is a claim, not verified
identity. Do not store sensitive profile data or promise account security;
before durable personalization, migrate to an opaque stable account ID or
obtain explicit approval for the guest identity trade-off. Use a random
room-bound session token to authorize room actions; knowing a room code alone
must not let someone impersonate a joined participant.

Generate join codes with a secure random source, place a unique constraint on
the code, and retry on the extremely unlikely collision. Rate-limit invalid
join attempts so the code is not treated as a substitute for participant
session authorization.

Suggested API (adapt to the existing Flask style):

```text
POST   /api/session/claim                 -> claim username, return guest token
POST   /api/session/heartbeat             -> renew active username lease
POST   /api/rooms                          -> create code + room settings
POST   /api/rooms/join                     -> join by code
GET    /api/rooms/<code>                   -> safe room status/readiness
PUT    /api/rooms/<code>/me/intake         -> hard constraints + logged-only form
POST   /api/rooms/<code>/start             -> lock cohort, build round 1
GET    /api/rooms/<code>/rounds/current    -> current ordered deck + aggregate state
PUT    /api/rooms/<code>/votes/<activity>  -> submit/update Yes/No, evaluate threshold
GET    /api/rooms/<code>/result            -> final match or recovery state
```

Return participant-safe JSON; don’t serialize private form payloads or other
members' votes into public room state. Use stable SideQuest activity IDs.

## 7. Recommender API handoff contract

The new service lives in `SideQuest-ML/backend/recommender_api/` and uses
FastAPI. Flask remains the public app backend and room authority. The browser
must call Flask only; Flask calls FastAPI server-to-server using
`X-Service-Token`. Do not expose the token or FastAPI internal routes in the
frontend.

### What the model is

- The model service loads the current real SideQuest activity catalog from
  Railway's existing `public.places_catalog` table and caches 46,195 activities
  in process memory at startup. Its checked-in item feature schema is
  `sidequest_personal_content_21_v1`: 12 category bits, normalized catalog
  price, and 8 category-imputed vibe features. Price is an item feature, never
  a hard cutoff. The preference form is not sent to the model API.
- A user embedding is a separate 21-value logistic coefficient vector plus a
  bias for that user: \(P(Yes\mid u,i)=\sigma(\theta_u^T x_i+b_u)\). There is
  no shared group preference vector. The 47,077-item synthetic experiment
  schema and its reported AUC/group metrics are not the production schema or a
  forecast for this API.
- On the first recommendation request, FastAPI creates a zero-vector row for
  each unseen member with `model_status=cold_start`. It does not score with
  that untrained vector. It reuses a `trained` row for the same normalized
  username and feature schema on later requests.
- A member becomes trainable after 20 labeled exposures by default, with both
  Yes and No labels. `MODEL_MIN_VOTES=20` and `MODEL_LOGISTIC_C=3.0` are
  tentative implementation defaults, not values validated on real users.
  Votes refit only that user's logistic model from their own exposures.
- If even one member has no compatible trained row, the group uses the
  transparent catalog-quality/category-diversity cold-start ranking. When all
  members are trained, rank by the Poisson-binomial probability that at least
  \(k=\lceil0.75N\rceil\) members say Yes. For four members, \(k=3\).
- The FastAPI service never returns individual vectors or member probabilities.
  Flask owns the room threshold decision and public vote state.

### Exact internal calls Flask must make

Once the round is locked and hard filters have produced the eligible catalog
IDs, Flask calls `POST /internal/v1/recommendations` with the internal service
token:

```json
{
  "room_id": "stable-room-id",
  "round_id": "stable-round-id",
  "member_ids": ["normalized-username-a", "normalized-username-b"],
  "threshold": 0.75,
  "eligible_activity_ids": ["places_catalog.master_id-1", "places_catalog.master_id-2"],
  "exclude_activity_ids": [],
  "deck_size": 8,
  "feature_schema_version": "sidequest_personal_content_21_v1"
}
```

The API returns `recommendations: [{activity_id, position}]`,
`eligible_pool_size`, `required_yes_count`, `mode` (`cold_start` or
`personalized`), `ranker_version`, and `feature_schema_version`. Flask persists
that deck under the round and hydrates the IDs into the card fields it sends
to the browser. Keep `round_id` stable on retries: FastAPI stores an immutable
deck by room/round and returns the same response for an identical retry; a
different request for an already-created round gets a conflict.

After Flask validates and commits a participant's explicit vote to the room's
canonical vote table, it forwards `PUT /internal/v1/feedback`:

```json
{
  "room_id": "stable-room-id",
  "round_id": "stable-round-id",
  "user_id": "normalized-username-a",
  "activity_id": "places_catalog.master_id-1",
  "vote": true
}
```

The body is made by Flask from the authenticated guest session and the
accepted vote, not copied from an arbitrary client-supplied `user_id`. The API
requires a matching exposure row, so an unseen card cannot become a No. Use a
transactional outbox/retry in Flask so a temporary FastAPI outage does not
lose model feedback after the vote has been saved. Calls are idempotent by
room, round, member, and activity.

Operational routes are `GET /health`, `GET /ready`, and
`GET /v1/catalog/status`. The model API is deployed at
`https://recommender-api-production-03dc7e98.up.railway.app`; `/ready` passes
and the service has the 46,195-row catalog cached. Flask's Railway variables
should set `RECOMMENDER_BASE_URL` to that base URL and use the same
`RECOMMENDER_SERVICE_TOKEN` as the model service. Keep secrets only in local
ignored env files/Railway variables.

### Current database facts and migration boundary

The Railway database has `places_catalog` (46,195 rows) plus the three model
tables created by the initial migration. All current `master_id` values are
unique in the data but there is no database key/index. The current catalog
import uses `if_exists="replace"`, which would drop added constraints, so do
not add a catalog foreign key until that loader is changed.
`user_preference_models` is keyed by `(user_id, feature_schema_version)` and
stores status, vector, bias, vote count, and versions;
`user_activity_exposures` stores each user's exposure, nullable vote, and the
exact item vector snapshot; `recommendation_decks` makes a round retry
deterministic. No vector DB or `pgvector` is needed.

### Shehreyar — full-stack website and model-endpoint integration

Shehreyar owns the SideQuest website end to end: React screens, Flask room
APIs, app-owned room/session/vote tables, and calling the ready-made model
endpoints described above. He does **not** need to implement user embeddings,
item features, training, group scoring, or the model-owned Postgres tables.

1. Build the guest username/create-room/join-room/lobby screens and the
   corresponding public Flask APIs. Keep the guest session token; Flask must
   resolve the current username from that session.
2. Implement shared borough and each member's availability/wheelchair intake,
   app-owned hard filtering, form logging, rooms/rounds/votes/matches
   persistence, and the public room-state APIs. Preserve the agreed rules:
   unknown hours may pass but must be labeled unknown; unknown wheelchair
   access fails when a member requires it; price is never a hard cutoff.
3. From Flask only, call `POST /internal/v1/recommendations` once the round
   and eligible activity IDs are locked. Pass stable room/round IDs, the
   normalized member usernames, threshold, `master_id` values, exclusions,
   deck size, and `sidequest_personal_content_21_v1`. Save the returned order
   and hydrate those IDs to the cards sent to React.
4. After committing a valid Yes/No to the app's canonical vote table, forward
   it through `PUT /internal/v1/feedback`. Use an outbox/retry so service
   downtime cannot lose feedback. Send the session-derived user ID; never
   accept an arbitrary user ID from the browser.
5. Build the voting card, aggregate threshold progress, round state,
   success/no-match results, and recovery UI. Show the required count (e.g.
   “3 of 4 needed”), not individual votes. Treat `cold_start` and
   `personalized` as opaque backend modes; never display model scores.
6. Do not call FastAPI directly from React, expose its service token, recreate
   its model tables, or change its feature/schema contract. Handle empty
   pools, stale rounds, duplicate votes, disconnections, and retryable errors.
   Keep the site responsive and accessible.

### You and me — model backend

1. Own `SideQuest-ML/backend/recommender_api/`: FastAPI endpoints, real
   catalog cache and feature schema, per-user profile lifecycle, group scorer,
   exposure/vote model tables, and model-service deployment.
2. Keep the internal endpoint contract stable and tell Shehreyar before any
   request/response or feature-schema change. Return activity IDs and ranker
   mode only; never expose per-user coefficients or probabilities.
3. Provide the model migration and runtime configuration. Apply it only after
   app/model ID formats are agreed; room/session/vote tables remain
   Shehreyar's app-owned schema.
4. Support his Flask adapter, help diagnose integration issues, and review
   pilot logs/metrics. The 20-vote minimum and `C=3` remain provisional; do
   not claim production quality from the synthetic experiment.

## 8. Delivery phases and acceptance criteria

### Phase A — contract and branch

- Continue work on the already-created and pushed
  `feature/room-code-voting-mvp` branch.
- Review this model API handoff with Shehreyar; lock user/room/round IDs,
  public Flask response schemas, group size, max rounds, and no-match behavior.
- Confirm whether borough permits one or several values.

### Phase B — room vertical slice

- A guest can claim a free username, create a room, and another guest can
  join with its code.
- A duplicate active username gets a clear conflict; two simultaneous
  claims cannot both succeed.
- State survives reloads and Railway process restarts because it is stored
  in Postgres.

### Phase C — constraints, form logging, deck

- Every member must submit required personal hard fields before start.
- No overlapping availability means no deck and a clear explanation.
- A wheelchair requirement filters to confirmed accessible candidates.
- Changing a logging-only form answer does not change the candidate set or
  ranker score; it is recorded with its form version.
- Every round stores a stable list of up to eight eligible, not-previously-
  shown activity IDs.

### Phase D — vote, match, recovery

- A member can submit at most one current Yes/No vote per activity; retries
  do not duplicate it.
- The server calculates `ceil(threshold × locked cohort size)` correctly.
- Reaching the count creates exactly one match; the result reports the Yes
  count and configured threshold.
- No match after five rounds opens recovery; no failed round is mislabeled a
  match and no hard constraint is relaxed silently.
- Late joins do not change a live round denominator; roster changes are
  visible and versioned.

### Phase E — staging and pilot instrumentation

- Run against a separate Railway staging environment/database.
- Verify form answers and individual votes are never returned to other
  members or logged in application plaintext logs.
- Export impression/vote data with stable IDs and no fabricated labels.
- Start a small consented pilot only after teammate review of the data notice
  and retention period.

### Phase F — FastAPI model service deployment (deployed)

- The model API is deployed as the separate Railway `recommender-api` service
  at `https://recommender-api-production-03dc7e98.up.railway.app`, using one
  worker and the existing Postgres service.
- The additive storage migration is applied. `/health` and `/ready` pass, and
  `/v1/catalog/status` reports 46,195 cached activities with the 21-feature
  schema.
- Smoke checks verified service-token enforcement, deck ranking, idempotent
  retries, vote recording, separate per-user model fitting at 20 labels, and
  personalized ranking after training. Temporary test rows were deleted.
  These checks used synthetic votes and do not establish real-world quality.
- Shehreyar's remaining work is Flask-to-FastAPI endpoint integration and
  feedback outbox/retry. Keep the token in Railway variables; never put it in
  React or source control. Review room authorization, hard-filter handling,
  and failure recovery before the website sends user traffic.

## 9. Experiment packet for the team

Use these as context for choosing what to implement; do not present them as
production guarantees.

### Recent per-person model experiment

Files: `sq_form_embed/README.md`,
`sq_form_embed/group_recommender_pipeline.py`,
`sq_form_embed/output/group_recommender_results.json`, and
`sq_form_embed/output/learned_group_seed_robustness.json`.

| Evidence | Result | Interpretation |
| --- | --- | --- |
| Main synthetic benchmark | 47,077 real activities; 320 synthetic people; 1,000 sessions. | Real items, simulated preferences/votes. |
| Unanimous within five rounds | Random 4.9%; learned 52.4%. | Agreement threshold in that report was 4/4, not this MVP's 75%. |
| At least 3/4 Yes within five rounds | Random 52.8%; learned 98.6%. | For four people, this matches 75%; different group sizes use a ceiling rule. |
| Average rounds to first 3/4 Yes (miss = 5) | Random 3.686; learned 1.266. | Post-hoc time-to-event in the simulated decks. |
| Average activities to first 3/4 Yes (miss = 40) | Random 29.488; learned 10.128. | Eight activities per round. |
| Individual held-out metrics | AUC 0.806; log loss 0.386. | Pooled synthetic user/activity pairs, 16 held-out labels/person. |
| Random AUC reference | 0.495 for one fixed random score draw; 0.500 expected. | AUC chance reference, not the group random-slate score. |
| Four more seeds × 500 sessions | Learned 48.0–50.0%; random 4.4–5.2%; 1.270–1.384 rounds saved. | Same simulator, not an independent real-user validation. |

The simulator is structurally favorable to the logistic recommender: synthetic
votes are generated from a logistic function of the same features. The
80-train/16-held-out sample sizes and online rate 0.08 are experimental
settings, not product decisions. The 75%-tail-probability ranking objective
has not yet been evaluated as a deployed model.

### Earlier SideQuest v1 model experiment

Files: `SideQuest-ML/models/places_kmeans_v1/README.md`, `output/`, and the
current `SideQuest/engine/`.

- K-means used 25 clusters over category, price, and vibe features. The
  offline report gives filtered Recall@10 of 0.960 over 575 form queries
  while searching about 5.5% of the fit catalog. This is retrieval fidelity
  against an exhaustive version of the same ranker, not user preference
  accuracy.
- In 500 synthetic rooms, the v1 group deck reported 0% borough/budget
  violations, 0% known-closed places, 94% of members receiving at least two
  liked cards, and 4.5 liked cards for the least-served member on average.
  Those scores were judged against synthetic member preferences and the old
  form-driven hard-budget policy. They do not establish real satisfaction or
  validate this MVP's logging-only form policy.
- The live prototype's current form answers drive its old ranking and some
  hard filters. That behavior conflicts with this MVP's logging-only form
  decision and must be explicitly changed.

### Other `sq_form_embed` prototype results

The top of `sq_form_embed/README.md` also reports a different nonlinear
form-embedding simulator: AUC 0.9198, simulated personalization from 0.6772 to
0.8577 after ten votes, and a 300-group validation run with adaptive agreement
0.7067 versus random 0.6167. These belong to an earlier synthetic world and
model path. They are not interchangeable with the 21D catalog logistic
benchmark above and are not real-user validation.

### Production conclusions to carry forward

1. Keep each participant's preference and vote history separate; don’t learn
   a shared group preference embedding.
2. Apply hard feasibility before ranking, and retain provenance/unknown state
   for hours and accessibility.
3. Log every item shown and each explicit response; unseen is not a No.
4. Match the group score to the chosen voting threshold. The unanimity product
   alone is not the 75% score.
5. Treat all simulator results as hypothesis-generation evidence until the
   live pilot supplies real data.

## 10. Decisions to resolve at kickoff

The owners should lock these before implementation begins:

| Decision | Recommended MVP default |
| --- | --- |
| Group size | Reuse current app's 2–5 range unless product owners want another cap. |
| Borough | One shared borough selection; allow multiple only if candidate supply needs it. |
| Times | Each person selects one or more available windows; use their common intersection. |
| Wheelchair | Require explicit Yes/No; any Yes means confirmed accessible only. |
| Form | Store all answers as versioned research data; no ranking/filter effect. |
| Agreement | Configurable percentage, default 75%; show integer count. |
| Cohort | Lock when a voting round starts; new joins wait for a later round. |
| Deck | Eight items/round; five rounds maximum, then explicit no-match recovery. |
| Votes | One Yes/No per person/activity; private; pending is not a vote. |
| Username | Normalize and reserve while active; guest names are not verified identity. |
| Live ranker | Cold-start groups use the quality/diversity fallback; groups with a trained vector for every member use the individual logistic threshold scorer. The 20-vote and `C=3` settings are pilot defaults to monitor and retune. |

