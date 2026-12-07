"""MCP service registry operations using the official, initialized SDK session."""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from pa_agent.data.connections import ConnectionError, connection_headers, validate_profile
from pa_agent.data.source_config import SourceProfile

MAX_CATALOG_PAGES = 1000


class MCPToolError(ConnectionError):
    """The server returned a tool-level isError result."""


class MCPQuotaError(MCPToolError):
    """A verified service response reports that its data quota is exhausted."""


class MCPProtocolError(ConnectionError):
    """The server rejected a JSON-RPC operation."""


def origin(url: str) -> str:
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{parsed.scheme.lower()}://{(parsed.hostname or '').lower()}:{port}"


def _http_client_factory(profile: SourceProfile):
    expected = profile.mcp_credential_origin or origin(profile.url)

    async def check_origin(request):
        # Covers redirects and SSE servers advertising a separate POST endpoint.
        if origin(str(request.url)) != expected:
            raise ConnectionError("MCP 请求地址跨越已配置的服务域名，已停止发送授权信息。")

    def factory(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(
            headers=headers,
            timeout=timeout or profile.timeout_seconds,
            auth=auth,
            follow_redirects=False,
            event_hooks={"request": [check_origin]},
        )

    return factory


async def _all_pages(method, field: str) -> list[dict]:
    records = []
    cursor = None
    seen = set()
    for _ in range(MAX_CATALOG_PAGES):
        page = await method(cursor=cursor)
        records.extend(
            item.model_dump(mode="json", exclude_none=True) for item in getattr(page, field)
        )
        cursor = page.nextCursor
        if not cursor:
            return records
        if cursor in seen:
            raise ConnectionError("MCP 目录分页重复，服务未返回完整目录。")
        seen.add(cursor)
    raise ConnectionError("MCP 目录分页超过读取上限，服务未返回完整目录。")


async def _catalog(session, initialized) -> dict:
    capabilities = initialized.capabilities.model_dump(mode="json", exclude_none=True)
    catalog = {
        "server": initialized.serverInfo.model_dump(mode="json", exclude_none=True),
        "protocol_version": initialized.protocolVersion,
        "capabilities": capabilities,
        "tools": [],
        "resources": [],
        "resourceTemplates": [],
        "discovered_at": datetime.now(UTC).isoformat(),
    }
    if "tools" in capabilities:
        catalog["tools"] = await _all_pages(session.list_tools, "tools")
    if "resources" in capabilities:
        catalog["resources"] = await _all_pages(session.list_resources, "resources")
        catalog["resourceTemplates"] = await _all_pages(
            session.list_resource_templates, "resourceTemplates"
        )
    return catalog


def decode_tool_result(result, profile: SourceProfile | None = None):
    if result.structuredContent is not None:
        payload = result.structuredContent
    else:
        texts = [item.text for item in result.content if item.type == "text"]
        payload = {"text": "\n".join(texts)}
        if len(texts) == 1:
            try:
                payload = json.loads(texts[0])
            except ValueError:
                pass
    # Verified official response: the service omits isError and returns only
    # this message when credits are exhausted. Never inspect news body text.
    if (
        profile is not None
        and origin(profile.url) == "https://mxapi.eastmoney.com:443"
        and isinstance(payload, dict)
        and set(payload) == {"message"}
        and isinstance(payload["message"], str)
        and payload["message"].strip().startswith("你的积分已用完")
    ):
        raise MCPQuotaError("东方财富妙想服务积分已用完。")
    if result.isError:
        raise MCPToolError("MCP 工具执行失败，请检查查询条件、授权权限或服务额度。")
    return payload


def validate_tool_arguments(tool: dict, arguments: dict) -> None:
    from jsonschema import SchemaError, ValidationError, validate

    schema = tool.get("inputSchema", {})
    if not isinstance(arguments, dict):
        raise ConnectionError("MCP 参数必须是对象。")
    declared = set(schema.get("properties", {}))
    # Some services omit additionalProperties; that is not a license for the
    # model to invent filters, limits or intervals the service never advertised.
    if set(arguments) - declared:
        raise ConnectionError("MCP 参数包含服务未声明的字段，请重新生成查询。")
    try:
        validate(arguments, schema)
    except (ValidationError, SchemaError):
        raise ConnectionError("MCP 参数不符合工具要求，请重新生成查询。") from None


async def _call(session, tool, arguments, *, paginate, max_pages, profile=None):
    validate_tool_arguments(tool, arguments)
    pages = []
    seen = set()
    next_cursor = None
    has_more = False
    for _ in range(max_pages if paginate else 1):
        result = decode_tool_result(await session.call_tool(tool["name"], arguments), profile)
        pages.append(result)
        data = result.get("data", result) if isinstance(result, dict) else {}
        data = data if isinstance(data, dict) else {}
        next_cursor = data.get("next_cursor", data.get("nextCursor"))
        has_more = bool(data.get("has_more", next_cursor))
        if not paginate or not has_more or not next_cursor:
            break
        if next_cursor in seen:
            raise ConnectionError("MCP 数据分页重复，请缩小查询范围。")
        seen.add(next_cursor)
        arguments = {**arguments, "cursor": next_cursor}
        validate_tool_arguments(tool, arguments)
    if not paginate:
        return pages[0]
    return {"pages": pages, "has_more": has_more, "next_cursor": next_cursor}


async def _request(
    profile, operation, *, name="", arguments=None, uri="", paginate=False, max_pages=5
):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.sse import sse_client
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamablehttp_client

    validate_profile(profile)
    if profile.mcp_credential_origin and origin(profile.url) != profile.mcp_credential_origin:
        raise ConnectionError("MCP 服务地址已改变，请重新配置对应服务的授权。")
    async with asyncio.timeout(profile.timeout_seconds), AsyncExitStack() as stack:
        if profile.transport == "mcp_stdio":
            errlog = stack.enter_context(open(os.devnull, "w"))
            transport = stdio_client(
                StdioServerParameters(
                    command=profile.command, args=profile.args, env={**os.environ, **profile.env}
                ),
                errlog=errlog,
            )
        else:
            factory = sse_client if profile.transport == "mcp_sse" else streamablehttp_client
            transport = factory(
                profile.url,
                headers=connection_headers(profile),
                timeout=profile.timeout_seconds,
                sse_read_timeout=profile.timeout_seconds,
                httpx_client_factory=_http_client_factory(profile),
            )
        streams = await stack.enter_async_context(transport)
        session = await stack.enter_async_context(
            ClientSession(
                streams[0],
                streams[1],
                read_timeout_seconds=timedelta(seconds=profile.timeout_seconds),
            )
        )
        initialized = await session.initialize()  # SDK also sends notifications/initialized.
        if operation == "discover":
            return await _catalog(session, initialized)
        if operation == "resource":
            result = await session.read_resource(uri)
            return result.model_dump(mode="json", exclude_none=True)
        tools = profile.mcp_catalog.get("tools")
        if not tools:
            tools = await _all_pages(session.list_tools, "tools")
        tool = next((tool for tool in tools if tool["name"] == name), None)
        if tool is None:
            raise ConnectionError("服务未提供所需 MCP 工具，请更新服务能力目录。")
        return await _call(
            session, tool, arguments or {}, paginate=paginate, max_pages=max_pages, profile=profile
        )


def _run(profile, operation, **kwargs):
    from mcp.shared.exceptions import McpError

    try:
        return asyncio.run(_request(profile, operation, **kwargs))
    except Exception as exc:

        def relevant(error):
            if isinstance(error, ConnectionError):
                return error
            if isinstance(error, McpError):
                return MCPProtocolError(f"MCP 协议请求失败（代码 {error.error.code}）。")
            for child in getattr(error, "exceptions", ()):
                found = relevant(child)
                if found:
                    return found
            return None

        safe = relevant(exc)
        raise safe or ConnectionError(
            "MCP 连接失败，请检查服务地址、授权、网络和超时设置。"
        ) from None


def discover_mcp(profile: SourceProfile) -> dict:
    return _run(profile, "discover")


def call_mcp_tool(
    profile: SourceProfile, name: str, arguments: dict, *, paginate=False, max_pages=5
):
    if origin(profile.url) == "https://mcp.jin10.com:443" and name == "get_kline":
        count = arguments.get("count", 100)
        start = arguments.get("time")
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 100:
            raise ConnectionError("金十分钟 K 线单次 count 需为 1–100。")
        if start is not None and (
            not isinstance(start, int) or not time.time() - 86400 <= start <= time.time()
        ):
            raise ConnectionError("金十分钟 K 线起始时间须在最近 24 小时内。")
    return _run(
        profile,
        "call",
        name=name,
        arguments=arguments,
        paginate=paginate,
        max_pages=max(1, min(max_pages, 100)),
    )


def read_mcp_resource(profile: SourceProfile, uri: str) -> dict:
    return _run(profile, "resource", uri=uri)
