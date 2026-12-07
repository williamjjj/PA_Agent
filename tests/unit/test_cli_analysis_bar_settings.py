"""Harness CLI analysis must use the same saved bar range as the desktop."""
import pytest
from datetime import datetime
from types import SimpleNamespace

from pa_agent import cli
from pa_agent.config import settings as settings_module


@pytest.mark.parametrize("arguments", [["factors"], ["research"], ["mine"], ["analyze", "--demo"]])
def test_retired_research_and_demo_commands_are_unavailable(arguments):
    with pytest.raises(SystemExit) as failure:
        cli.main(arguments)
    assert failure.value.code == 2


@pytest.mark.parametrize("saved,explicit,expected", [(3000, None, 3000), (1200, None, 1200), (3000, 200, 200)])
def test_cli_analysis_preserves_saved_range_and_explicit_override(monkeypatch, saved, explicit, expected):
    settings = settings_module.Settings(general={"analysis_bar_count": saved})
    monkeypatch.setattr(settings_module, "load_settings", lambda: settings)
    observed = []

    def analyze(args, cancel):
        observed.append(args.bars)
        return {"ok": True}

    monkeypatch.setattr(cli, "analyze", analyze)
    arguments = ["analyze", "--input", "snapshot.json"]
    if explicit is not None:
        arguments += ["--bars", str(explicit)]
    assert cli.main(arguments) == 0
    assert observed == [expected]


@pytest.mark.parametrize(
    "symbol,timeframe,head_time,expected_offset",
    [
        ("QQQ", "5m", "2026-12-02T04:55:00+08:00", 0),
        ("600519", "1d", "2026-12-01T09:30:00+08:00", 0),
        ("BTCUSDT", "5m", "2026-12-02T07:20:00+08:00", 1),
    ],
)
def test_cli_preserves_latest_closed_bar_and_full_range(
    monkeypatch, symbol, timeframe, head_time, expected_offset
):
    """A stale provider flag must not discard the final exchange-session candle."""
    from pa_agent.data import bar_close_wait, factory, akshare_source
    from pa_agent.data.base import KlineBar

    now = datetime.fromisoformat("2026-12-02T07:22:00+08:00").timestamp()
    monkeypatch.setattr(bar_close_wait.time, "time", lambda: now)
    monkeypatch.setattr(akshare_source, "_ashare_session_open", lambda: False)
    latest = datetime.fromisoformat(head_time).timestamp() * 1000
    duration = bar_close_wait.timeframe_to_seconds(timeframe) * 1000
    bars = [KlineBar(seq=i+1, ts_open=latest-i*duration, open=100, high=102,
                    low=99, close=101, volume=1000, closed=i != 0)
            for i in range(3055)]
    requested = []

    class Source:
        def connect(self):
            pass

        def disconnect(self):
            pass

        def subscribe(self, *_):
            pass

        def latest_snapshot(self, n):
            requested.append(n)
            return bars[:n]

    monkeypatch.setattr(factory, "create_data_source", lambda _: Source())
    args = SimpleNamespace(input=None, source="yfinance", symbol=symbol,
                           timeframe=timeframe, exchange="NASDAQ", bars=3000,
                           market_kind=None)
    result = cli._load_chart(args)
    assert requested == [3055]
    assert len(result["bars"]) == 3000
    assert all(bar["closed"] for bar in result["bars"])
    assert result["bars"][-1]["ts_open"] == bars[expected_offset].ts_open


@pytest.mark.parametrize("automatic,expected", [(True, 1023), (False, None)])
def test_cli_adapts_only_real_short_history(monkeypatch, automatic, expected):
    from pa_agent.data import factory
    from pa_agent.data.base import KlineBar

    settings = settings_module.Settings(general={"analysis_bar_count": 3000,
                                                "auto_history_limit": automatic})
    monkeypatch.setattr(settings_module, "load_settings", lambda: settings)
    latest = datetime.fromisoformat("2026-12-01T23:00:00+08:00").timestamp() * 1000
    bars = [KlineBar(seq=i+1, ts_open=latest-i*300000, open=100, high=102,
                    low=99, close=101, volume=1000, closed=True)
            for i in range(1023)]
    source = SimpleNamespace(connect=lambda: None, disconnect=lambda: None,
                             subscribe=lambda *_: None, latest_snapshot=lambda _: bars)
    monkeypatch.setattr(factory, "create_data_source", lambda _: source)
    args = SimpleNamespace(input=None, source="eastmoney_futures", symbol="RB0",
                           timeframe="5m", exchange="SHFE", bars=3000, market_kind=None)
    if expected is None:
        with pytest.raises(ValueError, match="Need at least 3000"):
            cli._load_chart(args)
        return
    result = cli._load_chart(args)
    assert len(result["bars"]) == expected
    assert result["history_window"] == {"requested_bars": 3000, "available_closed_bars": 1023,
                                        "actual_bars": 1023, "limited": True}
    assert settings.general.analysis_bar_count == 3000
