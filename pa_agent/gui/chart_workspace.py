"""Native chart workbench with indicators and bounded multi-timeframe readers."""
from __future__ import annotations

from datetime import datetime
from html import escape
import math
import threading

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetricsF
from PyQt6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QPushButton, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from pa_agent.gui.chart_widget import CandleTimeAxis, ChartWidget
from pa_agent.gui.theme import palette, semantic_color, theme_manager
from pa_agent.gui.theme.palette import apply_plot_palette, normalize_grid
from pa_agent.gui.worker_lifetime import retire_worker
from pa_agent.indicators.chart import DEFAULT_CHART_PARAMETERS, compute_chart_indicators

_COLORS = ("#f4b45f", "#76b5fa", "#b6a0ed", "#26c49a", "#ef6172", "#d6cb8c", "#85cfd5", "#dba2bd")
_PANELS = {"VOL": "成交量", "MACD": "MACD", "RSI": "RSI", "KDJ": "KDJ", "ATR": "ATR"}
_PANE_PARAMETERS = {**DEFAULT_CHART_PARAMETERS, "ema_periods": (12, 20, 60)}


class IndicatorValueAxis(pg.AxisItem):
    """Keep indicator tick labels legible even in a shallow multi-chart pane."""

    def __init__(self, *, volume=False):
        super().__init__(orientation="left")
        self.volume = volume
        self.enableAutoSIPrefix(False)
        self.setStyle(maxTickLevel=0, maxTextLevel=0)

    def tickValues(self, minVal, maxVal, size):
        if size <= 0 or maxVal <= minVal:
            return []
        metrics = QFontMetricsF(self.style.get("tickFont") or self.font())
        minimum_spacing = metrics.height() + 8
        count = max(1, min(6, int(size / minimum_spacing)))
        span = maxVal - minVal
        if count == 1:
            return [(span, [(minVal + maxVal) / 2])]
        target = span / count
        magnitude = 10 ** math.floor(math.log10(target))
        step = next(factor * magnitude for factor in (1, 2, 5, 10) if factor * magnitude >= target)
        edge = span * (metrics.height() / 2 + 3) / size
        first = math.ceil((minVal + edge) / step) * step
        values = np.arange(first, maxVal - edge + step * 1e-6, step).tolist()
        if not values:
            values = [(minVal + maxVal) / 2]
        return [(step, values)]

    def tickStrings(self, values, scale, spacing):
        labels = []
        for value in values:
            if self.volume and abs(value) >= 1_000_000:
                labels.append(f"{value / 1_000_000:.3g}M")
            elif self.volume and abs(value) >= 1000:
                labels.append(f"{value / 1000:.3g}K")
            else:
                labels.append(f"{value:.5g}")
        return labels


def _number(value):
    if not math.isfinite(float(value)):
        return "—"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    return f"{value:,.6g}"


