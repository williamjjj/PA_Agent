"""Discovered MCP K-line capability with bounded paging and quote-code resources."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone

from pa_agent.data.bar_close_wait import timeframe_to_seconds
from pa_agent.data.base import DataSourceTransientError
from pa_agent.data.configured_source import ConfiguredSource, parse_market_rows
from pa_agent.data.connections import ConnectionError, expand, value_at
from pa_agent.data.mcp_client import call_mcp_tool, origin, read_mcp_resource


def mx_ohlcv_rows(response):
    """Transpose the official data tables, retaining only a complete OHLCV table."""
    labels = {
        "开盘价": "open",
        "最高价": "high",
        "最低价": "low",
        "收盘价": "close",
        "成交量": "volume",
    }
    for table in response.get("data", []):
        fields = {
            row[0]: row[1:] for row in table.get("items", []) if isinstance(row, list) and row
        }
        if not labels.keys() <= fields.keys():
            continue
        dates = table.get("columns", [])[1:]
        if not dates or not all(
            re.fullmatch(r"\d{4}-\d{2}-\d{2}\(日\)", str(day)) for day in dates
        ):
            continue
        rows = []
        for index, day in enumerate(dates):
            date = datetime.strptime(day[:10], "%Y-%m-%d").replace(
                tzinfo=timezone(timedelta(hours=8))
            )
            row = {"time": date.timestamp()}
            for label, key in labels.items():
                if index >= len(fields[label]):
                    raise ConnectionError("妙想日线表缺少指标值。")
                value = str(fields[label][index]).replace(",", "").strip()
                match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)(亿|万)?(?:元|股|手)?", value)
                if not match:
                    raise ConnectionError("妙想日线表包含缺失或无法识别的行情数值。")
                row[key] = float(match[1]) * {None: 1, "万": 10000, "亿": 100000000}[match[2]]
            rows.append(row)
        return rows
    raise ConnectionError("妙想响应未包含完整的逐日日线 OHLCV 表。")


class MCPMarketSource(ConfiguredSource):
    def list_symbols(self):
        resources = self.profile.mcp_catalog.get("resources", [])
        resource = next((item for item in resources if item.get("uri") == "quote://codes"), None)
        if resource is None:
            return super().list_symbols()
        try:
            response = read_mcp_resource(self.profile, resource["uri"])
            codes = []

            def collect(value):
                if isinstance(value, list):
                    for item in value:
                        collect(item)
                elif isinstance(value, dict):
                    code = value.get("code", value.get("symbol"))
                    if isinstance(code, str) and code:
                        codes.append(code)
                    else:
                        for item in value.values():
                            if isinstance(item, (list, dict)):
                                collect(item)

            for content in response.get("contents", []):
                if content.get("text"):
                    collect(json.loads(content["text"]))
            return list(dict.fromkeys([self.profile.symbol, *codes]))
        except (ConnectionError, ValueError):
            return super().list_symbols()

    def _latest_snapshot(self, n, deadline, cancel_token):
        if not self._connected or not self._symbol:
            raise DataSourceTransientError("请先连接数据源并选择品种。")
        self._check_fetch(deadline, cancel_token)
        newly_closed = bool(
            self._cache
            and not self._cache[0].closed
            and self._cache[0].ts_open + timeframe_to_seconds(self._timeframe) * 1000
            <= time.time() * 1000
        )
        if (
            self._cache
            and n <= self._cache_n
            and not newly_closed
            and time.monotonic() - self._cache_at < self.profile.poll_seconds
        ):
            return self._cache[:n]
        variables = {
            "symbol": self._symbol,
            "timeframe": self.profile.timeframe_map[self._timeframe],
            "query": self._symbol,
            "limit": str(min(n, self.profile.max_bars)),
        }
        arguments = expand(self.profile.mcp_arguments, variables)
        if (
            origin(self.profile.url) == "https://mcp.jin10.com:443"
            and self.profile.mcp_tool == "get_kline"
        ):
            if self._timeframe != "1m":
                raise DataSourceTransientError("金十 K 线接口只提供 1 分钟周期。")
            arguments["count"] = min(n, self.profile.max_bars, 100)
            # Live verification: omitted time returns the latest minute; an
            # explicit past time is an upper boundary, despite the prose docs.
            arguments.pop("time", None)
        tool = next(
            (
                tool
                for tool in self.profile.mcp_catalog.get("tools", [])
                if tool["name"] == self.profile.mcp_tool
            ),
            {},
        )
        paginated = "cursor" in tool.get("inputSchema", {}).get("properties", {})
        try:
            response = call_mcp_tool(
                self.profile,
                self.profile.mcp_tool,
                arguments,
                paginate=paginated,
                max_pages=min(20, max(1, n // 100 + 1)),
            )
            pages = response["pages"] if paginated else [response]
            rows = []
            for page in pages:
                recipe = self.profile.mcp_recipes.get("market", {})
                if (
                    origin(self.profile.url) == "https://mxapi.eastmoney.com:443"
                    and recipe.get("format") == "mx_ohlcv_table"
                ):
                    found = mx_ohlcv_rows(page)
                else:
                    found = value_at(page, self.profile.rows_path)
                if not isinstance(found, list):
                    raise ConnectionError("MCP 行情响应未包含已配置的 K 线数组。")
                rows.extend(found)
            self._check_fetch(deadline, cancel_token)
            self._cache = parse_market_rows(rows, self.profile, self._timeframe)
            self._cache_at = time.monotonic()
            self._cache_n = n
            return self._cache[:n]
        except ConnectionError as exc:
            raise DataSourceTransientError(str(exc)) from None
