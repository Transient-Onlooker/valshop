"""CLI entrypoint for valshop."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time
from typing import Any, Sequence

from valshop.assets import AssetError
from valshop.auth import AuthError, SsidExpiredError, SsidMissingError, register_ssid
from valshop.config import Config, load_config
from valshop.pairing import (
    DEFAULT_LISTEN_BIND,
    DEFAULT_LISTEN_PORT,
    DEFAULT_PAIRING_TIMEOUT,
    run_pairing_listener,
)
from valshop.publish import PublishError
from valshop.storage import sanitize_shop_data, search_history
from valshop.storefront import StorefrontError, get_shop_data, sync_shop


def _format_remaining(expires_at: int | None, now_ts: int | None = None) -> str:
    if not expires_at:
        return "-"
    now = int(time.time()) if now_ts is None else now_ts
    diff = max(0, int(expires_at) - now)
    days, rem = divmod(diff, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    return f"{hours:02d}h {minutes:02d}m {seconds:02d}s"


def _format_vp(value: int | None) -> str:
    if value is None:
        return "-"
    return f"{value:,} VP"


def format_shop_text(shop: dict[str, Any], *, now_ts: int | None = None) -> str:
    """Format shop data as a clean terminal table."""
    lines: list[str] = []
    status = shop.get("status", "unknown")
    cycle_utc = shop.get("cycle_utc", "-")
    lines.append(f"=== VALSHOP ({cycle_utc} UTC | status: {status}) ===")

    if status == "ssid_expired":
        lines.append("[경고] Riot ssid 쿠키가 만료되었습니다. `valshop auth`로 다시 등록해 주세요.")

    bundles = shop.get("bundles") or []
    lines.append("")
    lines.append("[번들]")
    if not bundles:
        lines.append("  (표시할 번들 없음)")
    else:
        for b in bundles:
            rem = _format_remaining(b.get("expires_at"), now_ts=now_ts)
            lines.append(f"  - {b.get('name', '-')} | {_format_vp(b.get('price_vp'))} | 남은 시간: {rem}")

    daily = shop.get("daily_shop") or {}
    daily_rem = _format_remaining(daily.get("expires_at"), now_ts=now_ts)
    lines.append("")
    lines.append(f"[일일 상점] (남은 시간: {daily_rem})")
    daily_items = daily.get("items") or []
    if not daily_items:
        lines.append("  (표시할 아이템 없음)")
    else:
        for idx, item in enumerate(daily_items, start=1):
            tier = item.get("tier") or "-"
            lines.append(
                f"  {idx}. {item.get('name', '-')} [{tier}] — {_format_vp(item.get('price_vp'))}"
            )

    night_market = shop.get("night_market")
    if isinstance(night_market, dict):
        nm_rem = _format_remaining(night_market.get("expires_at"), now_ts=now_ts)
        lines.append("")
        lines.append(f"[야시장] (남은 시간: {nm_rem})")
        for idx, item in enumerate(night_market.get("items") or [], start=1):
            tier = item.get("tier") or "-"
            pct = item.get("discount_percent")
            pct_str = f"-{pct}%" if pct is not None else "-"
            lines.append(
                f"  {idx}. {item.get('name', '-')} [{tier}] — "
                f"{_format_vp(item.get('discount_vp'))} "
                f"(정가 {_format_vp(item.get('original_vp'))}, {pct_str})"
            )

    return "\n".join(lines)


def format_history_text(rows: list[dict[str, Any]]) -> str:
    """Format SQLite history rows as a clean terminal table."""
    if not rows:
        return "조회된 상점 히스토리가 없습니다."

    header = f"{'날짜(UTC)':<12} {'구분':<13} {'가격(VP)':>10} {'할인가':>10}  이름"
    sep = "-" * 72
    lines = [header, sep]
    for row in rows:
        price = f"{row['price_vp']:,}" if row.get("price_vp") is not None else "-"
        disc = f"{row['discount_vp']:,}" if row.get("discount_vp") is not None else "-"
        lines.append(
            f"{str(row.get('cycle_utc', '')):<12} "
            f"{str(row.get('kind', '')):<13} "
            f"{price:>10} {disc:>10}  {row.get('name', '')}"
        )
    return "\n".join(lines)


def _cmd_auth(args: argparse.Namespace, config: Config) -> int:
    if args.listen:
        result = run_pairing_listener(
            config,
            bind_addr=args.bind,
            port=args.port,
            timeout=args.timeout,
        )
        if result.success:
            print(f"인증 성공: {config.ssid_path}에 안전하게 저장되었습니다 (권한 0600).")
            return 0
        print(f"오류: {result.reason}", file=sys.stderr)
        return 1

    ssid = args.ssid
    if not ssid:
        if sys.stdin.isatty():
            ssid = getpass.getpass("Riot ssid 쿠키 입력: ").strip()
        else:
            ssid = sys.stdin.read().strip()

    if not ssid:
        print("오류: ssid 값이 비어 있습니다.", file=sys.stderr)
        return 1

    register_ssid(config, ssid)
    print(f"인증 성공: {config.ssid_path}에 안전하게 저장되었습니다 (권한 0600).")
    return 0


def _cmd_sync(args: argparse.Namespace, config: Config) -> int:
    shop, meta = sync_shop(config, publish=args.publish, force=args.force)
    daily_count = len((shop.get("daily_shop") or {}).get("items") or [])
    bundle_count = len(shop.get("bundles") or [])
    nm_status = "있음" if shop.get("night_market") else "없음"

    pub_msg = ""
    if args.publish:
        if meta["published"]:
            pub_msg = " | Gist 업로드 완료"
        elif meta["skipped_publish"]:
            pub_msg = " | 동일 사이클이라 업로드 생략 (--force로 강제 가능)"

    print(
        f"동기화 완료: {shop['cycle_utc']} UTC "
        f"(번들 {bundle_count}개, 일일 상점 {daily_count}개, 야시장 {nm_status}, "
        f"신규 히스토리 {meta['inserted_rows']}건){pub_msg}"
    )
    return 0


def _cmd_show(args: argparse.Namespace, config: Config) -> int:
    shop = sanitize_shop_data(get_shop_data(config, refresh=args.refresh))
    if args.json:
        print(json.dumps(shop, ensure_ascii=False, indent=2))
    else:
        print(format_shop_text(shop))
    return 0


def _cmd_history(args: argparse.Namespace, config: Config) -> int:
    rows = search_history(
        config.history_db_path,
        query=args.query or "",
        days=args.days,
    )
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(format_history_text(rows))
    return 0


def _cmd_mcp(args: argparse.Namespace, config: Config) -> int:
    from valshop.mcp_server import (
        McpIncompatibleVersionError,
        McpNotInstalledError,
        run_mcp_server,
    )

    try:
        run_mcp_server(config=config)
    except McpNotInstalledError as exc:
        print(
            "오류: MCP 서버를 실행하려면 선택 의존성 'mcp' 패키지가 필요합니다.\n"
            "설치 방법: pip install \"valshop[mcp]\" 또는 pip install \"mcp>=2.0.0,<3.0.0\"\n"
            f"원인: {exc.__cause__ or exc}",
            file=sys.stderr,
        )
        return 1
    except McpIncompatibleVersionError as exc:
        print(
            f"오류: {exc}\n"
            "해결 방법: pip install -U \"valshop[mcp]\" 또는 pip install \"mcp>=2.0.0,<3.0.0\"",
            file=sys.stderr,
        )
        return 1
    except ImportError as exc:
        print(f"오류: MCP 모듈을 불러오지 못했습니다: {exc}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="valshop",
        description="발로란트 개인 상점 조회 CLI · 정적 PWA · MCP 도구",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_auth = sub.add_parser("auth", help="Riot ssid 쿠키 검증 및 저장 (0600)")
    p_auth.add_argument("--ssid", default=None, help="Riot ssid 쿠키 값 (미지정 시 표준/숨김 입력)")
    p_auth.add_argument(
        "--listen",
        action="store_true",
        help="Chrome 확장에서 일회용 페어링 코드로 ssid를 수신하는 임시 HTTP 서버 실행",
    )
    p_auth.add_argument(
        "--port",
        type=int,
        default=DEFAULT_LISTEN_PORT,
        help=f"수신 서버 포트 (기본 {DEFAULT_LISTEN_PORT})",
    )
    p_auth.add_argument(
        "--bind",
        default=DEFAULT_LISTEN_BIND,
        help=f"수신 서버 바인딩 주소 (기본 {DEFAULT_LISTEN_BIND})",
    )
    p_auth.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_PAIRING_TIMEOUT,
        help=f"페어링 코드 유효 시간(초, 기본 {DEFAULT_PAIRING_TIMEOUT})",
    )
    p_auth.set_defaults(func=_cmd_auth)

    p_sync = sub.add_parser("sync", help="상점 조회 및 history.db / shop.json 갱신")
    p_sync.add_argument("--publish", action="store_true", help="GitHub Secret Gist에 shop.json 업로드")
    p_sync.add_argument("--force", action="store_true", help="동일 UTC 사이클이어도 강제 업로드")
    p_sync.set_defaults(func=_cmd_sync)

    p_show = sub.add_parser("show", help="오늘 상점 출력 (캐시 우선)")
    p_show.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    p_show.add_argument("--refresh", action="store_true", help="캐시를 무시하고 새로 동기화")
    p_show.set_defaults(func=_cmd_show)

    p_hist = sub.add_parser("history", help="SQLite 상점 출현 기록 검색")
    p_hist.add_argument("query", nargs="?", default="", help="스킨명 부분 검색어")
    p_hist.add_argument("--days", type=int, default=30, help="조회 기간 (일, 기본 30)")
    p_hist.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    p_hist.set_defaults(func=_cmd_history)

    p_mcp = sub.add_parser("mcp", help="MCP stdio 서버 실행")
    p_mcp.set_defaults(func=_cmd_mcp)

    return parser


def main(argv: Sequence[str] | None = None, *, config: Config | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    resolved_config = config or load_config()

    try:
        return int(args.func(args, resolved_config))
    except SsidMissingError as exc:
        print(f"오류: ssid 쿠키가 없습니다. 먼저 `valshop auth`를 실행하세요. ({exc})", file=sys.stderr)
        return 2
    except SsidExpiredError as exc:
        print(f"오류: ssid 쿠키가 만료되었습니다. `valshop auth`로 다시 등록하세요. ({exc})", file=sys.stderr)
        return 3
    except (AuthError, AssetError, StorefrontError, PublishError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
