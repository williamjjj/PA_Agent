"""Live submission works without the removed replay state."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from pa_agent.data.base import KlineBar
from pa_agent.gui.main_window import MainWindow


def closed_history():
    return [KlineBar(index + 1, 1_700_000_000_000 - index * 300_000,
                     100, 102, 99, 101, 1000, closed=True)
            for index in range(3000)]


def test_wait_close_submits_incremental_with_actual_history_without_replay_state():
    bars = closed_history()
    host = SimpleNamespace(
        _pending_submit_after_close=True,
        _wait_forming_ts=bars[1].ts_open,
        _pending_submit_symbol="BTCUSDT",
        _pending_submit_timeframe="5m",
        _pending_submit_bar_count=3000,
        _pending_force_incremental=True,
        _reference_now_ms=lambda: bars[0].ts_open + 300_000,
        _current_history_window=lambda rows: {"actual_bars": len(rows)},
        _clear_pending_bar_close_wait=MagicMock(),
        _status_bar=MagicMock(),
        _start_analysis=MagicMock(),
    )
    MainWindow._check_pending_bar_close(host, bars)
    host._clear_pending_bar_close_wait.assert_called_once()
    host._start_analysis.assert_called_once_with(
        "BTCUSDT", "5m", 3000, force_incremental=True, snapshot_bars=bars,
    )


def test_continuous_analysis_submits_new_close_once_without_replay_state():
    bars = closed_history()
    host = SimpleNamespace(
        _keep_analysis_checkbox=SimpleNamespace(isChecked=lambda: True),
        _analysis_in_progress=False,
        _pending_submit_after_close=False,
        _tf_combo=SimpleNamespace(currentText=lambda: "5m"),
        _symbol_combo=SimpleNamespace(currentText=lambda: "BTCUSDT"),
        _reference_now_ms=lambda: bars[0].ts_open + 300_000,
        _keep_analysis_last_closed_ts=bars[1].ts_open,
        _analysis_bar_count=lambda: 3000,
        _bars_sufficient_for_analysis=lambda rows, count: len(rows) >= count,
        _start_analysis_with_bars=MagicMock(),
    )
    MainWindow._check_keep_analysis(host, bars)
    MainWindow._check_keep_analysis(host, bars)
    host._start_analysis_with_bars.assert_called_once_with(
        "BTCUSDT", "5m", 3000, bars, force_incremental=False,
    )
