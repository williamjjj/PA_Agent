"""The displayed and submitted window follows real availability, not page size."""
from types import SimpleNamespace
import time
from unittest.mock import MagicMock

from pa_agent.data.history_window import history_window
from pa_agent.data.base import KlineBar
from pa_agent.gui.main_window import MainWindow
from tests.e2e.test_smoke_happy_path import _make_ctx


def raw_bars(count):
    latest = int(time.time() * 1000) - 30_000
    return [KlineBar(seq=i+1, ts_open=latest-i*300_000, open=100, high=102,
                    low=99, close=101, volume=100, closed=i != 0)
            for i in range(count)]


def test_history_window_distinguishes_page_limit_from_available_history():
    bars = raw_bars(3055)
    assert history_window(bars, 3000, "BTCUSDT", "5m")["actual_bars"] == 3000
    short = history_window(bars[:1024], 3000, "BTCUSDT", "5m")
    assert short == {"requested_bars": 3000, "available_closed_bars": 1023,
                     "actual_bars": 1023, "limited": True}


def test_desktop_adapts_visible_window_and_restores_target_after_switch(qtbot, tmp_path):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    ctx.settings.general.auto_history_limit = True
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window._stop_refresh_loop()
    window._symbol_combo.blockSignals(True)
    window._tf_combo.blockSignals(True)
    window._symbol_combo.setCurrentText("RB0")
    window._tf_combo.setCurrentText("5m")
    ctx.data_source = SimpleNamespace(_connected=True)
    window._last_frame_ready_bars = raw_bars(1024)
    window._history_window_identity = window._history_identity()
    window._update_history_window_label()
    assert window._analysis_bar_count() == 1023
    assert "1023" in window._history_window_label.text()
    assert "3000" in window._history_window_label.text()
    frame = window._build_chart_frame_from_bars(window._last_frame_ready_bars, include_forming=False)
    assert len(frame.bars) == 1023
    assert all(bar.closed for bar in frame.bars)
    assert ctx.settings.general.analysis_bar_count == 3000

    # A different symbol must never inherit the previous instrument's shortage.
    window._symbol_combo.setCurrentText("QQQ")
    assert window._analysis_bar_count() == 3000
    window._last_frame_ready_bars = raw_bars(3055)
    window._history_window_identity = window._history_identity()
    window._update_history_window_label()
    assert window._analysis_bar_count() == 3000
    assert "上限调整" not in window._history_window_label.text()


def test_desktop_strict_setting_keeps_requested_count(qtbot, tmp_path):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    ctx.settings.general.auto_history_limit = False
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window._stop_refresh_loop()
    window._last_frame_ready_bars = raw_bars(1024)
    window._history_window_identity = window._history_identity()
    window._update_history_window_label()
    assert window._analysis_bar_count() == 3000
    assert "当前仅" in window._history_window_label.text()


def test_first_background_fetch_submits_the_resolved_count(qtbot, tmp_path, monkeypatch):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    ctx.settings.general.auto_history_limit = True
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window._symbol_combo.blockSignals(True)
    window._tf_combo.blockSignals(True)
    window._symbol_combo.setCurrentText("RB0")
    window._tf_combo.setCurrentText("5m")
    bars = raw_bars(1024)
    ctx.data_source = SimpleNamespace(_connected=True, latest_snapshot=lambda _: bars)
    submit = MagicMock()
    monkeypatch.setattr(window, "_start_analysis_with_bars", submit)
    window._start_analysis_async_fetch("RB0", "5m", 3000)
    qtbot.waitUntil(lambda: submit.called, timeout=5000)
    assert submit.call_args.args[:3] == ("RB0", "5m", 1023)
    assert ctx.settings.general.analysis_bar_count == 3000
    window._analysis_in_progress = False


def test_wait_for_close_rechecks_available_window(qtbot, tmp_path, monkeypatch):
    ctx, _ = _make_ctx(tmp_path)
    ctx.settings.general.analysis_bar_count = 3000
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window._symbol_combo.blockSignals(True)
    window._tf_combo.blockSignals(True)
    window._symbol_combo.setCurrentText("RB0")
    window._tf_combo.setCurrentText("5m")
    bars = raw_bars(3055)
    window._pending_submit_after_close = True
    window._pending_submit_symbol = "RB0"
    window._pending_submit_timeframe = "5m"
    window._pending_submit_bar_count = 1023
    window._wait_forming_ts = bars[1].ts_open
    submit = MagicMock()
    monkeypatch.setattr(window, "_start_analysis", submit)
    window._check_pending_bar_close(bars)
    assert submit.call_args.args[:3] == ("RB0", "5m", 3000)
