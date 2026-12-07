"""ChartWidget — pyqtgraph-based K-line chart with EMA20 and overlay lines.

Tasks 14.2 + 14.5:
  - Renders N candles, EMA20 line, and sequence-number labels.
  - Draws entry/TP/SL horizontal lines when order_type != "不下单".
  - 30 Hz QTimer throttles redraws so the 1 Hz data thread never blocks the UI.
"""
from __future__ import annotations

import math
import time
from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF

from pa_agent.gui.widgets.candle_series_item import CandleSeriesItem
from pa_agent.gui.widgets.overlay_lines import OverlayLines
from pa_agent.gui.widgets.seq_label_item import SeqLabelItem
from pa_agent.util.trade_metrics import is_long_direction
from pa_agent.gui.theme import palette, semantic_color, theme_manager
from pa_agent.gui.theme.palette import apply_plot_palette, normalize_grid

if TYPE_CHECKING:
    from pa_agent.data.base import KlineFrame

# ── Constants ─────────────────────────────────────────────────────────────────

_TIMER_INTERVAL_MS = 33  # ~30 Hz
_NO_ORDER_TEXT = "不下单"
_X_MARGIN_BARS = 0.65
_Y_PADDING_RATIO = 0.07
_Y_TOP_EXTRA_RATIO = 0.04
_FIT_VISIBLE_BARS = 120
_AXIS_RESIZE_MIN_WIDTH = 40
_AXIS_RESIZE_EDGE_PX = 8
_MAX_VISIBLE_LABELS = 150


class CandleTimeAxis(pg.AxisItem):
    """Map compressed trading-bar positions to actual local timestamps."""

    def __init__(self, orientation="bottom"):
        super().__init__(orientation=orientation)
        self.timestamps = np.array([], dtype=float)
        self.compact = False
        self.setStyle(tickTextOffset=7, maxTickLevel=0, maxTextLevel=0)

    def set_frame(self, frame):
        self.timestamps = np.array([bar.ts_open for bar in reversed(frame.bars)], dtype=float)
        self.picture = None
        self.update()

    def tickValues(self, minVal, maxVal, size):
        """Budget actual timestamp labels in pixels, not nominal candle units."""
        if size <= 0 or maxVal <= minVal:
            return []
        metrics = QFontMetricsF(self.style.get("tickFont") or self.font())
        daily = len(self.timestamps) > 1 and np.median(np.diff(self.timestamps)) >= 43_200_000
        sample = "12/31 23:59" if self.compact and not daily else "12/31"
        text_width = metrics.horizontalAdvance(sample)
        count = max(1, min(10, int(size / (text_width + 18))))
        span = maxVal - minVal
        if count == 1:
            return [(max(1, math.ceil(span)), [round((minVal + maxVal) / 2)])]
        step = max(1, math.ceil(span / count))
        edge = span * (text_width / 2 + 4) / size
        first = math.ceil((minVal + edge) / step) * step
        values = list(range(first, math.floor(maxVal - edge) + 1, step))
        return [(step, values)]

    def tickStrings(self, values, scale, spacing):
        labels = []
        used = set()
        previous_date = None
        daily = len(self.timestamps) > 1 and np.median(np.diff(self.timestamps)) >= 43_200_000
        for value in values:
            index = int(round(value))
            if index < 0 or index >= len(self.timestamps) or index in used:
                labels.append("")
                continue
            used.add(index)
            stamp = self.timestamps[index]
            if stamp < 100_000_000_000:
                stamp *= 1000
            date = datetime.fromtimestamp(stamp / 1000)
            if self.compact:
                pattern = "%m/%d" if daily else ("%m/%d %H:%M" if date.date() != previous_date else "%H:%M")
                labels.append(date.strftime(pattern))
            else:
                labels.append(date.strftime("%m/%d\n%H:%M"))
            previous_date = date.date()
        return labels


