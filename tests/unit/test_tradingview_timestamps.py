from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from pa_agent.data.tradingview import _row_ts_ms


@pytest.mark.parametrize("epoch", [1704067200, 1719871200, 1793987400])
def test_tvdatafeed_host_local_datetime_roundtrip(epoch):
    # The upstream parser uses datetime.fromtimestamp, without UTC tzinfo.
    for value in (datetime.fromtimestamp(epoch), pd.Timestamp(datetime.fromtimestamp(epoch)),
                  datetime.fromtimestamp(epoch, timezone.utc)):
        assert _row_ts_ms(SimpleNamespace(datetime=value)) == epoch * 1000


@pytest.mark.parametrize(
    "symbol,timeframe,head_time,closed",
    [
        ("QQQ", "5m", "2026-12-02T04:55:00+08:00", True),
        ("600519", "1d", "2026-12-01T09:30:00+08:00", True),
        ("BTCUSDT", "5m", "2026-12-02T07:20:00+08:00", False),
    ],
)
def test_tradingview_marks_session_final_candle_closed(
    monkeypatch, symbol, timeframe, head_time, closed
):
    from pa_agent.data import akshare_source, bar_close_wait
    from pa_agent.data.tradingview import TradingViewSource

    now = datetime.fromisoformat("2026-12-02T07:22:00+08:00").timestamp()
    monkeypatch.setattr(bar_close_wait.time, "time", lambda: now)
    monkeypatch.setattr(akshare_source, "_ashare_session_open", lambda: False)
    frame = pd.DataFrame(
        {"open": [100.0], "high": [102.0], "low": [99.0], "close": [101.0], "volume": [10]},
        index=pd.DatetimeIndex([datetime.fromisoformat(head_time)], name="datetime"),
    )
    source = TradingViewSource()
    source._connected = True
    source._tv = SimpleNamespace(ws=None)
    source.set_exchange("SSE" if symbol == "600519" else "NASDAQ")
    source.subscribe(symbol, timeframe)
    monkeypatch.setattr(source, "_fetch_hist_with_retry", lambda **_: frame)
    bars = source.latest_snapshot(1)
    assert len(bars) == 1
    assert bars[0].closed is closed
