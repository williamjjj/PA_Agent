"""Read-only dashboard of saved, causally evaluated analysis records."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from threading import Event

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pa_agent.config.paths import RECORDS_PENDING_DIR
from pa_agent.gui.theme import palette, theme_manager
from pa_agent.gui.watchlist import WatchlistPanel, instrument_caption, source_label
from pa_agent.gui.worker_lifetime import retire_worker
from pa_agent.records.outcome_metrics import build_history_metrics

STATUS_LABELS = {
    "pending": "待后续行情", "abstained": "弃权", "expired": "预测已过期",
    "not_requested": "未请求预测", "not_available": "无订单建议",
    "no_order": "不下单", "invalid_order": "建议参数不完整",
    "partial_issue_bar": "发布时处于 K 线内", "no_post_issue_bars": "缺少发布后完整 K 线",
    "unfilled": "未成交", "open_at_cutoff": "窗口结束仍持有",
    "ambiguous_intrabar": "K 线内先后不明", "take_profit": "模拟止盈",
    "stop_loss": "模拟止损", "gap_invalidates_order": "跳空使建议失效",
    "history_gap": "后续历史不连续", "definition_unknown": "历史口径未记录",
    "insufficient_atr": "缺少冻结 ATR", "completion_unknown": "完成时间未记录",
    "identity_unknown": "来源未记录", "analysis_failed": "分析失败",
    "session_detail_required": "需要更细的时段行情",
}
DIRECTION_LABELS = {1: "看涨", -1: "看跌", 0: "震荡"}
NEXT_DEFINITION = (
    "分子为方向命中的合格预测，分母仅含目标 K 线收盘前发布、预测定义已记录且已取得目标 K 线的可评分预测。"
    "比较目标 K 线收盘价与开盘价，震荡带为发布时冻结的 ATR14 × 0.15。"
    "预测在目标 K 线收盘时或之后完成记为过期；弃权、待判定和历史口径缺失均单列。"
)
ORDER_DEFINITION = (
    "分子为毛盈亏大于零的已结束模拟订单，分母仅含明确触发止盈或止损的模拟订单。"
    "观察窗口从分析完成到同一数据流下一轮提交，以发布后的完整 OHLC K 线模拟，"
    "TP1 全部退出、每次 1 单位；不含手续费与滑点。未成交、窗口结束仍持有及"
    "K 线内成交/止盈/止损先后不明的订单单列。"
)


def _identity_key(identity: dict) -> tuple:
    return tuple(sorted(identity.items()))


def _identity_caption(identity: dict) -> str:
    return f"{identity.get('symbol', '未知标的')} · {instrument_caption(identity)}"


def _status_text(result: dict) -> str:
    status = result.get("status", "")
    if status == "scored":
        return "方向命中" if result.get("correct") else "方向未中"
    return STATUS_LABELS.get(status, "待评估")


def _elapsed(seconds) -> str:
    if seconds is None:
        return "未记录"
    seconds = float(seconds)
    if seconds < 60:
        return f"{seconds:.1f} 秒"
    return f"{int(seconds // 60)} 分 {seconds % 60:.0f} 秒"


def _timestamp(value) -> str:
    return datetime.fromtimestamp(value / 1000).strftime("%m-%d %H:%M") if value else "未记录"


class HistoryMetricsWorker(QThread):
    ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, records_dir: Path):
        super().__init__()
        self.records_dir = records_dir
        self.cancel_token = Event()

    def run(self) -> None:
        try:
            report = build_history_metrics(self.records_dir, limit=200,
                                           cancel_token=self.cancel_token)
            if not self.cancel_token.is_set():
                self.ready.emit(report)
        except Exception as exc:  # noqa: BLE001 - report failures across the Qt worker boundary.
            if not self.cancel_token.is_set():
                self.failed.emit(str(exc))


class DashboardWidget(QWidget):
    instrument_requested = pyqtSignal(dict)
    record_requested = pyqtSignal(str)
    add_current_requested = pyqtSignal()
    watchlist_changed = pyqtSignal(list)
    analyze_requested = pyqtSignal(dict)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("dashboard")
        self.settings = settings
        self.records_dir = RECORDS_PENDING_DIR
        self.report: dict = {}
        self._worker = None
        self._stopped = False
        self._refresh_pending = False
        self._visible_rows: list[dict] = []
        self._selected_record: dict | None = None
        general = settings.general
        self._active_instrument = {
            "symbol": general.last_symbol, "source": general.last_data_source,
            "exchange": general.last_tradingview_exchange, "timeframe": general.last_timeframe,
        }
        self._build_ui()
        self.set_watchlist(getattr(general, "watchlist", []))
        self.set_active_instrument(self._active_instrument)
        theme_manager().changed.connect(self._apply_style)
        self._apply_style()
        QTimer.singleShot(0, self.refresh)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("dashboardScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("dashboardBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(16)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        header = QHBoxLayout()
        title = QLabel("主页")
        title.setObjectName("dashboardTitle")
        header.addWidget(title)
        header.addStretch()
        self.refresh_button = QPushButton("刷新结果")
        self.refresh_button.setToolTip("从已保存分析及后续行情快照重新计算，不调用模型或行情服务")
        self.refresh_button.clicked.connect(self.refresh)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("统计数据流"))
        self.stream_filter = QComboBox()
        self.stream_filter.setMinimumWidth(300)
        self.stream_filter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.stream_filter.setAccessibleName("准确率统计的标的、来源、交易所与周期")
        self.stream_filter.setToolTip("每条数据流按品种、行情来源、交易所、周期和复权口径分别统计")
        self.stream_filter.currentIndexChanged.connect(self._scope_changed)
        scope_row.addWidget(self.stream_filter, 1)
        self.sample_label = QLabel("正在读取本地记录…")
        self.sample_label.setObjectName("dashboardMuted")
        scope_row.addWidget(self.sample_label)
        layout.addLayout(scope_row)

        metrics = QGridLayout()
        metrics.setHorizontalSpacing(24)
        self.metrics = {}
        for column, (key, title, tooltip) in enumerate((
            ("next", "下根 K 线方向准确率", NEXT_DEFINITION),
            ("order", "订单情景胜率", ORDER_DEFINITION),
            ("potential", "模拟毛收益 / 风险", ORDER_DEFINITION),
            ("elapsed", "最近分析耗时", "从分析提交到完整分析结果保存的时长；缺少完成时间的历史记录显示未记录。"),
        )):
            block = QWidget()
            box = QVBoxLayout(block)
            box.setContentsMargins(0, 6, 0, 8)
            box.setSpacing(5)
            label = QLabel(title)
            label.setObjectName("dashboardMuted")
            label.setToolTip(tooltip)
            value = QLabel("—")
            value.setObjectName("dashboardMetric")
            value.setToolTip(tooltip)
            detail = QLabel("等待记录")
            detail.setWordWrap(True)
            detail.setObjectName("dashboardMuted")
            detail.setToolTip(tooltip)
            box.addWidget(label)
            box.addWidget(value)
            box.addWidget(detail)
            box.addStretch()
            metrics.addWidget(block, 0, column)
            metrics.setColumnStretch(column, 1)
            self.metrics[key] = (value, detail)
        layout.addLayout(metrics)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        results = QFrame()
        results.setObjectName("dashboardSection")
        results.setMinimumWidth(640)
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(16, 16, 16, 16)
        result_layout.setSpacing(12)
        result_header = QHBoxLayout()
        heading = QLabel("最近分析与实际结果")
        heading.setObjectName("dashboardSectionTitle")
        result_header.addWidget(heading)
        result_header.addStretch()
        self.view_filter = QComboBox()
        self.view_filter.addItem("各数据流最新", "latest")
        self.view_filter.addItem("选中数据流历史", "history")
        self.view_filter.currentIndexChanged.connect(self._populate_table)
        result_header.addWidget(self.view_filter)
        result_layout.addLayout(result_header)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("结果类型"))
        self.type_filter = QComboBox()
        for text, value in (("全部", "all"), ("方向已评分", "scored"),
                            ("预测已过期", "expired"), ("待后续行情", "pending"),
                            ("预测弃权", "abstained"), ("不下单", "no_order"),
                            ("模拟订单已结束", "closed"), ("模拟未成交", "unfilled"),
                            ("K 线内先后不明", "ambiguous_intrabar"), ("资料不足", "missing")):
            self.type_filter.addItem(text, value)
        self.type_filter.currentIndexChanged.connect(self._populate_table)
        filter_row.addWidget(self.type_filter)
        filter_row.addStretch()
        hint = QLabel("双击记录查看分析")
        hint.setObjectName("dashboardMuted")
        filter_row.addWidget(hint)
        result_layout.addLayout(filter_row)
        self.table = QTableWidget(0, 7)
        self.table.setObjectName("dashboardResults")
        self.table.setHorizontalHeaderLabels(["品种 / 周期", "来源 / 交易所", "提交时间",
                                              "下根方向", "订单情景", "耗时", "模拟毛 R"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setMinimumHeight(220)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._record_selected)
        self.table.cellDoubleClicked.connect(self._open_record)
        result_layout.addWidget(self.table, 1)
        self.table_status = QLabel("读取记录后显示每条数据流的最新分析。")
        self.table_status.setObjectName("dashboardMuted")
        self.table_status.setWordWrap(True)
        result_layout.addWidget(self.table_status)
        split.addWidget(results)
        self.watchlist = WatchlistPanel()
        self.watchlist.setMinimumWidth(250)
        self.watchlist.setMaximumWidth(410)
        self.watchlist.selected.connect(self._watchlist_selected)
        self.watchlist.add_current_requested.connect(self.add_current_requested)
        self.watchlist.changed.connect(self.watchlist_changed)
        split.addWidget(self.watchlist)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([950, 290])
        layout.addWidget(split, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        comparison = QFrame()
        comparison.setObjectName("dashboardSection")
        comparison_layout = QVBoxLayout(comparison)
        comparison_layout.setContentsMargins(16, 16, 16, 16)
        comparison_layout.setSpacing(10)
        self.detail_title = QLabel("结果追踪")
        self.detail_title.setObjectName("dashboardSectionTitle")
        comparison_layout.addWidget(self.detail_title)
        self.detail_text = QLabel("尚无已保存分析。进入分析工作区后，完成的分析会在这里显示。")
        self.detail_text.setWordWrap(True)
        self.detail_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        comparison_layout.addWidget(self.detail_text)
        self.open_record_button = QPushButton("查看完整记录")
        self.open_record_button.setEnabled(False)
        self.open_record_button.clicked.connect(lambda: self._open_record())
        comparison_layout.addWidget(self.open_record_button, 0, Qt.AlignmentFlag.AlignLeft)
        bottom.addWidget(comparison, 3)
        action = QFrame()
        action.setObjectName("dashboardSection")
        action_layout = QVBoxLayout(action)
        action_layout.setContentsMargins(16, 16, 16, 16)
        action_title = QLabel("继续分析")
        action_title.setObjectName("dashboardSectionTitle")
        action_layout.addWidget(action_title)
        self.active_label = QLabel()
        self.active_label.setWordWrap(True)
        action_layout.addWidget(self.active_label)
        self.open_workspace_button = QPushButton("打开分析工作区")
        self.open_workspace_button.setObjectName("primaryButton")
        self.open_workspace_button.clicked.connect(
            lambda: self.instrument_requested.emit(dict(self._active_instrument)))
        action_layout.addWidget(self.open_workspace_button)
        self.analyze_button = QPushButton("获取行情并分析")
        self.analyze_button.setToolTip("使用所选标的和已配置周期获取行情，再提交分析")
        self.analyze_button.clicked.connect(
            lambda: self.analyze_requested.emit(dict(self._active_instrument)))
        action_layout.addWidget(self.analyze_button)
        action_layout.addStretch()
        bottom.addWidget(action, 1)
        layout.addLayout(bottom)
        self.methodology = QLabel("方向预测与订单情景分别统计。订单结果为 1 单位 OHLC 情景模拟，"
                                  "不含手续费与滑点；R 为毛盈亏除以入场至止损的单位风险。")
        self.methodology.setObjectName("dashboardMuted")
        self.methodology.setWordWrap(True)
        self.methodology.setToolTip(NEXT_DEFINITION + "\n\n" + ORDER_DEFINITION)
        layout.addWidget(self.methodology)
        self.load_status = QLabel()
        self.load_status.setObjectName("dashboardMuted")
        self.load_status.setWordWrap(True)
        layout.addWidget(self.load_status)

    def _apply_style(self, _mode=None) -> None:
        # The application remaps inline QSS from the canonical dark palette.
        # QColor table items below use the resolved palette directly.
        colors = palette("dark")
        self.setStyleSheet(f"""
            QWidget#dashboardBody {{ background: {colors['canvas']}; }}
            QFrame#dashboardSection, QWidget#watchlistPanel {{
                background: {colors['panel']}; border: 1px solid {colors['border']}; border-radius: 5px;
            }}
            QLabel#dashboardTitle {{ font-size: 27px; font-weight: 600; }}
            QLabel#dashboardSectionTitle {{ font-size: 17px; font-weight: 600; }}
            QLabel#dashboardMetric {{ font-size: 26px; font-weight: 600; }}
            QLabel#dashboardMuted {{ color: {colors['muted']}; }}
            QTableWidget#dashboardResults {{ border: none; background: {colors['panel']}; }}
            QTableWidget#dashboardResults::item {{ padding: 7px; border-bottom: 1px solid {colors['border']}; }}
            QTreeWidget#watchlistEntries {{ border: none; background: {colors['panel']}; }}
            QTreeWidget#watchlistEntries::item {{ padding: 12px 8px; border-bottom: 1px solid {colors['border']}; }}
        """)
        self._recolor_rows()

    def refresh(self) -> None:
        if self._stopped:
            return
        if self._worker is not None:
            self._refresh_pending = True
            return
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("正在读取…")
        self.load_status.setText("正在读取已保存分析与后续行情快照…")
        worker = HistoryMetricsWorker(Path(self.records_dir))
        self._worker = worker
        worker.ready.connect(self._apply_report)
        worker.failed.connect(self._load_failed)
        worker.finished.connect(self._worker_finished)
        worker.start()

    def _worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("刷新结果")
        if self._refresh_pending and not self._stopped:
            self._refresh_pending = False
            self.refresh()

    def _load_failed(self, error: str) -> None:
        self.load_status.setText("本地记录读取失败，可点击“刷新结果”重试。")
        self.load_status.setToolTip(error)

    def _apply_report(self, report: dict) -> None:
        if self._stopped:
            return
        previous = self.stream_filter.currentData()
        self.report = report
        latest_by_key = {_identity_key(row["identity"]): row for row in report.get("latest", [])}
        groups = sorted(report.get("by_identity", []),
                        key=lambda group: latest_by_key.get(_identity_key(group["identity"]), {}).get(
                            "submitted_at_ms", 0), reverse=True)
        self.stream_filter.blockSignals(True)
        self.stream_filter.clear()
        for group in groups:
            identity = group["identity"]
            self.stream_filter.addItem(_identity_caption(identity), identity)
        if previous:
            for index in range(self.stream_filter.count()):
                if self.stream_filter.itemData(index) == previous:
                    self.stream_filter.setCurrentIndex(index)
                    break
        self.stream_filter.blockSignals(False)
        self.stream_filter.setEnabled(bool(groups))
        self._scope_changed()
        errors = len(report.get("read_errors", []))
        self.load_status.setText(
            f"本地记录 · 最近 {report.get('files_read', 0)} 份文件，最多 {report.get('history_limit', 200)} 份"
            f" · 更新于 {datetime.now():%H:%M:%S}"
            + (f" · {errors} 份文件读取失败" if errors else "")
        )
        self.load_status.setToolTip("仅使用已保存的分析与行情快照；点击刷新不会请求模型或行情服务。")

    def _scope_changed(self, _index=None) -> None:
        identity = self.stream_filter.currentData()
        group = next((group for group in self.report.get("by_identity", [])
                      if group["identity"] == identity), {})
        count = group.get("samples", 0)
        self.sample_label.setText(f"{count} 次分析 · 同一数据流" if count else "尚无已保存分析")
        forecast = group.get("next_bar", {})
        orders = group.get("orders", {})
        self._set_metric("next", forecast.get("accuracy"),
                         f"命中 {forecast.get('correct', 0)} / 可评分 {forecast.get('denominator', 0)}")
        self._set_metric("order", orders.get("win_rate"),
                         f"获利 {orders.get('wins', 0)} / 已结束 {orders.get('denominator', 0)}")
        next_counts = forecast.get("counts", {})
        order_counts = orders.get("counts", {})
        self.metrics["next"][1].setText(self.metrics["next"][1].text() + "\n"
            f"过期 {next_counts.get('expired', 0)} · 待判定 {next_counts.get('pending', 0)} · 弃权 {next_counts.get('abstained', 0)}")
        if next_counts.get("definition_unknown", 0):
            self.metrics["next"][1].setText(self.metrics["next"][1].text()
                + f" · 口径缺失 {next_counts['definition_unknown']}")
        self.metrics["order"][1].setText(self.metrics["order"][1].text() + "\n"
            f"不下单 {order_counts.get('no_order', 0)} · 未成交 {order_counts.get('unfilled', 0)} · 路径不明 {order_counts.get('ambiguous_intrabar', 0)}")
        gross = orders.get("mean_gross_return")
        risk = orders.get("mean_risk_multiple")
        self.metrics["potential"][0].setText(f"{gross:+.2%}" if gross is not None else "—")
        self.metrics["potential"][1].setText(
            f"平均 {risk:+.2f} R · {orders.get('denominator', 0)} 个已结束情景\n每次 1 单位，费用前"
            if risk is not None else "尚无已结束模拟订单\n每次 1 单位，费用前")
        latest = next((row for row in self.report.get("latest", []) if row["identity"] == identity), None)
        self.metrics["elapsed"][0].setText(_elapsed(latest.get("elapsed_seconds")) if latest else "—")
        self.metrics["elapsed"][1].setText(
            f"提交于 {_timestamp(latest['submitted_at_ms'])}\n当前数据流最近一次" if latest else "完成分析后显示")
        if identity:
            if all(str(identity.get(key, "")) == str(self._active_instrument.get(key, ""))
                   for key in ("symbol", "source", "exchange", "timeframe")):
                self._active_instrument = {**identity, **self._active_instrument}
            else:
                self._active_instrument = dict(identity)
            self._update_active_label()
        self._populate_table()
        if latest:
            self._show_record(latest)
        elif not self.report.get("records"):
            self._show_empty_detail()
        details = []
        for name, counts in (("下根方向", next_counts), ("订单情景", order_counts)):
            details.append(name + "：" + "；".join(
                f"{STATUS_LABELS.get(status, '已评分' if status == 'scored' else status)} {number}"
                for status, number in counts.items()))
        self.sample_label.setToolTip("\n".join(details))

    def _set_metric(self, key: str, rate, description: str) -> None:
        self.metrics[key][0].setText(f"{rate:.1%}" if rate is not None else "—")
        self.metrics[key][1].setText(description)

    def _populate_table(self, _index=None) -> None:
        mode = self.view_filter.currentData()
        rows = self.report.get("latest" if mode == "latest" else "records", [])
        if mode != "latest":
            identity = self.stream_filter.currentData()
            rows = [row for row in rows if row["identity"] == identity]
        kind = self.type_filter.currentData()
        rows = [row for row in rows if self._matches_type(row, kind)]
        self._visible_rows = sorted(rows, key=lambda row: row["submitted_at_ms"], reverse=True)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._visible_rows))
        for index, row in enumerate(self._visible_rows):
            identity, order = row["identity"], row["order"]
            source = source_label(identity.get("source", ""))
            if identity.get("exchange"):
                source += f" · {identity['exchange']}"
            values = [f"{identity.get('symbol', '')} · {identity.get('timeframe', '')}", source,
                      _timestamp(row.get("submitted_at_ms")), _status_text(row["next_bar"]),
                      _status_text(order), _elapsed(row.get("elapsed_seconds")),
                      f"{order['risk_multiple']:+.2f} R" if order.get("risk_multiple") is not None else "—"]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text + "\n" + _identity_caption(identity))
                if column >= 5:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(index, column, item)
        self.table.blockSignals(False)
        self._recolor_rows()
        self.table_status.setText(
            f"{len(rows)} 条结果 · " + ("每条数据流仅显示最新分析" if mode == "latest" else "选中数据流的已保存分析")
            if rows else ("当前筛选没有记录。可更换结果类型或统计数据流。" if self.report.get("records")
                          else "尚无分析记录。完成首次分析后，将自动出现结果与可用统计。"))

    @staticmethod
    def _matches_type(row: dict, kind: str) -> bool:
        statuses = {row["next_bar"]["status"], row["order"]["status"]}
        if kind == "all":
            return True
        if kind == "closed":
            return bool(statuses & {"take_profit", "stop_loss"})
        if kind == "missing":
            return bool(statuses & {"completion_unknown", "identity_unknown", "definition_unknown",
                                    "insufficient_atr", "history_gap", "session_detail_required",
                                    "partial_issue_bar", "no_post_issue_bars", "analysis_failed",
                                    "invalid_order", "gap_invalidates_order"})
        return kind in statuses

    def _recolor_rows(self) -> None:
        colors = palette()
        for index, row in enumerate(self._visible_rows):
            for column, result in ((3, row["next_bar"]), (4, row["order"])):
                status = result["status"]
                color = colors["muted"]
                if status in {"expired", "pending", "ambiguous_intrabar"}:
                    color = colors["accent"]
                elif status == "take_profit" or (status == "scored" and result.get("correct")):
                    color = colors["up"]
                elif status == "stop_loss" or status == "scored":
                    color = colors["down"]
                item = self.table.item(index, column)
                if item is not None:
                    item.setForeground(QColor(color))

    def _record_selected(self) -> None:
        index = self.table.currentRow()
        if 0 <= index < len(self._visible_rows):
            row = self._visible_rows[index]
            self.set_active_instrument(row["identity"])
            self._show_record(row)

    def _show_record(self, row: dict) -> None:
        self._selected_record = row
        forecast, order = row["next_bar"], row["order"]
        self.detail_title.setText(f"结果追踪 · {row['identity'].get('symbol', '')} {row['identity'].get('timeframe', '')}")
        expected = DIRECTION_LABELS.get(forecast.get("expected_direction"), "未给出方向")
        actual = DIRECTION_LABELS.get(forecast.get("actual_direction"), "尚无可评分方向")
        lines = [f"下根预测：{expected} · {_status_text(forecast)}；实际：{actual}。"]
        timing = forecast.get("timing") or {}
        if timing.get("status") == "on_time":
            lines.append(f"发布时距目标 K 线收盘 {_elapsed(timing.get('remaining_ms', 0) / 1000)}。")
        if forecast.get("status") == "expired":
            late_by = timing.get("late_by_ms", forecast.get("late_by_ms", 0))
            lines.append(f"分析完成时目标 K 线已收盘 {_elapsed(late_by / 1000)}，已从准确率分母排除。")
        if forecast.get("observed_open") is not None:
            lines.append(f"目标 K 线：开盘 {forecast['observed_open']:g} → 收盘 {forecast['observed_close']:g}。")
        lines.append(f"订单情景：{_status_text(order)}。")
        if order.get("gross_pnl_per_unit") is not None:
            lines.append(f"模拟毛盈亏 {order['gross_pnl_per_unit']:+.4g} / 单位，"
                         f"毛收益 {order['gross_return']:+.2%}，{order['risk_multiple']:+.2f} R；费用前。")
        elif order.get("unrealized_gross_pnl_per_unit") is not None:
            lines.append(f"窗口结束时模拟浮动毛盈亏 {order['unrealized_gross_pnl_per_unit']:+.4g} / 单位；尚未结束。")
        if order.get("duration_max_ms") is not None:
            lines.append(f"模拟持有时长：{_elapsed(order.get('duration_min_ms', 0) / 1000)}"
                         f"至 {_elapsed(order['duration_max_ms'] / 1000)}（K 线粒度区间）。")
        if forecast.get("status") == "pending":
            remaining = timing.get("scheduled_remaining_ms")
            if timing.get("close_status") == "session_detail_required":
                lines.append("待交易时段资料核验目标 K 线实际收盘时间，暂不计评分。")
            elif remaining is not None and remaining > 0:
                lines.append(f"发布时距预计收盘 {_elapsed(remaining / 1000)}；待后续行情核验目标 K 线，暂不计评分。")
            elif remaining is not None:
                lines.append(f"发布时超出预计收盘 {_elapsed(abs(remaining) / 1000)}；待后续行情核验目标 K 线，暂不计评分。")
            else:
                lines.append("待同一数据流后续行情核验目标 K 线，暂不计评分。")
        if forecast.get("status") == "completion_unknown":
            lines.append("这份历史记录缺少完成时间，无法按发布时间核定预测时效。")
        if forecast.get("status") == "definition_unknown":
            lines.append("这份历史记录缺少发布时的预测定义，单独保留，不计入准确率。")
        lines.append(f"提交 {_timestamp(row.get('submitted_at_ms'))} · 分析耗时 {_elapsed(row.get('elapsed_seconds'))}。")
        self.detail_text.setText("\n".join(lines))
        self.open_record_button.setEnabled(bool(row.get("record_path")))

    def _show_empty_detail(self) -> None:
        self._selected_record = None
        self.detail_title.setText("结果追踪")
        self.detail_text.setText("尚无已保存分析。进入分析工作区后，完成的分析会在这里显示。")
        self.open_record_button.setEnabled(False)

    def _open_record(self, row_index=None, _column=None) -> None:
        row = self._selected_record
        if row_index is not None and 0 <= row_index < len(self._visible_rows):
            row = self._visible_rows[row_index]
        if row and row.get("record_path"):
            self.record_requested.emit(str(row["record_path"]))

    def set_watchlist(self, entries: list[dict]) -> None:
        self.watchlist.set_entries(entries)
        for entry in entries:
            if all(str(entry.get(key, "")) == str(self._active_instrument.get(key, ""))
                   for key in ("symbol", "source", "exchange", "timeframe")):
                self._active_instrument = dict(entry)
                break
        self.watchlist.set_active_instrument(self._active_instrument)

    def _watchlist_selected(self, instrument: dict) -> None:
        self.set_active_instrument(instrument)

    def set_active_instrument(self, instrument: dict) -> None:
        for index in range(self.stream_filter.count()):
            identity = self.stream_filter.itemData(index)
            if all(str(identity.get(key, "")) == str(instrument.get(key, ""))
                   for key in ("symbol", "source", "exchange", "timeframe")):
                self.stream_filter.setCurrentIndex(index)
                break
        # Keep the saved watchlist identity and news query through scope changes.
        self._active_instrument = dict(instrument)
        self._update_active_label()
        self.watchlist.set_active_instrument(instrument)

    def _update_active_label(self) -> None:
        self.active_label.setText(f"{self._active_instrument.get('symbol', '选择标的')}\n"
                                  f"{instrument_caption(self._active_instrument)}")
        available = bool(self._active_instrument.get("symbol"))
        self.open_workspace_button.setEnabled(available)
        self.analyze_button.setEnabled(available and self._active_instrument.get("source") != "unknown")

    def shutdown(self) -> None:
        self._stopped = True
        self._refresh_pending = False
        worker = self._worker
        if worker is not None:
            worker.cancel_token.set()
            worker.ready.disconnect(self._apply_report)
            worker.failed.disconnect(self._load_failed)
            worker.finished.disconnect(self._worker_finished)
            self._worker = None
            retire_worker(worker)


DashboardPanel = DashboardWidget
