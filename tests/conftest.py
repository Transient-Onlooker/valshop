"""Shared fixtures and mock HTTP utilities for valshop unit tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from valshop.config import VP_CURRENCY_ID, Config


@dataclass
class FakeResponse:
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    json_data: Any = None

    def json(self) -> Any:
        return self.json_data


class FakeSession:
    """Minimal mock HTTP session recording requests and returning queued/mapped responses."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        call = {"method": method, "url": url, **kwargs}
        self.calls.append(call)
        return self.handler(method, url, kwargs)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("PATCH", url, **kwargs)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def test_config(tmp_path: Path) -> Config:
    return Config(
        data_dir=tmp_path / "data",
        shard="kr",
        language="ko-KR",
        gist_id="gist-123",
        gist_token="ghp_test_token",
        discord_webhook="https://discord.example/api/webhooks/1/abc",
    )


@pytest.fixture
def sample_catalog() -> dict[str, Any]:
    return {
        "version": "release-09.10-shipping-1-123456",
        "language": "ko-KR",
        "weapons": {
            "lvl-reaver-vandal": {
                "skin_id": "skin-reaver-vandal",
                "name": "약탈자 밴달",
                "icon": "https://media.valorant-api.com/reaver-vandal.png",
                "tier_uuid": "tier-premium",
            },
            "lvl-prime-phantom": {
                "skin_id": "skin-prime-phantom",
                "name": "프라임 2.0 팬텀",
                "icon": "https://media.valorant-api.com/prime-phantom.png",
                "tier_uuid": "tier-premium",
            },
            "lvl-oni-claw": {
                "skin_id": "skin-oni-claw",
                "name": "도깨비 클로",
                "icon": "https://media.valorant-api.com/oni-claw.png",
                "tier_uuid": "tier-exclusive",
            },
            "lvl-ion-operator": {
                "skin_id": "skin-ion-operator",
                "name": "아이온 오퍼레이터",
                "icon": "https://media.valorant-api.com/ion-operator.png",
                "tier_uuid": "tier-premium",
            },
            "lvl-sovereign-ghost": {
                "skin_id": "skin-sovereign-ghost",
                "name": "소버린 고스트",
                "icon": "https://media.valorant-api.com/sovereign-ghost.png",
                "tier_uuid": "tier-premium",
            },
        },
        "bundles": {
            "bundle-evori": {
                "name": "에보리 꿈날개",
                "icon": "https://media.valorant-api.com/bundle-evori.png",
            }
        },
        "tiers": {
            "tier-premium": {
                "name": "프리미엄 에디션",
                "color": "d1548d33",
                "icon": "https://media.valorant-api.com/tier-premium.png",
            },
            "tier-exclusive": {
                "name": "익스클루시브 에디션",
                "color": "f5955b33",
                "icon": "https://media.valorant-api.com/tier-exclusive.png",
            },
        },
    }


@pytest.fixture
def sample_storefront_no_nm() -> dict[str, Any]:
    return {
        "FeaturedBundle": {
            "Bundles": [
                {
                    "DataAssetID": "bundle-evori",
                    "DurationRemainingInSeconds": 604800,
                    "TotalDiscountedCost": {VP_CURRENCY_ID: 9900},
                }
            ]
        },
        "SkinsPanelLayout": {
            "SingleItemOffersRemainingDurationInSeconds": 43200,
            "SingleItemStoreOffers": [
                {
                    "OfferID": "offer-1",
                    "Cost": {VP_CURRENCY_ID: 1775},
                    "Rewards": [{"ItemID": "lvl-reaver-vandal"}],
                },
                {
                    "OfferID": "offer-2",
                    "Cost": {VP_CURRENCY_ID: 1775},
                    "Rewards": [{"ItemID": "lvl-prime-phantom"}],
                },
                {
                    "OfferID": "offer-3",
                    "Cost": {VP_CURRENCY_ID: 3550},
                    "Rewards": [{"ItemID": "lvl-oni-claw"}],
                },
                {
                    "OfferID": "offer-4",
                    "Cost": {VP_CURRENCY_ID: 1775},
                    "Rewards": [{"ItemID": "lvl-ion-operator"}],
                },
            ],
        },
    }


@pytest.fixture
def sample_storefront_with_nm(sample_storefront_no_nm: dict[str, Any]) -> dict[str, Any]:
    data = dict(sample_storefront_no_nm)
    data["BonusStore"] = {
        "BonusStoreRemainingDurationInSeconds": 864000,
        "BonusStoreOffers": [
            {
                "BonusOfferID": "bonus-1",
                "Offer": {
                    "OfferID": "offer-nm-1",
                    "Cost": {VP_CURRENCY_ID: 1775},
                    "Rewards": [{"ItemID": "lvl-sovereign-ghost"}],
                },
                "DiscountPercent": 42,
                "DiscountCosts": {VP_CURRENCY_ID: 1029},
            }
        ],
    }
    return data
