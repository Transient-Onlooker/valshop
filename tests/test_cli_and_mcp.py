"""Unit tests for CLI subcommands and MCP tool handlers."""

from __future__ import annotations

import asyncio
import builtins
import importlib.util
import json
from datetime import datetime, timezone

import pytest

from valshop import cli
from valshop.config import Config
from valshop.mcp_server import (
    McpIncompatibleVersionError,
    McpNotInstalledError,
    _load_mcp_server_class,
    create_mcp_server,
    tool_get_shop,
    tool_search_history,
)
from valshop.storage import record_shop_offers, save_shop
from valshop.storefront import parse_storefront


def test_cli_show_uses_today_cache_and_formats_output(
    test_config: Config,
    sample_storefront_with_nm,
    sample_catalog,
    capsys,
):
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    shop = parse_storefront(
        sample_storefront_with_nm,
        sample_catalog,
        date_header="Sun, 20 Dec 2026 00:05:00 GMT",
    )
    shop["cycle_utc"] = today_utc
    save_shop(test_config.shop_path, shop)

    rc_json = cli.main(["show", "--json"], config=test_config)
    assert rc_json == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["cycle_utc"] == today_utc
    assert "puuid" not in out_json

    rc_text = cli.main(["show"], config=test_config)
    assert rc_text == 0
    out_text = capsys.readouterr().out
    assert "약탈자 밴달" in out_text
    assert "야시장" in out_text


def test_cli_history_and_mcp_tools(
    test_config: Config,
    sample_storefront_with_nm,
    sample_catalog,
    capsys,
):
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    shop = parse_storefront(
        sample_storefront_with_nm,
        sample_catalog,
        date_header="Sun, 20 Dec 2026 00:05:00 GMT",
    )
    shop["cycle_utc"] = today_utc
    save_shop(test_config.shop_path, shop)
    record_shop_offers(test_config.history_db_path, shop)

    rc = cli.main(["history", "약탈자", "--days", "30", "--json"], config=test_config)
    assert rc == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["name"] == "약탈자 밴달"

    mcp_shop = tool_get_shop(refresh=False, config=test_config)
    assert mcp_shop["cycle_utc"] == today_utc
    assert "ssid" not in mcp_shop

    mcp_hist = tool_search_history(query="도깨비", days=30, config=test_config)
    assert len(mcp_hist) == 1
    assert mcp_hist[0]["name"] == "도깨비 클로"


def test_cli_mcp_prints_install_hint_when_mcp_missing(test_config: Config, monkeypatch, capsys):
    def fake_run(*args, **kwargs):
        cause = ModuleNotFoundError("No module named 'mcp'", name="mcp")
        raise McpNotInstalledError("Optional dependency 'mcp' is not installed.") from cause

    monkeypatch.setattr("valshop.mcp_server.run_mcp_server", fake_run)
    rc = cli.main(["mcp"], config=test_config)
    assert rc == 1
    err = capsys.readouterr().err
    assert "valshop[mcp]" in err
    assert "No module named 'mcp'" in err


def test_cli_mcp_prints_version_mismatch_when_mcp_incompatible(
    test_config: Config,
    monkeypatch,
    capsys,
):
    def fake_run(*args, **kwargs):
        cause = ModuleNotFoundError(
            "No module named 'mcp.server.mcpserver'",
            name="mcp.server.mcpserver",
        )
        raise McpIncompatibleVersionError(
            "설치된 'mcp' 패키지 (설치된 버전: 1.9.0)가 valshop과 호환되지 않습니다. "
            "'mcp>=2.0.0,<3.0.0'이 필요합니다. (원인: No module named 'mcp.server.mcpserver')"
        ) from cause

    monkeypatch.setattr("valshop.mcp_server.run_mcp_server", fake_run)
    rc = cli.main(["mcp"], config=test_config)
    assert rc == 1
    err = capsys.readouterr().err
    assert "호환되지 않습니다" in err
    assert "mcp>=2.0.0,<3.0.0" in err
    assert "No module named 'mcp.server.mcpserver'" in err
    assert "선택 의존성 'mcp' 패키지가 필요합니다" not in err


def test_load_mcp_server_class_distinguishes_missing_and_incompatible(monkeypatch):
    real_import = builtins.__import__

    def fake_import_missing(name, *args, **kwargs):
        if name == "mcp.server.mcpserver":
            raise ModuleNotFoundError("No module named 'mcp'", name="mcp")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import_missing)
    with pytest.raises(McpNotInstalledError) as missing_exc:
        _load_mcp_server_class()
    assert isinstance(missing_exc.value.__cause__, ModuleNotFoundError)

    def fake_import_incompatible(name, *args, **kwargs):
        if name == "mcp.server.mcpserver":
            raise ModuleNotFoundError(
                "No module named 'mcp.server.mcpserver'",
                name="mcp.server.mcpserver",
            )
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import_incompatible)
    monkeypatch.setattr("valshop.mcp_server._get_installed_mcp_version", lambda: "1.9.0")
    with pytest.raises(McpIncompatibleVersionError) as compat_exc:
        _load_mcp_server_class()
    assert "1.9.0" in str(compat_exc.value)
    assert "mcp.server.mcpserver" in str(compat_exc.value)


def test_create_mcp_server_registers_tools_with_installed_mcp(test_config: Config):
    if importlib.util.find_spec("mcp") is None:
        pytest.skip("optional 'mcp' package is not installed in this environment")

    server = create_mcp_server(config=test_config)
    tools_result = asyncio.run(server.list_tools())
    tools = tools_result.tools if hasattr(tools_result, "tools") else tools_result
    tool_names = {tool.name for tool in tools}
    assert {"get_shop", "search_history"}.issubset(tool_names)
