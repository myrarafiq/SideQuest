"""One photo per place card, from Google Places API (New), fetched by the backend on demand.

For a place's Google place ID the service asks Place Details for its photos (field mask
"photos"), then asks the first photo's media endpoint for a short-lived image URL
(skipHttpRedirect=true). Browsers load that googleusercontent.com URL directly, so the API key
never leaves the server and every phone in a room reuses the same URL.

Costs are guarded three ways:
  - results (including "no photo") are cached in memory for CACHE_SECONDS, so a card shown to a
    whole room, or polled every 2 seconds, is looked up once;
  - only cards already dealt to a room the caller is in can be looked up (checked by RoomService);
  - at most PHOTO_DAILY_LIMIT lookups a day (each lookup = one Place Details + one photo call);
    after that, cards fall back to the category artwork until the next UTC day.

Without GOOGLE_PLACES_API_KEY the service is disabled and the app shows category artwork.
Google requires showing the photo's author attribution, so it's returned with the URL.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DETAILS_URL = "https://places.googleapis.com/v1/places/{place_id}"
MEDIA_URL = "https://places.googleapis.com/v1/{name}/media?maxWidthPx={width}&skipHttpRedirect=true"
PHOTO_WIDTH = 800
CACHE_SECONDS = 3600           # keep each result for an hour
FAILURE_CACHE_SECONDS = 300    # after an error, wait 5 minutes before trying that place again
DEFAULT_DAILY_LIMIT = 800      # lookups per UTC day


class PhotoService:
    def __init__(self, api_key: str | None = None, daily_limit: int | None = None,
                 fetch_json=None, clock=time.time):
        self.api_key = api_key if api_key is not None else os.environ.get("GOOGLE_PLACES_API_KEY", "")
        limit = daily_limit if daily_limit is not None else os.environ.get("PHOTO_DAILY_LIMIT")
        self.daily_limit = int(limit) if limit not in (None, "") else DEFAULT_DAILY_LIMIT
        self._fetch_json = fetch_json or self._http_json
        self._clock = clock
        self._cache: dict[str, tuple[float, dict | None]] = {}
        self._lock = threading.Lock()
        self._day: int | None = None
        self._used = 0
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="photos")

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def photo(self, place_id: str | None) -> dict | None:
        """{"url", "author", "author_uri"} for the place's first photo, or None."""
        if not self.enabled or not place_id:
            return None
        now = self._clock()
        with self._lock:
            hit = self._cache.get(place_id)
            if hit and hit[0] > now:
                return hit[1]
            if not self._take_budget(now):
                return None
        try:
            result = self._lookup(place_id)
            ttl = CACHE_SECONDS
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError):
            result, ttl = None, FAILURE_CACHE_SECONDS
        with self._lock:
            self._cache[place_id] = (self._clock() + ttl, result)
        return result

    def prefetch(self, place_ids) -> None:
        """Warm the cache for a freshly dealt deck without holding up the request."""
        if not self.enabled:
            return
        for place_id in dict.fromkeys(p for p in place_ids if p):
            self._pool.submit(self.photo, place_id)

    def _take_budget(self, now: float) -> bool:
        day = int(now // 86400)
        if day != self._day:
            self._day, self._used = day, 0
        if self._used >= self.daily_limit:
            return False
        self._used += 1
        return True

    def _lookup(self, place_id: str) -> dict | None:
        details = self._fetch_json(DETAILS_URL.format(place_id=urllib.parse.quote(place_id, safe="")),
                                   {"X-Goog-FieldMask": "photos"})
        photos = details.get("photos") or []
        if not photos:
            return None
        first = photos[0]
        media = self._fetch_json(MEDIA_URL.format(name=first["name"], width=PHOTO_WIDTH), {})
        url = media.get("photoUri")
        if not url:
            return None
        author = (first.get("authorAttributions") or [{}])[0]
        return {"url": url, "author": author.get("displayName"), "author_uri": author.get("uri")}

    def _http_json(self, url: str, headers: dict) -> dict:
        req = urllib.request.Request(url, headers={"X-Goog-Api-Key": self.api_key, **headers})
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read())
