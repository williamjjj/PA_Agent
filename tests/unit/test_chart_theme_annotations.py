"""Theme, per-pane grid and causally anchored annotation regressions."""
from dataclasses import replace

import pyqtgraph as pg
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QCheckBox, QColorDialog, QDialog, QLabel, QPushButton, QSpinBox

from pa_agent.data.base import KlineBar
from pa_agent.data.snapshot import take_snapshot_from_bars
from pa_agent.gui.chart_workspace import ChartWorkspace, MarketChartPane
from pa_agent.gui.theme import apply_theme, palette, theme_manager


def _frame(count=3000):
    newest = 1_790_000_000_000
    bars = [KlineBar(i + 1, newest - i * 300_000, 100 + i * .01, 102 + i * .01,
                     99 + i * .01, 101 + i * .01, 100 + i, closed=True) for i in range(count)]
    return take_snapshot_from_bars(bars, count, "QQQ", "5m")


def test_live_theme_preserves_chart_history_objects_and_inline_semantics(qtbot, qapp):
    apply_theme(qapp, "dark")
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    pane.chart.set_frame_now(_frame(), fit_view=True)
    label = QLabel("旧决策状态", pane)
    label.setStyleSheet("background:#21262d; color:#3fb950;")
    pane.show()
    qapp.processEvents()
    series = pane.chart._candle_series
    lines = dict(pane.chart._indicator_lines)
    count = len(pane.chart.scene().items())
    for mode in ("light", "dark", "light"):
        apply_theme(qapp, mode)
        qapp.processEvents()
        assert len(series.bars) == 3000
        assert len(series._blocks) == 24
        assert pane.chart._candle_series is series
        assert pane.chart._indicator_lines == lines
        assert len(pane.chart.scene().items()) == count
        assert pane.chart.backgroundBrush().color() == QColor(palette()["canvas"])
        assert pane._panels["VOL"]._positive.opts["brush"] == palette()["up"]
    assert "#087f63" in label.styleSheet()
    light_canvas = QLabel("当前主题色", pane)
    light_canvas.setStyleSheet(f"background:{palette()['canvas']};")
    assert "#ffffff" in light_canvas.styleSheet()
    # Legacy components can replace their inline styles after the theme changes.
    label.setStyleSheet("color:#f85149;")
    assert "#c1364a" in label.styleSheet()
    apply_theme(qapp, "dark")
    assert "#f85149" in label.styleSheet()


def test_system_scheme_events_follow_only_when_selected(qapp):
    manager = theme_manager(qapp)
    original_scheme = manager._system_scheme
    try:
        manager._system_changed(Qt.ColorScheme.Dark)
        apply_theme(qapp, "system")
        assert manager.mode == "system" and manager.resolved_mode == "dark"
        manager._system_changed(Qt.ColorScheme.Light)
        assert manager.resolved_mode == "light"
        apply_theme(qapp, "dark")
        manager._system_changed(Qt.ColorScheme.Light)
        assert manager.resolved_mode == "dark"
    finally:
        manager._system_changed(original_scheme)
        apply_theme(qapp, "dark")


def test_per_pane_grid_survives_layout_preferences_and_applies_to_indicators(qtbot):
    workspace = ChartWorkspace()
    qtbot.addWidget(workspace)
    workspace.set_layout("2x2")
    grid = {"horizontal": False, "vertical": True, "color": "#789abc", "opacity": .61}
    workspace.panes[1].set_grid_settings(grid)
    saved = workspace.preferences()
    restored = ChartWorkspace()
    qtbot.addWidget(restored)
    restored.restore_preferences(saved)
    pane = restored.panes[1]
    assert pane.preferences()["grid"] == grid
    assert restored.primary_pane.preferences()["grid"] != grid
    for plot in (pane.chart, pane._panels["VOL"].plot):
        assert plot.getAxis("left").grid is False
        assert plot.getAxis("top").grid == round(.61 * 255)
        assert plot.getAxis("top").tickPen().color().name() == "#789abc"
        assert plot.getAxis("left").tickPen().color().name() == "#789abc"


