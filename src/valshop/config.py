"""Configuration, paths, constants, and HTTP session factory for valshop."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VP_CURRENCY_ID = "85ad13f7-3d1b-5128-9eb2-7cd8ee0b5741"

RIOT_AUTH_URL = (
    "https://auth.riotgames.com/authorize"
    "?redirect_uri=https%3A%2F%2Fplayvalorant.com%2Fopt_in"
    "&client_id=play-valorant-web-prod"
    "&response_type=token%20id_token"
    "&nonce=1"
)
RIOT_ENTITLEMENTS_URL = "https://entitlements.auth.riotgames.com/api/token/v1"
RIOT_USERINFO_URL = "https://auth.riotgames.com/userinfo"

VALORANT_API_BASE = "https://valorant-api.com/v1"
DEFAULT_SHARD = "kr"
DEFAULT_LANGUAGE = "ko-KR"
DEFAULT_REQUEST_TIMEOUT = 20

CLIENT_PLATFORM_PAYLOAD = {
    "platformType": "PC",
    "platformOS": "Windows",
    "platformOSVersion": "10.0.19042.1.256.64bit",
    "platformChipset": "Unknown",
}
CLIENT_PLATFORM_B64 = base64.b64encode(
    json.dumps(CLIENT_PLATFORM_PAYLOAD, separators=(",", ":")).encode("utf-8")
).decode("ascii")

SENSITIVE_KEYS = frozenset(
    {
        "ssid",
        "access_token",
        "entitlements_token",
        "puuid",
        "id_token",
        "token",
    }
)


@dataclass(frozen=True)
class Config:
    """Runtime configuration resolved from environment variables and defaults."""

    data_dir: Path
    shard: str = DEFAULT_SHARD
    language: str = DEFAULT_LANGUAGE
    gist_id: str | None = None
    gist_token: str | None = None
    discord_webhook: str | None = None

    @property
    def ssid_path(self) -> Path:
        return self.data_dir / "ssid.txt"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def catalog_path(self) -> Path:
        return self.data_dir / "catalog.json"

    @property
    def shop_path(self) -> Path:
        return self.data_dir / "shop.json"

    @property
    def history_db_path(self) -> Path:
        return self.data_dir / "history.db"


def load_config(data_dir: Path | str | None = None) -> Config:
    """Load configuration from environment variables with sensible defaults."""
    resolved_dir = (
        Path(data_dir)
        if data_dir is not None
        else Path(os.environ.get("VALSHOP_DATA_DIR", "data"))
    )
    shard = os.environ.get("VALSHOP_SHARD", DEFAULT_SHARD).strip().lower() or DEFAULT_SHARD
    language = os.environ.get("VALSHOP_LANGUAGE", DEFAULT_LANGUAGE).strip() or DEFAULT_LANGUAGE
    gist_id = os.environ.get("VALSHOP_GIST_ID", "").strip() or None
    gist_token = os.environ.get("VALSHOP_GIST_TOKEN", "").strip() or None
    discord_webhook = os.environ.get("VALSHOP_DISCORD_WEBHOOK", "").strip() or None

    return Config(
        data_dir=resolved_dir,
        shard=shard,
        language=language,
        gist_id=gist_id,
        gist_token=gist_token,
        discord_webhook=discord_webhook,
    )


def create_http_session() -> Any:
    """Create a curl_cffi Session impersonating Chrome to bypass Cloudflare TLS checks."""
    from curl_cffi import requests as curl_requests

    return curl_requests.Session(impersonate="chrome")
