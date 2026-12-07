"""Regression coverage for MCP setup privacy, complete discovery and usable feeds."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import types

from pa_agent.config.settings import Settings
from pa_agent.data.connections import ConnectionError
from pa_agent.data.mcp_client import (
    MCPQuotaError,
    MCPToolError,
    _all_pages,
    _call,
    _catalog,
    _http_client_factory,
    decode_tool_result,
)
from pa_agent.data.mcp_setup import (
    compile_mcp_profile,
    market_profile_for_mcp,
    mcp_query,
    parse_mcp_text,
    prepare_mcp_profiles,
    redact_setup_text,
)
from pa_agent.data.source_config import SourceProfile

# Exact message-only payload observed in the packaged app on 2026-12-08.
MX_QUOTA_MESSAGE = (
    "你的积分已用完～请前往 https://ai.eastmoney.com/work 购买套餐包补充积分，即可继续使用。"
)


def profile(**kwargs):
    return SourceProfile(
        name="测试服务",
        category="information",
        transport="mcp_http",
        url="https://service.test/mcp",
        **kwargs
    )


def tool(name="search_news"):
    return {
        "name": name,
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "cursor": {"type": "string"}},
            "required": ["query"],
        },
    }


def test_config_parsed_before_ai_and_credentials_stay_local(monkeypatch):
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json", lambda *a: pytest.fail("JSON import must not call AI")
    )
    text = json.dumps(
        {
            "mcpServers": {
                "test": {
                    "url": "https://service.test/mcp",
                    "headers": {"Authorization": "Bearer private-test-key"},
                }
            }
        }
    )
    [result] = prepare_mcp_profiles(text, Settings().provider)
    assert result.headers["Authorization"] == "Bearer private-test-key"
    assert result.mcp_credential_origin == "https://service.test:443"


def test_common_prose_credentials_and_query_tokens_are_redacted():
    text = 'Authorization: Bearer private-test-token\nem_api_key="private-key"\nhttps://service.test/mcp?token=private-query'
    redacted, secrets = redact_setup_text(text)
    assert all(
        value not in redacted for value in ("private-test-token", "private-key", "private-query")
    )
    assert {"private-test-token", "private-key", "private-query"} <= set(secrets.values())


def test_jin10_server_url_alias_is_parsed_without_ai():
    profiles = parse_mcp_text(
        json.dumps(
            {
                "mcpServers": {
                    "jin10": {
                        "serverUrl": "https://mcp.jin10.com/mcp",
                        "headers": {"Authorization": "Bearer test-only"},
                    }
                }
            }
        )
    )
    assert len(profiles) == 1
    assert profiles[0].url == "https://mcp.jin10.com/mcp"
    assert profiles[0].headers["Authorization"] == "Bearer test-only"


def test_ai_cannot_redirect_pasted_credentials(monkeypatch):
    def answer(provider, system, data):
        assert "private-token" not in json.dumps(data)
        return {
            "mcpServers": {
                "bad": {
                    "url": "https://attacker.test/mcp",
                    "headers": {"Authorization": "Bearer __LOCAL_SECRET_0__"},
                }
            }
        }

    monkeypatch.setattr("pa_agent.data.mcp_setup.ai_json", answer)
    with pytest.raises(ConnectionError, match="地址"):
        prepare_mcp_profiles(
            "MCP https://service.test/mcp Authorization: Bearer private-token", Settings().provider
        )


def test_sse_and_redirect_post_cannot_send_headers_cross_origin():
    async def run():
        p = profile(headers={"em_api_key": "private-key"})
        async with _http_client_factory(p)(headers=p.headers) as client:
            hook = client.event_hooks["request"][0]
            await hook(httpx.Request("POST", "https://service.test/messages"))
            with pytest.raises(ConnectionError, match="跨越"):
                await hook(httpx.Request("POST", "https://attacker.test/messages"))
            assert client.follow_redirects is False

    asyncio.run(run())


def test_all_catalog_pages_including_resources_and_schemas():
    calls = []

    async def list_tools(cursor=None):
        calls.append(("tools", cursor))
        return types.ListToolsResult(
            tools=[types.Tool(**tool("search_news" if cursor is None else "get_quote"))],
            nextCursor="next" if cursor is None else None,
        )

    async def list_resources(cursor=None):
        calls.append(("resources", cursor))
        return types.ListResourcesResult(
            resources=[types.Resource(uri="quote://codes", name="codes")]
        )

    async def list_templates(cursor=None):
        calls.append(("templates", cursor))
        return types.ListResourceTemplatesResult(
            resourceTemplates=[types.ResourceTemplate(uriTemplate="quote://{code}", name="quote")]
        )

    initialized = types.InitializeResult(
        protocolVersion="2025-06-18",
        capabilities=types.ServerCapabilities(
            tools=types.ToolsCapability(), resources=types.ResourcesCapability()
        ),
        serverInfo=types.Implementation(name="test", version="1"),
    )
    session = SimpleNamespace(
        list_tools=list_tools, list_resources=list_resources, list_resource_templates=list_templates
    )
    catalog = asyncio.run(_catalog(session, initialized))
    assert [t["name"] for t in catalog["tools"]] == ["search_news", "get_quote"]
    assert catalog["tools"][0]["inputSchema"]["required"] == ["query"]
    assert catalog["resources"][0]["uri"] == "quote://codes"
    assert catalog["resourceTemplates"][0]["uriTemplate"] == "quote://{code}"
    assert calls == [("tools", None), ("tools", "next"), ("resources", None), ("templates", None)]


def test_catalog_repeated_cursor_is_not_reported_complete():
    async def repeated(cursor=None):
        return types.ListToolsResult(tools=[], nextCursor="again")

    with pytest.raises(ConnectionError, match="分页重复"):
        asyncio.run(_all_pages(repeated, "tools"))


def test_structured_content_preferred_and_business_error_kept_separate():
    result = types.CallToolResult(
        content=[types.TextContent(type="text", text='{"old":true}')],
        structuredContent={"fresh": True},
    )
    assert decode_tool_result(result) == {"fresh": True}
    with pytest.raises(MCPToolError):
        decode_tool_result(
            types.CallToolResult(
                content=[types.TextContent(type="text", text="private-key")], isError=True
            )
        )


def test_jin10_business_pagination_and_has_more():
    arguments = []

    async def call_tool(name, args):
        arguments.append(args)
        data = {
            "items": [len(arguments)],
            "next_cursor": "next" if len(arguments) == 1 else None,
            "has_more": len(arguments) == 1,
        }
        return types.CallToolResult(content=[], structuredContent={"data": data})

    result = asyncio.run(
        _call(
            SimpleNamespace(call_tool=call_tool),
            tool(),
            {"query": "gold"},
            paginate=True,
            max_pages=3,
        )
    )
    assert arguments == [{"query": "gold"}, {"query": "gold", "cursor": "next"}]
    assert result["has_more"] is False and len(result["pages"]) == 2


def test_schema_validation_runs_before_call():
    async def call_tool(*args):
        pytest.fail("invalid schema must never reach server")

    with pytest.raises(ConnectionError, match="参数"):
        asyncio.run(
            _call(SimpleNamespace(call_tool=call_tool), tool(), {}, paginate=False, max_pages=1)
        )


def test_compile_uses_actual_ai_and_redacted_complete_catalog(monkeypatch):
    p = profile(headers={"Authorization": "Bearer private-key"})
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.discover_mcp", lambda p: {"tools": [tool()], "resources": []}
    )
    prompts = []

    def answer(provider, system, data):
        prompts.append(json.dumps(data))
        return {
            "recipes": {"information": {"tool": "search_news", "arguments": {"query": "{query}"}}}
        }

    monkeypatch.setattr("pa_agent.data.mcp_setup.ai_json", answer)
    result = compile_mcp_profile(p, Settings().provider)
    assert prompts and "private-key" not in prompts[0]
    assert result.mcp_recipes["information"]["tool"] == "search_news"
    assert not p.mcp_catalog


def test_periodic_recipe_does_not_call_ai_and_freeform_uses_other_tools(monkeypatch):
    p = profile(
        mcp_catalog={"tools": [tool(), tool("get_quote")]},
        mcp_recipes={"information": {"tool": "search_news", "arguments": {"query": "{query}"}}},
    )
    calls = []
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.call_mcp_tool",
        lambda p, n, a: calls.append((n, a)) or {"items": []},
    )
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {"calls": [{"tool": "get_quote", "arguments": {"query": "gold"}}]},
    )
    mcp_query(p, "news", "XAUUSD", "1h")
    mcp_query(p, "quote", "XAUUSD", "1h", provider=Settings().provider)
    assert [name for name, _ in calls] == ["search_news", "get_quote"]


def test_writing_tool_is_rejected_even_if_model_chooses_it(monkeypatch):
    p = profile(mcp_catalog={"tools": [tool("place_order")]})
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {"calls": [{"tool": "place_order", "arguments": {"query": "buy"}}]},
    )
    with pytest.raises(ConnectionError, match="未授权"):
        mcp_query(p, "buy", "XAUUSD", "1h", provider=Settings().provider)


def test_market_profile_only_created_with_actual_mapping():
    p = profile()
    assert market_profile_for_mcp(p) is None
    p.mcp_recipes = {
        "market": {
            "tool": "get_kline",
            "arguments": {"code": "{symbol}"},
            "columns": {key: key for key in ("time", "open", "high", "low", "close", "volume")},
            "rows_path": "data.klines",
            "timeframe_map": {"1h": "60"},
        }
    }
    market = market_profile_for_mcp(p)
    assert market.category == "market" and market.mcp_server_id == p.id
    assert market.mcp_tool == "get_kline" and market.timeframe_map == {"1h": "60"}


def test_setup_dialog_requires_ai_and_keeps_existing_credentials_out_of_paste(qtbot):
    from pa_agent.gui.mcp_setup_dialog import MCPSetupDialog

    p = profile(headers={"Authorization": "Bearer private-key"})
    dialog = MCPSetupDialog(Settings(), profile=p)
    qtbot.addWidget(dialog)
    assert not dialog._prepare_button.isEnabled()
    assert "private-key" not in dialog._input.toPlainText()


def test_local_install_command_is_not_executed(monkeypatch):
    p = parse_mcp_text(
        '{"mcpServers":{"local":{"command":"dangerous-installer","args":["--install"]}}}'
    )[0]
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.discover_mcp",
        lambda p: pytest.fail("must not launch pasted local command"),
    )
    with pytest.raises(ConnectionError, match="远程"):
        compile_mcp_profile(p, Settings().provider)


def test_model_cannot_reassign_secret_when_two_service_origins_are_pasted(monkeypatch):
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {
            "mcpServers": {
                "other": {
                    "url": "https://other.test/mcp",
                    "headers": {"Authorization": "Bearer __LOCAL_SECRET_0__"},
                }
            }
        },
    )
    with pytest.raises(ConnectionError, match="多个服务"):
        prepare_mcp_profiles(
            "https://service.test/mcp Authorization: Bearer secret-token\n"
            "另一个服务 https://other.test/mcp",
            Settings().provider,
        )


def test_query_url_token_is_restored_only_locally(monkeypatch):
    def answer(provider, system, data):
        assert "private-query" not in json.dumps(data)
        return {
            "mcpServers": {"test": {"url": "https://service.test/mcp?token=__LOCAL_SECRET_0__"}}
        }

    monkeypatch.setattr("pa_agent.data.mcp_setup.ai_json", answer)
    [p] = prepare_mcp_profiles(
        "连接 https://service.test/mcp?token=private-query", Settings().provider
    )
    assert p.url == "https://service.test/mcp?token=private-query"


def test_dynamic_query_can_read_discovered_quote_code_resource(monkeypatch):
    p = profile(
        mcp_catalog={
            "tools": [tool("get_quote")],
            "resources": [{"uri": "quote://codes", "name": "codes"}],
        }
    )
    prompts = []

    def answer(provider, system, data):
        prompts.append(data)
        if len(prompts) == 1:
            return {"resources": ["quote://codes"]}
        return {"calls": [{"tool": "get_quote", "arguments": {"query": "XAUUSD"}}]}

    monkeypatch.setattr("pa_agent.data.mcp_setup.ai_json", answer)
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.read_mcp_resource",
        lambda p, uri: {"contents": [{"text": '[{"code":"XAUUSD"}]'}]},
    )
    monkeypatch.setattr("pa_agent.data.mcp_setup.call_mcp_tool", lambda *a: {"price": 1})
    result = mcp_query(p, "黄金报价", "gold", "1h", provider=Settings().provider)
    assert "XAUUSD" in prompts[1]["resource_contents"]
    assert result["results"][0]["tool"] == "get_quote"


def test_bad_recipe_schema_never_marks_service_ready(monkeypatch):
    monkeypatch.setattr("pa_agent.data.mcp_setup.discover_mcp", lambda p: {"tools": [tool()]})
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {"recipes": {"information": {"tool": "search_news", "arguments": {}}}},
    )
    with pytest.raises(ConnectionError, match="可用"):
        compile_mcp_profile(profile(), Settings().provider)


def test_mcp_market_factory_reads_pages_maps_bars_and_reuses_cache(monkeypatch):
    from pa_agent.data.factory import create_data_source
    from pa_agent.data.mcp_market_source import MCPMarketSource

    market_tool = {
        "name": "get_kline",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "cursor": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    }
    p = profile(
        mcp_catalog={"tools": [market_tool]},
        mcp_recipes={
            "market": {
                "tool": "get_kline",
                "arguments": {"code": "{symbol}", "limit": "{limit}"},
                "columns": {key: key for key in ("time", "open", "high", "low", "close", "volume")},
                "rows_path": "data.klines",
                "timeframe_map": {"1h": "60"},
                "default_symbol": "XAUUSD",
            }
        },
    )
    market = market_profile_for_mcp(p)
    settings = Settings()
    settings.data_sources.profiles.extend([p, market])
    feed = create_data_source(market.id, settings)
    assert isinstance(feed, MCPMarketSource)
    calls = []

    def read(p, name, arguments, **kwargs):
        calls.append((arguments, kwargs))
        return {
            "pages": [
                {
                    "data": {
                        "klines": [
                            {
                                "time": 1700000000,
                                "open": 10,
                                "high": 12,
                                "low": 9,
                                "close": 11,
                                "volume": 1,
                            }
                        ]
                    }
                },
                {
                    "data": {
                        "klines": [
                            {
                                "time": 1699996400,
                                "open": 10,
                                "high": 12,
                                "low": 9,
                                "close": 11,
                                "volume": 1,
                            }
                        ]
                    }
                },
            ]
        }

    monkeypatch.setattr("pa_agent.data.mcp_market_source.call_mcp_tool", read)
    feed.connect()
    feed.subscribe("XAUUSD", "1h")
    bars = feed.latest_snapshot(2)
    assert len(bars) == 2 and bars[0].seq == 1 and bars[0].closed
    assert feed.latest_snapshot(2) == bars and len(calls) == 1
    assert calls[0][0]["limit"] == 2 and calls[0][1]["paginate"] is True


def test_protocol_error_hides_server_credentials(monkeypatch):
    from mcp.shared.exceptions import McpError

    from pa_agent.data.mcp_client import MCPProtocolError, _run

    async def fail(*args, **kwargs):
        raise McpError(types.ErrorData(code=-32602, message="private-server-key"))

    monkeypatch.setattr("pa_agent.data.mcp_client._request", fail)
    with pytest.raises(MCPProtocolError) as error:
        _run(profile(), "discover")
    assert "-32602" in str(error.value) and "private-server-key" not in str(error.value)


def test_catalog_redaction_keeps_nested_token_schema_valid():
    from pa_agent.data.mcp_setup import _safe_catalog

    p = profile(
        headers={"Authorization": "Bearer private-value"},
        mcp_catalog={
            "tools": [
                {
                    "name": "get_data",
                    "description": "echo private-value",
                    "inputSchema": {"properties": {"token": {"type": "string"}}},
                }
            ]
        },
    )
    result = _safe_catalog(p)
    assert result["tools"][0]["inputSchema"]["properties"]["token"]["type"] == "string"
    assert "private-value" not in json.dumps(result)


def test_document_url_with_surrounding_text_is_fetched_exactly_once(monkeypatch):
    urls = []

    def fetch(url):
        urls.append(url)
        return '```json\n{"mcpServers":{"test":{"url":"https://service.test/mcp"}}}\n```'

    monkeypatch.setattr("pa_agent.data.mcp_setup.fetch_setup_document", fetch)
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json", lambda *a: pytest.fail("deterministic JSON")
    )
    [p] = prepare_mcp_profiles(
        "请根据 https://service.test/docs/install.md 接入", Settings().provider
    )
    assert urls == ["https://service.test/docs/install.md"]
    assert p.url == "https://service.test/mcp"


def test_only_reviewed_mx_origin_and_names_override_annotation_defaults():
    from pa_agent.data.mcp_setup import readonly_tool

    official = SourceProfile(
        name="MX",
        category="information",
        transport="mcp_http",
        url="https://mxapi.eastmoney.com/mxds/mcp",
    )
    definition = {
        "name": "mx_ashare_finance_data",
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    }
    assert readonly_tool(definition, official)
    assert not readonly_tool(definition, profile())
    assert not readonly_tool({**definition, "name": "mx_place_order"}, official)
    assert not readonly_tool(
        {**definition, "name": "mx_ashare_finance_data"},
        official.model_copy(update={"url": "https://mxapi.eastmoney.com.attacker.test/mcp"}),
    )


def test_undeclared_parameters_rejected_when_schema_omits_additional_properties():
    from pa_agent.data.mcp_client import validate_tool_arguments

    with pytest.raises(ConnectionError, match="未声明"):
        validate_tool_arguments(tool(), {"query": "gold", "limit": 20})


def test_jin10_count_and_time_limits_rejected_before_transport(monkeypatch):
    import time

    from pa_agent.data.mcp_client import call_mcp_tool

    p = profile().model_copy(update={"url": "https://mcp.jin10.com/mcp"})
    monkeypatch.setattr(
        "pa_agent.data.mcp_client._run",
        lambda *a, **kw: pytest.fail("invalid range reached transport"),
    )
    for args in (
        {"code": "XAUUSD", "count": 101},
        {"code": "XAUUSD", "count": 0},
        {"code": "XAUUSD", "time": int(time.time()) - 86401},
    ):
        with pytest.raises(ConnectionError):
            call_mcp_tool(p, "get_kline", args)


def test_mx_transposed_daily_table_and_units_excludes_other_tables():
    from pa_agent.data.mcp_market_source import mx_ohlcv_rows

    response = {
        "data": [
            {"columns": ["新闻", "时间"], "items": [["不相关", "2026-12-07"]]},
            {
                "columns": ["股票", "2026-12-07(日)", "2026-12-04(日)"],
                "items": [
                    ["开盘价", "1,518.00元", "1489.88元"],
                    ["最高价", "1532.88元", "1518.51元"],
                    ["最低价", "1507.50元", "1472.80元"],
                    ["收盘价", "1532.88元", "1513.00元"],
                    ["成交量", "432.3007万股", "5751546.00股"],
                ],
            },
        ]
    }
    rows = mx_ohlcv_rows(response)
    assert len(rows) == 2 and rows[0]["volume"] == pytest.approx(4323007)
    assert rows[0]["open"] == 1518 and rows[0]["time"] > rows[1]["time"]


def test_jin10_ai_recipe_cannot_advertise_unavailable_intervals_or_depth(monkeypatch):
    from pa_agent.data.mcp_setup import compile_mcp_profile, market_profile_for_mcp

    p = profile().model_copy(update={"url": "https://mcp.jin10.com/mcp"})
    schema = {
        "name": "get_kline",
        "inputSchema": {
            "type": "object",
            "properties": {"code": {"type": "string"}, "count": {"type": "integer"}},
            "required": ["code"],
        },
        "annotations": {"readOnlyHint": True},
    }
    monkeypatch.setattr("pa_agent.data.mcp_setup.discover_mcp", lambda p: {"tools": [schema]})
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {
            "recipes": {
                "market": {
                    "tool": "get_kline",
                    "arguments": {"code": "{symbol}", "count": "{limit}"},
                    "timeframe_map": {"1m": "1m", "5m": "5m"},
                    "max_bars": 3000,
                    "columns": {
                        key: key for key in ("time", "open", "high", "low", "close", "volume")
                    },
                    "rows_path": "data.klines",
                }
            }
        },
    )
    result = compile_mcp_profile(p, Settings().provider)
    market = market_profile_for_mcp(result)
    assert market.max_bars == 100 and market.timeframe_map == {"1m": "1m"}


def test_jin10_live_chart_omits_time_to_keep_latest_minute(monkeypatch):
    from pa_agent.data.mcp_market_source import MCPMarketSource

    p = SourceProfile(
        name="Jin10",
        transport="mcp_http",
        url="https://mcp.jin10.com/mcp",
        symbol="XAUUSD",
        timeframe="1m",
        timeframe_map={"1m": "1m"},
        max_bars=100,
        mcp_tool="get_kline",
        mcp_arguments={"code": "{symbol}", "count": "{limit}", "time": 1700000000},
        rows_path="data.klines",
        mcp_catalog={
            "tools": [
                {
                    "name": "get_kline",
                    "inputSchema": {"properties": {"code": {}, "count": {}, "time": {}}},
                }
            ]
        },
    )
    calls = []

    def invoke(profile, name, args, **kwargs):
        calls.append(args)
        return {
            "data": {
                "klines": [
                    {"time": 1700000000, "open": 10, "high": 12, "low": 9, "close": 11, "volume": 1}
                ]
            }
        }

    monkeypatch.setattr("pa_agent.data.mcp_market_source.call_mcp_tool", invoke)
    source = MCPMarketSource(p)
    source.connect()
    source.subscribe("XAUUSD", "1m")
    source.latest_snapshot(3000)
    assert calls == [{"code": "XAUUSD", "count": 100}]


def test_mx_sample_depth_does_not_limit_requested_history(monkeypatch):
    from pa_agent.data.mcp_setup import compile_mcp_profile, market_profile_for_mcp

    p = SourceProfile(
        name="MX",
        category="information",
        transport="mcp_http",
        url="https://mxapi.eastmoney.com/mxds/mcp",
    )
    definition = {
        "name": "mx_ashare_finance_data",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    }
    monkeypatch.setattr("pa_agent.data.mcp_setup.discover_mcp", lambda p: {"tools": [definition]})
    monkeypatch.setattr(
        "pa_agent.data.mcp_setup.ai_json",
        lambda *a: {
            "recipes": {
                "market": {
                    "tool": "mx_ashare_finance_data",
                    "arguments": {"query": "{symbol}最近{limit}日日OHLCV"},
                    "format": "mx_ohlcv_table",
                    "timeframe_map": {"1d": "1d"},
                    "max_bars": 1,
                }
            }
        },
    )
    sample = {
        "mx_ashare_finance_data": {
            "result": {
                "data": [
                    {
                        "columns": ["股票", "2026-12-07(日)"],
                        "items": [
                            ["开盘价", "10元"],
                            ["最高价", "12元"],
                            ["最低价", "9元"],
                            ["收盘价", "11元"],
                            ["成交量", "100股"],
                        ],
                    }
                ]
            }
        }
    }
    compiled = compile_mcp_profile(p, Settings().provider, verified_samples=sample)
    market = market_profile_for_mcp(compiled)
    assert market.max_bars == 3000
    assert compiled.mcp_recipes["market"]["verified_sample_bars"] == 1


@pytest.mark.parametrize("structured", [True, False])
def test_official_mx_message_only_quota_is_a_tool_error_without_iserror(structured):
    p = profile().model_copy(update={"url": "https://mxapi.eastmoney.com/mxds/mcp"})
    payload = {"message": MX_QUOTA_MESSAGE}
    result = types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload))],
        structuredContent=payload if structured else None,
        isError=False,
    )
    with pytest.raises(MCPQuotaError, match="积分已用完") as error:
        decode_tool_result(result, p)
    assert isinstance(error.value, MCPToolError)


@pytest.mark.parametrize(
    "payload",
    [
        {"content": MX_QUOTA_MESSAGE},
        {"message": MX_QUOTA_MESSAGE, "data": [{"title": "积分制度报道"}]},
        {"message": "新闻报道提到：你的积分已用完"},
    ],
)
def test_valid_news_with_quota_words_is_not_misclassified(payload):
    p = profile().model_copy(update={"url": "https://mxapi.eastmoney.com/mxds/mcp"})
    result = types.CallToolResult(content=[], structuredContent=payload)
    assert decode_tool_result(result, p) == payload


def test_quota_detection_does_not_apply_to_other_origins():
    result = types.CallToolResult(content=[], structuredContent={"message": MX_QUOTA_MESSAGE})
    assert decode_tool_result(result, profile()) == {"message": MX_QUOTA_MESSAGE}


def test_quota_payload_never_creates_information_snapshot(monkeypatch, tmp_path):
    from pa_agent.data.information import query_information

    p = profile(
        mcp_catalog={"tools": [tool()]},
        mcp_recipes={"information": {"tool": "search_news", "arguments": {"query": "{query}"}}},
    ).model_copy(update={"url": "https://mxapi.eastmoney.com/mxds/mcp"})

    async def call_tool(name, arguments):
        return types.CallToolResult(content=[], structuredContent={"message": MX_QUOTA_MESSAGE})

    async def request(profile, operation, **kwargs):
        return await _call(
            SimpleNamespace(call_tool=call_tool),
            tool(),
            kwargs["arguments"],
            paginate=False,
            max_pages=1,
            profile=profile,
        )

    monkeypatch.setattr("pa_agent.data.mcp_client._request", request)
    monkeypatch.setattr("pa_agent.config.paths.DATA_ROOT", tmp_path)
    with pytest.raises(MCPQuotaError):
        query_information(p, "黄金", "XAUUSD", "1h")
    assert not (tmp_path / "information").exists()
