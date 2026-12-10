"""Hard filters and card details for rooms, built on the catalog arrays the v1 engine already loads.

Hard filters (applied in Flask, before the model ranks anything):
  - in the room's borough
  - open at the start of the group's common window and not closing within 30 minutes
    (places whose hours are unknown pass, and their card says "Hours not listed")
  - confirmed wheelchair-accessible entrance if any member needs it (unknown fails)
  - a valid, recommendable catalog record (real type for its category, not clearly bad)
Price is never a filter here, and the preference form is never read.
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from rooms.rules import OPEN_MINUTES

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

    def eligible_ids(self, borough: str, when: datetime, needs_wheelchair: bool) -> list[str]:
        g = self.g
        ok = g.recommendable & (g.borough == borough) & g.open_at(when, OPEN_MINUTES)
        if needs_wheelchair:
            ok &= self.wheelchair_ok
        idx = np.flatnonzero(ok)
        if len(idx) > MODEL_POOL_LIMIT:   # keep the best-known places if a pool is ever too big
            keep = np.lexsort((self.ids[idx], -self.rating_count[idx], -self.rating[idx]))[:MODEL_POOL_LIMIT]
            idx = idx[keep]
        return sorted(self.ids[idx].tolist())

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
        return c
