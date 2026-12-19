"""SQLite history storage, state.json, and sanitized shop.json persistence."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from valshop.config import SENSITIVE_KEYS

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS shop_offers (
    cycle_utc   TEXT NOT NULL,
    kind        TEXT NOT NULL,
    slot        INTEGER NOT NULL,
    offer_id    TEXT NOT NULL,
    skin_id     TEXT,
    name        TEXT NOT NULL,
    price_vp    INTEGER,
    discount_vp INTEGER,
    PRIMARY KEY (cycle_utc, kind, slot)
);
"""


def sanitize_shop_data(obj: Any) -> Any:
    """Recursively remove sensitive credential keys before writing or returning shop data."""
    if isinstance(obj, dict):
        return {
            k: sanitize_shop_data(v)
            for k, v in obj.items()
            if str(k).lower() not in SENSITIVE_KEYS
        }
    if isinstance(obj, list):
        return [sanitize_shop_data(item) for item in obj]
    return obj


def _atomic_write_json(path: Path, data: dict[str, Any], *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        if mode is not None:
            os.chmod(tmp_path, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        if mode is not None:
            os.chmod(path, mode)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def load_state(path: Path) -> dict[str, Any]:
    """Load data/state.json or return an empty dict if missing/corrupt."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Atomically persist data/state.json with 0o600 permissions (caches PUUID)."""
    _atomic_write_json(path, state, mode=0o600)


def load_shop(path: Path) -> dict[str, Any] | None:
    """Load data/shop.json if it exists, returning sanitized data or None."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return sanitize_shop_data(data) if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_shop(path: Path, shop: dict[str, Any]) -> dict[str, Any]:
    """Sanitize and atomically persist data/shop.json."""
    clean = sanitize_shop_data(shop)
    _atomic_write_json(path, clean)
    return clean


def init_db(db_path: Path) -> None:
    """Initialize SQLite history database schema."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.executescript(_SCHEMA_SQL)


def record_shop_offers(db_path: Path, shop: dict[str, Any]) -> int:
    """Insert bundle, daily shop, and night market offers into history.db using INSERT OR IGNORE."""
    cycle_utc = shop.get("cycle_utc")
    if not cycle_utc:
        return 0

    rows: list[tuple[Any, ...]] = []

    for idx, bundle in enumerate(shop.get("bundles") or []):
        rows.append(
            (
                cycle_utc,
                "bundle",
                idx,
                str(bundle.get("uuid") or ""),
                None,
                str(bundle.get("name") or ""),
                bundle.get("price_vp"),
                None,
            )
        )

    daily = shop.get("daily_shop") or {}
    for idx, item in enumerate(daily.get("items") or []):
        rows.append(
            (
                cycle_utc,
                "daily",
                idx,
                str(item.get("offer_id") or ""),
                item.get("skin_id"),
                str(item.get("name") or ""),
                item.get("price_vp"),
                None,
            )
        )

    night_market = shop.get("night_market")
    if isinstance(night_market, dict):
        for idx, item in enumerate(night_market.get("items") or []):
            rows.append(
                (
                    cycle_utc,
                    "night_market",
                    idx,
                    str(item.get("offer_id") or ""),
                    item.get("skin_id"),
                    str(item.get("name") or ""),
                    item.get("original_vp"),
                    item.get("discount_vp"),
                )
            )

    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO shop_offers
                (cycle_utc, kind, slot, offer_id, skin_id, name, price_vp, discount_vp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
        return conn.total_changes - before


def search_history(
    db_path: Path,
    query: str = "",
    days: int = 30,
    *,
    today_utc: date | None = None,
) -> list[dict[str, Any]]:
    """Query historical shop offers by optional skin name substring within the last N days."""
    if not db_path.exists():
        return []

    anchor = today_utc or datetime.now(timezone.utc).date()
    cutoff = (anchor - timedelta(days=max(int(days), 0))).isoformat()
    cleaned_query = (query or "").strip()

    sql = """
        SELECT cycle_utc, kind, slot, offer_id, skin_id, name, price_vp, discount_vp
        FROM shop_offers
        WHERE cycle_utc >= ?
    """
    params: list[Any] = [cutoff]
    if cleaned_query:
        sql += " AND LOWER(name) LIKE LOWER(?)"
        params.append(f"%{cleaned_query}%")
    sql += " ORDER BY cycle_utc DESC, kind ASC, slot ASC"

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]
