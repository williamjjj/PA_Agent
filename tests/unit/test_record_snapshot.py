"""The preserved offline snapshot utility remains independent of GUI replay."""
from pa_agent.records.snapshot import frame_from_record_klines


def test_saved_snapshot_keeps_bar_order_values_and_capture_time():
    bars = [
        {"ts_open": 1_700_000_000_000 - index * 300_000, "open": 100 + index,
         "high": 102 + index, "low": 99 + index, "close": 101 + index,
         "volume": 1000 + index, "closed": True}
        for index in range(30)
    ]
    snapshot = frame_from_record_klines(
        bars, symbol="QQQ", timeframe="5m", snapshot_ts_local_ms=1_700_000_400_000,
    )
    assert (snapshot.symbol, snapshot.timeframe) == ("QQQ", "5m")
    assert snapshot.snapshot_ts_local_ms == 1_700_000_400_000
    assert len(snapshot.bars) == len(snapshot.indicators.ema20) == 30
    assert snapshot.bars[0].ts_open == 1_700_000_000
    assert snapshot.bars[0].close == 101
    assert snapshot.bars[-1].close == 130
    assert bars[0]["ts_open"] == 1_700_000_000_000
