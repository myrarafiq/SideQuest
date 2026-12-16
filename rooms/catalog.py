"""Hard filters and card details for rooms, built on the catalog arrays the v1 engine already loads.

Hard filters (applied in Flask, before the model ranks anything):
  - in the room's borough
  - in at least one participant's selected category
  - within the group's lowest selected max-price level
  - any selected shared extra filter
  - open at the start of the group's common window and not closing within 30 minutes
    (places whose hours are unknown pass, and their card says "Hours not listed")
  - confirmed wheelchair-accessible entrance if any member needs it (unknown fails)
  - a valid, recommendable catalog record (real type for its category, not clearly bad)
The group category set is the union of member choices. The lowest budget is used so every suggested place
fits the most restrictive participant. Selected extras are combined across the group.
"""
from __future__ import annotations

import re
from datetime import datetime

import numpy as np
import pandas as pd

from rooms.rules import OPEN_MINUTES

# Typical per-person range for each price tier, from the median Google price range of places in
# that tier (restaurants, cafes and bars). Used when a place has a tier but no range of its own.
TIER_RANGES = {1: (10, 20), 2: (20, 30), 3: (40, 90), 4: (100, None)}
NO_PRICE_CATEGORIES = {"Shopping"}   # a store's "price" isn't a per-person cost
# Food and drink places without a Google price still get "~" + the typical range for their tier
ESTIMATE_OK_CATEGORIES = {"Restaurants", "Cafes & Desserts", "Bars & Nightlife"}
PRICE_FIELDS = ("price_range", "price_note", "free", "free_if_library")   # the card's price chips
# Outdoor landmarks that are free to visit when they stand inside a park (not zoos, rinks, decks...)
FREE_LANDMARK_TYPES = {"historical_landmark", "tourist_attraction", "sculpture", "monument"}
# ...but not tours, cruises, or islands reached only by a paid ferry
NOT_FREE_WORDS = ("tour", "cruise", "ferry", "ellis island", "statue of liberty", "liberty island")


def is_park_landmark(r) -> bool:
    """An outdoor landmark inside a park. NYC neighborhood (NTA 2020) codes with 9 as the fifth
    character are parks: MN6491 Central Park, BK5591 Prospect Park (but QN1002 Ozone Park is homes)."""
    code = str(getattr(r, "nta_code", "") or "")
    name = str(r.name or "").lower()
    return (r.activity_category == "Attractions & Tours" and getattr(r, "subcategory", None) in FREE_LANDMARK_TYPES
            and len(code) >= 5 and code[4] == "9" and not any(word in name for word in NOT_FREE_WORDS))


def name_key(name) -> str:
    """Branches of one place share a key: "Dunkin'", "DUNKIN" and "Dunkin' - Penn Station" all match."""
    text = str(name or "").lower()
    for sep in (" - ", " | ", " @ ", " – "):
        text = text.split(sep)[0]
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


MODEL_POOL_LIMIT = 20_000   # the model service accepts at most this many eligible ids


