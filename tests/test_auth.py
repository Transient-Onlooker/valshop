"""Unit tests for Riot Cookie Reauth, atomic ssid rotation, and PUUID caching."""

from __future__ import annotations

import base64
import json
import stat

import pytest

from tests.conftest import FakeResponse, FakeSession
from valshop.auth import (
    AuthError,
    SsidExpiredError,
    authenticate,
    extract_puuid_from_jwt,
    fetch_puuid,
    reauth_with_ssid,
    register_ssid,
    save_ssid,
)
from valshop.config import Config
from valshop.storage import load_state, save_state


def _make_sample_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    body = base64.urlsafe_b64encode(
        json.dumps(payload).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    return f"{header}.{body}.mock_signature"


def test_reauth_success_and_atomic_ssid_rotation(tmp_path):
    ssid_path = tmp_path / "data" / "ssid.txt"
    save_ssid(ssid_path, "old-ssid-value")

    def handler(method, url, kwargs):
        assert method == "GET"
        assert kwargs["allow_redirects"] is False
        assert kwargs["cookies"] == {"ssid": "old-ssid-value"}
        return FakeResponse(
            status_code=303,
            headers={
                "Location": "https://playvalorant.com/opt_in#access_token=mock_access_123&scope=openid&token_type=Bearer",
                "Set-Cookie": "ssid=new-rotated-ssid-999; Path=/; HttpOnly; Secure",
            },
        )

    session = FakeSession(handler)
    access_token, rotated = reauth_with_ssid(
        "old-ssid-value",
        ssid_path=ssid_path,
        session=session,
    )

    assert access_token == "mock_access_123"
    assert rotated == "new-rotated-ssid-999"
    assert ssid_path.read_text(encoding="utf-8").strip() == "new-rotated-ssid-999"
    mode = stat.S_IMODE(ssid_path.stat().st_mode)
    assert mode == 0o600


def test_reauth_expired_raises_error(tmp_path):
    ssid_path = tmp_path / "data" / "ssid.txt"
    save_ssid(ssid_path, "expired-ssid")

    def handler(method, url, kwargs):
        return FakeResponse(
            status_code=303,
            headers={"Location": "https://authenticate.riotgames.com/login"},
        )

    session = FakeSession(handler)
    with pytest.raises(SsidExpiredError):
        reauth_with_ssid("expired-ssid", ssid_path=ssid_path, session=session)

    # Original ssid file should remain intact
    assert ssid_path.read_text(encoding="utf-8").strip() == "expired-ssid"


def test_authenticate_reuses_cached_puuid(test_config: Config):
    save_ssid(test_config.ssid_path, "valid-ssid")
    save_state(test_config.state_path, {"puuid": "cached-puuid-001"})

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(
                status_code=303,
                headers={"Location": "https://playvalorant.com/opt_in#access_token=tok_abc&expires_in=3600"},
            )
        if "entitlements.auth.riotgames.com" in url:
            return FakeResponse(status_code=200, json_data={"entitlements_token": "ent_xyz"})
        if "auth.riotgames.com/userinfo" in url:
            raise AssertionError("/userinfo should not be called when puuid is cached")
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    auth = authenticate(test_config, session=session)

    assert auth.access_token == "tok_abc"
    assert auth.entitlements_token == "ent_xyz"
    assert auth.puuid == "cached-puuid-001"


def test_register_ssid_resets_cached_puuid(test_config: Config):
    save_state(test_config.state_path, {"puuid": "old-account-puuid"})

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(
                status_code=303,
                headers={
                    "Location": "https://playvalorant.com/opt_in#access_token=tok_new&expires_in=3600",
                    "Set-Cookie": "ssid=fresh-ssid-val; Path=/; HttpOnly",
                },
            )
        if "entitlements.auth.riotgames.com" in url:
            return FakeResponse(status_code=200, json_data={"entitlements_token": "ent_new"})
        if "auth.riotgames.com/userinfo" in url:
            return FakeResponse(status_code=200, json_data={"sub": "new-account-puuid"})
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    auth = register_ssid(test_config, "initial-ssid", session=session)

    assert auth.puuid == "new-account-puuid"
    assert test_config.ssid_path.read_text(encoding="utf-8").strip() == "fresh-ssid-val"
    assert stat.S_IMODE(test_config.ssid_path.stat().st_mode) == 0o600
    assert load_state(test_config.state_path)["puuid"] == "new-account-puuid"


def test_fetch_puuid_falls_back_to_jwt_sub_on_userinfo_403(test_config: Config):
    sample_jwt = _make_sample_jwt({"sub": "puuid-from-jwt-403", "iss": "https://auth.riotgames.com"})

    direct_session = FakeSession(
        lambda m, u, kw: FakeResponse(
            status_code=403,
            headers={"server": "cloudflare", "cf-ray": "1234567890-ICN"},
            json_data=None,
        )
    )
    assert fetch_puuid(sample_jwt, session=direct_session) == "puuid-from-jwt-403"

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(
                status_code=303,
                headers={
                    "Location": f"https://playvalorant.com/opt_in#access_token={sample_jwt}&expires_in=3600",
                    "Set-Cookie": "ssid=rotated-after-403; Path=/; HttpOnly; Secure",
                },
            )
        if "entitlements.auth.riotgames.com" in url:
            return FakeResponse(status_code=200, json_data={"entitlements_token": "ent_403"})
        if "auth.riotgames.com/userinfo" in url:
            return FakeResponse(
                status_code=403,
                headers={"server": "cloudflare", "cf-ray": "1234567890-ICN"},
                json_data=None,
            )
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    auth = register_ssid(test_config, "input-ssid", session=session)

    assert auth.puuid == "puuid-from-jwt-403"
    assert test_config.ssid_path.read_text(encoding="utf-8").strip() == "rotated-after-403"
    assert stat.S_IMODE(test_config.ssid_path.stat().st_mode) == 0o600
    assert load_state(test_config.state_path)["puuid"] == "puuid-from-jwt-403"


def test_extract_puuid_from_jwt_errors_on_invalid_payload():
    with pytest.raises(AuthError):
        extract_puuid_from_jwt("not-a-jwt-token")

    with pytest.raises(AuthError):
        extract_puuid_from_jwt("hdr.!!!invalid_base64!!!.sig")

    bad_json_b64 = base64.urlsafe_b64encode(b"{not json").rstrip(b"=").decode("ascii")
    with pytest.raises(AuthError):
        extract_puuid_from_jwt(f"hdr.{bad_json_b64}.sig")

    no_sub_jwt = _make_sample_jwt({"iss": "https://auth.riotgames.com"})
    with pytest.raises(AuthError):
        extract_puuid_from_jwt(no_sub_jwt)


def test_register_ssid_preserves_existing_ssid_and_state_on_failure(test_config: Config):
    save_ssid(test_config.ssid_path, "existing-good-ssid")
    save_state(test_config.state_path, {"puuid": "existing-good-puuid"})

    def handler(method, url, kwargs):
        if "auth.riotgames.com/authorize" in url:
            return FakeResponse(
                status_code=303,
                headers={
                    "Location": "https://playvalorant.com/opt_in#access_token=opaque_non_jwt&expires_in=3600",
                    "Set-Cookie": "ssid=new-uncommitted-ssid; Path=/; HttpOnly",
                },
            )
        if "entitlements.auth.riotgames.com" in url:
            return FakeResponse(status_code=200, json_data={"entitlements_token": "ent_ok"})
        if "auth.riotgames.com/userinfo" in url:
            return FakeResponse(status_code=403, headers={"server": "cloudflare"})
        raise AssertionError(f"Unexpected URL: {url}")

    session = FakeSession(handler)
    with pytest.raises(AuthError) as exc_info:
        register_ssid(test_config, "attempted-new-ssid", session=session)

    assert "HTTP 403" in str(exc_info.value)
    assert "JWT fallback failed" in str(exc_info.value)
    assert "opaque_non_jwt" not in str(exc_info.value)
    # Existing ssid.txt and state.json must remain intact and consistent
    assert test_config.ssid_path.read_text(encoding="utf-8").strip() == "existing-good-ssid"
    assert load_state(test_config.state_path)["puuid"] == "existing-good-puuid"