class ChartWidget(pg.PlotWidget):
    """Interactive K-line chart widget.

    Parameters
    ----------
    parent:
        Optional Qt parent widget.
    """

    frame_rendered = pyqtSignal(object)
    frame_cleared = pyqtSignal()
    cursor_changed = pyqtSignal(int, object)

    def __init__(self, parent=None) -> None:
        self._time_axis = CandleTimeAxis()
        super().__init__(parent=parent, axisItems={"bottom": self._time_axis})

        # Configure plot appearance
        self.setBackground("#101318")
        self.showGrid(x=True, y=True, alpha=0.12)
        self.getPlotItem().getAxis("left").setWidth(65)
        self.getPlotItem().hideButtons()
        for axis_name in ("left", "bottom"):
            axis = self.getPlotItem().getAxis(axis_name)
            axis.setTextPen("#9caabd")
            axis.setPen("#242c38")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Internal state
        self._latest_frame: KlineFrame | None = None
        self._dirty: bool = False
        self._candle_series = CandleSeriesItem()
        self.addItem(self._candle_series)
        self._seq_labels: list[SeqLabelItem] = []
        self._labels_by_x: dict[int, SeqLabelItem] = {}
        self._ema_line: pg.PlotDataItem | None = None
        self._overlay = OverlayLines()
        self._sr_items: list[pg.GraphicsItem] = []  # support/resistance level lines
        self._pending_decision: dict | None = None
        self._direction_items: list[pg.GraphicsItem] = []
        self._grid_settings = normalize_grid()
        self._annotation_settings = {"forecast": True, "orders": True}
        self._indicator_colors: dict[str, str] = {}
        self._support_resistance_levels = []
        self._seq_label_font_pt: int = 11
        self._fit_on_next_render: bool = False
        self._first_frame_fitted: bool = False
        self._show_sequence_labels = False
        self._show_ema20 = True
        self._indicator_lines: dict[str, pg.PlotDataItem] = {}
        self._indicator_values: dict[str, np.ndarray] = {}
        self._drawings: list = []
        self._crosshair_enabled = True
        self._last_cursor_y = None

        self._crosshair_x = pg.InfiniteLine(angle=90, movable=False,
            pen=pg.mkPen("#657286", width=1, style=Qt.PenStyle.DashLine))
        self._crosshair_y = pg.InfiniteLine(angle=0, movable=False,
            pen=pg.mkPen("#657286", width=1, style=Qt.PenStyle.DashLine))
        for item in (self._crosshair_x, self._crosshair_y):
            item.setZValue(50)
            self.addItem(item, ignoreBounds=True)
            item.hide()
        self._last_price_line = pg.InfiniteLine(angle=0, movable=False,
            pen=pg.mkPen("#9caabd", width=1, style=Qt.PenStyle.DotLine),
            label="{value:.6g}", labelOpts={"position": .98, "anchors": [(1, 0), (1, 1)],
                                           "color": "#e6edf5", "fill": "#181d26"})
        self.addItem(self._last_price_line, ignoreBounds=True)
        self._last_price_line.hide()
        self._mouse_proxy = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=30, slot=self._on_mouse_move)

        # Price-axis resize state
        self._axis_resizing: bool = False
        self._axis_drag_origin_x: float = 0.0
        self._axis_drag_origin_w: float = 0.0

        vb = self.getViewBox()
        vb.enableAutoRange(x=False, y=False)
        vb.sigXRangeChanged.connect(self._sync_visible_labels)

        # 30 Hz redraw timer (task 14.5)
        self._timer = QTimer(self)
        self._timer.setInterval(_TIMER_INTERVAL_MS)
        self._timer.timeout.connect(self._on_timer)
        self._timer.start()
        theme_manager().changed.connect(self.apply_theme)
        self.apply_theme()

    # ── Public API ────────────────────────────────────────────────────────────

    def apply_theme(self, _mode=None) -> None:
        colors = palette()
        apply_plot_palette(self, self._grid_settings)
        self._candle_series.refresh_palette()
        for line in (self._crosshair_x, self._crosshair_y):
            line.setPen(pg.mkPen(colors["grid"], width=1, style=Qt.PenStyle.DashLine))
        self._last_price_line.label.setColor(colors["text"])
        self._last_price_line.label.fill = pg.mkBrush(colors["panel"])
        if self._ema_line is not None:
            self._ema_line.setPen(pg.mkPen(colors["accent"], width=1))
        for name, line in self._indicator_lines.items():
            line.setPen(pg.mkPen(semantic_color(self._indicator_colors[name]), width=1.25))
        for label in self._seq_labels:
            label.setColor(colors["muted"])
        if self._latest_frame is not None and self._latest_frame.bars:
            bar = self._latest_frame.bars[0]
            self._last_price_line.setPen(pg.mkPen(colors["up" if bar.close >= bar.open else "down"],
                                                width=1, style=Qt.PenStyle.DotLine))
        for item in self._drawings:
            color = colors["accent"] if isinstance(item, pg.InfiniteLine) else colors["blue"]
            item.setPen(pg.mkPen(color, width=1.3))
            if isinstance(item, pg.InfiniteLine):
                item.label.setColor(color)
        self._overlay.apply_theme()
        if self._support_resistance_levels:
            self.set_support_resistance(self._support_resistance_levels)
        self._update_direction_marker()

    def set_grid_settings(self, settings: dict) -> None:
        self._grid_settings = normalize_grid(settings)
        apply_plot_palette(self, self._grid_settings)

    def set_annotation_settings(self, settings: dict) -> None:
        self._annotation_settings.update({key: bool(settings[key]) for key in ("forecast", "orders")
                                          if key in settings})
        if self._pending_decision is not None:
            self.set_decision(self._pending_decision)

    def set_sequence_labels_visible(self, visible: bool) -> None:
        self._show_sequence_labels = bool(visible)
        self._sync_visible_labels()

    def set_ema20_visible(self, visible: bool) -> None:
        self._show_ema20 = bool(visible)
        if self._ema_line is not None:
            self._ema_line.setVisible(self._show_ema20)

    def set_indicator_lines(self, series: dict[str, tuple[np.ndarray, str]]) -> None:
        """Reuse a bounded line object for each selected overlay."""
        self._indicator_values = {key: values for key, (values, _color) in series.items()}
        self._indicator_colors = {key: color for key, (_values, color) in series.items()}
        for key in list(self._indicator_lines):
            if key not in series:
                self.removeItem(self._indicator_lines.pop(key))
        for key, (values, color) in series.items():
            if key not in self._indicator_lines:
                self._indicator_lines[key] = pg.PlotDataItem(connect="finite")
                self.addItem(self._indicator_lines[key])
            item = self._indicator_lines[key]
            item.setPen(pg.mkPen(semantic_color(color), width=1.25))
            item.setData(np.arange(len(values)), values, connect="finite")
            item.show()

    def set_crosshair_enabled(self, enabled: bool) -> None:
        self._crosshair_enabled = bool(enabled)
        if not enabled:
            self._crosshair_x.hide()
            self._crosshair_y.hide()

    def _on_mouse_move(self, event) -> None:
        if not self._crosshair_enabled or not self.isVisible() or self._latest_frame is None:
            return
        point = event[0]
        view = self.getViewBox()
        if not view.sceneBoundingRect().contains(point):
            self._crosshair_x.hide()
            self._crosshair_y.hide()
            return
        position = view.mapSceneToView(point)
        count = len(self._latest_frame.bars)
        if not count:
            return
        index = max(0, min(count - 1, int(round(position.x()))))
        self._last_cursor_y = position.y()
        self._crosshair_x.setPos(index)
        self._crosshair_y.setPos(position.y())
        self._crosshair_x.show()
        self._crosshair_y.show()
        self.cursor_changed.emit(index, self._latest_frame.bars[count - 1 - index])

    def zoom_time(self, factor: float) -> None:
        view = self.getViewBox()
        left, right = view.viewRange()[0]
        midpoint = (left + right) / 2
        span = max(8, min(10000, (right - left) * factor))
        view.setXRange(midpoint - span / 2, midpoint + span / 2, padding=0)
        self.fit_visible_price()

    def fit_visible_price(self) -> None:
        frame = self._latest_frame
        if frame is None or not frame.bars:
            return
        count = len(frame.bars)
        left, right = self.getViewBox().viewRange()[0]
        first, last = max(0, int(left)), min(count - 1, math.ceil(right))
        if first > last:
            return
        visible = frame.bars[count - 1 - last:count - first]
        low, high = min(bar.low for bar in visible), max(bar.high for bar in visible)
        for values in self._indicator_values.values():
            chunk = values[first:last + 1]
            finite = chunk[np.isfinite(chunk)]
            if len(finite):
                low, high = min(low, float(finite.min())), max(high, float(finite.max()))
        pad = max((high - low) * .08, abs(high) * .0005, 1e-8)
        self.getViewBox().setYRange(low - pad, high + pad, padding=0)

    def go_latest(self) -> None:
        if self._latest_frame is None:
            return
        left, right = self.getViewBox().viewRange()[0]
        end = len(self._latest_frame.bars) - .35
        self.getViewBox().setXRange(end - (right - left), end, padding=0)
        self.fit_visible_price()

    def add_horizontal_reference(self) -> None:
        if self._latest_frame is None or not self._latest_frame.bars:
            return
        price = self._last_cursor_y if self._last_cursor_y is not None else self._latest_frame.bars[0].close
        line = pg.InfiniteLine(pos=price, angle=0, movable=True,
            pen=pg.mkPen("#f4b45f", width=1.3), hoverPen=pg.mkPen("#f6ca8f", width=2),
            label="参考 {value:.6g}", labelOpts={"position": .2, "color": "#f4b45f"})
        self._add_drawing(line)

    def add_trend_reference(self) -> None:
        if self._latest_frame is None:
            return
        (left, right), (low, high) = self.getViewBox().viewRange()
        line = pg.LineSegmentROI([[left + (right-left)*.25, low + (high-low)*.3],
                                  [left + (right-left)*.75, low + (high-low)*.7]],
                                 pen=pg.mkPen("#76b5fa", width=1.5), movable=True)
        self._add_drawing(line)

    def _add_drawing(self, item) -> None:
        if len(self._drawings) >= 20:
            self.removeItem(self._drawings.pop(0))
        self._drawings.append(item)
        self.addItem(item, ignoreBounds=True)

    def clear_drawings(self) -> None:
        for item in self._drawings:
            self.removeItem(item)
        self._drawings.clear()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_time(.75)
        elif key == Qt.Key.Key_Minus:
            self.zoom_time(1.33)
        elif key == Qt.Key.Key_Home:
            self.fit_view()
        elif key == Qt.Key.Key_End:
            self.go_latest()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        self._timer.start()
        super().showEvent(event)

    def closeEvent(self, event):
        self._timer.stop()
        super().closeEvent(event)

    def set_seq_label_font_pt(self, point_size: int) -> None:
        """Set K-line sequence label font size and refresh the chart if needed."""
        point_size = max(6, min(24, int(point_size)))
        if point_size == self._seq_label_font_pt:
            return
        self._seq_label_font_pt = point_size
        for label in self._seq_labels:
            self.removeItem(label)
        self._seq_labels.clear()
        self._labels_by_x.clear()
        if self._latest_frame is not None:
            self._dirty = True

    def set_frame(self, frame: "KlineFrame", *, fit_view: bool = False) -> None:
        """Cache the latest KlineFrame; actual redraw happens on the timer."""
        if self._should_skip_redraw(frame):
            self._latest_frame = frame
            if fit_view or not self._first_frame_fitted:
                self._fit_on_next_render = True
            return
        self._latest_frame = frame
        if fit_view or not self._first_frame_fitted:
            self._fit_on_next_render = True
        self._dirty = True

    def set_frame_now(self, frame: "KlineFrame", *, fit_view: bool = False) -> None:
        """Apply *frame* to the chart immediately (bypass 30 Hz throttle)."""
        if self._should_skip_redraw(frame):
            self._latest_frame = frame
            if fit_view and not self._first_frame_fitted:
                self.fit_view()
            return
        self._latest_frame = frame
        self._dirty = False
        self._render_frame(frame)
        if fit_view:
            self.fit_view()

    def _should_skip_redraw(self, frame: "KlineFrame") -> bool:
        """Skip repaint when the screen already shows the same closed-only snapshot."""
        from pa_agent.data.snapshot import frame_is_pure_closed, frames_equal_for_chart

        current = self._latest_frame
        if current is None or not self._candle_series.bars:
            return False
        if not frame_is_pure_closed(current) or not frame_is_pure_closed(frame):
            return False
        return frames_equal_for_chart(current, frame)

    def request_fit_on_next_render(self) -> None:
        """Zoom/pan to fit the next rendered frame (or now if one is already shown)."""
        self._fit_on_next_render = True
        if self._latest_frame is not None:
            self._dirty = True

    def fit_view(self) -> None:
        """Set view range to show all bars and a comfortable price span."""
        frame = self._latest_frame
        if frame is None or not frame.bars:
            return
        x_range, y_range = self._view_ranges_for_frame(frame)
        self.getViewBox().setRange(
            xRange=x_range,
            yRange=y_range,
            padding=0,
        )
        self._first_frame_fitted = True

    def displayed_frame(self) -> "KlineFrame | None":
        """Return the KlineFrame currently shown on the chart."""
        return self._latest_frame

    def set_decision(self, decision: dict) -> None:
        """Draw or clear entry/TP/SL lines and direction marker from the AI decision."""
        decision = dict(decision)
        frame = self._latest_frame
        if frame is not None and frame.bars:
            decision.setdefault("chart_anchor_ts", frame.bars[0].ts_open)
        decision.setdefault("chart_issued_at_ms", int(time.time() * 1000))
        self._pending_decision = decision
        order_type = decision.get("order_type", _NO_ORDER_TEXT)
        overlay_active = bool(decision.get("chart_overlay_active"))

        if (order_type == _NO_ORDER_TEXT and not overlay_active) or not self._annotation_settings["orders"]:
            self._overlay.clear_lines(self)
            self._update_direction_marker()
            return

        entry = decision.get("entry_price")
        tp = decision.get("take_profit_price")
        tp2 = decision.get("take_profit_price_2")
        sl = decision.get("stop_loss_price")

        if entry is not None and tp is not None and sl is not None:
            try:
                tp2_val = float(tp2) if tp2 is not None else None
                self._overlay.set_lines(
                    self,
                    float(entry),
                    float(tp),
                    float(sl),
                    tp2=tp2_val,
                    continuity=overlay_active,
                )
            except (TypeError, ValueError):
                self._overlay.clear_lines(self)
        else:
            self._overlay.clear_lines(self)

        self._update_direction_marker()

    def clear_decision_overlay(self) -> None:
        """Remove entry/TP/SL lines and direction marker; keep the current K-line frame."""
        self._overlay.clear_lines(self)
        self._clear_direction_marker()
        self._pending_decision = None

    def set_support_resistance(self, levels: list) -> None:
        """Draw horizontal support/resistance lines from StructureLevel objects.

        Parameters
        ----------
        levels:
            List of ``StructureLevel`` objects (from ``pa_agent.gui.support_resistance``).
            Supports are drawn in green, resistances in red/amber.
        """
        self._support_resistance_levels = list(levels)
        plot = self.getPlotItem()
        for item in self._sr_items:
            plot.removeItem(item)
        self._sr_items.clear()

        for level in levels:
            kind = getattr(level, "kind", "support")
            price = getattr(level, "price", None)
            low = getattr(level, "low", price)
            high = getattr(level, "high", price)
            label_text = getattr(level, "label", kind)
            if price is None:
                continue

            if kind == "support":
                base = QColor(palette()["up"])
            else:
                base = QColor(palette()["accent"])
            color = (base.red(), base.green(), base.blue(), 180)
            text_color = base

            # Draw the midline
            line = pg.InfiniteLine(
                pos=price,
                angle=0,
                pen=pg.mkPen(color=color, width=1,
                             style=pg.QtCore.Qt.PenStyle.DashLine),
                movable=False,
            )
            plot.addItem(line)
            self._sr_items.append(line)

            # Draw a zone fill if it's a range (high != low)
            is_zone = abs((high or price) - (low or price)) > 1e-9
            if is_zone and low is not None and high is not None:
                zone_color = (*color[:3], 28)  # very transparent fill
                fill = pg.LinearRegionItem(
                    values=(low, high),
                    orientation="horizontal",
                    movable=False,
                    brush=pg.mkBrush(color=zone_color),
                    pen=pg.mkPen(None),
                )
                plot.addItem(fill)
                self._sr_items.append(fill)

            # Label
            label = pg.TextItem(
                text=f"{label_text}: {price:.5g}",
                color=text_color,
                anchor=(0.0, 0.5),
            )
            plot.addItem(label)
            self._sr_items.append(label)
            label._sr_price = float(price)  # type: ignore[attr-defined]

        # Position labels at left edge (use exact price, not rounded display text)
        if self._sr_items:
            try:
                x_min = self.getViewBox().viewRange()[0][0]
                for item in self._sr_items:
                    if isinstance(item, pg.TextItem):
                        p = getattr(item, "_sr_price", None)
                        if p is not None:
                            item.setPos(x_min, float(p))
            except Exception:  # noqa: BLE001
                pass

    def clear_support_resistance(self) -> None:
        """Remove all support/resistance lines from the chart."""
        self._support_resistance_levels = []
        plot = self.getPlotItem()
        for item in self._sr_items:
            plot.removeItem(item)
        self._sr_items.clear()

    # ── Price-axis resize via viewportEvent ──────────────────────────────────

    def _axis_right_edge_wx(self) -> float:
        """Right edge x of the left price axis in viewport coordinates."""
        axis = self.getPlotItem().getAxis("left")
        geom = axis.geometry()  # layout-managed rect (not sceneBoundingRect!)
        return float(self.mapFromScene(geom.bottomRight()).x())

    def _axis_vertical_range_wy(self) -> tuple[float, float]:
        """Top/bottom y of the left price axis in viewport coordinates."""
        axis = self.getPlotItem().getAxis("left")
        geom = axis.geometry()
        return (
            float(self.mapFromScene(geom.topLeft()).y()),
            float(self.mapFromScene(geom.bottomRight()).y()),
        )

    def _in_axis_resize_zone(self, vx: float, vy: float) -> bool:
        """True when (vx, vy) is within ``_AXIS_RESIZE_EDGE_PX`` of the axis right edge."""
        edge = self._axis_right_edge_wx()
        top, bot = self._axis_vertical_range_wy()
        return abs(vx - edge) < _AXIS_RESIZE_EDGE_PX and top <= vy <= bot

    def viewportEvent(self, ev):  # noqa: N802
        """Intercept viewport mouse events to handle price-axis width resizing.

        This is the canonical entry-point for viewport events in
        ``QAbstractScrollArea`` (parent of ``QGraphicsView``).  We check
        whether the event is inside the price-axis resize zone; if so, we
        handle the drag ourselves and return ``True`` to prevent the event
        from reaching ``QGraphicsView::viewportEvent`` (and thus the scene).
        Otherwise we delegate to the superclass so normal pan/zoom/drag
        on the ViewBox works as usual.
        """
        et = ev.type()

        if et == QEvent.Type.MouseMove:
            pos = ev.position()
            if self._axis_resizing:
                dx = pos.x() - self._axis_drag_origin_x
                new_w = max(
                    _AXIS_RESIZE_MIN_WIDTH,
                    int(self._axis_drag_origin_w + dx),
                )
                self.getPlotItem().getAxis("left").setWidth(new_w)
                ev.accept()
                return True  # consume event — don't forward to scene
            # Cursor hint (on the viewport, not the QGraphicsView)
            vp = self.viewport()
            if self._in_axis_resize_zone(pos.x(), pos.y()):
                vp.setCursor(Qt.CursorShape.SplitHCursor)
            else:
                vp.unsetCursor()

        elif et == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
            pos = ev.position()
            if self._in_axis_resize_zone(pos.x(), pos.y()):
                self._axis_resizing = True
                self._axis_drag_origin_x = pos.x()
                self._axis_drag_origin_w = self.getPlotItem().getAxis("left").width()
                ev.accept()
                return True

        elif et == QEvent.Type.MouseButtonRelease and self._axis_resizing:
            self._axis_resizing = False
            ev.accept()
            return True

        return super().viewportEvent(ev)

    def reset(self) -> None:
        """Clear all chart items (candles, labels, EMA, overlay lines)."""
        self._latest_frame = None
        self.clear_decision_overlay()
        self._clear_candles_and_labels()
        if self._ema_line is not None:
            self.removeItem(self._ema_line)
            self._ema_line = None
        self._latest_frame = None
        self._dirty = False
        self._fit_on_next_render = False
        self._first_frame_fitted = False
        self.clear_drawings()
        for line in self._indicator_lines.values():
            line.setData([], [])
        self._last_price_line.hide()
        self._crosshair_x.hide()
        self._crosshair_y.hide()
        self._time_axis.timestamps = np.array([], dtype=float)
        self._time_axis.picture = None
        self._time_axis.update()
        self.frame_cleared.emit()

    # ── Timer slot ────────────────────────────────────────────────────────────

    def _on_timer(self) -> None:
        """Called every ~33 ms; redraws only when a new frame is available."""
        if not self._dirty or self._latest_frame is None:
            return
        self._dirty = False
        self._render_frame(self._latest_frame)

    # ── Internal rendering ────────────────────────────────────────────────────

    def _render_frame(self, frame: "KlineFrame") -> None:
        """Update cached candle blocks, one EMA item, and visible labels."""
        self._candle_series.set_bars(frame.bars)
        self._time_axis.set_frame(frame)
        bars = frame.bars
        n = len(bars)
        if n == 0:
            self._sync_visible_labels()
            if self._ema_line is not None:
                self._ema_line.setData([], [])
            return

        # bars[0] is newest (seq=1); we want x=0 for oldest, x=n-1 for newest
        # so x_pos for bars[i] = (n - 1 - i)
        ema_x: list[float] = []
        ema_y: list[float] = []

        for i, bar in enumerate(bars):
            x_pos = n - 1 - i  # oldest bar at x=0, newest at x=n-1

            # EMA20 point (skip NaN)
            ema_val = frame.indicators.ema20[i]
            if not math.isnan(ema_val):
                ema_x.append(float(x_pos))
                ema_y.append(ema_val)

        # EMA20 line (slightly dimmed through forming bar)
        if ema_x:
            newest_forming = len(bars) > 0 and not bars[0].closed
            ema_color = QColor(palette()["accent"])
            if newest_forming:
                ema_color.setAlpha(140)
            if self._ema_line is None:
                self._ema_line = pg.PlotDataItem()
                self.addItem(self._ema_line)
            self._ema_line.setPen(pg.mkPen(color=ema_color, width=1))
            self._ema_line.setData(x=np.array(ema_x), y=np.array(ema_y))
            self._ema_line.setVisible(self._show_ema20)
        elif self._ema_line is not None:
            self._ema_line.setData([], [])

        self._sync_visible_labels()

        self._update_direction_marker()
        self._last_price_line.setPos(bars[0].close)
        self._last_price_line.setPen(pg.mkPen(palette()["up" if bars[0].close >= bars[0].open else "down"],
                                            width=1, style=Qt.PenStyle.DotLine))
        self._last_price_line.show()
        # InfLineLabel skips its position callback while hidden on first load.
        self._last_price_line.label.setText(f"{bars[0].close:.6g}")
        self.frame_rendered.emit(frame)

        if self._fit_on_next_render:
            self._fit_on_next_render = False
            self.fit_view()

    def _sync_visible_labels(self, *_args) -> None:
        """Keep labels for the viewport; the underlying frame always stays complete."""
        frame = self._latest_frame
        bars = self._candle_series.bars if frame is not None else ()
        n = len(bars)
        left, right = self.getViewBox().viewRange()[0]
        first = max(0, math.floor(left) - 1)
        last = min(n - 1, math.ceil(right) + 1)
        candidates = [(x, bars[n - 1 - x]) for x in range(first, last + 1)
                      if bars[n - 1 - x].seq > 0 and bars[n - 1 - x].seq % 2 == 1]
        stride = max(1, math.ceil(len(candidates) / _MAX_VISIBLE_LABELS))
        desired = dict(candidates[::stride])
        if not self._show_sequence_labels:
            desired = {}
        for x in list(self._labels_by_x):
            if x not in desired:
                self.removeItem(self._labels_by_x.pop(x))
        for x, bar in desired.items():
            label = self._labels_by_x.get(x)
            if label is None:
                label = SeqLabelItem(bar.seq, x, bar.high, font_pt=self._seq_label_font_pt,
                                     forming=not bar.closed)
                self.addItem(label)
                self._labels_by_x[x] = label
            else:
                label.setText(f"#{bar.seq}")
                label.setPos(float(x), bar.high)
            label.setColor(palette()["muted"])
        self._seq_labels = list(self._labels_by_x.values())

    def _view_ranges_for_frame(
        self,
        frame: "KlineFrame",
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        """Compute (x_range, y_range) for the newest ``_FIT_VISIBLE_BARS`` bars."""
        bars = frame.bars
        n = len(bars)
        visible_count = min(_FIT_VISIBLE_BARS, n)
        visible_bars = bars[:visible_count]
        visible_ema = frame.indicators.ema20[:visible_count]

        y_min = min(b.low for b in visible_bars)
        y_max = max(b.high for b in visible_bars)

        for ema_val in visible_ema:
            if not math.isnan(ema_val):
                y_min = min(y_min, ema_val)
                y_max = max(y_max, ema_val)

        decision = self._pending_decision
        if (decision is not None and self._annotation_settings["orders"] and
                (decision.get("order_type", _NO_ORDER_TEXT) != _NO_ORDER_TEXT or decision.get("chart_overlay_active"))):
            for key in (
                "entry_price",
                "take_profit_price",
                "take_profit_price_2",
                "stop_loss_price",
            ):
                raw = decision.get(key)
                if raw is None:
                    continue
                try:
                    price = float(raw)
                except (TypeError, ValueError):
                    continue
                y_min = min(y_min, price)
                y_max = max(y_max, price)

        span = y_max - y_min
        if span <= 0:
            mid = y_max if y_max != 0 else 1.0
            span = abs(mid) * 0.01 or 1.0
        y_pad = span * _Y_PADDING_RATIO
        y_top = span * _Y_TOP_EXTRA_RATIO

        # x=0 is oldest; newest bar is at x=n-1 — show only the rightmost window.
        x_left = float(max(0, n - _FIT_VISIBLE_BARS))
        x_min = x_left - _X_MARGIN_BARS
        x_max = float(n - 1) + _X_MARGIN_BARS
        return (
            (x_min, x_max),
            (y_min - y_pad, y_max + y_pad + y_top),
        )

    def _clear_direction_marker(self) -> None:
        for item in self._direction_items:
            self.removeItem(item)
        self._direction_items.clear()

    def _update_direction_marker(self) -> None:
        """Anchor the latest forecast and unexecuted order advice to its frozen bar."""
        self._clear_direction_marker()
        decision = self._pending_decision
        frame = self._latest_frame
        if decision is None or frame is None or not frame.bars:
            return
        anchor_ts = decision.get("chart_anchor_ts")
        if anchor_ts is None:
            anchor_ts = decision["chart_anchor_ts"] = frame.bars[0].ts_open
        bars = list(reversed(frame.bars))
        index = next((i for i, bar in enumerate(bars) if bar.ts_open == anchor_ts), None)
        if index is None:
            return
        bar = bars[index]
        colors = palette()
        issued_ms = int(decision.get("chart_issued_at_ms") or 0)
        issued = datetime.fromtimestamp(issued_ms / 1000).strftime("%m/%d %H:%M:%S") if issued_ms else ""
        prediction = decision.get("next_bar_prediction") or decision.get("next_cycle_prediction") or {}
        forecast_kind = "下根" if decision.get("next_bar_prediction") else "下周期"
        direction = str(prediction.get("direction") or "").lower()
        direction_value = {"bullish": 1, "up": 1, "上涨": 1, "看涨": 1,
                           "bearish": -1, "down": -1, "下跌": -1, "看跌": -1,
                           "neutral": 0, "sideways": 0, "震荡": 0}.get(direction)
        no_order = decision.get("order_type", _NO_ORDER_TEXT) == _NO_ORDER_TEXT
        if self._annotation_settings["forecast"] and prediction:
            text = "暂不预测" if prediction.get("unpredictable") or direction_value is None else {
                1: f"{forecast_kind}看涨", -1: f"{forecast_kind}看跌", 0: f"{forecast_kind}震荡"}[direction_value]
            status = str(decision.get("chart_prediction_status") or "")
            timing = {}
            if forecast_kind == "下根" and not status and issued_ms:
                from pa_agent.records.outcome_metrics import forecast_timing
                target_ts = min((item.ts_open for item in frame.bars
                                 if item.ts_open > anchor_ts), default=None)
                timing = forecast_timing(anchor_ts, frame.timeframe, issued_ms,
                                         target_bar_ts=target_ts,
                                         identity=decision.get("chart_market_identity"))
                status = timing["status"]
            if status in {"late", "expired", "late_for_target", "expired_next_bar"}:
                text += " · 已过期（目标已收盘）"
            if issued:
                text += " · " + issued[-8:]
            remaining_ms = timing.get("remaining_ms") if status == "on_time" else timing.get("scheduled_remaining_ms")
            if status in {"on_time", "awaiting_target"} and remaining_ms is not None:
                minutes, seconds = divmod(math.ceil(abs(remaining_ms) / 1000), 60)
                duration = f"{minutes}分{seconds:02d}秒"
                if status == "on_time":
                    text += f"\n发布时距目标收盘 {duration}"
                elif remaining_ms > 0:
                    text += f"\n发布时距预计收盘 {duration} · 待行情核验"
                else:
                    text += f"\n发布时超出预计收盘 {duration} · 待行情核验"
            elif status == "session_detail_required" or timing.get("close_status") == "session_detail_required":
                text += "\n待交易时段资料核验收盘"
            if no_order:
                text += "\n不下单 · 未执行"
            color = colors["up" if direction_value == 1 else "down" if direction_value == -1 else "muted"]
            self._add_annotation(index, bar.high, text, color, direction_value, issued, above=True)
        elif no_order and self._annotation_settings["orders"]:
            self._add_annotation(index, bar.high, "不下单 · 未执行", colors["muted"], None, issued, above=True)

        if self._annotation_settings["orders"] and (not no_order or decision.get("chart_overlay_active")):
            long = is_long_direction(decision.get("order_direction"))
            try:
                entry = float(decision.get("entry_price"))
            except (TypeError, ValueError):
                return
            if long is None or not math.isfinite(entry):
                return
            text = ("延续做多方案" if long else "延续做空方案") if no_order else ("做多建议" if long else "做空建议")
            self._add_annotation(index, entry, text + " · 未执行", colors["up" if long else "down"],
                                 1 if long else -1, issued, above=False)

    def _add_annotation(self, index, price, text, color, direction, issued, *, above):
        tooltip = f"{text.replace(chr(10), '；')}\n分析完成：{issued}\n标记固定在分析使用的已收盘 K 线上。"
        if direction is not None:
            arrow = pg.ArrowItem(pos=(index, price), angle={1: -90, -1: 90, 0: 180}[direction],
                                 headLen=14, tailLen=12, tailWidth=3, pen=pg.mkPen(color), brush=color)
            arrow.setToolTip(tooltip)
            arrow.setZValue(40)
            self.addItem(arrow, ignoreBounds=True)
            self._direction_items.append(arrow)
        label = pg.TextItem(text=text, color=color, anchor=(1.02, 1.35 if above else -.35),
                            fill=pg.mkBrush(palette()["canvas"]))
        label.setFont(QFont("Microsoft YaHei UI", 9))
        label.setPos(index, price)
        label.setToolTip(tooltip)
        label.setZValue(41)
        self.addItem(label, ignoreBounds=True)
        self._direction_items.append(label)

    def _clear_candles_and_labels(self) -> None:
        """Clear drawing caches while retaining the reusable candle item."""
        self._candle_series.set_bars(())

        for item in self._seq_labels:
            self.removeItem(item)
        self._seq_labels.clear()
        self._labels_by_x.clear()
