"""One-shot local HTTP pairing receiver for Chrome extension ssid handoff."""

from __future__ import annotations

import hmac
import json
import secrets
import socket
import sys
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable

from valshop.auth import AuthError, AuthSession, register_ssid
from valshop.config import Config

DEFAULT_LISTEN_PORT = 18423
DEFAULT_LISTEN_BIND = "0.0.0.0"
DEFAULT_PAIRING_TIMEOUT = 300
MAX_REQUEST_BYTES = 16 * 1024
MAX_FAILED_ATTEMPTS = 5

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True)
class PairingResult:
    """Outcome of a one-shot pairing listener session."""

    success: bool
    reason: str
    auth_session: AuthSession | None = None


def generate_pairing_code() -> str:
    """Generate a one-time pairing code formatted as XXXX-XXXX."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_pairing_code(code: str) -> str:
    """Normalize user-entered pairing code (strip spaces/hyphens, uppercase)."""
    return "".join(ch for ch in code.strip().upper() if ch.isalnum())


def verify_pairing_code(expected: str, provided: str) -> bool:
    """Constant-time pairing code comparison."""
    exp_norm = normalize_pairing_code(expected)
    prov_norm = normalize_pairing_code(provided)
    if not exp_norm or not prov_norm:
        return False
    return hmac.compare_digest(exp_norm, prov_norm)


def _scrub_secret(text: str, secret: str) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _is_allowed_origin(origin: str) -> bool:
    return (
        origin.startswith("chrome-extension://")
        or origin.startswith("moz-extension://")
        or origin.startswith("http://localhost")
        or origin.startswith("http://127.0.0.1")
    )


def discover_candidate_urls(bind_addr: str, port: int) -> list[str]:
    """Return candidate HTTP URLs for connecting from the Chrome extension."""
    if bind_addr not in ("0.0.0.0", "::", ""):
        return [f"http://{bind_addr}:{port}"]

    hosts: list[str] = []

    # Primary outbound interface IP (typically LAN or Tailscale IP)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("100.100.100.100", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                hosts.append(ip)
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127.") and ip not in hosts:
                hosts.append(ip)
    except OSError:
        pass

    if "127.0.0.1" not in hosts:
        hosts.append("127.0.0.1")

    return [f"http://{host}:{port}" for host in hosts]


class _PairingHTTPServer(HTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        config: Config,
        pairing_code: str,
        deadline: float,
        register_fn: Callable[..., AuthSession],
    ) -> None:
        self.valshop_config = config
        self.pairing_code = pairing_code
        self.deadline = deadline
        self.register_fn = register_fn
        self.failed_attempts = 0
        self.done = False
        self.result: PairingResult | None = None
        super().__init__(server_address, handler_cls)


class _PairingRequestHandler(BaseHTTPRequestHandler):
    server: _PairingHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress default HTTP access logs so no sensitive request context leaks.
        return

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin and _is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ("/pair", "/"):
            self._send_json(404, {"ok": False, "error": "지원하지 않는 경로입니다."})
            return

        if time.monotonic() >= self.server.deadline:
            self.server.done = True
            self.server.result = PairingResult(success=False, reason="페어링 코드가 만료되었습니다.")
            self._send_json(410, {"ok": False, "error": "페어링 코드가 만료되었습니다."})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"ok": False, "error": "잘못된 Content-Length 헤더입니다."})
            return

        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            self._send_json(413, {"ok": False, "error": "요청 본문 크기가 올바르지 않습니다."})
            return

        raw_body = self.rfile.read(content_length)
        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": "JSON 형식이 올바르지 않습니다."})
            return

        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error": "JSON 객체가 필요합니다."})
            return

        provided_code = str(data.get("code") or "")
        if not verify_pairing_code(self.server.pairing_code, provided_code):
            self.server.failed_attempts += 1
            if self.server.failed_attempts >= MAX_FAILED_ATTEMPTS:
                self.server.done = True
                self.server.result = PairingResult(
                    success=False,
                    reason="페어링 코드 오입력 횟수를 초과해 수신을 종료했습니다.",
                )
                self._send_json(
                    429,
                    {"ok": False, "error": "페어링 코드 오입력 횟수를 초과했습니다. CLI에서 다시 시작하세요."},
                )
                return
            self._send_json(403, {"ok": False, "error": "페어링 코드가 일치하지 않습니다."})
            return

        raw_ssid = data.get("ssid")
        if not isinstance(raw_ssid, str) or not raw_ssid.strip():
            self._send_json(400, {"ok": False, "error": "ssid 값이 비어 있습니다."})
            return

        ssid = raw_ssid.strip()
        try:
            auth_session = self.server.register_fn(self.server.valshop_config, ssid)
        except AuthError as exc:
            safe_msg = _scrub_secret(str(exc), ssid)
            self.server.done = True
            self.server.result = PairingResult(success=False, reason=safe_msg)
            self._send_json(400, {"ok": False, "error": safe_msg})
            return
        except Exception as exc:
            safe_msg = _scrub_secret(str(exc), ssid)
            self.server.done = True
            self.server.result = PairingResult(success=False, reason=safe_msg)
            self._send_json(500, {"ok": False, "error": f"인증 처리 중 오류: {safe_msg}"})
            return

        self.server.done = True
        self.server.result = PairingResult(
            success=True,
            reason="인증 완료 및 저장됨",
            auth_session=auth_session,
        )
        self._send_json(200, {"ok": True, "message": "Riot ssid 인증 및 저장이 완료되었습니다."})


def run_pairing_listener(
    config: Config,
    *,
    bind_addr: str = DEFAULT_LISTEN_BIND,
    port: int = DEFAULT_LISTEN_PORT,
    timeout: int = DEFAULT_PAIRING_TIMEOUT,
    pairing_code: str | None = None,
    register_fn: Callable[..., AuthSession] = register_ssid,
    on_ready: Callable[[str, int, str, list[str]], None] | None = None,
) -> PairingResult:
    """Start a one-shot HTTP pairing receiver and wait for one registration or timeout."""
    code = pairing_code or generate_pairing_code()
    deadline = time.monotonic() + max(float(timeout), 0.1)

    server = _PairingHTTPServer(
        (bind_addr, port),
        _PairingRequestHandler,
        config=config,
        pairing_code=code,
        deadline=deadline,
        register_fn=register_fn,
    )
    actual_port = int(server.server_address[1])
    candidate_urls = discover_candidate_urls(bind_addr, actual_port)
    server.timeout = 0.2

    if on_ready is not None:
        on_ready(bind_addr, actual_port, code, candidate_urls)
    else:
        print("=== valshop 확장 페어링 수신 대기 ===")
        print(f"페어링 코드: {code} (유효 시간: {int(timeout)}초)")
        print("접속 주소 후보:")
        for url in candidate_urls:
            print(f"  - {url}")
        print("※ 신뢰할 수 있는 LAN 또는 Tailscale 내부망에서만 사용하고 공인 인터넷에 노출하지 마세요.")
        sys.stdout.flush()

    try:
        while not server.done:
            if time.monotonic() >= deadline:
                return PairingResult(
                    success=False,
                    reason=f"대기 시간({int(timeout)}초)이 초과되어 페어링 코드가 만료되었습니다.",
                )
            server.handle_request()
    except KeyboardInterrupt:
        return PairingResult(success=False, reason="사용자에 의해 중단되었습니다.")
    finally:
        server.server_close()

    return server.result or PairingResult(success=False, reason="등록 요청이 완료되지 않았습니다.")
