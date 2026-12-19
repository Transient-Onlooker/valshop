"""Storefront v3 fetching, UTC cycle calculation, catalog joining, and sync orchestration."""

from __future__ import annotations

import email.utils
import time
from datetime import datetime, timezone
from typing import Any

from valshop.assets import ensure_catalog
from valshop.auth import SsidExpiredError, authenticate
from valshop.config import (
    CLIENT_PLATFORM_B64,
    DEFAULT_REQUEST_TIMEOUT,
    VP_CURRENCY_ID,
    Config,
    create_http_session,
)
from valshop.publish import PublishError, notify_discord_ssid_expired, publish_to_gist
from valshop.storage import (
    load_shop,
    load_state,
    record_shop_offers,
    sanitize_shop_data,
    save_shop,
    save_state,
)


class StorefrontError(Exception):
    """Raised when Storefront v3 retrieval fails."""


def _get_header_ci(headers: Any, name: str) -> str | None:
    if not headers:
        return None
    target = name.lower()
    for key, val in headers.items():
        if str(key).lower() == target:
            return str(val)
    return None


def _normalize_color(raw_color: str | None) -> str | None:
    if not raw_color:
        return None
    cleaned = raw_color.strip().lstrip("#")
    if len(cleaned) == 8:
        # valorant-api.com highlightColor is RRGGBBAA; use RRGGBB for CSS hex
        return f"#{cleaned[:6]}"
    if len(cleaned) == 6:
        return f"#{cleaned}"
    return f"#{cleaned}"