class IndicatorPlot(QWidget):
    cursor_moved = pyqtSignal(int)

    def __init__(self, kind, primary, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._values = {}
        self._frame = None
        self._grid_settings = dict(primary._grid_settings)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._legend = QLabel(_PANELS[kind])
        self._legend.setObjectName("chartIndicatorLegend")
        root.addWidget(self._legend)
        self._axis = CandleTimeAxis()
        self._axis.compact = True
        self._axis.setHeight(26)
        self.plot = pg.PlotWidget(axisItems={"bottom": self._axis,
                                           "left": IndicatorValueAxis(volume=kind == "VOL")})
        self.plot.setBackground("#101318")
        self.plot.showGrid(x=True, y=True, alpha=.10)
        self.plot.getPlotItem().hideButtons()
        self.plot.setMenuEnabled(False)
        self.plot.setXLink(primary)
        self.plot.getViewBox().setMouseEnabled(x=True, y=False)
        for name in ("left", "bottom"):
            self.plot.getAxis(name).setTextPen("#9caabd")
            self.plot.getAxis(name).setPen("#242c38")
        self.plot.getAxis("left").setWidth(65)
        self.plot.setMinimumHeight(48)
        root.addWidget(self.plot, 1)
        self._lines = {}
        self._positive = pg.BarGraphItem(x=[], height=[], width=.65, brush="#26c49a", pen=None)
        self._negative = pg.BarGraphItem(x=[], height=[], width=.65, brush="#ef6172", pen=None)
        if kind in {"VOL", "MACD"}:
            self.plot.addItem(self._positive)
            self.plot.addItem(self._negative)
        self._cursor = pg.InfiniteLine(angle=90, movable=False,
            pen=pg.mkPen("#657286", style=Qt.PenStyle.DashLine))
        self.plot.addItem(self._cursor, ignoreBounds=True)
        self._cursor.hide()
        self._reference_lines = []
        if kind in {"RSI", "KDJ"}:
            for level in ((30, 70) if kind == "RSI" else (20, 80)):
                line = pg.InfiniteLine(pos=level, angle=0,
                    pen=pg.mkPen("#465163", style=Qt.PenStyle.DotLine))
                self.plot.addItem(line)
                self._reference_lines.append(line)
        self._mouse = pg.SignalProxy(self.plot.scene().sigMouseMoved, rateLimit=30, slot=self._mouse_move)
        primary.getViewBox().sigXRangeChanged.connect(self.fit_visible)
        theme_manager().changed.connect(self.apply_theme)
        self.apply_theme()

    def apply_theme(self, _mode=None):
        colors = palette()
        apply_plot_palette(self.plot, self._grid_settings)
        self._positive.setOpts(brush=colors["up"])
        self._negative.setOpts(brush=colors["down"])
        self._cursor.setPen(pg.mkPen(colors["grid"], style=Qt.PenStyle.DashLine))
        for index, line in enumerate(self._lines.values()):
            line.setPen(pg.mkPen(semantic_color(_COLORS[index % len(_COLORS)]), width=1.2))
        for line in self._reference_lines:
            line.setPen(pg.mkPen(semantic_color("#465163"), style=Qt.PenStyle.DotLine))

    def set_grid_settings(self, settings):
        self._grid_settings = normalize_grid(settings)
        apply_plot_palette(self.plot, self._grid_settings)

    def _mouse_move(self, event):
        if self._frame is None or not self.isVisible():
            return
        view = self.plot.getViewBox()
        if view.sceneBoundingRect().contains(event[0]):
            position = view.mapSceneToView(event[0])
            index = max(0, min(len(self._frame.bars) - 1, int(round(position.x()))))
            self.cursor_moved.emit(index)

    def set_values(self, frame, values):
        self._frame = frame
        self._axis.set_frame(frame)
        definitions = {
            "VOL": [("volume_ma5", "MA5"), ("volume_ma10", "MA10")],
            "MACD": [("macd_dif", "DIF"), ("macd_dea", "DEA")],
            "RSI": [("rsi", "RSI")],
            "KDJ": [("k", "K"), ("d", "D"), ("j", "J")],
            "ATR": [("atr", "ATR")],
        }[self.kind]
        self._values = {label: values[key] for key, label in definitions}
        x = np.arange(len(frame.bars))
        for index, (label, data) in enumerate(self._values.items()):
            if label not in self._lines:
                self._lines[label] = self.plot.plot(pen=pg.mkPen(semantic_color(_COLORS[index]), width=1.2), connect="finite")
            self._lines[label].setData(x, data, connect="finite")
        if self.kind in {"VOL", "MACD"}:
            heights = values["volume"] if self.kind == "VOL" else values["macd_hist"]
            positive = (np.array([b.close >= b.open for b in reversed(frame.bars)])
                        if self.kind == "VOL" else heights >= 0)
            finite = np.isfinite(heights)
            self._positive.setOpts(x=x[finite & positive], height=heights[finite & positive])
            self._negative.setOpts(x=x[finite & ~positive], height=heights[finite & ~positive])
            self._values["VOL" if self.kind == "VOL" else "柱"] = heights
        self.inspect(len(frame.bars) - 1, cursor=False)
        self.fit_visible()

    def inspect(self, index, *, cursor=True):
        if self._frame is None:
            return
        index = max(0, min(len(self._frame.bars)-1, index))
        self._legend.setText("  ".join([_PANELS[self.kind]] +
            [f"{name} {_number(values[index])}" for name, values in self._values.items()]))
        if cursor:
            self._cursor.setPos(index)
            self._cursor.show()

    def fit_visible(self, *_):
        if not self._values or self._frame is None:
            return
        left, right = self.plot.getViewBox().viewRange()[0]
        first, last = max(0, math.floor(left)), min(len(self._frame.bars), math.ceil(right)+1)
        finite = [array[first:last][np.isfinite(array[first:last])] for array in self._values.values()]
        finite = [array for array in finite if len(array)]
        if not finite:
            return
        low = min(float(array.min()) for array in finite)
        high = max(float(array.max()) for array in finite)
        if self.kind == "VOL":
            low = 0
        elif self.kind == "RSI":
            low, high = 0, 100
        elif self.kind == "KDJ":
            low, high = min(low, 0), max(high, 100)
        elif self.kind == "MACD":
            low, high = min(low, 0), max(high, 0)
        padding = max((high-low)*.08, 1e-8)
        self.plot.setYRange(low-padding, high+padding, padding=0)

    def clear(self):
        self._frame = None
        self._values = {}
        self._legend.setText(_PANELS[self.kind])
        for line in self._lines.values():
            line.setData([], [])
        self._positive.setOpts(x=[], height=[])
        self._negative.setOpts(x=[], height=[])
        self._cursor.hide()


class MarketChartPane(QWidget):
    preferences_changed = pyqtSignal()
    timeframe_changed = pyqtSignal(str)
    cursor_timestamp = pyqtSignal(float)

    def __init__(self, timeframe=None, parent=None):
        super().__init__(parent)
        self.setObjectName("marketChartPane")
        self._compact = False
        self._frame = None
        self._values = {}
        self._parameters = dict(_PANE_PARAMETERS)
        self._overlays = ["EMA"]
        self._selected_panels = ["VOL", "MACD"]
        self._panels = {}
        self._grid_settings = normalize_grid()
        self._inspection_index = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        top = QWidget()
        top.setObjectName("chartPaneHeader")
        row = QHBoxLayout(top)
        row.setContentsMargins(10, 4, 8, 4)
        row.setSpacing(8)
        self._title = QLabel("等待行情")
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setObjectName("chartPaneTitle")
        row.addWidget(self._title)
        self.timeframe_combo = None
        if timeframe is not None:
            self.timeframe_combo = QComboBox()
            self.timeframe_combo.addItems(["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d", "1w"])
            self.timeframe_combo.setCurrentText(timeframe)
            self.timeframe_combo.setMaximumWidth(78)
            self.timeframe_combo.setAccessibleName("辅助图表周期")
            self.timeframe_combo.currentTextChanged.connect(self.timeframe_changed)
            row.addWidget(self.timeframe_combo)
        row.addStretch(1)
        self._meta = QLabel("未获取")
        self._meta.setObjectName("chartPaneMeta")
        row.addWidget(self._meta)
        root.addWidget(top)

        tools = QWidget()
        tools.setObjectName("chartPaneTools")
        controls = QHBoxLayout(tools)
        controls.setContentsMargins(8, 2, 8, 2)
        controls.setSpacing(6)
        self._overlay_button = QToolButton()
        self._overlay_button.setText("主图指标")
        self._overlay_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._overlay_menu = QMenu(self)
        self._overlay_actions = {}
        for key, title in (("MA", "MA 均线"), ("EMA", "EMA 指数均线"),
                           ("BOLL", "BOLL 布林带"), ("VWAP", "VWAP 当前窗口累计")):
            action = self._overlay_menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in self._overlays)
            action.toggled.connect(lambda checked, name=key: self._toggle_overlay(name, checked))
            self._overlay_actions[key] = action
        self._overlay_menu.addSeparator()
        self._overlay_menu.addAction("指标参数…", self._edit_parameters)
        self._overlay_button.setMenu(self._overlay_menu)
        controls.addWidget(self._overlay_button)
        self._panel_button = QToolButton()
        self._panel_button.setText("副图指标")
        self._panel_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._panel_button.setToolTip("单图显示最多两个副图，多图显示首个；切回单图保留选择")
        menu = QMenu(self)
        self._panel_actions = {}
        for key, title in _PANELS.items():
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in self._selected_panels)
            action.toggled.connect(lambda checked, name=key: self._toggle_panel(name, checked))
            self._panel_actions[key] = action
        self._panel_button.setMenu(menu)
        controls.addWidget(self._panel_button)
        controls.addStretch(1)
        tool = QToolButton()
        tool.setText("图表工具")
        tool.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        menu.addAction("放大时间轴 (+)", lambda: self.chart.zoom_time(.75))
        menu.addAction("缩小时间轴 (-)", lambda: self.chart.zoom_time(1.33))
        menu.addAction("重置视图 (Home)", lambda: self.chart.fit_view())
        menu.addAction("回到最新 (End)", lambda: self.chart.go_latest())
        menu.addAction("适配可见价格", lambda: self.chart.fit_visible_price())
        menu.addSeparator()
        cursor = menu.addAction("十字光标")
        cursor.setCheckable(True)
        cursor.setChecked(True)
        cursor.toggled.connect(lambda checked: self.chart.set_crosshair_enabled(checked))
        self._sequence_action = menu.addAction("显示 K 线序号")
        self._sequence_action.setCheckable(True)
        self._sequence_action.toggled.connect(self._sequence_changed)
        menu.addAction("网格外观…", self._edit_grid)
        self._annotation_actions = {}
        for key, title in (("forecast", "显示预测方向"), ("orders", "显示交易建议与价位")):
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(self._annotation_changed)
            self._annotation_actions[key] = action
        menu.addSeparator()
        menu.addAction("添加可拖动水平线", lambda: self.chart.add_horizontal_reference())
        menu.addAction("添加可拖动趋势线", lambda: self.chart.add_trend_reference())
        menu.addAction("清除手动画线", lambda: self.chart.clear_drawings())
        menu.addSeparator()
        menu.addAction("导出此图与指标为 PNG…", self._export_png)
        tool.setMenu(menu)
        controls.addWidget(tool)
        root.addWidget(tools)

        self._readout = QLabel("获取行情后显示 OHLC、成交量与指标")
        self._readout.setObjectName("chartReadout")
        self._readout.setWordWrap(True)
        self._readout.setTextFormat(Qt.TextFormat.RichText)
        self._readout.setMinimumHeight(32)
        root.addWidget(self._readout)
        self._plots = QSplitter(Qt.Orientation.Vertical)
        self._plots.setChildrenCollapsible(False)
        self._plots.setHandleWidth(3)
        self.chart = ChartWidget()
        self.chart.setMinimumHeight(80)
        self._plots.addWidget(self.chart)
        root.addWidget(self._plots, 1)
        self.chart.frame_rendered.connect(self._apply_frame)
        self.chart.frame_cleared.connect(self._clear)
        self.chart.cursor_changed.connect(self._cursor)
        self.chart.getViewBox().sigResized.connect(self._sync_price_axes)
        self._sync_panels()
        theme_manager().changed.connect(self.apply_theme)

    def apply_theme(self, _mode=None):
        self._render_indicators()
        if self._frame is not None:
            self._read_bar(self._inspection_index if self._inspection_index is not None else len(self._frame.bars) - 1)

    def _annotation_changed(self, _enabled):
        self.chart.set_annotation_settings({key: action.isChecked() for key, action in self._annotation_actions.items()})
        self.preferences_changed.emit()

    def set_grid_settings(self, settings):
        self._grid_settings = normalize_grid(settings)
        self.chart.set_grid_settings(self._grid_settings)
        for panel in self._panels.values():
            panel.set_grid_settings(self._grid_settings)

    def _edit_grid(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("此图网格外观")
        form = QFormLayout(dialog)
        horizontal = QCheckBox("显示水平价格线")
        vertical = QCheckBox("显示垂直时间线")
        horizontal.setChecked(self._grid_settings["horizontal"])
        vertical.setChecked(self._grid_settings["vertical"])
        opacity = QSpinBox()
        opacity.setRange(0, 100)
        opacity.setSuffix(" %")
        opacity.setValue(round(self._grid_settings["opacity"] * 100))
        color = QPushButton(self._grid_settings["color"] or "跟随主题")
        selected_color = [self._grid_settings["color"]]
        original = dict(self._grid_settings)
        form.addRow(horizontal)
        form.addRow(vertical)
        form.addRow("不透明度", opacity)
        form.addRow("颜色", color)
        reset = QPushButton("恢复主题默认")
        form.addRow(reset)

        def preview():
            self.set_grid_settings({"horizontal": horizontal.isChecked(), "vertical": vertical.isChecked(),
                                    "opacity": opacity.value() / 100, "color": selected_color[0]})

        def choose_color():
            chosen = QColorDialog.getColor(QColor(selected_color[0] or palette()["grid"]), dialog, "网格颜色")
            if chosen.isValid():
                selected_color[0] = chosen.name()
                color.setText(chosen.name())
                preview()

        def defaults():
            selected_color[0] = ""
            color.setText("跟随主题")
            horizontal.setChecked(True)
            vertical.setChecked(True)
            opacity.setValue(22)
            preview()

        horizontal.toggled.connect(preview)
        vertical.toggled.connect(preview)
        opacity.valueChanged.connect(preview)
        color.clicked.connect(choose_color)
        reset.clicked.connect(defaults)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.preferences_changed.emit()
        else:
            self.set_grid_settings(original)

    def _sync_price_axes(self):
        width = self.chart.getPlotItem().getAxis("left").width()
        for panel in self._panels.values():
            axis = panel.plot.getPlotItem().getAxis("left")
            if abs(axis.width() - width) > .5:
                axis.setWidth(width)

    def _sequence_changed(self, enabled):
        self.chart.set_sequence_labels_visible(enabled)
        self.preferences_changed.emit()

    def _toggle_overlay(self, name, enabled):
        self._overlays = [item for item in self._overlays if item != name]
        if enabled:
            self._overlays.append(name)
        self._render_indicators()
        self.preferences_changed.emit()

    def _toggle_panel(self, name, enabled):
        self._selected_panels = [item for item in self._selected_panels if item != name]
        if enabled:
            self._selected_panels.append(name)
        self._selected_panels = self._selected_panels[-2:]
        for key, action in self._panel_actions.items():
            action.blockSignals(True)
            action.setChecked(key in self._selected_panels)
            action.blockSignals(False)
        self._sync_panels()
        self._render_indicators()
        self.preferences_changed.emit()

    def set_compact(self, compact):
        self._compact = compact
        self._readout.setMinimumHeight(24 if compact else 36)
        self._readout.setWordWrap(not compact)
        self._sync_panels()
        if self._frame is not None:
            self._read_bar(len(self._frame.bars)-1)

    def _sync_panels(self):
        selected = self._selected_panels[:1] if self._compact else self._selected_panels
        for key in selected:
            if key not in self._panels:
                panel = self._panels[key] = IndicatorPlot(key, self.chart)
                panel.cursor_moved.connect(self._sub_cursor)
                self._plots.addWidget(panel)
            self._panels[key].show()
        for key, panel in self._panels.items():
            panel.setVisible(key in selected)
            panel.setMinimumHeight(72 if self._compact else 96)
            panel.plot.showAxis("bottom", key == (selected[-1] if selected else None))
        self.chart.showAxis("bottom", not selected)
        self._panel_button.setText(" / ".join(selected) or "副图指标")
        self._plots.setSizes([480] + [95 if key in selected else 0 for key in self._panels])

    def _apply_frame(self, frame):
        self._frame = frame
        self._title.setText(f"{frame.symbol} · {frame.timeframe}")
        closed = sum(bar.closed for bar in frame.bars)
        stamp = datetime.fromtimestamp(frame.snapshot_ts_local_ms / 1000).strftime("%H:%M:%S")
        self._meta.setText(f"{closed} 根 · {stamp}")
        self._values = compute_chart_indicators(frame, self._parameters)
        self._render_indicators()
        self._read_bar(len(frame.bars)-1)

    def _render_indicators(self):
        if self._frame is None or not self._values:
            return
        lines = {}
        keys = []
        if "MA" in self._overlays:
            keys += [f"ma{p}" for p in self._parameters["ma_periods"]]
        if "EMA" in self._overlays:
            keys += [f"ema{p}" for p in self._parameters["ema_periods"]]
        if "BOLL" in self._overlays:
            keys += ["boll_mid", "boll_upper", "boll_lower"]
        if "VWAP" in self._overlays:
            keys += ["vwap"]
        for index, key in enumerate(keys):
            lines[key] = (self._values[key], _COLORS[index % len(_COLORS)])
        self.chart.set_ema20_visible(False)
        self.chart.set_indicator_lines(lines)
        self._overlay_button.setText(" / ".join(self._overlays) or "主图指标")
        selected = self._selected_panels[:1] if self._compact else self._selected_panels
        self._panel_button.setText(" / ".join(selected) or "副图指标")
        for key in selected:
            self._panels[key].set_values(self._frame, self._values)

    def _read_bar(self, index):
        if self._frame is None or not self._frame.bars:
            return
        index = max(0, min(len(self._frame.bars)-1, index))
        self._inspection_index = index
        bar = self._frame.bars[len(self._frame.bars)-1-index]
        stamp = bar.ts_open / 1000 if bar.ts_open >= 100_000_000_000 else bar.ts_open
        when = datetime.fromtimestamp(stamp).strftime("%m/%d %H:%M")
        self._readout.setText(f"{when}   开 {_number(bar.open)}  高 {_number(bar.high)}  "
                             f"低 {_number(bar.low)}  收 {_number(bar.close)}  量 {_number(bar.volume)}")
        full_readout = self._readout.text()
        if self._compact:
            self._readout.setText(f"{when}  收 {_number(bar.close)}  量 {_number(bar.volume)}")
        indicator_text = [f"{name.upper()} {_number(values[index])}"
                          for name, values in self._values.items()
                          if name in self.chart._indicator_values]
        if not self._compact and indicator_text:
            self._readout.setText(full_readout + "<br>" + " &nbsp; ".join(
                f'<span style="color:{semantic_color(_COLORS[i % len(_COLORS)])}">{text}</span>'
                for i, text in enumerate(indicator_text[:6])) +
                (f" &nbsp; +{len(indicator_text)-6}（悬停查看）" if len(indicator_text) > 6 else ""))
        self._readout.setToolTip("\n".join([f"{self._frame.symbol} · {self._frame.timeframe} · 北京时间", full_readout, *indicator_text,
            "VWAP：当前加载窗口累计；成交量单位由来源定义；MACD 柱为 2×(DIF−DEA)。"]))
        for panel in self._panels.values():
            if panel.isVisible():
                panel.inspect(index)

    def _cursor(self, index, bar):
        self._read_bar(index)
        self.cursor_timestamp.emit(float(bar.ts_open))

    def _sub_cursor(self, index):
        if self._frame is None:
            return
        self.chart._crosshair_x.setPos(index)
        self.chart._crosshair_x.show()
        bar = self._frame.bars[len(self._frame.bars)-1-index]
        self._cursor(index, bar)

    def show_timestamp(self, timestamp):
        if self._frame is None:
            return
        stamps = self.chart._time_axis.timestamps
        if not len(stamps) or timestamp < stamps[0] or timestamp > stamps[-1] + 86400000:
            return
        index = min(len(stamps)-1, int(np.searchsorted(stamps, timestamp, side="right"))-1)
        self.chart._crosshair_x.setPos(index)
        self.chart._crosshair_x.show()
        self._read_bar(index)

    def _clear(self):
        self._frame = None
        self._values = {}
        self._title.setText("等待行情")
        self._meta.setText("未获取")
        self._readout.setText("获取行情后显示 OHLC、成交量与指标")
        for panel in self._panels.values():
            panel.clear()

    def set_loading(self, symbol, timeframe):
        self._title.setText(f"{symbol} · {timeframe}")
        self._meta.setText("读取中…")

    def set_error(self, text):
        stamp = (datetime.fromtimestamp(self._frame.snapshot_ts_local_ms / 1000).strftime("%H:%M:%S")
                 if self._frame is not None else None)
        self._meta.setText(f"失败 · 上次 {stamp}" if stamp else "读取失败")
        self._readout.setText(escape(str(text)))
        self._readout.setToolTip(str(text))

    def preferences(self):
        return {"overlays": list(self._overlays), "panels": list(self._selected_panels),
                "parameters": dict(self._parameters), "sequence_labels": self._sequence_action.isChecked(),
                "grid": dict(self._grid_settings),
                "annotations": {key: action.isChecked() for key, action in self._annotation_actions.items()}}

    def restore_preferences(self, value):
        self._overlays = [item for item in value.get("overlays", self._overlays) if item in self._overlay_actions]
        self._selected_panels = [item for item in value.get("panels", self._selected_panels) if item in _PANELS][-2:]
        parameters = {**_PANE_PARAMETERS, **value.get("parameters", {})}
        try:
            # The indicator layer validates ranges and period groups on use.
            if self._frame is not None:
                compute_chart_indicators(self._frame, parameters)
            self._parameters = parameters
        except (TypeError, ValueError):
            self._parameters = dict(_PANE_PARAMETERS)
        for key, action in self._overlay_actions.items():
            action.blockSignals(True)
            action.setChecked(key in self._overlays)
            action.blockSignals(False)
        for key, action in self._panel_actions.items():
            action.blockSignals(True)
            action.setChecked(key in self._selected_panels)
            action.blockSignals(False)
        self._sequence_action.blockSignals(True)
        self._sequence_action.setChecked(bool(value.get("sequence_labels", False)))
        self._sequence_action.blockSignals(False)
        self.chart.set_sequence_labels_visible(self._sequence_action.isChecked())
        self.set_grid_settings(value.get("grid", self._grid_settings))
        annotations = value.get("annotations", {})
        for key, action in self._annotation_actions.items():
            action.blockSignals(True)
            action.setChecked(bool(annotations.get(key, action.isChecked())))
            action.blockSignals(False)
        self.chart.set_annotation_settings({key: action.isChecked() for key, action in self._annotation_actions.items()})
        self._sync_panels()
        if self._frame is not None:
            self._apply_frame(self._frame)

    def _edit_parameters(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("图表指标参数")
        form = QFormLayout(dialog)
        groups = {}
        for key, title in (("ma_periods", "MA 周期"), ("ema_periods", "EMA 周期")):
            edit = QLineEdit(", ".join(map(str, self._parameters[key])))
            edit.setToolTip("逗号分隔，最多 8 个周期，每个 1–1000")
            form.addRow(title, edit)
            groups[key] = edit
        numeric = {}
        for key, title in (("boll_period", "BOLL 周期"), ("rsi_period", "RSI 周期"),
                           ("kdj_period", "KDJ 周期"), ("atr_period", "ATR 周期")):
            spin = QSpinBox()
            spin.setRange(1, 1000)
            spin.setValue(self._parameters[key])
            form.addRow(title, spin)
            numeric[key] = spin
        deviation = QDoubleSpinBox()
        deviation.setRange(.1, 10)
        deviation.setSingleStep(.1)
        deviation.setValue(self._parameters["boll_std"])
        form.addRow("BOLL 标准差倍数", deviation)
        note = QLabel("指标只影响图表显示。VWAP 从当前加载窗口起点累计；MACD 使用 12/26/9。")
        note.setWordWrap(True)
        form.addRow(note)
        error = QLabel("")
        error.setWordWrap(True)
        form.addRow(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        form.addRow(buttons)
        def apply():
            try:
                parameters = dict(self._parameters)
                for key, edit in groups.items():
                    periods = [int(text.strip()) for text in edit.text().split(",") if text.strip()]
                    if not 1 <= len(periods) <= 8 or any(not 1 <= period <= 1000 for period in periods):
                        raise ValueError("均线需要 1–8 个周期，范围 1–1000。")
                    parameters[key] = list(dict.fromkeys(periods))
                parameters.update({key: spin.value() for key, spin in numeric.items()})
                parameters["boll_std"] = deviation.value()
                self._parameters = parameters
                if self._frame is not None:
                    self._apply_frame(self._frame)
                self.preferences_changed.emit()
                dialog.accept()
            except ValueError as exc:
                error.setText(str(exc))
        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def _export_png(self):
        if self._frame is None:
            self._readout.setText("请先获取行情，再导出此图与指标。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出此图与指标", "PA-Agent-chart.png", "PNG 图像 (*.png)")
        if path:
            if not self.grab().save(path, "PNG"):
                self._readout.setText("图像保存失败，请检查路径和写入权限。")


class _HistoryWorker(QThread):
    ready = pyqtSignal(int, int, object, dict)
    failed = pyqtSignal(int, int, str)

    def __init__(self, generation, index, context, timeframe, token=None):
        super().__init__(None)
        self.generation, self.index = generation, index
        self.context, self.timeframe = context, timeframe
        self.cancelled = threading.Event()
        self.source = None
        self._tv_token = token

    def cancel(self):
        self.cancelled.set()
        abort = getattr(self.source, "cancel_pending", None)
        if callable(abort):
            abort()

    def run(self):
        from pa_agent.data.factory import create_data_source
        from pa_agent.data.history_window import history_window
        from pa_agent.data.snapshot import INDICATOR_WARMUP_BARS, take_snapshot_from_bars
        kind, settings, symbol, _timeframe, exchange, count = self.context
        try:
            if self.cancelled.is_set():
                return
            if kind == "tradingview":
                # Reuse the already established main session in a separate socket,
                # avoiding repeated account sign-in for each comparison pane.
                from pa_agent.data.tradingview import TradingViewSource
                self.source = TradingViewSource()
                self.source.connect()
                if self._tv_token:
                    self.source._tv.token = self._tv_token
                self.source.set_exchange(exchange)
            else:
                self.source = create_data_source(kind, settings)
                self.source.connect()
            self.source.subscribe(symbol, self.timeframe)
            if self.cancelled.is_set():
                return
            requested = count + INDICATOR_WARMUP_BARS + 5
            fetch = getattr(self.source, "latest_snapshot_cancellable", None)
            bars = fetch(requested, self.cancelled) if callable(fetch) else self.source.latest_snapshot(requested)
            if self.cancelled.is_set():
                return
            window = history_window(bars, count, symbol, self.timeframe,
                allow_reduce=getattr(settings.general, "auto_history_limit", True))
            if window["actual_bars"] < 2:
                raise ValueError("此周期尚无足够的已收盘 K 线。")
            frame = take_snapshot_from_bars(bars, window["actual_bars"], symbol, self.timeframe)
            if not self.cancelled.is_set():
                self.ready.emit(self.generation, self.index, frame, window)
        except Exception as exc:
            if not self.cancelled.is_set():
                self.failed.emit(self.generation, self.index, str(exc))
        finally:
            if self.source is not None and kind != "mt5":
                self.source.disconnect()
            self._tv_token = None


class ChartWorkspace(QWidget):
    preferences_changed = pyqtSignal(dict)
    request_data = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chartWorkspace")
        self._layout_name = "single"
        self._context = None
        self._identity = None
        self._primary_source = None
        self._generation = 0
        self._workers = {}
        self._pending = []
        self._restoring = False
        self._saved_panes = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        toolbar = QWidget()
        toolbar.setObjectName("chartWorkspaceToolbar")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(6)
        self._single = QPushButton("单图")
        self._multiple = QPushButton("多图 · 2×2")
        for button in (self._single, self._multiple):
            button.setCheckable(True)
            row.addWidget(button)
        self._single.setChecked(True)
        self._single.clicked.connect(lambda: self.set_layout("single"))
        self._multiple.clicked.connect(lambda: self.set_layout("2x2"))
        row.addStretch(1)
        self._fetch = QPushButton("获取多周期")
        self._fetch.setToolTip("独立读取每个辅助图的真实周期行情；最多同时两路请求")
        self._fetch.clicked.connect(self.refresh_comparisons)
        self._fetch.setEnabled(False)
        row.addWidget(self._fetch)
        self._cancel = QPushButton("取消")
        self._cancel.setEnabled(False)
        self._cancel.clicked.connect(self.cancel_fetches)
        row.addWidget(self._cancel)
        root.addWidget(toolbar)
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(3)
        self.primary_pane = MarketChartPane()
        self.primary_chart = self.primary_pane.chart
        self.panes = [self.primary_pane]
        self._grid.addWidget(self.primary_pane, 0, 0)
        root.addLayout(self._grid, 1)
        self.primary_pane.preferences_changed.connect(self._emit_preferences)
        self.primary_pane.cursor_timestamp.connect(self._link_cursor)

    def apply_theme(self, mode=None):
        for pane in self.panes:
            pane.chart.apply_theme(mode)
            for panel in pane._panels.values():
                panel.apply_theme(mode)
            pane.apply_theme(mode)

    def _ensure_comparisons(self):
        if len(self.panes) > 1:
            return
        for index, timeframe in enumerate(("15m", "1h", "1d"), 1):
            pane = MarketChartPane(timeframe)
            pane.preferences_changed.connect(self._emit_preferences)
            pane.timeframe_changed.connect(self._timeframe_changed)
            pane.cursor_timestamp.connect(self._link_cursor)
            self.panes.append(pane)
            if index < len(self._saved_panes):
                pane.restore_preferences(self._saved_panes[index])
                pane.timeframe_combo.blockSignals(True)
                pane.timeframe_combo.setCurrentText(self._saved_panes[index].get("timeframe", timeframe))
                pane.timeframe_combo.blockSignals(False)

    def set_layout(self, layout):
        layout = "single" if layout == "single" else "2x2"
        if layout == self._layout_name:
            self._single.setChecked(layout == "single")
            self._multiple.setChecked(layout != "single")
            return
        self._layout_name = layout
        self._single.setChecked(layout == "single")
        self._multiple.setChecked(layout != "single")
        if layout != "single":
            self._ensure_comparisons()
        for pane in self.panes:
            self._grid.removeWidget(pane)
        if layout == "single":
            self.cancel_fetches()
            for pane in self.panes[1:]:
                pane.hide()
            self.primary_pane.set_compact(False)
            self._grid.addWidget(self.primary_pane, 0, 0)
            self._grid.setRowStretch(0, 1)
            self._grid.setRowStretch(1, 0)
            self._grid.setColumnStretch(0, 1)
            self._grid.setColumnStretch(1, 0)
        else:
            for index, pane in enumerate(self.panes):
                pane.set_compact(True)
                self._grid.addWidget(pane, index // 2, index % 2)
                pane.show()
            for index in (0, 1):
                self._grid.setRowStretch(index, 1)
                self._grid.setColumnStretch(index, 1)
            self.refresh_comparisons()
        self._fetch.setEnabled(layout != "single")
        self._emit_preferences()

    def request_context(self, kind, settings, symbol, timeframe, exchange, target_count, *, primary_source=None):
        identity = (kind, symbol, timeframe, exchange, target_count)
        self._primary_source = primary_source
        self._context = (kind, settings.model_copy(deep=True), symbol, timeframe, exchange, target_count)
        if identity == self._identity:
            return
        self._identity = identity
        self.cancel_fetches()
        for pane in self.panes[1:]:
            pane.chart.reset()
        self._fetch.setEnabled(self._layout_name != "single")
        if self._layout_name != "single":
            self.refresh_comparisons()

    def refresh_comparisons(self):
        if self._layout_name == "single":
            return
        if self._context is None:
            self.request_data.emit()
            return
        self.cancel_fetches()
        self._ensure_comparisons()
        symbol = self._context[2]
        self._pending = [(index, pane.timeframe_combo.currentText()) for index, pane in enumerate(self.panes) if index]
        for index, timeframe in self._pending:
            self.panes[index].set_loading(symbol, timeframe)
        self._cancel.setEnabled(True)
        self._start_pending()

    def _start_pending(self):
        maximum = 1 if self._context and self._context[0] == "mt5" else 2
        while self._pending and len(self._workers) < maximum:
            index, timeframe = self._pending.pop(0)
            token = getattr(getattr(self._primary_source, "_tv", None), "token", None)
            worker = _HistoryWorker(self._generation, index, self._context, timeframe, token)
            self._workers[worker] = (self._generation, index)
            worker.ready.connect(self._history_ready)
            worker.failed.connect(self._history_failed)
            worker.finished.connect(self._worker_finished)
            worker.start()
            retire_worker(worker)
        self._cancel.setEnabled(bool(self._pending or self._workers))

    def _history_ready(self, generation, index, frame, window):
        if generation != self._generation or self._layout_name == "single":
            return
        pane = self.panes[index]
        pane.chart.set_frame_now(frame, fit_view=True)
        if window["limited"]:
            pane._meta.setText(f"{window['actual_bars']} / 目标 {window['requested_bars']} 根")
        pane._meta.setToolTip(f"独立获取 {frame.symbol} {frame.timeframe}；更新时间 "
                             f"{datetime.fromtimestamp(frame.snapshot_ts_local_ms/1000):%Y-%m-%d %H:%M:%S}")

    def _history_failed(self, generation, index, text):
        if generation == self._generation and self._layout_name != "single":
            self.panes[index].set_error(text)

    def _worker_finished(self):
        self._workers.pop(self.sender(), None)
        self._start_pending()

    def cancel_fetches(self):
        self._generation += 1
        self._pending.clear()
        for worker in tuple(self._workers):
            worker.cancel()
        for pane in self.panes[1:]:
            if pane._meta.text() == "读取中…":
                pane._meta.setText("已取消")
        self._cancel.setEnabled(False)

    def _timeframe_changed(self, _value):
        pane = self.sender()
        if isinstance(pane, MarketChartPane):
            pane.chart.reset()
        self._emit_preferences()
        self.refresh_comparisons()

    def _link_cursor(self, timestamp):
        sender = self.sender()
        for pane in self.panes:
            if pane is not sender and pane.isVisible():
                pane.show_timestamp(timestamp)

    def preferences(self):
        panes = []
        for pane in self.panes:
            value = pane.preferences()
            if pane.timeframe_combo is not None:
                value["timeframe"] = pane.timeframe_combo.currentText()
            panes.append(value)
        if len(panes) < len(self._saved_panes):
            panes.extend(self._saved_panes[len(panes):])
        return {"layout": self._layout_name, "panes": panes}

    def restore_preferences(self, value):
        if not isinstance(value, dict):
            return
        self._restoring = True
        try:
            self._saved_panes = value.get("panes", [])
            if self._saved_panes:
                self.primary_pane.restore_preferences(self._saved_panes[0])
            self.set_layout(value.get("layout", "single"))
        finally:
            self._restoring = False

    def _emit_preferences(self):
        if not self._restoring:
            self.preferences_changed.emit(self.preferences())

    def hideEvent(self, event):
        self.cancel_fetches()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.cancel_fetches()
        super().closeEvent(event)
