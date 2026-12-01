import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from pa_agent.data.base import DataSourceTransientError
from pa_agent.data.configured_source import ConfiguredSource
from pa_agent.data.source_config import source_templates


def market_rows(count):
    return [
        [1700000100000 + index * 300000, "10", "12", "9", "11", str(index), "0", "0", "1"]
        for index in range(count)
    ]


def install_exchange(monkeypatch, venue, rows, *, duplicate_boundary=False):
    calls = []

    def request(profile, variables):
        url = urlsplit(profile.url)
        query = parse_qs(url.query)
        limit = int(query["limit"][0])
        calls.append((url.path, query))
        if venue == "binance":
            end = int(query.get("endTime", [2**63])[0])
            eligible = [row for row in rows if row[0] <= end]
            page = eligible[-limit:]
        else:
            end = int(query.get("after", [2**63])[0])
            eligible = [row for row in rows if row[0] < end]
            page = list(reversed(eligible[-limit:]))
        if duplicate_boundary and len(calls) > 1:
            boundary = next((row for row in rows if row[0] == end + (venue == "binance")), None)
            if boundary:
                page = [boundary, *page]
        return page if venue == "binance" else {"code": "0", "data": page}

    monkeypatch.setattr("pa_agent.data.configured_source.request_json", request)
    template = "币安 · 现货行情" if venue == "binance" else "OKX · 现货 / 合约行情"
    source = ConfiguredSource(source_templates()[template])
    source.connect()
    source.subscribe(source.profile.symbol, "5m")
    return source, calls


@pytest.mark.parametrize("venue,expected_pages", [("binance", 4), ("okx", 11)])
def test_existing_templates_fetch_3055_real_unique_periods(monkeypatch, venue, expected_pages):
    rows = market_rows(5000)
    source, calls = install_exchange(monkeypatch, venue, rows, duplicate_boundary=True)
    bars = source.latest_snapshot(3055)
    assert len(calls) == expected_pages
    assert [bar.ts_open for bar in bars] == [row[0] for row in reversed(rows[-3055:])]
    assert all(bar.closed for bar in bars)
    assert bars[-1].seq == 3055
    assert [bar.volume for bar in bars] == list(reversed(range(1945, 5000)))
    if venue == "okx":
        assert calls[0][0] == "/api/v5/market/candles"
        assert all(path == "/api/v5/market/history-candles" for path, _ in calls[1:])


@pytest.mark.parametrize("venue", ["binance", "okx"])
def test_refresh_reuses_overlapping_history_and_includes_new_bar(monkeypatch, venue):
    rows = market_rows(5000)
    source, calls = install_exchange(monkeypatch, venue, rows)
    source.latest_snapshot(3055)
    previous = len(calls)
    rows.append([rows[-1][0] + 300000, "10", "12", "9", "11", "5000", "0", "0", "1"])
    source._cache_at = 0
    bars = source.latest_snapshot(3055)
    assert len(calls) == previous + 1
    assert bars[0].ts_open == rows[-1][0]
    assert bars[-1].ts_open == rows[-3055][0]


def test_long_refresh_gap_is_bridged_before_using_cached_history(monkeypatch):
    rows = market_rows(3500)
    source, calls = install_exchange(monkeypatch, "okx", rows)
    source.latest_snapshot(3055)
    rows.extend(market_rows(4400)[3500:])
    source._cache_at = 0
    previous = len(calls)
    bars = source.latest_snapshot(3055)
    assert len(calls) == previous + 4
    assert [bar.ts_open for bar in bars] == [row[0] for row in reversed(rows[-3055:])]


def test_missing_page_interval_is_rejected(monkeypatch):
    rows = market_rows(5000)
    del rows[4000:4100]
    source, _ = install_exchange(monkeypatch, "okx", rows)
    with pytest.raises(DataSourceTransientError, match="时间缺口"):
        source.latest_snapshot(3055)
    assert source._cache == []


def test_verified_history_end_returns_actual_available_depth(monkeypatch):
    source, calls = install_exchange(monkeypatch, "binance", market_rows(999))
    bars = source.latest_snapshot(3055)
    assert len(bars) == 999
    assert len(calls) == 2
    assert all(bar.closed for bar in bars)
    assert source.latest_snapshot(3055) == bars
    assert len(calls) == 2


def test_repeated_page_stops_without_overwriting_good_cache(monkeypatch):
    source, _ = install_exchange(monkeypatch, "okx", market_rows(1000))
    page = market_rows(300)
    monkeypatch.setattr("pa_agent.data.configured_source.request_json", lambda *args: {"code": "0", "data": page})
    with pytest.raises(DataSourceTransientError, match="没有向前推进"):
        source.latest_snapshot(3055)
    assert source._cache == []


