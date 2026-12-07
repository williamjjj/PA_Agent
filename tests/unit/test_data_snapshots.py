"""Saved PA snapshots keep their original warm-up indicators after migration."""
import math

import pytest

from pa_agent.data.base import IndicatorBundle, KlineBar, KlineFrame
from pa_agent.data.datasets import chart_data, dataset_hash, restore_frame
from pa_agent.data.markets import bar_end_ms


def test_snapshot_round_trip_preserves_indicator_history_and_hash():
    bars = tuple(
        KlineBar(seq=index + 1, ts_open=1704070800000 - index * 3600000,
                 open=100, high=102, low=99, close=101, volume=1000)
        for index in range(2)
    )
    frame = KlineFrame("BTCUSD", "1h", bars,
                       IndicatorBundle((99.2, math.nan), (2.5, math.nan)),
                       1704074400000)
    chart = {**chart_data(frame), "source": "csv", "captured_at": frame.snapshot_ts_local_ms}
    fingerprint = dataset_hash(chart)
    restored = restore_frame(chart)
    assert restored.bars == frame.bars
    assert restored.indicators.ema20[0] == 99.2
    assert restored.indicators.atr14[0] == 2.5
    assert math.isnan(restored.indicators.ema20[1])
    assert math.isnan(restored.indicators.atr14[1])
    assert restored.snapshot_ts_local_ms == frame.snapshot_ts_local_ms
    assert dataset_hash({**chart, **chart_data(restored)}) == fingerprint
    chart["bars"][-1]["ema"] = 100
    assert dataset_hash(chart) != fingerprint


@pytest.mark.parametrize("opening,expected", [
    (1706745600000, 1709251200000),  # Leap-year February 2024.
    (1733011200000, 1735689600000),  # December 2024 to January 2025.
])
def test_monthly_bar_end_preserves_calendar_boundary(opening, expected):
    bar = KlineBar(seq=1, ts_open=opening, open=100, high=102, low=99,
                   close=101, volume=1000)
    assert bar_end_ms(bar, "1M") == expected
