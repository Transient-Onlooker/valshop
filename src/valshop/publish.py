"""GitHub Secret Gist publishing and optional Discord ssid-expiry notification."""

from __future__ import annotations

import json
from typing import Any

from valshop.config import DEFAULT_REQUEST_TIMEOUT, create_http_session
from valshop.storage import sanitize_shop_data


class PublishError(Exception):
    """Raised when publishing shop.json to a remote static host fails."""


def publish_to_gist(
    shop: dict[str, Any],
    *,
    gist_id: str,
    gist_token: str,
    filename: str = "shop.json",
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> dict[str, Any]:
    """Update a GitHub Secret Gist file with sanitized shop.json content."""
    if not gist_id or not gist_token:
        raise PublishError("VALSHOP_GIST_ID and VALSHOP_GIST_TOKEN are required to publish")

    clean_shop = sanitize_shop_data(shop)
    url = f"https://api.github.com/gists/{gist_id}"
    headers = {
        "Authorization": f"Bearer {gist_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload = {
        "files": {
            filename: {
                "content": json.dumps(clean_shop, ensure_ascii=False, indent=2) + "\n"
            }
        }
    }

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.patch(url, headers=headers, json=payload, timeout=timeout)
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    status_code = getattr(response, "status_code", 0)
    if not (200 <= status_code < 300):
        raise PublishError(f"GitHub Gist PATCH failed (HTTP {status_code})")

    try:
        return response.json()
    except Exception:
        return {"status_code": status_code}


def notify_discord_ssid_expired(
    webhook_url: str,
    *,
    message: str | None = None,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> bool:
    """Send a Discord webhook warning when the Riot ssid cookie expires."""
    if not webhook_url:
        return False

    content = message or (
        "[valshop] Riot `ssid` 쿠키가 만료되었습니다. "
        "`valshop auth` 명령어로 새 쿠키를 등록해 주세요."
    )

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.post(
            webhook_url,
            json={"content": content},
            timeout=timeout,
        )
        return 200 <= getattr(response, "status_code", 0) < 300
    except Exception:
        return False
    finally:
        if own_session and hasattr(client, "close"):
            client.close()
