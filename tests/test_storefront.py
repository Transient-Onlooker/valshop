"""Unit tests for Storefront v3 parsing, UTC cycle calculation, and sync pipeline."""

from __future__ import annotations

import pytest

from tests.conftest import FakeResponse, FakeSession
from valshop.auth import SsidExpiredError, save_ssid
from valshop.config import CLIENT_PLATFORM_B64, Config
from valshop.storage import load_shop, save_shop, save_state
from valshop.storefront import fetch_storefront, parse_storefront, sync_shop


def test_parse_storefront_without_night_market(sample_storefront_no_nm, sample_catalog):
    date_header = "Sun, 20 Dec 2026 00:05:00 GMT"
    shop = parse_storefront(
        sample_storefront_no_nm,
        sample_catalog,
        date_header=date_header,
    )

    assert shop["status"] == "ok"
    assert shop["cycle_utc"] == "2026-12-20"
    assert shop["fetched_at"] == 1797725100
    assert shop["night_market"] is None

    assert len(shop["bundles"]) == 1
    assert shop["bundles"][0]["name"] == "에보리 꿈날개"
    assert shop["bundles"][0]["price_vp"] == 9900
    assert shop["bundles"][0]["expires_at"] == 1797725100 + 604800

    daily = shop["daily_shop"]
    assert daily["expires_at"] == 1797725100 + 43200
    assert len(daily["items"]) == 4
    assert daily["items"][0]["name"] == "약탈자 밴달"
    assert daily["items"][0]["skin_id"] == "skin-reaver-vandal"
    assert daily["items"][0]["tier"] == "프리미엄 에디션"
    assert daily["items"][0]["tier_color"] == "#d1548d"
    assert daily["items"][0]["price_vp"] == 1775


def test_parse_storefront_with_night_market(sample_storefront_with_nm, sample_catalog):
    date_header = "Sun, 20 Dec 2026 00:05:00 GMT"
    shop = parse_storefront(
        sample_storefront_with_nm,
        sample_catalog,
        date_header=date_header,
    )

    nm = shop["night_market"]
    assert nm is not None
    assert nm["expires_at"] == 1797725100 + 864000
    assert len(nm["items"]) == 1
    item = nm["items"][0]
    assert item["name"] == "소버린 고스트"
    assert item["original_vp"] == 1775
    assert item["discount_percent"] == 42
    assert item["discount_vp"] == 1029


def test_fetch_storefront_sends_required_headers():
    def handler(method, url, kwargs):
        assert method == "POST"
        assert url == "https://pd.kr.a.pvp.net/store/v3/storefront/puuid-123"
        assert kwargs["json"] == {}
        headers = kwargs["headers"]
        assert headers["Authorization"] == "Bearer acc-tok"
        assert headers["X-Riot-Entitlements-JWT"] == "ent-tok"
        assert headers["X-Riot-ClientVersion"] == "release-10.01"
        assert headers["X-Riot-ClientPlatform"] == CLIENT_PLATFORM_B64
        return FakeResponse(
            status_code=200,
            headers={"Date": "Sun, 20 Dec 2026 00:05:00 GMT"},
            json_data={"FeaturedBundle": {}, "SkinsPanelLayout": {}},
        )

    session = FakeSession(handler)
    raw, date_hdr = fetch_storefront(
        "kr",
        "puuid-123",
        "acc-tok",
        "ent-tok",
        "release-10.01",
        session=session,
    )
    assert raw == {"FeaturedBundle": {}, "SkinsPanelLayout": {}}
    assert date_hdr == "Sun, 20 Dec 2026 00:05:00 GMT"


def test_sync_shop_preserves_data_and_notifies_on_ssid_expired(test_config: Config):
    save_ssid(test_config.ssid_path, "expired-ssid")
    save_shop(
        test_config.shop_path,
        {
            "status": "ok",
            "cycle_utc": "2026-12-19",
            "fetched_at": 1797638700,
            "bundles": [{"uuid": "b1", "name": "기존 번들", "price_vp": 7100, "icon": None, "expires_at": 1798000000}],
            "daily_shop": {"expires_at": 1797724800, "items": [{"offer_id": "o1", "name": "기존 스킨", "price_vp": 1775}]},
            "night_market": None,
        },
    )

    discord_called = []

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(status_code=303, headers={"Location": "https://authenticate.riotgames.com/login"})
        if "discord.example" in url:
            discord_called.append(kwargs["json"]["content"])
            return FakeResponse(status_code=204)
        if "api.github.com/gists/" in url:
            return FakeResponse(status_code=200, json_data={"id": "gist-123"})
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    with pytest.raises(SsidExpiredError):
        sync_shop(test_config, publish=True, session=session)

    saved = load_shop(test_config.shop_path)
    assert saved is not None
    assert saved["status"] == "ssid_expired"
    assert saved["daily_shop"]["items"][0]["name"] == "기존 스킨"
    assert len(discord_called) == 1


def test_sync_shop_skips_duplicate_gist_publish_unless_forced(
    test_config: Config,
    sample_storefront_no_nm,
    sample_catalog,
):
    save_ssid(test_config.ssid_path, "valid-ssid")
    save_state(
        test_config.state_path,
        {
            "puuid": "puuid-1",
            "riot_client_version": sample_catalog["version"],
            "catalog_version": sample_catalog["version"],
        },
    )
    test_config.catalog_path.parent.mkdir(parents=True, exist_ok=True)
    import json

    test_config.catalog_path.write_text(json.dumps(sample_catalog), encoding="utf-8")

    gist_calls = []

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(status_code=303, headers={"Location": "https://playvalorant.com/opt_in#access_token=tok_1&x=1"})
        if "entitlements.auth.riotgames.com" in url:
            return FakeResponse(status_code=200, json_data={"entitlements_token": "ent_1"})
        if "valorant-api.com/v1/version" in url:
            return FakeResponse(status_code=200, json_data={"data": {"riotClientVersion": sample_catalog["version"]}})
        if "pd.kr.a.pvp.net/store/v3/storefront/puuid-1" in url:
            return FakeResponse(
                status_code=200,
                headers={"Date": "Sun, 20 Dec 2026 00:05:00 GMT"},
                json_data=sample_storefront_no_nm,
            )
        if "api.github.com/gists/gist-123" in url:
            gist_calls.append(kwargs)
            return FakeResponse(status_code=200, json_data={"id": "gist-123"})
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    _, meta1 = sync_shop(test_config, publish=True, force=False, session=session)
    assert meta1["published"] is True
    assert len(gist_calls) == 1

    # Same UTC cycle -> skip publish
    _, meta2 = sync_shop(test_config, publish=True, force=False, session=session)
    assert meta2["published"] is False
    assert meta2["skipped_publish"] is True
    assert len(gist_calls) == 1

    # Forced -> publish again
    _, meta3 = sync_shop(test_config, publish=True, force=True, session=session)
    assert meta3["published"] is True
    assert len(gist_calls) == 2
