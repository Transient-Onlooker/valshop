"""Unit tests for SQLite history deduplication, search, and shop.json sanitization."""

from __future__ import annotations

import json
from datetime import date

from valshop.config import SENSITIVE_KEYS, Config
from valshop.storage import record_shop_offers, save_shop, search_history
from valshop.storefront import parse_storefront


def _collect_all_keys(obj) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k).lower())
            keys.update(_collect_all_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_all_keys(item))
    return keys


def test_history_db_deduplication_and_skin_search(
    test_config: Config,
    sample_storefront_with_nm,
    sample_catalog,
):
    shop = parse_storefront(
        sample_storefront_with_nm,
        sample_catalog,
        date_header="Sun, 20 Dec 2026 00:05:00 GMT",
    )

    inserted_first = record_shop_offers(test_config.history_db_path, shop)
    # 1 bundle + 4 daily + 1 night_market = 6 rows
    assert inserted_first == 6

    # Re-inserting same cycle must be ignored by PRIMARY KEY (cycle_utc, kind, slot)
    inserted_second = record_shop_offers(test_config.history_db_path, shop)
    assert inserted_second == 0

    all_rows = search_history(
        test_config.history_db_path,
        query="",
        days=30,
        today_utc=date(2026, 12, 20),
    )
    assert len(all_rows) == 6

    vandal_rows = search_history(
        test_config.history_db_path,
        query="약탈자",
        days=30,
        today_utc=date(2026, 12, 20),
    )
    assert len(vandal_rows) == 1
    assert vandal_rows[0]["name"] == "약탈자 밴달"
    assert vandal_rows[0]["kind"] == "daily"
    assert vandal_rows[0]["price_vp"] == 1775

    nm_rows = search_history(
        test_config.history_db_path,
        query="고스트",
        days=30,
        today_utc=date(2026, 12, 20),
    )
    assert len(nm_rows) == 1
    assert nm_rows[0]["kind"] == "night_market"
    assert nm_rows[0]["price_vp"] == 1775
    assert nm_rows[0]["discount_vp"] == 1029

    # Outside day window -> empty
    expired_window = search_history(
        test_config.history_db_path,
        query="약탈자",
        days=5,
        today_utc=date(2027, 1, 15),
    )
    assert expired_window == []


def test_shop_json_excludes_sensitive_fields(test_config: Config):
    dirty_shop = {
        "status": "ok",
        "cycle_utc": "2026-12-20",
        "fetched_at": 1797725100,
        "ssid": "LEAK_SSID",
        "puuid": "LEAK_PUUID",
        "access_token": "LEAK_ACCESS",
        "entitlements_token": "LEAK_ENTITLEMENTS",
        "token": "LEAK_GENERIC_TOKEN",
        "bundles": [],
        "daily_shop": {
            "expires_at": 1797811200,
            "items": [{"offer_id": "o1", "name": "약탈자 밴달", "puuid": "NESTED_LEAK"}],
        },
        "night_market": None,
    }

    saved = save_shop(test_config.shop_path, dirty_shop)
    raw_text = test_config.shop_path.read_text(encoding="utf-8")
    loaded = json.loads(raw_text)

    for obj in (saved, loaded):
        keys = _collect_all_keys(obj)
        assert keys.isdisjoint(SENSITIVE_KEYS)

    for forbidden in ("LEAK_SSID", "LEAK_PUUID", "LEAK_ACCESS", "LEAK_ENTITLEMENTS", "LEAK_GENERIC_TOKEN", "NESTED_LEAK"):
        assert forbidden not in raw_text
