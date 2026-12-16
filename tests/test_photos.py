"""PhotoService: lookups, caching, the daily cap, and failures (no network)."""
import urllib.error

from rooms.photos import PhotoService


class FakeGoogle:
    def __init__(self, photos=True, fail=False):
        self.calls, self.photos, self.fail = [], photos, fail

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        if self.fail:
            raise urllib.error.URLError("down")
        if "/media?" in url:
            return {"photoUri": "https://lh3.googleusercontent.com/p/abc"}
        if not self.photos:
            return {}
        return {"photos": [{"name": "places/X/photos/P1",
                            "authorAttributions": [{"displayName": "Dana", "uri": "https://maps.google.com/u/1"}]}]}


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def test_lookup_returns_url_and_attribution_and_is_cached():
    g, clock = FakeGoogle(), Clock()
    svc = PhotoService("key", 10, fetch_json=g, clock=clock)
    first = svc.photo("X")
    assert first == {"url": "https://lh3.googleusercontent.com/p/abc", "author": "Dana",
                     "author_uri": "https://maps.google.com/u/1"}
    assert g.calls[0][0].endswith("/places/X") and g.calls[0][1] == {"X-Goog-FieldMask": "photos"}
    assert "places/X/photos/P1/media?maxWidthPx=800&skipHttpRedirect=true" in g.calls[1][0]
    assert svc.photo("X") == first and len(g.calls) == 2          # cached: no new calls
    clock.t += 3601
    svc.photo("X")
    assert len(g.calls) == 4                                       # cache expired after an hour


def test_place_without_photos_is_cached_as_none():
    g = FakeGoogle(photos=False)
    svc = PhotoService("key", 10, fetch_json=g, clock=Clock())
    assert svc.photo("Y") is None and svc.photo("Y") is None
    assert len(g.calls) == 1


def test_daily_limit_stops_lookups_until_the_next_day():
    g, clock = FakeGoogle(), Clock()
    svc = PhotoService("key", 2, fetch_json=g, clock=clock)
    assert svc.photo("A") and svc.photo("B")
    assert svc.photo("C") is None                                  # over the cap
    assert svc.photo("A")                                          # cached ones still work
    clock.t += 86400
    assert svc.photo("C")


def test_errors_fall_back_and_retry_after_a_few_minutes():
    g, clock = FakeGoogle(fail=True), Clock()
    svc = PhotoService("key", 10, fetch_json=g, clock=clock)
    assert svc.photo("Z") is None and svc.photo("Z") is None
    assert len(g.calls) == 1
    clock.t += 301
    g.fail = False
    assert svc.photo("Z")


def test_disabled_without_a_key():
    g = FakeGoogle()
    svc = PhotoService("", 10, fetch_json=g)
    assert not svc.enabled and svc.photo("X") is None and g.calls == []
