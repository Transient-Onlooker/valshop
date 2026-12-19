"""Riot Cookie Reauth, atomic ssid rotation, Entitlements token, and PUUID lookup."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from valshop.config import (
    DEFAULT_REQUEST_TIMEOUT,
    RIOT_AUTH_URL,
    RIOT_ENTITLEMENTS_URL,
    RIOT_USERINFO_URL,
    Config,
    create_http_session,
)
from valshop.storage import load_state, save_state

_ACCESS_TOKEN_RE = re.compile(r"access_token=([^&]+)")
_SET_COOKIE_SSID_RE = re.compile(r"(?i)(?:^|,\s*)ssid=([^;,\s]+)")


class AuthError(Exception):
    """Base error for Riot authentication failures."""


class SsidMissingError(AuthError):
    """Raised when data/ssid.txt does not exist or is empty."""


class SsidExpiredError(AuthError):
    """Raised when Cookie Reauth fails to return an access_token."""


@dataclass(frozen=True)
class AuthSession:
    """Authenticated Riot session credentials (never persisted to shop.json)."""

    access_token: str
    entitlements_token: str
    puuid: str
    ssid_rotated: bool = False


def save_ssid(path: Path, ssid: str) -> None:
    """Atomically write ssid cookie to disk with strict 0o600 permissions."""
    cleaned = ssid.strip()
    if not cleaned:
        raise ValueError("ssid value must not be empty")

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ssid.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(cleaned + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def load_ssid(path: Path) -> str:
    """Read ssid cookie from path; raise SsidMissingError if absent or blank."""
    if not path.exists():
        raise SsidMissingError(f"ssid file not found: {path}")
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise SsidMissingError(f"ssid file is empty: {path}")
    return value


def _get_header_ci(headers: Any, name: str) -> str | None:
    """Case-insensitive header lookup supporting mapping-like objects."""
    if not headers:
        return None
    target = name.lower()
    for key, val in headers.items():
        if str(key).lower() == target:
            return str(val)
    return None


def _extract_rotated_ssid(response: Any) -> str | None:
    """Extract a rotated ssid cookie from Set-Cookie headers or response.cookies."""
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw_list: list[str] = []
        if hasattr(headers, "get_list"):
            raw_list = list(headers.get_list("set-cookie") or [])
        if not raw_list:
            single = _get_header_ci(headers, "set-cookie")
            if single:
                raw_list = [single]
        for header_val in raw_list:
            match = _SET_COOKIE_SSID_RE.search(header_val)
            if match:
                candidate = match.group(1).strip()
                if candidate and candidate.lower() != "deleted":
                    return candidate

    cookies = getattr(response, "cookies", None)
    if cookies is not None:
        candidate = cookies.get("ssid")
        if candidate and str(candidate).strip().lower() != "deleted":
            return str(candidate).strip()

    return None


def extract_puuid_from_jwt(access_token: str) -> str:
    """Extract the 'sub' claim (PUUID) from a Riot OIDC access_token JWT payload.

    Signature verification is intentionally omitted because the token is received
    directly from Riot's authoritative HTTPS endpoint in the same TLS session, and
    the extracted PUUID is only used as a path parameter whose ownership is verified
    server-side by Riot against the Authorization and Entitlements tokens.
    """
    parts = access_token.strip().split(".")
    if len(parts) != 3 or not parts[1]:
        raise AuthError("access_token is not a valid 3-part JWT")

    payload_b64 = parts[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded_bytes.decode("utf-8"))
    except Exception as exc:
        raise AuthError(f"Failed to decode access_token JWT payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise AuthError("access_token JWT payload is not a JSON object")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthError("sub (PUUID) claim missing from access_token JWT payload")
    return sub.strip()


def reauth_with_ssid(
    ssid: str,
    *,
    ssid_path: Path | None = None,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> tuple[str, str | None]:
    """Perform Riot Cookie Reauth and atomically update ssid if rotated."""
    cleaned_ssid = ssid.strip()
    if not cleaned_ssid:
        raise SsidExpiredError("Empty ssid cookie")

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.get(
            RIOT_AUTH_URL,
            cookies={"ssid": cleaned_ssid},
            allow_redirects=False,
            timeout=timeout,
        )
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    location = _get_header_ci(getattr(response, "headers", None), "location") or ""
    match = _ACCESS_TOKEN_RE.search(location)
    if not match:
        raise SsidExpiredError("Cookie reauth failed: access_token not found in Location header")

    access_token = match.group(1)
    rotated_ssid = _extract_rotated_ssid(response)
    if rotated_ssid and ssid_path is not None:
        save_ssid(ssid_path, rotated_ssid)

    return access_token, rotated_ssid


def fetch_entitlements_token(
    access_token: str,
    *,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> str:
    """Exchange a Riot access_token for an entitlements JWT."""
    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        response = client.post(
            RIOT_ENTITLEMENTS_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            json={},
            timeout=timeout,
        )
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    if getattr(response, "status_code", 0) != 200:
        raise AuthError(f"Failed to fetch entitlements token (HTTP {getattr(response, 'status_code', '?')})")

    payload = response.json()
    token = payload.get("entitlements_token")
    if not token:
        raise AuthError("entitlements_token missing from Riot response")
    return str(token)


def fetch_puuid(
    access_token: str,
    *,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> str:
    """Fetch Riot account PUUID (sub) from /userinfo, falling back to JWT sub on error."""
    own_session = session is None
    client = create_http_session() if own_session else session
    userinfo_error: str | None = None
    try:
        response = client.get(
            RIOT_USERINFO_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            timeout=timeout,
        )
        status_code = getattr(response, "status_code", 0)
        if status_code == 200:
            payload = response.json()
            if isinstance(payload, dict) and payload.get("sub"):
                return str(payload["sub"])
            userinfo_error = "sub (PUUID) missing from userinfo response"
        else:
            userinfo_error = f"HTTP {status_code}"
    except Exception as exc:
        userinfo_error = str(exc)
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    try:
        return extract_puuid_from_jwt(access_token)
    except AuthError as jwt_exc:
        raise AuthError(
            f"Failed to fetch userinfo ({userinfo_error}) and JWT fallback failed ({jwt_exc})"
        ) from jwt_exc


def authenticate(
    config: Config,
    *,
    state: dict[str, Any] | None = None,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> AuthSession:
    """Run full authentication flow using data/ssid.txt and cached PUUID in state.json."""
    ssid = load_ssid(config.ssid_path)
    state_obj = state if state is not None else load_state(config.state_path)

    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        access_token, rotated_ssid = reauth_with_ssid(
            ssid,
            ssid_path=config.ssid_path,
            session=client,
            timeout=timeout,
        )
        entitlements_token = fetch_entitlements_token(
            access_token,
            session=client,
            timeout=timeout,
        )
        puuid = state_obj.get("puuid")
        if not puuid:
            puuid = fetch_puuid(access_token, session=client, timeout=timeout)
            state_obj["puuid"] = puuid
            save_state(config.state_path, state_obj)
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    return AuthSession(
        access_token=access_token,
        entitlements_token=entitlements_token,
        puuid=str(puuid),
        ssid_rotated=rotated_ssid is not None,
    )


def register_ssid(
    config: Config,
    ssid: str,
    *,
    session: Any | None = None,
    timeout: int = DEFAULT_REQUEST_TIMEOUT,
) -> AuthSession:
    """Validate a user-provided ssid via live reauth, resolve PUUID, then persist ssid & state."""
    own_session = session is None
    client = create_http_session() if own_session else session
    try:
        access_token, rotated_ssid = reauth_with_ssid(
            ssid,
            ssid_path=None,
            session=client,
            timeout=timeout,
        )
        entitlements_token = fetch_entitlements_token(
            access_token,
            session=client,
            timeout=timeout,
        )
        puuid = fetch_puuid(access_token, session=client, timeout=timeout)

        # Persist ssid.txt and state.json only after full auth succeeds so a failed
        # registration never leaves ssid.txt and cached puuid out of sync.
        effective_ssid = rotated_ssid or ssid.strip()
        save_ssid(config.ssid_path, effective_ssid)

        state = load_state(config.state_path)
        state["puuid"] = puuid
        save_state(config.state_path, state)
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    return AuthSession(
        access_token=access_token,
        entitlements_token=entitlements_token,
        puuid=puuid,
        ssid_rotated=rotated_ssid is not None,
    )
