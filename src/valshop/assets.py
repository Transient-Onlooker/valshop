"""valorant-api.com version resolution and local catalog caching."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from valshop.config import (
    DEFAULT_REQUEST_TIMEOUT,
    VALORANT_API_BASE,
    Config,
    create_http_session,
)
from valshop.storage import save_state


class AssetError(Exception):
    """Raised when Valorant static asset catalog or version cannot be resolved."""


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".catalog.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def fetch_client_version(
    state: dict[str, Any],
    *,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> str:
    """Fetch data.riotClientVersion from valorant-api.com, falling back to cached version."""
    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.get(f"{VALORANT_API_BASE}/version", timeout=timeout)
        if getattr(response, "status_code", 0) == 200:
            payload = response.json()
            version = (payload.get("data") or {}).get("riotClientVersion")
            if version:
                return str(version)
    except Exception:
        pass
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    fallback = state.get("riot_client_version") or state.get("catalog_version")
    if fallback:
        return str(fallback)
    raise AssetError("Failed to fetch riotClientVersion and no cached version is available")


def _index_weapons(weapons_data: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for weapon in weapons_data:
        for skin in weapon.get("skins") or []:
            skin_id = skin.get("uuid")
            skin_icon = skin.get("displayIcon")
            skin_name = skin.get("displayName") or ""
            tier_uuid = skin.get("contentTierUuid")
            for level in skin.get("levels") or []:
                level_uuid = level.get("uuid")
                if not level_uuid:
                    continue
                indexed[str(level_uuid)] = {
                    "skin_id": skin_id,
                    "name": level.get("displayName") or skin_name,
                    "icon": level.get("displayIcon") or skin_icon,
                    "tier_uuid": tier_uuid,
                }
    return indexed


def _index_bundles(bundles_data: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for bundle in bundles_data:
        bundle_uuid = bundle.get("uuid")
        if not bundle_uuid:
            continue
        indexed[str(bundle_uuid)] = {
            "name": bundle.get("displayName") or "",
            "icon": bundle.get("displayIcon") or bundle.get("displayIcon2"),
        }
    return indexed


def _index_tiers(tiers_data: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for tier in tiers_data:
        tier_uuid = tier.get("uuid")
        if not tier_uuid:
            continue
        indexed[str(tier_uuid)] = {
            "name": tier.get("displayName") or "",
            "color": tier.get("highlightColor"),
            "icon": tier.get("displayIcon"),
        }
    return indexed


def load_catalog(path: Path) -> dict[str, Any]:
    """Load cached catalog.json from disk."""
    return json.loads(path.read_text(encoding="utf-8"))


def ensure_catalog(
    config: Config,
    state: dict[str, Any],
    *,
    client_version: str | None = None,
    session: Any | None = None,
    force: bool = False,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> tuple[dict[str, Any], str]:
    """Ensure local catalog.json matches the current client version, fetching only when needed."""
    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        version = client_version or fetch_client_version(
            state,
            session=client,
            timeout=timeout,
        )
        if state.get("riot_client_version") != version:
            state["riot_client_version"] = version
            save_state(config.state_path, state)

        if (
            not force
            and state.get("catalog_version") == version
            and config.catalog_path.exists()
        ):
            return load_catalog(config.catalog_path), version

        params = {"language": config.language}
        weapons_resp = client.get(f"{VALORANT_API_BASE}/weapons", params=params, timeout=timeout)
        bundles_resp = client.get(f"{VALORANT_API_BASE}/bundles", params=params, timeout=timeout)
        tiers_resp = client.get(f"{VALORANT_API_BASE}/contenttiers", params=params, timeout=timeout)

        for label, resp in (
            ("weapons", weapons_resp),
            ("bundles", bundles_resp),
            ("contenttiers", tiers_resp),
        ):
            if getattr(resp, "status_code", 0) != 200:
                raise AssetError(
                    f"Failed to fetch valorant-api.com/{label} (HTTP {getattr(resp, 'status_code', '?')})"
                )

        catalog = {
            "version": version,
            "language": config.language,
            "weapons": _index_weapons(weapons_resp.json().get("data") or []),
            "bundles": _index_bundles(bundles_resp.json().get("data") or []),
            "tiers": _index_tiers(tiers_resp.json().get("data") or []),
        }
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    _atomic_write_json(config.catalog_path, catalog)
    state["catalog_version"] = version
    state["riot_client_version"] = version
    save_state(config.state_path, state)
    return catalog, version
