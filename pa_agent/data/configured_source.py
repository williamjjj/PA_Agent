"""CSV, HTTP and MCP market feeds exposing the existing DataSource contract."""

from __future__ import annotations

import csv
import math
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pa_agent.data.base import DataSource, DataSourceTransientError as DataSourceError, KlineBar
from pa_agent.data.bar_close_wait import timeframe_to_seconds
from pa_agent.data.connections import (
    ConnectionError,
    expand,
    mcp_request,
    request_json,
    validate_profile,
    value_at,
)
from pa_agent.data.source_config import SourceProfile


def parse_market_rows(rows, profile: SourceProfile, timeframe: str) -> list[KlineBar]:
    if not isinstance(rows, list) or not rows:
        raise DataSourceError("未返回 K 线数组，请检查数据路径、品种和参数。")
    if len(rows) > 100_000:
        raise DataSourceError("最多读取 100000 行，请缩小数据文件或接口范围。")
    now = time.time() * 1000
    step = timeframe_to_seconds(timeframe)
    if not step:
        raise DataSourceError("不支持此 K 线周期。")
    bars = []
    seen = set()
    for index, row in enumerate(rows, 1):
        try:
            raw = value_at(row, profile.columns["time"])
            try:
                ts = float(raw)
                if ts > 100_000_000_000_000:  # Unix microseconds
                    ts /= 1000
                elif ts < 100_000_000_000:
                    ts *= 1000
            except (TypeError, ValueError):
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                ts = (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt).timestamp() * 1000
            o, h, l, c, v = (
                float(value_at(row, profile.columns[key]))
                for key in ("open", "high", "low", "close", "volume")
            )
            if not all(math.isfinite(n) for n in (ts, o, h, l, c, v)):
                raise ValueError
            if not 0 < ts <= now or ts in seen or not 0 < l <= min(o, c) <= max(o, c) <= h or v < 0:
                raise ValueError
            closed = ts + step * 1000 <= now
            if profile.columns.get("closed"):
                flag = str(value_at(row, profile.columns["closed"])).lower()
                if flag not in ("0", "1", "false", "true"):
                    raise ValueError
                closed = closed and flag in ("1", "true")
            bars.append(
                KlineBar(seq=0, ts_open=ts, open=o, high=h, low=l, close=c, volume=v, closed=closed)
            )
            seen.add(ts)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise DataSourceError(
                f"第 {index} 行无效：请检查时间、字段映射、价格范围、成交量或重复时间。"
            ) from None
    bars.sort(key=lambda bar: bar.ts_open, reverse=True)
    return [replace(bar, seq=i + 1) for i, bar in enumerate(bars)]


