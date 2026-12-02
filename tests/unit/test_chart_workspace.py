"""Working chart interactions and asynchronous multi-timeframe lifecycle."""
import math
import threading
import time

import numpy as np
from PyQt6.QtGui import QFontMetricsF

from pa_agent.config.settings import Settings
from pa_agent.data.base import KlineBar
from pa_agent.data.snapshot import take_snapshot_from_bars
from pa_agent.gui.chart_widget import CandleTimeAxis
from pa_agent.gui.chart_workspace import ChartWorkspace, IndicatorValueAxis, MarketChartPane


def _bars(count=200, timeframe="5m"):
    from pa_agent.data.bar_close_wait import timeframe_to_seconds
    step = timeframe_to_seconds(timeframe) * 1000
    latest = int(time.time() * 1000) - step * 2
    return [KlineBar(i+1, latest-i*step, 100+i*.02, 102+i*.02, 99+i*.02,
                     101+i*.02, 100+i, closed=True) for i in range(count)]


def _frame(count=200, symbol="QQQ", timeframe="5m"):
    return take_snapshot_from_bars(_bars(count, timeframe), count, symbol, timeframe)


def test_indicator_overlays_and_macd_bars_are_finite(qtbot):
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    pane.chart.set_frame_now(_frame(), fit_view=True)
    assert "ema20" in pane.chart._indicator_lines
    macd = pane._panels["MACD"]
    for item in (macd._positive, macd._negative):
        assert np.isfinite(item.opts["height"]).all()
        bounds = item.boundingRect()
        assert all(math.isfinite(v) for v in (bounds.x(), bounds.y(), bounds.width(), bounds.height()))
    assert "EMA20" in pane._readout.text()
    assert ":" in pane.chart._time_axis.tickStrings([0, 50, 199], 1, 50)[-1]
    assert pane.chart._last_price_line.label.toPlainText() == f"{pane._frame.bars[0].close:.6g}"
    assert pane.chart.getAxis("left").width() == macd.plot.getAxis("left").width()


def test_overlay_period_changes_reuse_only_selected_lines(qtbot):
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    frame = _frame()
    pane.chart.set_frame_now(frame)
    for period in range(5, 30):
        pane.restore_preferences({"overlays": ["MA"], "parameters": {"ma_periods": [period]}})
        assert list(pane.chart._indicator_lines) == [f"ma{period}"]
    pane.chart.add_horizontal_reference()
    pane.chart.add_trend_reference()
    assert len(pane.chart._drawings) == 2
    pane.chart.clear_drawings()
    assert not pane.chart._drawings


def test_partial_preferences_keep_the_same_ema_defaults(qtbot):
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    pane.chart.set_frame_now(_frame())
    before = set(pane.chart._indicator_lines)
    pane.restore_preferences({"overlays": ["EMA"], "parameters": {"rsi_period": 21}})
    assert set(pane.chart._indicator_lines) == before == {"ema12", "ema20", "ema60"}


def test_compact_time_axis_labels_have_measured_horizontal_gaps(qapp):
    axis = CandleTimeAxis()
    axis.compact = True
    axis.set_frame(_frame(3000, timeframe="1h"))
    metrics = QFontMetricsF(axis.style.get("tickFont") or axis.font())
    for width in (260, 370, 700):
        levels = axis.tickValues(2880, 3000, width)
        assert len(levels) == 1
        step, ticks = levels[0]
        labels = axis.tickStrings(ticks, 1, step)
        boxes = [(width * (tick - 2880) / 120 - metrics.horizontalAdvance(label) / 2,
                  width * (tick - 2880) / 120 + metrics.horizontalAdvance(label) / 2)
                 for tick, label in zip(ticks, labels) if label]
        assert boxes
        assert any("/" in label and ":" in label for label in labels)
        assert all(right + 6 <= next_left for (_, right), (next_left, _) in zip(boxes, boxes[1:]))


