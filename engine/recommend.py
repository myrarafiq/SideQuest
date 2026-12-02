"""Fitted-model output: load the k-means centroids, assign every place to its nearest centroid, and the shared
ranking helpers group.py uses. No fitting or evaluation here; that lives in the SideQuest-ML repo.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
import pandas as pd

from features import CATEGORIES, OUTPUT, VIBES, load_places, load_spec, transform

MODEL_PATH = OUTPUT / "model_v1.json"
DECK_SIZE = 10
MAX_PER_SUBCATEGORY = 3
RATING_PRIOR_COUNT = 50          # Bayesian smoothing: a 5.0 from 3 ratings is pulled toward the mean
QUALITY_WEIGHT = 0.5             # how much rating quality counts against feature-space distance
VIBE_TOGGLES = {                 # optional user toggles -> vibe flags
    "kids": {"kids": 1.0},
    "outdoors": {"outdoor": 1.0},
    "nightlife": {"open_late": 1.0, "alcohol": 1.0},
    "dogs": {"dogs": 1.0},
    "groups": {"groups": 1.0},
    "live_music": {"live_music": 1.0},
}
PRICE_LABEL = {0: "Free", 1: "$", 2: "$$", 3: "$$$", 4: "$$$$"}


def expressed_mask(vibes: dict[str, float] | None) -> np.ndarray:
    """Feature dims the user expressed: all category dims, price, and toggled vibe flags."""
    return np.array([True] * len(CATEGORIES) + [True] + [v in (vibes or {}) for v in VIBES])


def assign(X: np.ndarray, centers: np.ndarray) -> np.ndarray:
    """Nearest fitted centroid for each place."""
    d2 = ((X[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
    return d2.argmin(axis=1)


def quality(df: pd.DataFrame, prior_mean: float) -> np.ndarray:
    """Bayesian-smoothed rating scaled to ~[0, 1] (3.5 -> 0, 5.0 -> 1). Unrated places get the prior."""
    r = df["rating"].fillna(prior_mean).to_numpy()
    n = df["rating_count"].fillna(0).to_numpy()
    bayes = (RATING_PRIOR_COUNT * prior_mean + r * n) / (RATING_PRIOR_COUNT + n)
    return np.clip((bayes - 3.5) / 1.5, 0, 1)


def place_type(p: pd.Series) -> str:
    """Display type: Google's label, else its type id, else the activity category (116 places have no type)."""
    for col in ("subcategory_label", "subcategory", "activity_category"):
        if pd.notna(p[col]):
            return str(p[col])
    return ""


@dataclass
class Recommender:
    """The fitted model (centroids) applied to the place catalog."""
    centers: np.ndarray
    w_cat: float
    names: list[str]
    spec: dict
    places: pd.DataFrame
    X: np.ndarray
    labels: np.ndarray
    qual: np.ndarray

    @classmethod
    def load(cls, model_path=MODEL_PATH, places: pd.DataFrame | None = None) -> "Recommender":
        model = json.loads(model_path.read_text())
        spec = load_spec()
        places = load_places() if places is None else places
        centers = np.asarray(model["centroids"], dtype=float)
        X = transform(places, spec, model["w_cat"])
        return cls(centers, model["w_cat"], [c["name"] for c in model["clusters"]], spec, places, X,
                   assign(X, centers), quality(places, float(places["rating"].mean())))
