"""Unit tests for valorant-api.com version fallback and local catalog caching."""

from __future__ import annotations

from tests.conftest import FakeResponse, FakeSession
from valshop.assets import ensure_catalog, fetch_client_version
from valshop.config import Config


def test_fetch_client_version_falls_back_to_cached_state():
    def failing_handler(method, url, kwargs):
        raise RuntimeError("network unreachable")

    session = FakeSession(failing_handler)
    state = {"riot_client_version": "release-09.09-fallback"}
    version = fetch_client_version(state, session=session)
    assert version == "release-09.09-fallback"


def test_ensure_catalog_caches_and_falls_back_level_icon(test_config: Config):
    def handler(method, url, kwargs):
        if url.endswith("/version"):
            return FakeResponse(
                status_code=200,
                json_data={"data": {"riotClientVersion": "release-10.01-test"}},
            )
        if url.endswith("/weapons"):
            assert kwargs["params"] == {"language": "ko-KR"}
            return FakeResponse(
                status_code=200,
                json_data={
                    "data": [
                        {
                            "skins": [
                                {
                                    "uuid": "skin-1",
                                    "displayName": "약탈자 밴달",
                                    "displayIcon": "https://img/skin-parent.png",
                                    "contentTierUuid": "tier-1",
                                    "levels": [
                                        {
                                            "uuid": "lvl-1",
                                            "displayName": "약탈자 밴달",
                                            "displayIcon": None,
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                },
            )
        if url.endswith("/bundles"):
            return FakeResponse(
                status_code=200,
                json_data={
                    "data": [
                        {
                            "uuid": "bundle-1",
                            "displayName": "에보리 꿈날개",
                            "displayIcon": "https://img/bundle-1.png",
                        }
                    ]
                },
            )
        if url.endswith("/contenttiers"):
            return FakeResponse(
                status_code=200,
                json_data={
                    "data": [
                        {
                            "uuid": "tier-1",
                            "displayName": "프리미엄 에디션",
                            "highlightColor": "d1548d33",
                            "displayIcon": "https://img/tier-1.png",
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    state: dict = {}
    catalog, version = ensure_catalog(test_config, state, session=session)

    assert version == "release-10.01-test"
    assert catalog["weapons"]["lvl-1"]["icon"] == "https://img/skin-parent.png"
    assert catalog["bundles"]["bundle-1"]["name"] == "에보리 꿈날개"
    assert catalog["tiers"]["tier-1"]["color"] == "d1548d33"
    assert len(session.calls) == 4

    # Second call with same version should only check /version and reuse catalog.json
    session2 = FakeSession(handler)
    catalog2, version2 = ensure_catalog(test_config, state, session=session2)
    assert version2 == "release-10.01-test"
    assert catalog2 == catalog
    assert len(session2.calls) == 1
