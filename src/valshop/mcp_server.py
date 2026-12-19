"""MCP SDK v2 (MCPServer) stdio wrapper exposing get_shop and search_history tools."""

from __future__ import annotations

import importlib.metadata
import importlib.util
from typing import Any

from valshop.config import Config, load_config
from valshop.storage import sanitize_shop_data, search_history as storage_search_history
from valshop.storefront import get_shop_data


class McpNotInstalledError(ImportError):
    """Raised when the optional 'mcp' package is not installed at all."""


class McpIncompatibleVersionError(ImportError):
    """Raised when 'mcp' is installed but does not provide the expected v2 MCPServer API."""


def _get_installed_mcp_version() -> str | None:
    try:
        return importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None


def _load_mcp_server_class() -> type[Any]:
    """Import MCPServer from mcp>=2.0.0,<3.0.0, distinguishing missing vs incompatible package."""
    try:
        from mcp.server.mcpserver import MCPServer
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name == "mcp":
            raise McpNotInstalledError(
                f"Optional dependency 'mcp' is not installed ({exc})."
            ) from exc

        installed_version = _get_installed_mcp_version()
        if installed_version is None and importlib.util.find_spec("mcp") is None:
            raise McpNotInstalledError(
                f"Optional dependency 'mcp' is not installed ({exc})."
            ) from exc

        version_note = f" (설치된 버전: {installed_version})" if installed_version else ""
        raise McpIncompatibleVersionError(
            f"설치된 'mcp' 패키지{version_note}가 valshop과 호환되지 않습니다. "
            f"'mcp>=2.0.0,<3.0.0'이 필요합니다. (원인: {exc})"
        ) from exc

    return MCPServer


def tool_get_shop(
    refresh: bool = False,
    *,
    config: Config | None = None,
) -> dict[str, Any]:
    """Internal handler for the MCP get_shop tool."""
    cfg = config or load_config()
    return sanitize_shop_data(get_shop_data(cfg, refresh=refresh))


def tool_search_history(
    query: str = "",
    days: int = 30,
    *,
    config: Config | None = None,
) -> list[dict[str, Any]]:
    """Internal handler for the MCP search_history tool."""
    cfg = config or load_config()
    return storage_search_history(cfg.history_db_path, query=query, days=days)


def create_mcp_server(config: Config | None = None) -> Any:
    """Create and configure an MCPServer('valshop') instance."""
    mcp_server_cls = _load_mcp_server_class()

    cfg = config or load_config()
    mcp = mcp_server_cls("valshop")

    @mcp.tool()
    def get_shop(refresh: bool = False) -> dict[str, Any]:
        """Return the current Valorant personal storefront (bundles, daily shop, night market)."""
        return tool_get_shop(refresh=refresh, config=cfg)

    @mcp.tool()
    def search_history(query: str = "", days: int = 30) -> list[dict[str, Any]]:
        """Search local SQLite shop appearance history by skin name substring and day window."""
        return tool_search_history(query=query, days=days, config=cfg)

    return mcp


def run_mcp_server(config: Config | None = None) -> None:
    """Start the MCPServer over stdio transport."""
    server = create_mcp_server(config=config)
    server.run(transport="stdio")


if __name__ == "__main__":
    run_mcp_server()