class ConfiguredSource(DataSource):
    def __init__(self, profile: SourceProfile):
        self.profile = profile.model_copy(deep=True)
        self._connected = False
        self._symbol = ""
        self._timeframe = ""
        self._cache = []
        self._cache_at = 0.0
        self._cache_n = 0
        self._snapshot_lock = threading.Lock()
        self._request_cancelled = threading.Event()

    def connect(self):
        validate_profile(self.profile)
        if self.profile.category != "market":
            raise DataSourceError("该连接是资讯来源，请在资讯窗口查询。")
        self._connected = True

    def disconnect(self):
        self.cancel_pending()
        self._connected = False
        self.unsubscribe()

    def list_symbols(self):
        return [self.profile.symbol]

    def supported_timeframes(self):
        return (
            [self.profile.timeframe]
            if self.profile.transport == "csv"
            else list(self.profile.timeframe_map)
        )

    def subscribe(self, symbol, timeframe):
        if timeframe not in self.supported_timeframes():
            raise DataSourceError("此数据源不支持当前周期，请选择已配置的周期。")
        if self.profile.transport == "csv" and symbol != self.profile.symbol:
            raise DataSourceError("CSV 文件对应固定品种，请在数据源设置中修改品种。")
        self._symbol, self._timeframe = symbol, timeframe
        self._cache = []
        self._cache_at = 0.0
        self._cache_n = 0

    def unsubscribe(self):
        self._symbol = self._timeframe = ""
        self._cache = []
        self._cache_at = 0.0
        self._cache_n = 0

    def latest_snapshot(self, n):
        return self.latest_snapshot_cancellable(n)

    def cancel_pending(self):
        self._request_cancelled.set()

    def latest_snapshot_cancellable(self, n, cancel_token=None):
        deadline = time.monotonic() + self.profile.timeout_seconds
        while not self._snapshot_lock.acquire(timeout=.05):
            if time.monotonic() >= deadline or (cancel_token and cancel_token.is_set()):
                raise DataSourceError("行情获取已取消或等待超时。")
        try:
            self._request_cancelled.clear()
            return self._latest_snapshot(n, deadline, cancel_token)
        finally:
            self._snapshot_lock.release()

    def _check_fetch(self, deadline, cancel_token):
        if self._request_cancelled.is_set() or (cancel_token and cancel_token.is_set()):
            raise DataSourceError("行情获取已取消。")
        if time.monotonic() >= deadline:
            raise DataSourceError("历史行情获取超时，请稍后重试。")

    def _latest_snapshot(self, n, deadline, cancel_token):
        if not self._connected or not self._symbol:
            raise DataSourceError("请先连接数据源并选择品种。")
        self._check_fetch(deadline, cancel_token)
        cached_bar_closed = bool(
            self._cache and not self._cache[0].closed
            and self._cache[0].ts_open + timeframe_to_seconds(self._timeframe) * 1000 <= time.time() * 1000
        )
        if (
            self._cache
            and n <= self._cache_n
            and not cached_bar_closed
            and time.monotonic() - self._cache_at < self.profile.poll_seconds
        ):
            return self._cache[:n]
        try:
            venue = self._paged_venue()
            if venue:
                bars = self._paged_snapshot(n, venue, deadline, cancel_token)
                self._check_fetch(deadline, cancel_token)
                self._cache = bars
                self._cache_at = time.monotonic()
                self._cache_n = n
                return bars[:n]
            if self.profile.transport == "csv":
                path = Path(self.profile.csv_path).expanduser()
                if path.stat().st_size > 16_000_000:
                    raise DataSourceError("CSV 文件最大 16 MB。")
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.DictReader(handle))
            else:
                variables = {
                    "symbol": self._symbol,
                    "timeframe": self.profile.timeframe_map[self._timeframe],
                    "limit": str(min(n, self.profile.max_bars)),
                    "query": self._symbol,
                }
                response = (
                    request_json(self.profile, variables)
                    if self.profile.transport == "http"
                    else mcp_request(self.profile, variables=variables)
                )
                rows = value_at(response, self.profile.rows_path)
            self._check_fetch(deadline, cancel_token)
            self._cache = parse_market_rows(rows, self.profile, self._timeframe)
            self._cache_at = time.monotonic()
            self._cache_n = n
            return self._cache[:n]
        except (OSError, UnicodeError):
            raise DataSourceError("无法读取 CSV，请检查文件路径、权限及 UTF-8 编码。") from None
        except ConnectionError as exc:
            raise DataSourceError(str(exc)) from None

    def _paged_venue(self):
        """Recognize existing official templates without migrating saved profiles."""
        if self.profile.transport != "http" or self.profile.method != "GET":
            return None
        url = urlsplit(self.profile.url)
        # Explicit ranges are user-selected historical queries, not live templates.
        # Keep their original request semantics instead of discarding their cursors.
        if {"startTime", "endTime", "after", "before"} & dict(parse_qsl(url.query)).keys():
            return None
        if url.hostname in {
            "data-api.binance.vision", "api.binance.com", "api1.binance.com",
            "api2.binance.com", "api3.binance.com", "api4.binance.com",
        } and url.path == "/api/v3/klines":
            return "binance"
        if url.hostname in {"www.okx.com", "okx.com", "eea.okx.com", "us.okx.com"} and url.path in {
            "/api/v5/market/candles", "/api/v5/market/history-candles",
        }:
            return "okx"
        return None

    def _paged_snapshot(self, n, venue, deadline, cancel_token, history=None):
        if not 1 <= n <= 10000:
            raise DataSourceError("交易所历史行情每次支持 1–10000 根。")
        page_limit = min(self.profile.max_bars, 1000 if venue == "binance" else 300)
        variables = {
            "symbol": self._symbol,
            "timeframe": self.profile.timeframe_map[self._timeframe],
            "limit": str(min(n, page_limit)),
            "query": self._symbol,
        }
        url = urlsplit(expand(self.profile.url, variables, url=True))
        query = dict(parse_qsl(url.query, keep_blank_values=True))
        collected = {}
        cached = {bar.ts_open: bar for bar in (self._cache if history is None else history)}
        cursor = None
        history_exhausted = False
        # A repeated/empty page must stop instead of spinning or reporting full depth.
        for _ in range(math.ceil(n / page_limit) + 2):
            self._check_fetch(deadline, cancel_token)
            page_query = dict(query, limit=str(min(page_limit, n - len(collected))))
            path = url.path
            if cursor is not None:
                if venue == "binance":
                    page_query["endTime"] = str(int(cursor) - 1)
                else:
                    path = "/api/v5/market/history-candles"
                    page_query["after"] = str(int(cursor))
            profile = self.profile.model_copy(update={
                "url": urlunsplit((url.scheme, url.netloc, path, urlencode(page_query), url.fragment)),
                "timeout_seconds": min(10.0, deadline - time.monotonic()),
            })
            response = request_json(profile, variables)
            self._check_fetch(deadline, cancel_token)
            if venue == "okx" and str(response.get("code", "0")) != "0":
                raise DataSourceError("OKX 行情接口返回业务错误，请检查品种、周期或服务限额。")
            rows = value_at(response, self.profile.rows_path)
            if not rows:
                history_exhausted = True
                break
            page = parse_market_rows(rows, self.profile, self._timeframe)
            older = [bar for bar in page if cursor is None or bar.ts_open < cursor]
            if not older:
                raise DataSourceError("历史行情分页没有向前推进，请稍后重试。")
            for bar in older:
                collected[bar.ts_open] = bar
            oldest = older[-1].ts_open
            # Refresh only the latest page when it overlaps the cached history.
            # Without an overlap, continue paging to bridge the missing interval.
            if any(bar.ts_open in cached for bar in older):
                collected.update({ts: bar for ts, bar in cached.items() if ts < oldest})
            if len(collected) >= n:
                break
            cursor = min(collected)
        bars = sorted(collected.values(), key=lambda bar: bar.ts_open, reverse=True)[:n]
        if not bars:
            raise DataSourceError("交易所未返回该品种的历史行情。")
        if len(bars) < n and not history_exhausted:
            raise DataSourceError(
                f"交易所历史分页未完成：请求 {n} 根，暂取得 {len(bars)} 根，请稍后重试。"
            )
        step = timeframe_to_seconds(self._timeframe) * 1000
        if any(newer.ts_open - older.ts_open != step for newer, older in zip(bars, bars[1:])):
            raise DataSourceError("交易所历史行情存在时间缺口，未将不连续分页作为完整数据。")
        if any(not bar.closed and bar.ts_open + step <= time.time() * 1000 for bar in bars):
            if history is not None:
                raise DataSourceError("交易所尚未确认最新收盘 K 线，稍后重试；未采用收盘前价格。")
            # A candle may close while older pages are downloading. Refresh its
            # actual final OHLCV before the snapshot builder treats it as closed.
            # The fetched history overlaps the next latest page, so this normally
            # needs only one extra request, once, with the same overall deadline.
            return self._paged_snapshot(n, venue, deadline, cancel_token, history=bars)
        return [replace(bar, seq=index + 1) for index, bar in enumerate(bars)]