def parse_cycle_utc(
    date_header: str | None,
    *,
    fallback_now: datetime | None = None,
) -> tuple[str, int]:
    """Compute UTC cycle date (YYYY-MM-DD) and Unix timestamp from HTTP Date header."""
    dt: datetime | None = None
    if date_header:
        try:
            parsed = email.utils.parsedate_to_datetime(date_header)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            dt = parsed.astimezone(timezone.utc)
        except (TypeError, ValueError):
            dt = None

    if dt is None:
        dt = (fallback_now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    return dt.strftime("%Y-%m-%d"), int(dt.timestamp())


def fetch_storefront(
    shard: str,
    puuid: str,
    access_token: str,
    entitlements_token: str,
    client_version: str,
    *,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> tuple[dict[str, Any], str | None]:
    """Call Valorant Storefront v3 endpoint and return (json_body, date_header)."""
    url = f"https://pd.{shard}.a.pvp.net/store/v3/storefront/{puuid}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Riot-Entitlements-JWT": entitlements_token,
        "X-Riot-ClientVersion": client_version,
        "X-Riot-ClientPlatform": CLIENT_PLATFORM_B64,
    }

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.post(url, headers=headers, json={}, timeout=timeout)
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    status_code = getattr(response, "status_code", 0)
    if status_code != 200:
        raise StorefrontError(f"Storefront v3 request failed (HTTP {status_code})")

    date_header = _get_header_ci(getattr(response, "headers", None), "date")
    return response.json(), date_header


def _extract_bundle_price(bundle_obj: dict[str, Any]) -> int | None:
    for field in ("TotalDiscountedCost", "TotalBaseCost"):
        cost_map = bundle_obj.get(field)
        if isinstance(cost_map, dict) and VP_CURRENCY_ID in cost_map:
            return int(cost_map[VP_CURRENCY_ID])

    items = bundle_obj.get("Items") or []
    if items:
        total = 0
        found = False
        for entry in items:
            if "DiscountedPrice" in entry:
                total += int(entry["DiscountedPrice"])
                found = True
            elif "BasePrice" in entry:
                total += int(entry["BasePrice"])
                found = True
        if found:
            return total
    return None


def _lookup_weapon_and_tier(
    catalog: dict[str, Any],
    level_uuid: str | None,
    offer_id: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    weapons = catalog.get("weapons") or {}
    tiers = catalog.get("tiers") or {}
    weapon_meta = (
        (weapons.get(level_uuid) if level_uuid else None)
        or (weapons.get(offer_id) if offer_id else None)
        or {}
    )
    tier_uuid = weapon_meta.get("tier_uuid")
    tier_meta = tiers.get(tier_uuid, {}) if tier_uuid else {}
    return weapon_meta, tier_meta


def parse_storefront(
    raw: dict[str, Any],
    catalog: dict[str, Any],
    *,
    date_header: str | None = None,
    fetched_at: int | None = None,
) -> dict[str, Any]:
    """Parse Storefront v3 response and join against local valorant-api.com catalog."""
    cycle_utc, header_ts = parse_cycle_utc(date_header)
    fetched_ts = int(fetched_at) if fetched_at is not None else header_ts

    # 1. FeaturedBundle
    featured = raw.get("FeaturedBundle") or {}
    raw_bundles = featured.get("Bundles")
    if raw_bundles is None:
        single_bundle = featured.get("Bundle")
        raw_bundles = [single_bundle] if isinstance(single_bundle, dict) else []

    catalog_bundles = catalog.get("bundles") or {}
    bundles: list[dict[str, Any]] = []
    for b in raw_bundles:
        if not isinstance(b, dict):
            continue
        bundle_uuid = str(b.get("DataAssetID") or "")
        meta = catalog_bundles.get(bundle_uuid) or {}
        duration = int(b.get("DurationRemainingInSeconds") or 0)
        bundles.append(
            {
                "uuid": bundle_uuid,
                "name": meta.get("name") or bundle_uuid,
                "price_vp": _extract_bundle_price(b),
                "icon": meta.get("icon"),
                "expires_at": fetched_ts + duration,
            }
        )

    # 2. SkinsPanelLayout (Daily Shop)
    skins_panel = raw.get("SkinsPanelLayout") or {}
    daily_duration = int(skins_panel.get("SingleItemOffersRemainingDurationInSeconds") or 0)
    daily_items: list[dict[str, Any]] = []
    for offer in skins_panel.get("SingleItemStoreOffers") or []:
        offer_id = str(offer.get("OfferID") or "")
        rewards = offer.get("Rewards") or []
        level_uuid = str(rewards[0].get("ItemID")) if rewards and rewards[0].get("ItemID") else offer_id
        weapon_meta, tier_meta = _lookup_weapon_and_tier(catalog, level_uuid, offer_id)
        cost_map = offer.get("Cost") or {}
        price_vp = int(cost_map[VP_CURRENCY_ID]) if VP_CURRENCY_ID in cost_map else None

        daily_items.append(
            {
                "offer_id": offer_id,
                "skin_id": weapon_meta.get("skin_id"),
                "name": weapon_meta.get("name") or level_uuid,
                "tier": tier_meta.get("name"),
                "tier_color": _normalize_color(tier_meta.get("color")),
                "price_vp": price_vp,
                "icon": weapon_meta.get("icon"),
            }
        )

    # 3. BonusStore (Night Market)
    bonus = raw.get("BonusStore")
    night_market: dict[str, Any] | None = None
    if isinstance(bonus, dict) and bonus.get("BonusStoreOffers") is not None:
        nm_duration = int(bonus.get("BonusStoreRemainingDurationInSeconds") or 0)
        nm_items: list[dict[str, Any]] = []
        for bo in bonus.get("BonusStoreOffers") or []:
            offer = bo.get("Offer") or {}
            offer_id = str(offer.get("OfferID") or bo.get("BonusOfferID") or "")
            rewards = offer.get("Rewards") or []
            level_uuid = (
                str(rewards[0].get("ItemID"))
                if rewards and rewards[0].get("ItemID")
                else offer_id
            )
            weapon_meta, tier_meta = _lookup_weapon_and_tier(catalog, level_uuid, offer_id)
            orig_cost = offer.get("Cost") or {}
            disc_cost = bo.get("DiscountCosts") or {}
            original_vp = int(orig_cost[VP_CURRENCY_ID]) if VP_CURRENCY_ID in orig_cost else None
            discount_vp = int(disc_cost[VP_CURRENCY_ID]) if VP_CURRENCY_ID in disc_cost else None
            discount_pct = bo.get("DiscountPercent")

            nm_items.append(
                {
                    "offer_id": offer_id,
                    "skin_id": weapon_meta.get("skin_id"),
                    "name": weapon_meta.get("name") or level_uuid,
                    "tier": tier_meta.get("name"),
                    "tier_color": _normalize_color(tier_meta.get("color")),
                    "original_vp": original_vp,
                    "discount_percent": int(discount_pct) if discount_pct is not None else None,
                    "discount_vp": discount_vp,
                    "icon": weapon_meta.get("icon"),
                }
            )
        night_market = {
            "expires_at": fetched_ts + nm_duration,
            "items": nm_items,
        }

    return sanitize_shop_data(
        {
            "status": "ok",
            "cycle_utc": cycle_utc,
            "fetched_at": fetched_ts,
            "bundles": bundles,
            "daily_shop": {
                "expires_at": fetched_ts + daily_duration,
                "items": daily_items,
            },
            "night_market": night_market,
        }
    )


def build_ssid_expired_shop(
    existing_shop: dict[str, Any] | None,
    *,
    fetched_at: int | None = None,
) -> dict[str, Any]:
    """Preserve prior shop items while marking status as 'ssid_expired'."""
    now_ts = int(fetched_at) if fetched_at is not None else int(time.time())
    if isinstance(existing_shop, dict):
        preserved = sanitize_shop_data(dict(existing_shop))
        preserved["status"] = "ssid_expired"
        preserved["fetched_at"] = now_ts
        return preserved

    return {
        "status": "ssid_expired",
        "cycle_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "fetched_at": now_ts,
        "bundles": [],
        "daily_shop": {"expires_at": 0, "items": []},
        "night_market": None,
    }


def sync_shop(
    config: Config,
    *,
    publish: bool = False,
    force: bool = False,
    session: Any | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run full sync pipeline: auth -> catalog -> storefront -> SQLite/shop.json -> optional publish."""
    state = load_state(config.state_path)
    existing_shop = load_shop(config.shop_path)

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        try:
            auth_session = authenticate(config, state=state, session=client)
        except SsidExpiredError:
            expired_shop = build_ssid_expired_shop(existing_shop)
            save_shop(config.shop_path, expired_shop)
            if config.discord_webhook:
                notify_discord_ssid_expired(config.discord_webhook, session=client)
            if publish and config.gist_id and config.gist_token:
                try:
                    publish_to_gist(
                        expired_shop,
                        gist_id=config.gist_id,
                        gist_token=config.gist_token,
                        session=client,
                    )
                except PublishError:
                    pass
            raise

        catalog, client_version = ensure_catalog(config, state, session=client)
        raw_storefront, date_header = fetch_storefront(
            config.shard,
            auth_session.puuid,
            auth_session.access_token,
            auth_session.entitlements_token,
            client_version,
            session=client,
        )
        shop = parse_storefront(raw_storefront, catalog, date_header=date_header)
        shop = save_shop(config.shop_path, shop)
        inserted_rows = record_shop_offers(config.history_db_path, shop)

        published = False
        skipped_publish = False
        if publish:
            last_published = state.get("last_published_cycle_utc")
            if not force and last_published == shop["cycle_utc"]:
                skipped_publish = True
            else:
                if not config.gist_id or not config.gist_token:
                    raise PublishError(
                        "VALSHOP_GIST_ID and VALSHOP_GIST_TOKEN must be set for --publish"
                    )
                publish_to_gist(
                    shop,
                    gist_id=config.gist_id,
                    gist_token=config.gist_token,
                    session=client,
                )
                state["last_published_cycle_utc"] = shop["cycle_utc"]
                save_state(config.state_path, state)
                published = True
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    meta = {
        "inserted_rows": inserted_rows,
        "published": published,
        "skipped_publish": skipped_publish,
        "ssid_rotated": auth_session.ssid_rotated,
    }
    return shop, meta


def get_shop_data(
    config: Config,
    *,
    refresh: bool = False,
    session: Any | None = None,
    today_utc: str | None = None,
) -> dict[str, Any]:
    """Return today's cached shop.json if fresh, otherwise run sync_shop()."""
    today = today_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not refresh:
        cached = load_shop(config.shop_path)
        if cached and cached.get("status") == "ok" and cached.get("cycle_utc") == today:
            return cached

    shop, _ = sync_shop(config, publish=False, force=False, session=session)
    return shop