def test_forecast_no_order_and_order_advice_keep_original_anchor(qtbot):
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    frame = _frame(200)
    pane.chart.set_frame_now(frame)
    anchor = frame.bars[0].ts_open
    pane.chart.set_decision({"order_type": "不下单", "next_bar_prediction": {"direction": "bullish"},
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 301_000})
    labels = [item for item in pane.chart._direction_items if isinstance(item, pg.TextItem)]
    assert any("下根看涨" in label.toPlainText() and "距预计收盘 4分59秒" in label.toPlainText()
               and "待行情核验" in label.toPlainText() and "已过期" not in label.toPlainText()
               and "不下单 · 未执行" in label.toPlainText() for label in labels)
    assert not pane.chart._overlay._items
    pane.chart.set_decision({"order_type": "不下单", "next_bar_prediction": {"direction": "bullish"},
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 601_000})
    assert any(isinstance(item, pg.TextItem) and "超出预计收盘 0分01秒" in item.toPlainText()
               and "待行情核验" in item.toPlainText() and "已过期" not in item.toPlainText()
               for item in pane.chart._direction_items)
    pane.chart.set_decision({"order_type": "不下单", "next_bar_prediction": {"direction": "bullish"},
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 301_000})
    new_bar = replace(frame.bars[0], ts_open=anchor + 300_000)
    next_frame = take_snapshot_from_bars([new_bar, *frame.bars], 201, frame.symbol, frame.timeframe)
    pane.chart.set_frame_now(next_frame)
    assert all(item.pos().x() == 199 for item in pane.chart._direction_items)
    assert any(isinstance(item, pg.TextItem) and "距目标收盘 4分59秒" in item.toPlainText()
               for item in pane.chart._direction_items)
    assert not any(isinstance(item, pg.TextItem) and "已过期" in item.toPlainText()
                   for item in pane.chart._direction_items)
    pane.chart.set_decision({"order_type": "不下单", "next_bar_prediction": {"direction": "bullish"},
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 601_000})
    assert any(isinstance(item, pg.TextItem) and "已过期" in item.toPlainText()
               for item in pane.chart._direction_items)
    # A session gap moves the actual next candle; estimated clock lateness alone
    # must not become an expired forecast before that real candle is observed.
    gap_bar = replace(frame.bars[0], ts_open=anchor + 600_000)
    gap_frame = take_snapshot_from_bars([gap_bar, *frame.bars], 201, frame.symbol, frame.timeframe)
    pane.chart.set_frame_now(gap_frame)
    assert not any(isinstance(item, pg.TextItem) and "已过期" in item.toPlainText()
                   for item in pane.chart._direction_items)
    pane.chart.set_decision({"order_type": "不下单", "next_bar_prediction": {"direction": "bullish"},
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 301_000,
                             "chart_prediction_status": "expired"})
    assert any(isinstance(item, pg.TextItem) and "已过期" in item.toPlainText()
               for item in pane.chart._direction_items)
    pane.chart.set_decision({"order_type": "限价单", "order_direction": "做空", "entry_price": 101,
                             "take_profit_price": 98, "stop_loss_price": 103,
                             "chart_anchor_ts": anchor, "chart_issued_at_ms": anchor + 299_000})
    assert any(isinstance(item, pg.TextItem) and "做空建议 · 未执行" in item.toPlainText()
               for item in pane.chart._direction_items)
    assert len(pane.chart._overlay._items) == 6
    pane.chart.set_annotation_settings({"orders": False, "forecast": False})
    assert not pane.chart._direction_items and not pane.chart._overlay._items


def test_result_flow_and_explicit_tree_brushes_switch_without_idle_animation(qtbot, qapp):
    from pa_agent.gui.decision_flow_viz import DecisionFlowVizPanel, _TerminalNode
    from pa_agent.gui.decision_tree_panel import DecisionTreePanel

    flow = DecisionFlowVizPanel()
    tree = DecisionTreePanel()
    qtbot.addWidget(flow)
    qtbot.addWidget(tree)
    payload = {"decision_trace": [{"node_id": "9.0", "question": "信号是否清晰？", "answer": "否"}],
               "terminal": {"node_id": "9.0P", "outcome": "wait", "label": "等待下一个信号"}}
    flow.set_trace(**payload)
    tree.set_trace(**payload)
    for mode in ("light", "dark"):
        apply_theme(qapp, mode)
        assert not hasattr(flow, "_fx_timer")
        assert not flow._play_timer.isActive()
        assert flow._view.backgroundBrush().color() == QColor(palette()["canvas"])
        terminal = next(item for item in flow._scene.items() if isinstance(item, _TerminalNode))
        assert terminal._color.name() == palette()["accent"]
        assert tree._path_table.item(0, 0).background().color() == QColor(palette()["canvas"])
        assert tree._path_table.item(0, 3).foreground().color() == QColor(palette()["down"])
        assert flow._last_trace_kw["terminal"] == payload["terminal"]


def test_grid_dialog_preview_cancel_and_save(qtbot, qapp, monkeypatch):
    pane = MarketChartPane()
    qtbot.addWidget(pane)
    original = pane.preferences()["grid"]
    saved = []
    pane.preferences_changed.connect(lambda: saved.append(pane.preferences()["grid"]))
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor("#2466ab"))

    def edit(accept):
        dialog = qapp.activeModalWidget()
        assert isinstance(dialog, QDialog)
        dialog.findChild(QSpinBox).setValue(40)
        dialog.findChildren(QCheckBox)[1].setChecked(False)
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "跟随主题").click()
        assert pane.chart._grid_settings["opacity"] == .4
        assert pane.chart.getAxis("left").tickPen().color().name() == "#2466ab"
        dialog.accept() if accept else dialog.reject()

    QTimer.singleShot(0, lambda: edit(False))
    pane._edit_grid()
    assert pane.preferences()["grid"] == original and saved == []
    QTimer.singleShot(0, lambda: edit(True))
    pane._edit_grid()
    assert saved == [{"horizontal": True, "vertical": False, "color": "#2466ab", "opacity": .4}]