def test_cancelled_pagination_stops_before_second_page(monkeypatch):
    token = threading.Event()
    source, calls = install_exchange(monkeypatch, "binance", market_rows(5000))
    from pa_agent.data import configured_source

    original = configured_source.request_json

    def cancel_after_first(*args):
        page = original(*args)
        token.set()
        return page

    monkeypatch.setattr(configured_source, "request_json", cancel_after_first)
    with pytest.raises(DataSourceTransientError, match="已取消"):
        source.latest_snapshot_cancellable(3055, token)
    assert len(calls) == 1
    assert source._cache == []


@pytest.mark.parametrize("venue,cursor", [("binance", "startTime=1700000100000&endTime=1700030100000"), ("okx", "after=1700030100000&before=1700000100000")])
def test_user_selected_time_range_is_preserved(monkeypatch, venue, cursor):
    source, calls = install_exchange(monkeypatch, venue, market_rows(1000))
    source.profile.url += "&" + cursor
    original_url = source.profile.url
    received = []

    def request(profile, variables):
        received.append(profile.url)
        page = market_rows(50)
        return page if venue == "binance" else {"code": "0", "data": page}

    monkeypatch.setattr("pa_agent.data.configured_source.request_json", request)
    bars = source.latest_snapshot(100)
    assert len(bars) == 50
    assert received == [original_url]


def test_candle_closing_during_pagination_is_read_again_before_analysis(monkeypatch):
    from pa_agent.data import configured_source
    from pa_agent.data.snapshot import take_snapshot_from_bars

    rows = market_rows(5000)
    old_head_ts = rows[-1][0]
    now_ms = [old_head_ts + 299000]
    monkeypatch.setattr(configured_source.time, "time", lambda: now_ms[0] / 1000)
    source, calls = install_exchange(monkeypatch, "binance", rows)
    original = configured_source.request_json

    def advance_clock_during_history(*args):
        result = original(*args)
        if len(calls) == 2:
            rows[-1][4] = "11.5"
            rows.append([old_head_ts + 300000, "11.5", "12", "9", "11", "5000", "0", "0", "1"])
            now_ms[0] = old_head_ts + 301000
        return result

    monkeypatch.setattr(configured_source, "request_json", advance_clock_during_history)
    bars = source.latest_snapshot(3055)
    assert len(calls) == 5
    assert bars[0].ts_open == old_head_ts + 300000 and not bars[0].closed
    assert bars[1].ts_open == old_head_ts and bars[1].closed and bars[1].close == 11.5
    frame = take_snapshot_from_bars(bars, 3000, "BTCUSDT", "5m")
    assert frame.bars[0].ts_open == old_head_ts
    assert frame.bars[0].close == 11.5


def test_exchange_must_confirm_close_after_one_refresh(monkeypatch):
    rows = market_rows(200)
    rows[-1][-1] = "0"
    source, calls = install_exchange(monkeypatch, "okx", rows)
    with pytest.raises(DataSourceTransientError, match="尚未确认"):
        source.latest_snapshot(100)
    assert len(calls) == 2
    assert source._cache == []


def test_poll_cache_expires_when_forming_candle_closes(monkeypatch):
    from pa_agent.data import configured_source

    rows = market_rows(200)
    old_head_ts = rows[-1][0]
    now_ms = [old_head_ts + 299000]
    monkeypatch.setattr(configured_source.time, "time", lambda: now_ms[0] / 1000)
    source, calls = install_exchange(monkeypatch, "binance", rows)
    source.latest_snapshot(100)
    rows[-1][4] = "11.5"
    rows.append([old_head_ts + 300000, "11.5", "12", "9", "11", "5000", "0", "0", "1"])
    now_ms[0] = old_head_ts + 301000
    bars = source.latest_snapshot(100)
    assert len(calls) == 2
    assert bars[1].ts_open == old_head_ts and bars[1].close == 11.5 and bars[1].closed


def test_failed_history_page_is_not_treated_as_a_short_dataset(monkeypatch):
    from pa_agent.data import configured_source
    from pa_agent.data.connections import ConnectionError

    source, calls = install_exchange(monkeypatch, "binance", market_rows(5000))
    original = configured_source.request_json

    def fail_second_page(*args):
        if calls:
            raise ConnectionError("接口请求超时")
        return original(*args)

    monkeypatch.setattr(configured_source, "request_json", fail_second_page)
    with pytest.raises(DataSourceTransientError, match="超时"):
        source.latest_snapshot(3055)
    assert source._cache == []