class RoomCatalog:
    def __init__(self, group_engine):
        self.g = group_engine
        P = group_engine.P
        self.ids = P["master_id"].to_numpy()
        self.row = {mid: i for i, mid in enumerate(self.ids)}
        self.wheelchair_ok = P["wheelchair_entrance"].eq(True).fillna(False).to_numpy(dtype=bool)
        self.rating = P["rating"].fillna(0).to_numpy()
        self.rating_count = P["rating_count"].fillna(0).to_numpy()
        self.category = P["activity_category"].to_numpy()
        self.name_keys = np.array([name_key(n) for n in P["name"]], dtype=object)
        self.price_text = [self._price_text(r) for r in P.itertuples(index=False)]
        self.guessed_price = (((P["price_final_source"] == "category_estimate") &
                              ~P["activity_category"].isin(ESTIMATE_OK_CATEGORIES)).to_numpy(dtype=bool)
            if "price_final_source" in P else np.zeros(len(P), dtype=bool))
        self.google_ids = (P["google_place_id"].where(P["google_place_id"].notna(), None).to_numpy()
                           if "google_place_id" in P else np.full(len(P), None, dtype=object))
        self.price = pd.to_numeric(P["price_final"], errors="coerce").to_numpy(dtype=float)
        # a place the card calls Free counts as free for the budget filter too (e.g. park landmarks whose
        # guessed tier was "$$"), so Free-budget groups can be dealt it
        self.price[np.array([t == "Free" for t in self.price_text], dtype=bool)] = 0
        self.kids_ok = P["good_for_children"].eq(True).fillna(False).to_numpy(dtype=bool)
        self.outdoor_ok = (P["activity_category"].eq("Parks & Outdoors") |
                           P["outdoor_seating"].eq(True)).fillna(False).to_numpy(dtype=bool)
        nightlife_fields = [P[col].eq(True).fillna(False).to_numpy(dtype=bool)
                            for col in ("open_late", "serves_cocktails", "serves_beer", "serves_wine")]
        self.nightlife_ok = P["activity_category"].eq("Bars & Nightlife").to_numpy(dtype=bool).copy()
        for values in nightlife_fields:
            self.nightlife_ok |= values

    def eligible_ids(self, borough: str, when: datetime, needs_wheelchair: bool, *,
                     categories: list[str] | None = None, max_price: int | None = None,
                     toggles: list[str] | None = None) -> list[str]:
        g = self.g
        ok = g.recommendable & (g.borough == borough) & g.open_at(when, OPEN_MINUTES)
        if needs_wheelchair:
            ok &= self.wheelchair_ok
        if categories:
            ok &= np.isin(self.category, categories)
        if max_price is not None and max_price < 4:
            ok &= self.price <= max_price
        extra_masks = []
        for toggle, mask in (("kids", self.kids_ok), ("outdoors", self.outdoor_ok),
                             ("nightlife", self.nightlife_ok)):
            if toggle in (toggles or []):
                extra_masks.append(mask)
        if extra_masks:
            ok &= np.logical_or.reduce(extra_masks)
        idx = np.flatnonzero(ok)
        if len(idx) > MODEL_POOL_LIMIT:   # keep the best-known places if a pool is ever too big
            keep = np.lexsort((self.ids[idx], -self.rating_count[idx], -self.rating[idx]))[:MODEL_POOL_LIMIT]
            idx = idx[keep]
        return sorted(self.ids[idx].tolist())

    @staticmethod
    def _price_text(r) -> str | None:
        """Per-person price for the card badge, or None to show no badge.

        Real prices only, except food and drink: the place's own Google range, Google's price level
        ("~" + that tier's typical range), or free public places. For other categories a "category
        estimate" is a guess (e.g. "~$20–30" on a free monument), so those show no badge, except
        outdoor landmarks inside a park, which are free."""
        category = r.activity_category
        if category in NO_PRICE_CATEGORIES or pd.isna(r.price_final):
            return None
        estimated = getattr(r, "price_final_source", None) == "category_estimate"
        if estimated and category not in ESTIMATE_OK_CATEGORIES:
            return "Free" if is_park_landmark(r) else None
        if r.price_final == 0:
            return "Free"
        lo, hi = r.price_min_usd, r.price_max_usd
        if pd.notna(lo):
            return f"${int(lo)}–{int(hi)}" if pd.notna(hi) and hi > lo else f"${int(lo)}+"
        tier = TIER_RANGES.get(int(r.price_final))
        if tier is None:
            return None
        return f"~${tier[0]}–{tier[1]}" if tier[1] else f"~${tier[0]}+"

    def one_per_name(self, eligible: list[str], shown: list[str]) -> list[str]:
        """Keep one location per place name (the best rated), and none of a name already shown in the room."""
        seen = {self.name_keys[self.row[a]] for a in shown if a in self.row}
        best: dict[str, int] = {}
        for activity_id in eligible:
            i = self.row.get(activity_id)
            if i is None:
                continue
            key = self.name_keys[i] or activity_id
            if key in seen:
                continue
            j = best.get(key)
            if j is None or (self.rating[i], self.rating_count[i], -i) > (self.rating[j], self.rating_count[j], -j):
                best[key] = i
        return sorted(self.ids[i] for i in best.values())

    def google_place_id(self, activity_id: str) -> str | None:
        i = self.row.get(activity_id)
        value = self.google_ids[i] if i is not None else None
        return value if isinstance(value, str) and value else None

    def card(self, activity_id: str, when: datetime) -> dict:
        i = self.row.get(activity_id)
        if i is None:
            return {"id": activity_id, "name": "Unknown place", "category": None, "fields": {}}
        c = self.g.card(i, when)
        p = self.g.P.loc[i]
        for k in ("cluster", "cluster_name", "for"):
            c.pop(k, None)
        c["address"] = p["address"] if isinstance(p["address"], str) else None
        c["hours_known"] = bool(self.g.has_hours[i])
        c["wheelchair"] = None if pd.isna(p["wheelchair_entrance"]) else bool(p["wheelchair_entrance"])
        c["price"] = self.price_text[i]
        if self.guessed_price[i]:   # no made-up "$$ · price estimated" chip either
            c["fields"] = {k: v for k, v in (c.get("fields") or {}).items() if k not in PRICE_FIELDS}
        return c
