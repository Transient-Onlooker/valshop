"""Unit tests for one-shot CLI pairing receiver and Chrome extension manifest."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from valshop import cli
from valshop.auth import AuthError, AuthSession
from valshop.config import Config
from valshop.pairing import (
    PairingResult,
    generate_pairing_code,
    run_pairing_listener,
    verify_pairing_code,
)


def _post_json(
    url: str,
    payload: dict,
    *,
    origin: str = "chrome-extension://abcdefghijklmnop",
) -> tuple[int, dict, dict]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Origin": origin,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8")), dict(err.headers.items())


def test_pairing_code_generation_and_constant_time_verify():
    code = generate_pairing_code()
    assert len(code) == 9
    assert code[4] == "-"
    assert verify_pairing_code(code, code)
    assert verify_pairing_code(code, code.lower().replace("-", ""))
    assert not verify_pairing_code(code, "WRONG-CODE")
    assert not verify_pairing_code(code, "")


def test_pairing_listener_success_and_no_ssid_leak(test_config: Config, capsys):
    ready = threading.Event()
    server_info: dict = {}
    received: list[tuple[Config, str]] = []
    secret_ssid = "super-secret-mock-ssid-value-12345"

    def fake_register(cfg: Config, ssid: str) -> AuthSession:
        received.append((cfg, ssid))
        return AuthSession(
            access_token="acc-secret",
            entitlements_token="ent-secret",
            puuid="puuid-secret",
            ssid_rotated=False,
        )

    def on_ready(bind_addr, port, code, urls):
        server_info["port"] = port
        server_info["code"] = code
        ready.set()

    holder: dict[str, PairingResult] = {}

    def run_server():
        holder["result"] = run_pairing_listener(
            test_config,
            bind_addr="127.0.0.1",
            port=0,
            timeout=10,
            pairing_code="ABCD-2345",
            register_fn=fake_register,
            on_ready=on_ready,
        )

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    assert ready.wait(timeout=3)

    url = f"http://127.0.0.1:{server_info['port']}/pair"

    # 1. Wrong pairing code is rejected with 403 and server stays alive for retry
    bad_status, bad_body, bad_headers = _post_json(
        url,
        {"code": "ZZZZ-9999", "ssid": secret_ssid},
    )
    assert bad_status == 403
    assert bad_body["ok"] is False
    assert secret_ssid not in json.dumps(bad_body)
    assert bad_headers.get("Access-Control-Allow-Origin") == "chrome-extension://abcdefghijklmnop"
    assert bad_headers.get("Access-Control-Allow-Private-Network") == "true"

    # 2. Correct pairing code succeeds (case/hyphen insensitive) and stops server
    ok_status, ok_body, _ = _post_json(
        url,
        {"code": "abcd2345", "ssid": secret_ssid},
    )
    assert ok_status == 200
    assert ok_body["ok"] is True
    assert secret_ssid not in json.dumps(ok_body)
    assert "puuid-secret" not in json.dumps(ok_body)

    thread.join(timeout=3)
    assert not thread.is_alive()
    assert holder["result"].success is True
    assert len(received) == 1
    assert received[0][1] == secret_ssid

    captured = capsys.readouterr()
    assert secret_ssid not in captured.out
    assert secret_ssid not in captured.err


def test_pairing_listener_scrubs_ssid_from_register_error(test_config: Config, capsys):
    ready = threading.Event()
    port_holder: dict[str, int] = {}
    secret_ssid = "leak-check-ssid-98765"

    def failing_register(cfg: Config, ssid: str) -> AuthSession:
        raise AuthError(f"Reauth failed for {ssid}")

    def on_ready(bind_addr, port, code, urls):
        port_holder["port"] = port
        ready.set()

    holder: dict[str, PairingResult] = {}

    def run_server():
        holder["result"] = run_pairing_listener(
            test_config,
            bind_addr="127.0.0.1",
            port=0,
            timeout=10,
            pairing_code="WXYZ-6789",
            register_fn=failing_register,
            on_ready=on_ready,
        )

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    assert ready.wait(timeout=3)

    status, body, _ = _post_json(
        f"http://127.0.0.1:{port_holder['port']}/pair",
        {"code": "WXYZ-6789", "ssid": secret_ssid},
    )
    assert status == 400
    assert body["ok"] is False
    assert secret_ssid not in body["error"]
    assert "[REDACTED]" in body["error"]

    thread.join(timeout=3)
    assert holder["result"].success is False
    assert secret_ssid not in holder["result"].reason

    captured = capsys.readouterr()
    assert secret_ssid not in captured.out
    assert secret_ssid not in captured.err


def test_pairing_listener_expires_on_timeout(test_config: Config):
    result = run_pairing_listener(
        test_config,
        bind_addr="127.0.0.1",
        port=0,
        timeout=0,
        pairing_code="TIME-0001",
        on_ready=lambda *args: None,
    )
    assert result.success is False
    assert "만료" in result.reason


def test_cli_auth_listen_invokes_pairing_listener(test_config: Config, monkeypatch, capsys):
    called = {}

    def fake_listener(cfg, *, bind_addr, port, timeout):
        called["bind_addr"] = bind_addr
        called["port"] = port
        called["timeout"] = timeout
        return PairingResult(success=True, reason="ok")

    monkeypatch.setattr("valshop.cli.run_pairing_listener", fake_listener)
    rc = cli.main(
        ["auth", "--listen", "--bind", "127.0.0.1", "--port", "19999", "--timeout", "120"],
        config=test_config,
    )
    assert rc == 0
    assert called == {"bind_addr": "127.0.0.1", "port": 19999, "timeout": 120}
    assert "인증 성공" in capsys.readouterr().out


def test_extension_manifest_has_minimal_permissions():
    manifest_path = Path(__file__).resolve().parents[1] / "extension" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert set(manifest["permissions"]) == {"cookies", "storage"}
    assert manifest["host_permissions"] == ["https://auth.riotgames.com/*"]
    assert "optional_host_permissions" in manifest


def test_extension_persists_popup_drafts_and_resumes_after_permission_grant():
    ext_dir = Path(__file__).resolve().parents[1] / "extension"
    popup_js = (ext_dir / "popup.js").read_text(encoding="utf-8")
    bg_js = (ext_dir / "background.js").read_text(encoding="utf-8")

    # popup.js persists drafts on input, saves pendingPermissionPairing before permission request,
    # clears pairingCodeDraft on success, and never stores/handles ssid
    assert 'addEventListener("input", saveServerUrlDraft)' in popup_js
    assert 'addEventListener("input", savePairingCodeDraft)' in popup_js
    assert '"pairingCodeDraft"' in popup_js
    assert 'remove("pairingCodeDraft")' in popup_js
    assert "pendingPermissionPairing" in popup_js
    assert popup_js.index("pendingPermissionPairing") < popup_js.index("chrome.permissions.request")
    assert "ssid" not in popup_js.lower()

    # background.js resumes pairing on chrome.permissions.onAdded, clears pairingCodeDraft on success,
    # and never logs secrets to console
    assert "chrome.permissions.onAdded.addListener" in bg_js
    assert "resumePendingPermissionPairing" in bg_js
    assert 'remove("pairingCodeDraft")' in bg_js
    assert "console.log" not in bg_js
