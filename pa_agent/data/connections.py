"""Bounded HTTP and MCP requests shared by quotes and information queries."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from pa_agent.data.source_config import SourceProfile

MAX_RESPONSE_BYTES = 8_000_000


class ConnectionError(ValueError):
    """Messages may be shown in the GUI; never include credentials or raw URLs."""


def expand(value, variables: dict[str, str], *, url: bool = False):
    if isinstance(value, dict):
        return {key: expand(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [expand(item, variables) for item in value]
    if isinstance(value, str):
        if not url and value == "{limit}" and "limit" in variables:
            return int(variables["limit"])
        for key, item in variables.items():
            value = value.replace("{" + key + "}", quote(str(item), safe="") if url else str(item))
    return value


def value_at(value, path: str):
    for key in path.split(".") if path else ():
        try:
            value = value[int(key)] if isinstance(value, list) else value[key]
        except (KeyError, IndexError, TypeError, ValueError):
            raise ConnectionError(f"响应中找不到字段路径：{path}") from None
    return value


def environment_value(name: str) -> str:
    value = os.environ.get(name, "")
    if not value and os.name == "nt":
        # A running desktop app may predate a user's environment-variable update.
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = str(winreg.QueryValueEx(key, name)[0])
        except OSError:
            pass
    if not value:
        raise ConnectionError(f"环境变量 {name} 未设置，请在数据源设置中填写授权信息。")
    return value


def connection_headers(profile: SourceProfile) -> dict[str, str]:
    return {
        **profile.headers,
        **{key: environment_value(name) for key, name in profile.env_headers.items()},
    }


def validate_profile(profile: SourceProfile) -> None:
    if not profile.name.strip():
        raise ConnectionError("请填写数据源名称。")
    if profile.transport == "csv":
        if profile.category != "market" or not profile.csv_path.strip():
            raise ConnectionError("CSV 行情需要选择本地文件。")
    elif profile.transport == "mcp_stdio":
        if not profile.command.strip():
            raise ConnectionError("请填写本地 MCP 程序路径。")
    else:
        url = urlsplit(profile.url)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            raise ConnectionError("请填写 http:// 或 https:// 接口地址；授权信息请放在请求头中。")
    if profile.category == "market":
        from pa_agent.data.source_config import OHLCV_COLUMNS, TIMEFRAMES

        if not profile.symbol.strip() or not set(OHLCV_COLUMNS) <= profile.columns.keys():
            raise ConnectionError(
                "行情源需要默认品种和 time/open/high/low/close/volume 六项字段映射。"
            )
        if not profile.timeframe_map or any(t not in TIMEFRAMES for t in profile.timeframe_map):
            raise ConnectionError("周期映射中含有不支持的周期。")
        if profile.timeframe not in profile.timeframe_map:
            raise ConnectionError("默认周期必须包含在周期映射中。")
    if profile.transport.startswith("mcp_") and ("{" in profile.url or "}" in profile.url):
        raise ConnectionError("MCP 地址固定不变，查询变量请放在工具参数中。")


def request_json(profile: SourceProfile, variables: dict[str, str]):
    validate_profile(profile)
    headers = connection_headers(profile)
    url = expand(profile.url, variables, url=True)
    body = expand(profile.body, variables) if profile.method == "POST" else None
    try:
        with httpx.Client(timeout=profile.timeout_seconds, follow_redirects=False) as client:
            with client.stream(profile.method, url, headers=headers, json=body) as response:
                if response.status_code >= 300:
                    raise ConnectionError(
                        f"接口返回 HTTP {response.status_code}，请检查地址、授权或服务额度。"
                    )
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_RESPONSE_BYTES:
                        raise ConnectionError("接口返回内容超过 8 MB，请缩小查询范围。")
        return json.loads(chunks)
    except httpx.TimeoutException:
        raise ConnectionError("接口请求超时，请检查网络或缩小查询范围。") from None
    except httpx.HTTPError:
        raise ConnectionError("接口连接失败，请检查网络、代理和接口地址。") from None
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, ConnectionError):
            raise
        raise ConnectionError("接口未返回有效 JSON，请检查接口类型。") from None


def mcp_request(
    profile: SourceProfile, *, discover: bool = False, variables: dict[str, str] | None = None
):
    from pa_agent.data.mcp_client import call_mcp_tool, discover_mcp

    if discover:
        return discover_mcp(profile)["tools"]
    return call_mcp_tool(profile, profile.mcp_tool, expand(profile.mcp_arguments, variables or {}))


def import_mcp_config(path: Path) -> list[SourceProfile]:
    """Import user-owned plain MCP configuration; retain environment references."""
    import tomllib

    raw = path.read_text(encoding="utf-8-sig")
    data = tomllib.loads(raw) if path.suffix.lower() == ".toml" else json.loads(raw)
    servers = data.get("mcp_servers", data.get("mcpServers", {}))
    profiles = []
    for name, entry in servers.items():
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            continue
        if not entry.get("url") and not entry.get("command"):
            continue
        url = entry.get("url", "")
        transport = "mcp_http" if url else "mcp_stdio"
        if entry.get("type", entry.get("transport")) == "sse":
            transport = "mcp_sse"
        headers = dict(entry.get("http_headers", entry.get("headers", {})))
        env_headers = dict(entry.get("env_http_headers", {}))
        if entry.get("bearer_token_env_var"):
            # Codex's bearer reference requires its prefix, so resolve on import.
            headers["Authorization"] = "Bearer " + environment_value(entry["bearer_token_env_var"])
        profiles.append(
            SourceProfile(
                name=name,
                category="information",
                transport=transport,
                url=url,
                headers=headers,
                env_headers=env_headers,
                command=entry.get("command", ""),
                args=entry.get("args", []),
                env=entry.get("env", {}),
                mcp_tool=(
                    "mx_finance_search_news"
                    if urlsplit(url).hostname == "mxapi.eastmoney.com"
                    else ""
                ),
                description="从本机 MCP 配置导入。",
            )
        )
    return profiles
