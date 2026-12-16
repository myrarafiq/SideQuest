"""RoomCatalog helpers that don't need a database: price text and one location per name."""
from types import SimpleNamespace

import numpy as np
import pandas as pd

from rooms.catalog import RoomCatalog, name_key


def catalog(rows):
    base = {"wheelchair_entrance": None, "rating": np.nan, "rating_count": np.nan, "google_place_id": None,
            "price_min_usd": np.nan, "price_max_usd": np.nan, "price_final": 1, "activity_category": "Restaurants",
            "good_for_children": None, "outdoor_seating": None, "open_late": None, "serves_cocktails": None,
            "serves_beer": None, "serves_wine": None, "price_final_source": "google", "subcategory": None,
            "nta_code": None}
    P = pd.DataFrame([{**base, **r} for r in rows])
    return RoomCatalog(SimpleNamespace(P=P))


def test_price_text_prefers_the_places_own_range_then_its_tiers_typical_range():
    cat = catalog([
        {"master_id": "a", "name": "A", "price_min_usd": 10, "price_max_usd": 20, "price_final_source": "google"},
        {"master_id": "b", "name": "B", "price_min_usd": 100, "price_max_usd": np.nan, "price_final": 4,
         "price_final_source": "google"},
        {"master_id": "c", "name": "C", "price_final": 2, "price_final_source": "category_estimate"},
        {"master_id": "e", "name": "E", "price_final": 0, "activity_category": "Parks & Outdoors",
         "price_final_source": "public_free"},
        {"master_id": "f", "name": "F", "price_final": 2, "activity_category": "Shopping"},
        {"master_id": "g", "name": "G", "price_final": 2, "activity_category": "Spas & Wellness",
         "price_final_source": "google"},
    ])
    assert cat.price_text == ["$10–20", "$100+", "~$20–30", "Free", None, "~$20–30"]
    assert not cat.guessed_price.any()      # food estimates and real prices keep their chips


def test_no_made_up_prices_outside_food_and_park_landmarks_are_free():
    est = {"price_final_source": "category_estimate", "activity_category": "Attractions & Tours"}
    cat = catalog([
        {**est, "master_id": "obelisk", "name": "The Obelisk", "price_final": 2,
         "subcategory": "tourist_attraction", "nta_code": "MN6491"},                       # Central Park
        {**est, "master_id": "arch", "name": "Washington Square Arch", "price_final": 2,
         "subcategory": "historical_landmark", "nta_code": "MN0202"},                      # Greenwich Village
        {**est, "master_id": "zoo", "name": "Central Park Zoo", "price_final": 2,
         "subcategory": "zoo", "nta_code": "MN6491"},
        {**est, "master_id": "ozone", "name": "Old House", "price_final": 2,
         "subcategory": "historical_landmark", "nta_code": "QN1002"},                      # Ozone Park: homes
        {**est, "master_id": "pier", "name": "Pier 57", "price_final": 0,
         "subcategory": "tourist_attraction", "nta_code": "MN0401"},
        {"master_id": "museum", "name": "Cooper Hewitt", "price_final": 2, "subcategory": "museum",
         "activity_category": "Museums & Galleries", "price_final_source": "category_estimate"},
        {**est, "master_id": "liberty", "name": "Statue of Liberty", "price_final": 2,
         "subcategory": "historical_landmark", "nta_code": "MN0191"},                      # paid ferry
        {**est, "master_id": "tour", "name": "Ellis Island Hard Hat Tour", "price_final": 2,
         "subcategory": "tourist_attraction", "nta_code": "MN0191"},
    ])
    assert cat.price_text == ["Free", None, None, None, None, None, None, None]
    assert cat.guessed_price.all()          # so their "$$ · price estimated" chips are dropped too
    assert cat.price[0] == 0 and cat.price[1] == 2   # the Obelisk passes a Free budget; the Arch keeps its guess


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
