"""Unit tests for GitHub Secret Gist publishing and Discord webhook alerts."""

from __future__ import annotations

import json

import pytest

from tests.conftest import FakeResponse, FakeSession
from valshop.publish import PublishError, notify_discord_ssid_expired, publish_to_gist


def test_publish_to_gist_sanitizes_and_patches():
    captured = {}

    def handler(method, url, kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        captured["json"] = kwargs["json"]
        return FakeResponse(status_code=200, json_data={"id": "gist-999"})

    session = FakeSession(handler)
    result = publish_to_gist(
        {"status": "ok", "cycle_utc": "2026-12-20", "ssid": "SHOULD_NOT_APPEAR", "puuid": "NO"},
        gist_id="gist-999",
        gist_token="ghp_secret",
        session=session,
    )

    assert result["id"] == "gist-999"
    assert captured["method"] == "PATCH"
    assert captured["url"] == "https://api.github.com/gists/gist-999"
    assert captured["headers"]["Authorization"] == "Bearer ghp_secret"

    content = captured["json"]["files"]["shop.json"]["content"]
    parsed = json.loads(content)
    assert "ssid" not in parsed
    assert "puuid" not in parsed
    assert parsed["status"] == "ok"


def test_publish_to_gist_raises_on_http_error():
    session = FakeSession(lambda m, u, kw: FakeResponse(status_code=401))
    with pytest.raises(PublishError):
        publish_to_gist(
            {"status": "ok"},
            gist_id="gist-999",
            gist_token="bad",
            session=session,
        )


def test_notify_discord_ssid_expired():
    sent = []

    def handler(method, url, kwargs):
        sent.append((method, url, kwargs["json"]))
        return FakeResponse(status_code=204)

    ok = notify_discord_ssid_expired(
        "https://discord.example/webhook",
        session=FakeSession(handler),
    )
    assert ok is True
    assert len(sent) == 1
    assert "ssid" in sent[0][2]["content"]
