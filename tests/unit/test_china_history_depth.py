"""Regression checks for long history and matching adjustment at page boundaries."""
from datetime import datetime, timedelta
import threading

import pytest

from pa_agent.data import ashare_fallback as tx
from pa_agent.data import eastmoney_baostock as bs
from pa_agent.data import eastmoney_source as em
from pa_agent.data.base import DataSourceTransientError


def test_tencent_pages_retain_requested_depth_and_boundary(monkeypatch):
    rows = [[(datetime(2000, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d"),
             "10", "11", "12", "9", "100"] for i in range(4000)]
    calls = []

    def payload(path, param):
        code, period, _, end, count, adjust = param.split(",")
        calls.append((end, int(count), adjust))
        selected = [r for r in rows if not end or r[0] <= end][-int(count):]
        return {code: {adjust + period: selected}}

    monkeypatch.setattr(tx, "_tencent_kline_payload", payload)
    result = tx.tencent_period("600519", count=3060, adjust="hfq")
    assert len(result) == 3060
    assert len({r["time"] for r in result}) == 3060
    assert result[0]["time"] == datetime(2000, 1, 1) + timedelta(days=940)
    assert len(calls) == 5
    assert all(count <= 640 and adjust == "hfq" for _, count, adjust in calls)


def test_tencent_rejects_changed_adjustment_between_pages(monkeypatch):
    calls = []

    def payload(path, param):
        calls.append(param)
        date = "2026-01-01" if len(calls) == 1 else "2025-12-31"
        if len(calls) == 1:
            rows = [["2026-01-01", "10", "11", "12", "9", "100"],
                    ["2026-01-02", "10", "11", "12", "9", "100"]]
        else:
            rows = [[date, "10", "11", "12", "9", "100"],
                    ["2026-01-01", "20", "21", "22", "19", "100"]]
        return {"sh600519": {"qfqday": rows}}

    monkeypatch.setattr(tx, "TENCENT_DAILY_MAX_BARS", 2)
    monkeypatch.setattr(tx, "_tencent_kline_payload", payload)
    with pytest.raises(ValueError, match="复权"):
        tx.tencent_period("600519", count=3)


def test_baostock_date_window_uses_timeframe_density():
    assert 100 < bs._calendar_days_for_bars(3060, bars_per_day=48) < 180
    assert bs._calendar_days_for_bars(3060, bars_per_day=1) > 4500
    assert bs._calendar_days_for_bars(3060, bars_per_day=4) > 1200


def test_baostock_logout_does_not_wait_for_timed_out_query(monkeypatch):
    lock = threading.Lock()
    monkeypatch.setattr(bs._BaostockSession, "_lock", lock)
    lock.acquire()
    try:
        bs._BaostockSession.logout()
        assert lock.locked()
    finally:
        lock.release()


def test_deep_minute_uses_full_history_before_short_windows(monkeypatch):
    wanted = 3060
    history = [{"ts_open": i} for i in range(wanted)]
    monkeypatch.setattr(em, "fetch_minute_history_baostock", lambda *args: history)
    source = em.EastMoneySource()
    monkeypatch.setattr(source, "_try_eastmoney_minute", lambda *a: pytest.fail("short rolling window"))
    assert source._minute_rows("600519", "5m", "5", wanted) == history


def test_deep_minute_retains_actual_short_history_without_padding(monkeypatch):
    monkeypatch.setattr(em, "fetch_minute_history_baostock", lambda *args: [{"ts_open": 1}])
    source = em.EastMoneySource()
    monkeypatch.setattr(source, "_try_eastmoney_minute", lambda *args: [])
    assert source._minute_rows("600519", "5m", "5", 3060) == [{"ts_open": 1}]


def test_four_hour_source_fetches_hourly_history_before_one_resample(monkeypatch):
    calls = []
    def history(symbol, timeframe, wanted):
        calls.append((symbol, timeframe, wanted))
        return [{"ts_open": i} for i in range(wanted)]
    monkeypatch.setattr(em, "fetch_minute_history_baostock", history)
    em.EastMoneySource()._minute_rows("600519", "4h", "60", 12008)
    assert calls == [("600519", "1h", 12008)]


def test_weekly_fallback_cannot_return_daily_bars(monkeypatch):
    source = em.EastMoneySource()
    monkeypatch.setattr(source, "_try_tencent_daily", lambda *a: [])
    monkeypatch.setattr(source, "_try_eastmoney_daily", lambda *a: [])
    monkeypatch.setattr(source, "_try_baostock_daily", lambda *a: pytest.fail("daily bars in weekly series"))
    with pytest.raises(DataSourceTransientError):
        source._fetch_daily("600519", 3000, timeframe="1w")


def test_long_daily_can_return_actual_listing_history(monkeypatch):
    source = em.EastMoneySource()
    short = [{"ts_open": 1, "low": 1}]
    monkeypatch.setattr(source, "_try_baostock_daily", lambda *args: short)
    monkeypatch.setattr(source, "_try_tencent_daily", lambda *args: [])
    monkeypatch.setattr(source, "_try_eastmoney_daily", lambda *args: [])
    assert source._fetch_daily("600519", 3000) == short