def test_shallow_volume_axis_labels_have_measured_vertical_gaps(qapp):
    axis = IndicatorValueAxis(volume=True)
    line_height = QFontMetricsF(axis.style.get("tickFont") or axis.font()).height()
    for height in (18, 30, 48, 90):
        levels = axis.tickValues(0, 600000, height)
        assert len(levels) == 1
        step, ticks = levels[0]
        assert ticks
        assert all((b-a) / 600000 * height >= line_height + 6 for a, b in zip(ticks, ticks[1:]))
        assert all(len(label) <= 5 for label in axis.tickStrings(ticks, 1, step))
    assert axis.tickStrings([200000, 400000, 2000000], 1, 200000) == ["200K", "400K", "2M"]


def test_layout_and_preferences_keep_auxiliary_state_in_single_mode(qtbot):
    workspace = ChartWorkspace()
    qtbot.addWidget(workspace)
    requests = []
    workspace.request_data.connect(lambda: requests.append(True))
    workspace.set_layout("2x2")
    assert len(workspace.panes) == 4 and requests
    workspace.panes[1].timeframe_combo.setCurrentText("30m")
    state = workspace.preferences()
    state["layout"] = "single"
    fresh = ChartWorkspace()
    qtbot.addWidget(fresh)
    fresh.restore_preferences(state)
    assert len(fresh.preferences()["panes"]) == 4
    fresh.set_layout("2x2")
    assert fresh.panes[1].timeframe_combo.currentText() == "30m"


def test_multi_period_reads_are_independent_and_never_exceed_two(qtbot, monkeypatch):
    from pa_agent.data import factory

    lock = threading.Lock()
    observations = {"active": 0, "peak": 0, "calls": []}

    class Source:
        def connect(self):
            pass

        def subscribe(self, symbol, timeframe):
            self.symbol, self.timeframe = symbol, timeframe

        def latest_snapshot(self, count):
            with lock:
                observations["active"] += 1
                observations["peak"] = max(observations["peak"], observations["active"])
                observations["calls"].append((self.symbol, self.timeframe))
            time.sleep(.05)
            with lock:
                observations["active"] -= 1
            return _bars(count, self.timeframe)

        def disconnect(self):
            pass

    monkeypatch.setattr(factory, "create_data_source", lambda *_: Source())
    workspace = ChartWorkspace()
    qtbot.addWidget(workspace)
    workspace.request_context("test", Settings(), "QQQ", "5m", "NASDAQ", 100)
    workspace.set_layout("2x2")
    qtbot.waitUntil(lambda: not workspace._workers and not workspace._pending, timeout=5000)
    assert observations["peak"] == 2
    assert {tf for _, tf in observations["calls"]} == {"15m", "1h", "1d"}
    assert [p.chart.displayed_frame().timeframe for p in workspace.panes[1:]] == ["15m", "1h", "1d"]
    assert all(len(p.chart.displayed_frame().bars) == 100 for p in workspace.panes[1:])
    before = len(observations["calls"])
    workspace.request_context("test", Settings(), "QQQ", "5m", "NASDAQ", 100)
    qtbot.wait(100)
    assert len(observations["calls"]) == before


def test_changed_context_discards_old_requests_and_cancel_stops_queue(qtbot, monkeypatch):
    from pa_agent.data import factory

    class Source:
        def connect(self):
            pass

        def subscribe(self, symbol, timeframe):
            self.symbol, self.timeframe = symbol, timeframe

        def latest_snapshot(self, count):
            time.sleep(.07)
            return _bars(count, self.timeframe)

        def disconnect(self):
            pass

    monkeypatch.setattr(factory, "create_data_source", lambda *_: Source())
    workspace = ChartWorkspace()
    qtbot.addWidget(workspace)
    workspace.request_context("test", Settings(), "OLD", "5m", "NASDAQ", 80)
    workspace.set_layout("2x2")
    workspace.request_context("test", Settings(), "NEW", "5m", "NASDAQ", 80)
    qtbot.waitUntil(lambda: not workspace._workers and not workspace._pending, timeout=5000)
    assert all(p.chart.displayed_frame().symbol == "NEW" for p in workspace.panes[1:])
    workspace.refresh_comparisons()
    workspace.set_layout("single")
    qtbot.waitUntil(lambda: not workspace._workers, timeout=5000)
    assert not workspace._pending
