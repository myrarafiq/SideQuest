"""Server-to-server client for the recommender service (SideQuest-ML/backend/recommender_api).

The browser never calls this service and never sees the token. Usernames are prefixed with
MODEL_USER_PREFIX (e.g. "dev-" for local testing) so test users never share learned preferences with
real users of the same name.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit, urlunsplit
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://recommender-api-production-03dc7e98.up.railway.app"
FEATURE_SCHEMA_VERSION = "sq_exp_personal_13cat_pca8_v1"


class ModelServiceError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retryable: bool = True):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class ModelClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, user_prefix: str | None = None,
                 timeout: float = 15.0):
        configured_url = base_url or os.environ.get("RECOMMENDER_BASE_URL") or DEFAULT_BASE_URL
        parsed_url = urlsplit(configured_url)
        if parsed_url.scheme == "http" and (parsed_url.hostname or "").endswith(".up.railway.app"):
            # Railway's public domains redirect HTTP to HTTPS with 301; urllib follows that
            # redirect by changing POST/PUT into GET, which breaks the internal API requests.
            configured_url = urlunsplit(parsed_url._replace(scheme="https"))
        self.base_url = configured_url.rstrip("/")
        self.token = token if token is not None else os.environ.get("RECOMMENDER_SERVICE_TOKEN", "")
        self.user_prefix = user_prefix if user_prefix is not None else os.environ.get("MODEL_USER_PREFIX", "")
        self.timeout = timeout

    def user_id(self, username: str) -> str:
        return f"{self.user_prefix}{username}"

    def _call(self, method: str, path: str, body: dict) -> dict:
        if not self.token:
            raise ModelServiceError("RECOMMENDER_SERVICE_TOKEN is not set", retryable=False)
        req = urllib.request.Request(
            self.base_url + path, data=json.dumps(body).encode(), method=method,
            headers={"Content-Type": "application/json", "X-Service-Token": self.token})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            raise ModelServiceError(f"model service {e.code}: {detail}", status=e.code,
                                    retryable=e.code >= 500 or e.code == 429) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ModelServiceError(f"model service unreachable: {e}") from e

    def recommend(self, room_id: str, round_id: str, members: list[str], eligible: list[str],
                  exclude: list[str], deck_size: int, threshold: float,
                  member_categories: dict[str, list[str]] | None = None) -> dict:
        body = {
            "room_id": room_id, "round_id": round_id,
            "member_ids": [self.user_id(m) for m in members],
            "threshold": threshold, "eligible_activity_ids": eligible,
            "exclude_activity_ids": exclude, "deck_size": deck_size,
            "feature_schema_version": FEATURE_SCHEMA_VERSION}
        if member_categories:
            # each member's chosen categories, so the deck includes at least one place for everyone
            body["member_categories"] = {self.user_id(m): cats for m, cats in member_categories.items()}
        return self._call("POST", "/internal/v1/recommendations", body)

    def feedback(self, payload: dict) -> dict:
        """payload: room_id, round_id, username, activity_id, vote (username is mapped to the model's user id)."""
        return self._call("PUT", "/internal/v1/feedback", {
            "room_id": payload["room_id"], "round_id": payload["round_id"],
            "user_id": self.user_id(payload["username"]),
            "activity_id": payload["activity_id"], "vote": bool(payload["vote"])})
