"""Desktop workspace navigation and independent concurrent timeframe results."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
from __future__ import annotations

import copy
import time
from uuid import uuid4

from PyQt6.QtCore import Qt, QThread
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pa_agent.gui.worker_lifetime import retire_worker


class TerminalWorkspace:
    """Keep the established chart and analysis panels inside a two-workspace shell."""

    def _build_terminal_shell(self, shell):
        from pa_agent.gui.dashboard import DashboardWidget
        from pa_agent.gui.news_panel import NewsPanel
        from pa_agent.gui.workbench_navigation import WorkbenchNavigation

        self._pages = QStackedWidget()
        workbench = self._build_workbench()
        self._dashboard = DashboardWidget(self._ctx.settings)
        self._news_panel = NewsPanel(self._ctx)
        self._page_widgets = {"home": self._dashboard, "chart": workbench,
                              "news": self._news_panel, "settings": self._build_settings_hub()}
        for page in self._page_widgets.values():
            self._pages.addWidget(page)
        self._navigation = WorkbenchNavigation([
            ("home", "主页总览", lambda: self._show_terminal_page("home")),
            ("chart", "分析工作区", lambda: self._show_terminal_page("chart")),
            ("news", "标的资讯", lambda: self._show_terminal_page("news")),
            ("review", "增量复盘", self._open_review_dialog),
            ("settings", "设置", lambda: self._show_terminal_page("settings")),
            ("help", "帮助", lambda: self._open_help("quickstart")),
        ])
        shell.addWidget(self._navigation)
        shell.addWidget(self._pages, 1)
        self._dashboard.instrument_requested.connect(self._open_watchlist_instrument)
        self._dashboard.analyze_requested.connect(self._analyze_watchlist_instrument)
        self._dashboard.add_current_requested.connect(self._add_current_watchlist)
        self._dashboard.watchlist_changed.connect(self._save_watchlist)
        self._dashboard.record_requested.connect(self._open_saved_result)
        self._news_panel.manage_requested.connect(self._open_data_sources_dialog)
        self._news_panel.settings_changed.connect(self._news_settings_changed)
        self._news_panel.snapshots_ready.connect(self._update_news_caption)
        self._sync_terminal_instrument()
        self._show_terminal_page("home")
        guide = QAction("使用指南", self)
        guide.setShortcut("F1")
        guide.triggered.connect(lambda: self._open_help("quickstart"))
        self.addAction(guide)

    def _show_terminal_page(self, name):
        self._pages.setCurrentWidget(self._page_widgets[name])
        self._navigation.set_current(name)
        if name == "home":
            self._dashboard.refresh()
        if name == "news":
            self._sync_terminal_instrument()

    def _save_terminal_settings(self):
        from pa_agent.config.paths import SETTINGS_JSON_PATH
        from pa_agent.config.settings import save_settings
        save_settings(self._ctx.settings, SETTINGS_JSON_PATH)

    def _news_settings_changed(self):
        self._save_terminal_settings()
        self._update_news_caption()

    def _build_settings_hub(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(18)
        title = QLabel("设置")
        title.setObjectName("dashboardTitle")
        root.addWidget(title)
        form = QFormLayout()
        form.setSpacing(16)
        self._theme_mode_combo = QComboBox()
        for label, mode in (("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")):
            self._theme_mode_combo.addItem(label, mode)
        index = self._theme_mode_combo.findData(self._ctx.settings.general.theme_mode)
        self._theme_mode_combo.setCurrentIndex(max(index, 0))
        self._theme_mode_combo.currentIndexChanged.connect(self._change_terminal_theme)
        form.addRow("界面主题", self._theme_mode_combo)
        self._incremental_profile_combo = QComboBox()
        self._incremental_profile_combo.addItem("完整历史上下文（默认）", "full")
        self._incremental_profile_combo.addItem("实验：缓存增量上下文（保留完整基表）", "cached_delta")
        incremental_note = (
            "实验模式仍保留完整历史基表。本次固定历史样本未见明显用量节省，判断可能变化。"
            "缓存收益取决于服务商的实际命中；默认使用完整历史上下文。"
        )
        self._incremental_profile_combo.setItemData(1, incremental_note, Qt.ItemDataRole.ToolTipRole)
        self._incremental_profile_combo.setToolTip(incremental_note)
        self._incremental_profile_combo.setCurrentIndex(
            max(0, self._incremental_profile_combo.findData(self._ctx.settings.prompt.incremental_context_mode)))
        self._incremental_profile_combo.currentIndexChanged.connect(self._change_incremental_profile)
        form.addRow("连续分析上下文", self._incremental_profile_combo)
        root.addLayout(form)
        for label, description, callback in (
            ("AI 模型", "选择官方 API、本地 Harness 和模型参数。", self._open_ai_model_settings_dialog),
            ("行情与 MCP 数据源", "管理行情授权、资讯服务和已验证的 MCP 工具。", self._open_data_sources_dialog),
            ("通用与图表设置", "分析历史窗口、决策倾向、持续分析和图表显示。", self._open_general_settings_dialog),
            ("导出当前分析", "导出当前主周期的分析记录。各周期详情中可单独导出。", self._open_analysis_export),
            ("手动查询资讯", "检索已配置的信息工具并选取资料加入分析。", self._open_information_dialog),
        ):
            row = QHBoxLayout()
            button = QPushButton(label)
            button.setMinimumWidth(190)
            button.setMinimumHeight(42)
            button.clicked.connect(callback)
            row.addWidget(button)
            caption = QLabel(description)
            caption.setObjectName("mutedLabel")
            caption.setWordWrap(True)
            row.addWidget(caption, 1)
            root.addLayout(row)
        root.addStretch()
        return page

    def _change_terminal_theme(self):
        from pa_agent.gui.theme import apply_theme
        self._ctx.settings.general.theme_mode = self._theme_mode_combo.currentData()
        self._save_terminal_settings()
        apply_theme(QApplication.instance(), self._ctx.settings.general.theme_mode)

    def _change_incremental_profile(self):
        self._ctx.settings.prompt.incremental_context_mode = self._incremental_profile_combo.currentData()
        self._save_terminal_settings()

    def _current_instrument(self):
        source = self._current_data_source_kind()
        exchange = self._tv_exchange_text() if source == "tradingview" else ""
        from pa_agent.data.factory import source_profile
        profile = source_profile(source, self._ctx.settings)
        if profile is not None:
            exchange = getattr(profile, "exchange", "") or exchange
        entry = {"symbol": self._symbol_combo.currentText().strip(), "source": source,
                 "exchange": exchange, "timeframe": self._tf_combo.currentText(),
                 "adjustment": "provider"}
        for saved in self._ctx.settings.general.watchlist:
            if all(str(saved.get(key, "")) == str(entry.get(key, ""))
                   for key in ("symbol", "source", "exchange", "timeframe")):
                entry.update(saved)
                break
        return entry

    def _sync_terminal_instrument(self):
        if not hasattr(self, "_news_panel"):
            return
        instrument = self._current_instrument()
        self._dashboard.set_active_instrument(instrument)
        self._news_panel.set_instrument(instrument)
        self._update_news_caption()

    def _update_news_caption(self, *_):
        if not hasattr(self, "_news_panel"):
            return
        instrument = self._current_instrument()
        count = len(self._news_panel.context_for_analysis())
        self._news_caption.setText(f"{instrument['symbol']} 资讯 · {count} 份有效资料自动附加")

    def _save_watchlist(self, entries):
        self._ctx.settings.general.watchlist = [dict(entry) for entry in entries]
        self._save_terminal_settings()
        self._dashboard.set_watchlist(entries)

    def _add_current_watchlist(self):
        entry = self._current_instrument()
        entries = list(self._ctx.settings.general.watchlist)
        fields = ("source", "exchange", "symbol", "timeframe")
        if not any(all(item.get(key, "") == entry.get(key, "") for key in fields) for item in entries):
            entry.update(id=str(uuid4()), label=entry.get("label") or entry["symbol"],
                         news_query=entry.get("news_query") or entry["symbol"])
            entries.append(entry)
            self._save_watchlist(entries)
        self._status_bar.showMessage(f"已保存自选：{entry['symbol']} · {entry['timeframe']}")

    def _open_watchlist_instrument(self, entry):
        if self._analysis_in_progress:
            self._status_bar.showMessage("请先完成或取消当前分析，再切换标的。")
            return False
        source = str(entry.get("source", ""))
        if self._data_source_combo.findData(source) < 0:
            QMessageBox.information(self, "来源未启用", "请在设置中启用这条自选对应的数据源。")
            return False
        self._select_data_source_kind(source, switch=source != self._current_data_source_kind())
        exchange = str(entry.get("exchange", ""))
        self._tv_exchange_combo.blockSignals(True)
        index = self._tv_exchange_combo.findData(exchange)
        if index < 0:
            self._tv_exchange_combo.addItem(exchange, exchange)
            index = self._tv_exchange_combo.count() - 1
        self._tv_exchange_combo.setCurrentIndex(index)
        self._tv_exchange_combo.blockSignals(False)
        symbol, timeframe = str(entry.get("symbol", "")), str(entry.get("timeframe", "15m"))
        self._symbol_combo.blockSignals(True)
        self._symbol_combo.setCurrentText(symbol)
        self._symbol_combo.blockSignals(False)
        self._tf_combo.blockSignals(True)
        if self._tf_combo.findText(timeframe) < 0:
            self._tf_combo.addItem(timeframe)
        self._tf_combo.setCurrentText(timeframe)
        self._tf_combo.blockSignals(False)
        self._apply_tv_exchange_to_source(self._ctx.data_source)
        self._persist_tradingview_exchange()
        self._on_symbol_or_tf_changed(symbol, timeframe)
        self._sync_terminal_instrument()
        self._show_terminal_page("chart")
        return True

    def _analyze_watchlist_instrument(self, entry):
        if self._open_watchlist_instrument(entry):
            self._on_submit_analysis()

    def _open_saved_result(self, path):
        from pa_agent.gui.record_result_dialog import RecordResultDialog
        try:
            dialog = RecordResultDialog.from_path(path, settings=self._ctx.settings, parent=self)
            dialog.exec()
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "记录无法打开", str(exc))

    def _build_timeframe_controls(self, layout):
        self._timeframe_button = QToolButton()
        self._timeframe_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._timeframe_menu = QMenu(self._timeframe_button)
        self._timeframe_menu.aboutToShow.connect(self._rebuild_timeframe_menu)
        self._timeframe_button.setMenu(self._timeframe_menu)
        self._timeframe_button.setToolTip("勾选 1 至 6 个周期，各周期独立并发分析；未勾选时仅分析当前图表周期")
        self._update_timeframe_caption()
        layout.addWidget(self._timeframe_button)

    def _selected_analysis_timeframes(self):
        choices = self._ctx.settings.general.analysis_timeframes
        return list(choices) if choices else [self._tf_combo.currentText()]

    def _update_timeframe_caption(self):
        if not hasattr(self, "_timeframe_button"):
            return
        selected = self._selected_analysis_timeframes()
        self._timeframe_button.setText(f"分析周期（{len(selected)}）")
        self._timeframe_button.setToolTip("同步分析：" + " / ".join(selected) + "；勾选最多 6 个周期")

    def _rebuild_timeframe_menu(self):
        self._timeframe_menu.clear()
        selected = self._selected_analysis_timeframes()
        for index in range(self._tf_combo.count()):
            timeframe = self._tf_combo.itemText(index)
            action = self._timeframe_menu.addAction(timeframe)
            action.setCheckable(True)
            action.setChecked(timeframe in selected)
            action.setEnabled(not self._analysis_in_progress)
            action.triggered.connect(lambda checked, tf=timeframe: self._toggle_analysis_timeframe(tf, checked))
        self._timeframe_menu.addSeparator()
        current = self._timeframe_menu.addAction("仅分析当前图表周期")
        current.setEnabled(not self._analysis_in_progress)
        current.triggered.connect(self._reset_analysis_timeframes)

    def _reset_analysis_timeframes(self):
        self._ctx.settings.general.analysis_timeframes = []
        self._save_terminal_settings()
        self._update_timeframe_caption()

    def _toggle_analysis_timeframe(self, timeframe, checked):
        selected = self._selected_analysis_timeframes()
        if checked and timeframe not in selected:
            if len(selected) >= 6:
                self._status_bar.showMessage("最多同时分析 6 个周期。")
                return
            selected.append(timeframe)
        elif not checked and timeframe in selected:
            selected.remove(timeframe)
        self._ctx.settings.general.analysis_timeframes = selected
        self._save_terminal_settings()
        self._update_timeframe_caption()

    def _build_batch_status(self, layout):
        row = QHBoxLayout()
        row.addWidget(QLabel("周期进度"))
        self._batch_selector = QComboBox()
        self._batch_selector.setMinimumWidth(230)
        self._batch_selector.currentIndexChanged.connect(self._select_batch_stream)
        row.addWidget(self._batch_selector)
        self._inspect_result_button = QPushButton("查看该周期完整结果")
        self._inspect_result_button.setEnabled(False)
        self._inspect_result_button.clicked.connect(self._inspect_batch_result)
        row.addWidget(self._inspect_result_button)
        row.addStretch()
        self._news_caption = QLabel("当前标的资讯")
        self._news_caption.setObjectName("mutedLabel")
        row.addWidget(self._news_caption)
        news = QPushButton("查看资讯")
        news.clicked.connect(lambda: self._show_terminal_page("news"))
        row.addWidget(news)
        layout.addLayout(row)
        self._batch_summary = QLabel("选择多个周期后，同时分析各自的已收盘行情并比较方向与交易建议。")
        self._batch_summary.setObjectName("mutedLabel")
        self._batch_summary.setWordWrap(True)
        layout.addWidget(self._batch_summary)

    def _start_concurrent_analysis(self, symbol, timeframe, bar_count, snapshot_bars, *, force_incremental=False):
        from pa_agent.gui.multi_timeframe_worker import MultiTimeframeWorker
        bar_count = self._ctx.settings.general.analysis_bar_count
        self._sync_buffer_from_snapshot_bars(snapshot_bars)
        self._sync_terminal_instrument()
        selected = self._selected_analysis_timeframes()
        if not selected or len(selected) > 6:
            return
        identity = self._current_instrument()
        self._batch_primary_timeframe = timeframe if timeframe in selected else selected[0]
        self._batch_trigger_timeframe = timeframe
        from pa_agent.data.bar_close_wait import current_forming_ts
        forming_ts = current_forming_ts(list(snapshot_bars), timeframe, symbol=symbol,
                                         now_ms=self._reference_now_ms()) if snapshot_bars else None
        self._keep_analysis_submit_closed_ts = next(
            (int(bar.ts_open) for bar in snapshot_bars if int(bar.ts_open) != forming_ts), None)
        self._batch_frames, self._batch_records, self._batch_buffers = {}, {}, {}
        self._batch_errors = {}
        self._batch_selector.blockSignals(True)
        self._batch_selector.clear()
        for tf in selected:
            self._batch_selector.addItem(f"{tf} · 准备行情", tf)
        self._batch_selector.setCurrentIndex(selected.index(self._batch_primary_timeframe))
        self._batch_selector.blockSignals(False)
        self._inspect_result_button.setEnabled(False)
        self._batch_summary.setText(f"{symbol} · {len(selected)} 个周期并发分析 · 目标每周期 {bar_count} 根已收盘 K 线")
        self._analysis_in_progress = True
        self._last_analysis_had_error = False
        self._update_ai_mode_label()
        self._task_started_at = time.monotonic()
        self._task_stage = "准备各周期行情"
        self._set_chart_refresh_paused(True)
        self._update_submit_button_state()
        self._flow_bar.reset_all()
        self._summary_strip.reset()
        self._chart_widget.clear_decision_overlay()
        self._chart_widget.clear_support_resistance()
        self._stream_panel.clear()
        self._stream_panel.on_analysis_started()
        self._debug_widget.clear()
        self._decision_panel.clear()
        self._future_trend_panel.clear()
        self._decision_tree_panel.clear()
        self._decision_flow_viz_panel.clear()
        self._disable_chat_input()
        self._ai_sidebar.focus_stream()
        self._analysis_previous_record = None
        self._last_analysis_record = None
        self._last_stage1_diagnosis = None
        self._batch_primary_frame_is_current = self._batch_primary_timeframe == timeframe

        # Workers read only copied Python data; they never touch a Qt object.
        ctx = self._ctx
        def quote_snapshot(tf):
            quote = dict(ctx.market_observation)
            if not all(str(quote.get(key, "")) == str(identity.get(key, ""))
                       for key in ("symbol", "source", "exchange")):
                return {}
            quote["observation_timeframe"] = quote.get("timeframe")
            quote["observation_latest_closed_ts"] = quote.get("latest_closed_ts")
            if quote.get("timeframe") != tf:
                quote.pop("latest_closed_ts", None)
            quote["timeframe"] = tf
            quote["quote_scope"] = "shared_current_instrument"
            return quote

        manual = [copy.deepcopy(item) for item in ctx.information_context
                  if not item.get("automatic")]
        information = manual + self._news_panel.context_for_analysis()
        worker = MultiTimeframeWorker(settings=ctx.settings, identity=identity,
            timeframes=selected, target_bars=bar_count, information_context=information,
            quote_snapshot_fn=quote_snapshot,
            initial_bars={timeframe: list(snapshot_bars)} if snapshot_bars else {},
            force_incremental=force_incremental)
        self._worker = worker
        self._cancel_token = worker.cancel_token
        worker_id = self._analysis_worker_id = object()
        def current():
            return self._analysis_worker_id is worker_id and self._ui_is_alive()
        worker.frame_ready.connect(lambda tf, frame: self._batch_frame_ready(tf, frame) if current() else None)
        worker.progress_event.connect(lambda tf, event: self._batch_event(tf, event) if current() else None)
        worker.prompt.connect(lambda tf, stage, system, user: self._batch_prompt(tf, stage, system, user) if current() else None)
        worker.text.connect(lambda tf, stage, kind, text: self._batch_text(tf, stage, kind, text) if current() else None)
        worker.record.connect(lambda tf, record: self._batch_record_ready(tf, record) if current() else None)
        worker.failed.connect(lambda tf, message: self._batch_failed(tf, message) if current() else None)
        worker.completed.connect(lambda result: self._batch_completed(result) if current() else None)
        QThread.finished.__get__(worker).connect(lambda: self._on_worker_done() if current() else None)
        worker.start()
        retire_worker(worker)
        self._decision_badge.setText(f"{len(selected)} 个周期分析中")
        self._status_bar.showMessage("各周期独立并发分析中，可在周期进度中切换查看输出。")

    def _set_batch_status(self, timeframe, status):
        index = self._batch_selector.findData(timeframe)
        if index >= 0:
            self._batch_selector.setItemText(index, f"{timeframe} · {status}")

    def _batch_frame_ready(self, timeframe, frame):
        self._batch_frames[timeframe] = frame
        self._set_batch_status(timeframe, f"{len(frame.bars)} 根 · 等待模型")
        if timeframe == self._batch_primary_timeframe:
            self._last_analysis_frame = frame
            if self._batch_primary_frame_is_current:
                self._chart_widget.set_frame(frame, fit_view=True)
        if timeframe == self._batch_trigger_timeframe and frame.bars:
            self._keep_analysis_submit_closed_ts = int(frame.bars[0].ts_open)

    def _batch_event(self, timeframe, event):
        labels = {"Stage1Started": "阶段一分析中", "Stage1Done": "阶段一完成", "Stage2Started": "阶段二分析中",
                  "Stage2Done": "阶段二完成", "RecordSaved": "已保存", "Cancelled": "已取消",
                  "Stage1Failed": "阶段一失败", "Stage2Failed": "阶段二失败",
                  "Stage1Retry": "阶段一重试", "Stage2Retry": "阶段二重试"}
        label = labels.get(event.name, event.name)
        self._set_batch_status(timeframe, label)
        if timeframe == self._batch_selector.currentData():
            self._on_status_update(label + "…" if event.name in {"Stage1Started", "Stage2Started"} else label)

    def _batch_prompt(self, timeframe, stage, system, user):
        bucket = self._batch_buffers.setdefault(timeframe, {})
        bucket[(stage, "prompt")] = (system, user)
        if timeframe == self._batch_selector.currentData():
            self._stream_panel.on_stage_prompt_ready(stage, system, user)

    def _batch_text(self, timeframe, stage, kind, chunk):
        bucket = self._batch_buffers.setdefault(timeframe, {})
        key = (stage, kind)
        bucket[key] = (bucket.get(key, "") + chunk)[-250_000:]
        if timeframe == self._batch_selector.currentData():
            callback = self._stream_panel.on_reasoning_token if kind == "reasoning" else self._stream_panel.on_content_token
            callback(stage, chunk)

    def _select_batch_stream(self):
        timeframe = self._batch_selector.currentData()
        records = getattr(self, "_batch_records", {})
        self._inspect_result_button.setEnabled(timeframe in records)
        if not self._analysis_in_progress:
            return
        self._stream_panel.clear()
        self._stream_panel.on_analysis_started()
        bucket = self._batch_buffers.get(timeframe, {})
        for stage in ("stage1", "stage2"):
            if (stage, "prompt") in bucket:
                self._stream_panel.on_stage_prompt_ready(stage, *bucket[(stage, "prompt")])
            if bucket.get((stage, "reasoning")):
                self._stream_panel.on_reasoning_token(stage, bucket[(stage, "reasoning")])
            if bucket.get((stage, "content")):
                self._stream_panel.on_content_token(stage, bucket[(stage, "content")])

    def _batch_record_ready(self, timeframe, record):
        self._batch_records[timeframe] = record
        self._set_batch_status(timeframe, "部分结果 / 异常" if record.exception else "已完成")
        self._inspect_result_button.setEnabled(self._batch_selector.currentData() in self._batch_records)

    def _batch_failed(self, timeframe, message):
        self._batch_errors[timeframe] = message
        self._set_batch_status(timeframe, "失败 · " + message[:70])

    def _batch_completed(self, result):
        self._batch_records.update(result.records)
        self._batch_errors.update(result.errors)
        self._last_analysis_had_error = bool(result.errors)
        parts = []
        directions = {"bullish": "偏多", "bearish": "偏空", "neutral": "震荡", "up": "偏多", "down": "偏空"}
        for row in result.summary.get("timeframes", []):
            tf = row["timeframe"]
            window = result.history_windows.get(tf, {})
            bars = window.get("actual_bars", len(self._batch_frames[tf].bars) if tf in self._batch_frames else 0)
            parts.append(f"{tf} {directions.get(row.get('direction'), row.get('direction') or '方向待定')} / "
                         f"{row.get('order_type') or '无决策'} · {bars} 根")
        conflicts = result.summary.get("conflicts", [])
        complete = sum(not record.exception for record in result.records.values())
        if complete < 2:
            comparison = "仅 1 个周期完成，可单独查看结果。" if complete else "尚无已完成周期可供比较。"
        else:
            comparison = "；".join(item["message"] for item in conflicts) if conflicts else "已完成周期未发现方向或交易建议冲突。"
        errors = "；".join(f"{tf}：{message}" for tf, message in result.errors.items())
        self._batch_summary.setText("跨周期规则汇总：" + "；".join(parts) + "\n" + comparison +
                                    ("\n未完成周期：" + errors if errors else ""))
        primary = result.records.get(self._batch_primary_timeframe)
        if primary is not None and self._batch_primary_frame_is_current:
            # One delivery to the existing primary session; inspecting other records is read-only.
            self._last_analysis_frame = self._batch_frames.get(self._batch_primary_timeframe)
            self._stream_panel.clear()
            self._on_record_ready(primary)
            self._on_analysis_finished(primary.stage2_decision or {})
        else:
            self._disable_chat_input()
            self._flow_bar.reset_all()
            self._decision_badge.setText(f"{complete} / {self._batch_selector.count()} 个周期完成")
        self._dashboard.refresh()
        self._inspect_result_button.setEnabled(self._batch_selector.currentData() in self._batch_records)

    def _inspect_batch_result(self):
        from pa_agent.gui.record_result_dialog import RecordResultDialog
        timeframe = self._batch_selector.currentData()
        record = getattr(self, "_batch_records", {}).get(timeframe)
        if record is not None:
            RecordResultDialog(record, self._batch_frames.get(timeframe), self._ctx.settings, self).exec()
