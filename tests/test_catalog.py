"""RoomCatalog helpers that don't need a database: price text and one location per name."""
from types import SimpleNamespace

import numpy as np
import pandas as pd

from rooms.catalog import RoomCatalog, name_key


def catalog(rows):
    base = {"wheelchair_entrance": None, "rating": np.nan, "rating_count": np.nan, "google_place_id": None,
            "price_min_usd": np.nan, "price_max_usd": np.nan, "price_final": 1, "activity_category": "Restaurants",
            "good_for_children": None, "outdoor_seating": None, "open_late": None, "serves_cocktails": None,
            "serves_beer": None, "serves_wine": None}
    P = pd.DataFrame([{**base, **r} for r in rows])
    return RoomCatalog(SimpleNamespace(P=P))


def test_price_text_prefers_the_places_own_range_then_its_tiers_typical_range():
    cat = catalog([
        {"master_id": "a", "name": "A", "price_min_usd": 10, "price_max_usd": 20},
        {"master_id": "b", "name": "B", "price_min_usd": 100, "price_max_usd": np.nan, "price_final": 4},
        {"master_id": "c", "name": "C", "price_final": 2},
        {"master_id": "d", "name": "D", "price_final": 4, "activity_category": "Shows & Live Events"},
        {"master_id": "e", "name": "E", "price_final": 0, "activity_category": "Parks & Outdoors"},
        {"master_id": "f", "name": "F", "price_final": 2, "activity_category": "Shopping"},
    ])
    assert cat.price_text == ["$10–20", "$100+", "~$20–30", "~$100+", "Free", None]


def test_name_key_matches_branches():
    assert name_key("Dunkin'") == name_key("DUNKIN") == name_key("Dunkin' - Penn Station") == "dunkin"
    assert name_key("Joe's Pizza") != name_key("Joe & The Juice")


def test_one_location_per_name_keeps_the_best_rated_and_skips_names_already_shown():
    cat = catalog([
        {"master_id": "d1", "name": "Dunkin'", "rating": 3.9, "rating_count": 100},
        {"master_id": "d2", "name": "Dunkin' - Penn Station", "rating": 4.2, "rating_count": 50},
        {"master_id": "s1", "name": "Starbucks", "rating": 4.0, "rating_count": 10},
        {"master_id": "s2", "name": "Starbucks", "rating": 4.0, "rating_count": 10},
        {"master_id": "x", "name": "Xi'an Famous Foods", "rating": 4.5, "rating_count": 900},
        {"master_id": "s3", "name": "STARBUCKS", "rating": 4.8, "rating_count": 9},
    ])
    ids = ["d1", "d2", "s1", "s2", "x"]
    assert cat.one_per_name(ids, []) == ["d2", "s1", "x"]          # ties keep the first location
    assert cat.one_per_name(ids, ["s3"]) == ["d2", "x"]            # a Starbucks was already shown
