"""Current-instrument news, refreshed through saved read-only service recipes."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
from __future__ import annotations

from datetime import UTC, datetime
from threading import Event

from PyQt6.QtCore import QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pa_agent.data.connections import ConnectionError
from pa_agent.data.information import query_information
from pa_agent.data.mcp_client import MCPQuotaError
from pa_agent.gui.information_dialog import render_information
from pa_agent.gui.theme import palette, theme_manager
from pa_agent.gui.watchlist import instrument_caption
from pa_agent.gui.worker_lifetime import retire_worker

IDENTITY_FIELDS = ("symbol", "source", "exchange", "timeframe")


def market_identity(instrument: dict) -> dict:
    return {key: str(instrument.get(key) or "").strip() for key in IDENTITY_FIELDS}


def automatic_information_source(profile) -> bool:
    """Refresh only a configured information route; do not request an AI plan."""
    if not profile.enabled or profile.category != "information":
        return False
    if profile.transport == "http":
        return True
    if not profile.transport.startswith("mcp_"):
        return False
    if not profile.mcp_catalog:
        return bool(profile.mcp_tool)
    return bool(profile.mcp_recipes.get("information"))


def _fresh(snapshot: dict, max_age: int, now: datetime) -> bool:
    try:
        captured = datetime.fromisoformat(snapshot["captured_at"])
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=UTC)
        return -5 <= (now - captured).total_seconds() <= max_age
    except (KeyError, TypeError, ValueError):
        return False


def _local_time(snapshot: dict) -> str:
    try:
        captured = datetime.fromisoformat(snapshot["captured_at"])
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=UTC)
        return captured.astimezone().strftime("%m-%d %H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return "时间未记录"


class NewsRefreshWorker(QThread):
    completed = pyqtSignal(int, list, list)

    def __init__(self, profiles: list, query: str, identity: dict, generation: int):
        super().__init__()
        self.profiles = profiles
        self.query = query
        self.identity = dict(identity)
        self.generation = generation
        self.cancel_token = Event()

    def run(self) -> None:
        snapshots, errors = [], []
        for profile in self.profiles:
            if self.cancel_token.is_set():
                break
            try:
                result = query_information(profile, self.query, self.identity["symbol"],
                                           self.identity["timeframe"])
                snapshots.append({**result, "automatic": True,
                                  "market_identity": dict(self.identity)})
            except MCPQuotaError as exc:
                errors.append({"source_id": profile.id, "source": profile.name,
                               "message": str(exc), "paused": True})
            except ConnectionError as exc:
                errors.append({"source_id": profile.id, "source": profile.name, "message": str(exc)})
            except Exception as exc:  # noqa: BLE001 - no raw service exceptions across the Qt boundary.
                errors.append({"source_id": profile.id, "source": profile.name,
                               "message": f"资讯读取失败（{type(exc).__name__}），请检查数据源后重试。"})
        if not self.cancel_token.is_set():
            self.completed.emit(self.generation, snapshots, errors)
        else:
            paused = [error for error in errors if error.get("paused")]
            if paused:
                self.completed.emit(self.generation, [], paused)


class NewsPanel(QWidget):
    snapshots_ready = pyqtSignal(list)
    settings_changed = pyqtSignal()
    manage_requested = pyqtSignal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.setObjectName("newsPanel")
        self._ctx = ctx
        self._worker = None
        self._generation = 0
        self._pending_refresh = False
        self._pending_retry_paused = False
        self._stopped = False
        self._instrument: dict = {}
        self._identity: dict = {}
        self._snapshots: dict[str, dict] = {}
        self._errors: dict[str, str] = {}
        self._paused_sources: dict[str, str] = {
            profile.id: "该服务额度已耗尽。"
            for profile in ctx.settings.data_sources.profiles if profile.quota_paused
        }
        self._source_rows: list[str] = []
        self._selected_source = ""
        self._query_value = ""
        self._build_ui()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._deferred_refresh = QTimer(self)
        self._deferred_refresh.setSingleShot(True)
        self._deferred_refresh.timeout.connect(self.refresh)
        self._freshness_timer = QTimer(self)
        self._freshness_timer.setInterval(15000)
        self._freshness_timer.timeout.connect(self._update_freshness)
        self._freshness_timer.start()
        self._configure_timer()
        theme_manager().changed.connect(self._apply_style)
        self._apply_style()
        general = ctx.settings.general
        self.set_instrument({"symbol": general.last_symbol, "source": general.last_data_source,
                             "exchange": general.last_tradingview_exchange,
                             "timeframe": general.last_timeframe})

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel("资讯")
        title.setObjectName("newsTitle")
        header.addWidget(title)
        header.addStretch()
        self.manage_button = QPushButton("管理资讯来源")
        self.manage_button.clicked.connect(self.manage_requested)
        header.addWidget(self.manage_button)
        root.addLayout(header)
        self.instrument_label = QLabel()
        self.instrument_label.setObjectName("newsMuted")
        self.instrument_label.setWordWrap(True)
        root.addWidget(self.instrument_label)
        query_row = QHBoxLayout()
        query_row.addWidget(QLabel("检索内容"))
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("输入标的名称或新闻关键词")
        self.query_edit.setAccessibleName("当前标的的资讯检索内容")
        self.query_edit.returnPressed.connect(self._manual_refresh)
        self.query_edit.editingFinished.connect(self._query_edited)
        query_row.addWidget(self.query_edit, 1)
        self.refresh_button = QPushButton("刷新资讯")
        self.refresh_button.setObjectName("primaryButton")
        self.refresh_button.clicked.connect(self._manual_refresh)
        query_row.addWidget(self.refresh_button)
        root.addLayout(query_row)
        options = QHBoxLayout()
        self.auto_refresh_checkbox = QCheckBox("自动刷新")
        self.auto_refresh_checkbox.setChecked(self._ctx.settings.general.news_auto_refresh)
        self.auto_refresh_checkbox.toggled.connect(self._auto_refresh_changed)
        options.addWidget(self.auto_refresh_checkbox)
        self.interval_label = QLabel()
        self.interval_label.setObjectName("newsMuted")
        options.addWidget(self.interval_label)
        options.addSpacing(16)
        self.auto_attach_checkbox = QCheckBox("自动加入当前标的分析")
        self.auto_attach_checkbox.setChecked(self._ctx.settings.general.news_auto_attach)
        self.auto_attach_checkbox.toggled.connect(self._auto_attach_changed)
        options.addWidget(self.auto_attach_checkbox)
        options.addStretch()
        root.addLayout(options)

        self.sources_table = QTableWidget(0, 4)
        self.sources_table.setObjectName("newsSources")
        self.sources_table.setHorizontalHeaderLabels(["来源", "获取时间", "绑定标的", "状态"])
        self.sources_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sources_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sources_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sources_table.setShowGrid(False)
        self.sources_table.setWordWrap(False)
        self.sources_table.verticalHeader().hide()
        self.sources_table.verticalHeader().setDefaultSectionSize(38)
        self.sources_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.sources_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.sources_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.sources_table.setMinimumHeight(90)
        self.sources_table.setMaximumHeight(190)
        self.sources_table.itemSelectionChanged.connect(self._select_source)
        root.addWidget(self.sources_table)
        self.article_view = QTextBrowser()
        self.article_view.setObjectName("newsArticles")
        self.article_view.setOpenExternalLinks(True)
        self.article_view.setAccessibleName("当前来源的资讯正文与原文链接")
        root.addWidget(self.article_view, 1)
        self.status_label = QLabel()
        self.status_label.setObjectName("newsMuted")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.context_label = QLabel()
        self.context_label.setObjectName("newsMuted")
        self.context_label.setWordWrap(True)
        root.addWidget(self.context_label)

    def _apply_style(self, _mode=None) -> None:
        colors = palette("dark")
        self.setStyleSheet(f"""
            QLabel#newsTitle {{ font-size: 26px; font-weight: 600; }}
            QLabel#newsMuted {{ color: {colors['muted']}; }}
            QTableWidget#newsSources {{ background: {colors['panel']}; border: 1px solid {colors['border']}; }}
            QTableWidget#newsSources::item {{ padding: 6px; border-bottom: 1px solid {colors['border']}; }}
            QTextBrowser#newsArticles {{ background: {colors['panel']}; border: 1px solid {colors['border']}; padding: 12px; }}
        """)
        self._render_selected()
        self._update_freshness()

    def _profiles(self) -> list:
        return [profile for profile in self._ctx.settings.data_sources.profiles
                if automatic_information_source(profile)]

    def _configure_timer(self) -> None:
        seconds = self._ctx.settings.general.news_refresh_seconds
        self._timer.setInterval(seconds * 1000)
        self.interval_label.setText(f"每 {seconds} 秒")
        if self.auto_refresh_checkbox.isChecked() and not self._stopped:
            self._timer.start()
        else:
            self._timer.stop()

    def _auto_refresh_changed(self, enabled: bool) -> None:
        self._ctx.settings.general.news_auto_refresh = enabled
        self._configure_timer()
        if enabled:
            self.refresh()
        else:
            self._pending_refresh = False
        self.settings_changed.emit()

    def _auto_attach_changed(self, enabled: bool) -> None:
        self._ctx.settings.general.news_auto_attach = enabled
        if enabled:
            self._merge_context(self.context_for_analysis())
        else:
            self._ctx.information_context = [
                item for item in self._ctx.information_context
                if not (item.get("automatic") and item.get("market_identity") == self._identity)
            ]
        self._update_freshness()
        self.settings_changed.emit()

    def set_instrument(self, instrument: dict) -> None:
        identity = market_identity(instrument)
        query = str(instrument.get("news_query") or identity["symbol"]).strip()
        if identity == self._identity and instrument == self._instrument:
            return
        changed = identity != self._identity or query != self._query_value
        self._instrument = dict(instrument)
        self._identity = identity
        self.instrument_label.setText(f"绑定标的：{identity['symbol'] or '尚未选择'} · "
                                      f"{instrument_caption(identity)}")
        if not changed:
            return
        self._generation += 1
        self._query_value = query
        self.query_edit.setText(query)
        self._snapshots = {
            item["source_id"]: dict(item) for item in self._ctx.information_context
            if item.get("automatic") and item.get("market_identity") == identity and item.get("source_id")
        }
        self._errors = dict(self._paused_sources)
        if self._worker is not None:
            self._worker.cancel_token.set()
        self._pending_refresh = self.auto_refresh_checkbox.isChecked()
        self._populate_sources()
        if self._pending_refresh and self._worker is None:
            self._deferred_refresh.start(0)

    def _query_edited(self) -> None:
        query = self.query_edit.text().strip()
        if query == self._query_value:
            return
        self._query_value = query
        self._generation += 1
        if self._worker is not None:
            self._worker.cancel_token.set()
            self._pending_refresh = self.auto_refresh_checkbox.isChecked()

    def _manual_refresh(self) -> None:
        self.refresh(retry_paused=True)

    def _set_quota_paused(self, source_ids, paused: bool) -> None:
        changed = False
        for profile in self._ctx.settings.data_sources.profiles:
            if profile.id in source_ids and profile.quota_paused != paused:
                profile.quota_paused = paused
                changed = True
        if changed:
            self.settings_changed.emit()

    def refresh(self, *, retry_paused: bool = False) -> None:
        if self._stopped:
            return
        self._deferred_refresh.stop()
        self._query_edited()
        self._configure_timer()
        if self._worker is not None:
            self._pending_refresh = True
            self._pending_retry_paused |= retry_paused
            return
        if retry_paused or self._pending_retry_paused:
            resumed = set(self._paused_sources)
            for source_id in self._paused_sources:
                self._errors.pop(source_id, None)
            self._paused_sources.clear()
            self._set_quota_paused(resumed, False)
        self._pending_retry_paused = False
        self._pending_refresh = False
        profiles = [profile for profile in self._profiles() if profile.id not in self._paused_sources]
        self._populate_sources()
        if not self._identity.get("symbol"):
            self.status_label.setText("先在分析工作区选择标的，再刷新资讯。")
            return
        if not self._query_value:
            self.status_label.setText("请输入资讯检索内容。")
            return
        if not profiles:
            if self._paused_sources and self._profiles():
                self.status_label.setText("资讯服务额度耗尽，自动读取已暂停。点击“刷新资讯”可重试一次。")
            else:
                self.status_label.setText("尚未配置可自动查询的资讯来源。请在“管理资讯来源”连接服务并配置资讯用途。")
            return
        copied_profiles = []
        for profile in profiles:
            copied = profile.model_copy(deep=True)
            copied.timeout_seconds = min(copied.timeout_seconds, 6)
            copied_profiles.append(copied)
        worker = NewsRefreshWorker(copied_profiles, self._query_value,
                                   self._identity, self._generation)
        self._worker = worker
        worker.completed.connect(self._receive)
        worker.finished.connect(self._finished)
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("正在获取…")
        self.status_label.setText(f"正在从 {len(profiles)} 个已配置来源获取 {self._identity['symbol']} 资讯…")
        worker.start()

    def _receive(self, generation: int, snapshots: list, errors: list) -> None:
        if self._stopped:
            return
        paused = {item["source_id"]: item["message"] for item in errors if item.get("paused")}
        self._paused_sources.update(paused)
        self._set_quota_paused(paused, True)
        if generation != self._generation:
            self._errors.update(paused)
            self._populate_sources()
            return
        self._errors = {**self._paused_sources,
                        **{item["source_id"]: item["message"] for item in errors}}
        active_source_ids = {profile.id for profile in self._profiles()}
        accepted = []
        for snapshot in snapshots:
            if (snapshot.get("market_identity") == self._identity
                    and snapshot.get("source_id") in active_source_ids):
                accepted.append(snapshot)
                self._snapshots[snapshot["source_id"]] = dict(snapshot)
        self._merge_context(self.context_for_analysis())
        self._populate_sources()
        self.status_label.setText(
            f"已更新 {len(accepted)} 个来源 · {datetime.now():%H:%M:%S}"
            + (f" · {len(errors)} 个来源失败，选择来源查看原因" if errors else "")
            + (f" · {len(self._paused_sources)} 个来源已暂停自动读取" if self._paused_sources else "")
        )
        self.snapshots_ready.emit(accepted)

    def _finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.refresh_button.setText("刷新资讯")
        self.refresh_button.setEnabled(True)
        if self._pending_refresh and not self._stopped:
            self._pending_refresh = False
            self._deferred_refresh.start(0)

    def context_for_analysis(self) -> list:
        if not self.auto_attach_checkbox.isChecked():
            return []
        now = datetime.now(UTC)
        max_age = self._ctx.settings.general.news_max_age_seconds
        active_ids = {profile.id for profile in self._profiles()}
        return [dict(snapshot) for source_id, snapshot in self._snapshots.items()
                if source_id in active_ids and snapshot.get("market_identity") == self._identity
                and _fresh(snapshot, max_age, now)]

    def _merge_context(self, snapshots: list) -> None:
        if not snapshots:
            return
        incoming = {(item["source_id"], tuple(sorted(item["market_identity"].items())))
                    for item in snapshots}
        kept = [item for item in self._ctx.information_context
                if not (item.get("automatic")
                        and (item.get("source_id"), tuple(sorted(item.get("market_identity", {}).items())))
                        in incoming)]
        self._ctx.information_context = kept + [dict(item) for item in snapshots]

    def _populate_sources(self) -> None:
        profiles = self._profiles()
        self._source_rows = [profile.id for profile in profiles]
        self.sources_table.setVisible(bool(profiles))
        self.sources_table.setFixedHeight(min(190, max(90, 38 * (len(profiles) + 1) + 2)))
        self.sources_table.blockSignals(True)
        self.sources_table.setRowCount(len(profiles))
        for index, profile in enumerate(profiles):
            snapshot = self._snapshots.get(profile.id)
            values = [profile.name, _local_time(snapshot) if snapshot else "尚未获取",
                      f"{self._identity.get('symbol', '')} · {self._identity.get('timeframe', '')}", ""]
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.sources_table.setItem(index, column, item)
        self.sources_table.blockSignals(False)
        if self._selected_source not in self._source_rows:
            self._selected_source = self._source_rows[0] if self._source_rows else ""
        if self._selected_source:
            self.sources_table.selectRow(self._source_rows.index(self._selected_source))
        self._update_freshness()
        self._render_selected()
        if not profiles:
            self.status_label.setText("尚未配置可自动查询的资讯来源。")

    def _select_source(self) -> None:
        row = self.sources_table.currentRow()
        if 0 <= row < len(self._source_rows):
            self._selected_source = self._source_rows[row]
            self._render_selected()

    def _render_selected(self) -> None:
        source_id = self._selected_source
        snapshot = self._snapshots.get(source_id)
        error = self._errors.get(source_id)
        colors = palette()
        self.article_view.document().setDefaultStyleSheet(
            f"body {{ color: {colors['text']}; font-family: 'Segoe UI', 'Microsoft YaHei UI'; }}"
            f"h3 {{ font-size: 17px; font-weight: 600; }}"
            f"p {{ line-height: 1.5; }} a {{ color: {colors['blue']}; }}"
            f"hr {{ color: {colors['border']}; }}"
        )
        if source_id in self._paused_sources:
            self.article_view.setPlainText(
                f"该来源自动读取已暂停：{self._paused_sources[source_id]}\n\n"
                "其他资讯来源继续刷新。点击“刷新资讯”可对该来源重试一次。"
            )
        elif snapshot:
            from html import escape
            prefix = f"<p><b>最近获取失败：</b>{escape(error)}</p>" if error else ""
            self.article_view.setHtml(prefix + render_information(snapshot))
        elif error:
            self.article_view.setPlainText(f"该来源获取失败：{error}\n\n检查来源设置后，可点击“刷新资讯”重试。")
        elif not self._source_rows:
            self.article_view.setPlainText(
                "连接金十、东方财富妙想或其他资讯服务后，在这里阅读当前标的的新闻与公告。\n\n"
                "点击“管理资讯来源”完成接入；自动刷新使用已保存的资讯查询配置。")
        else:
            self.article_view.setPlainText(f"尚未获取 {self._identity.get('symbol', '')} 的资讯。点击“刷新资讯”开始查询。")

    def _update_freshness(self) -> None:
        now = datetime.now(UTC)
        max_age = self._ctx.settings.general.news_max_age_seconds
        colors = palette()
        for row, source_id in enumerate(self._source_rows):
            snapshot = self._snapshots.get(source_id)
            fresh = snapshot is not None and _fresh(snapshot, max_age, now)
            error = self._errors.get(source_id)
            if source_id in self._paused_sources:
                status = "额度耗尽 · 已暂停" + (" · 沿用有效资料" if fresh else "")
            elif error:
                status = "刷新失败 · 沿用有效资料" if fresh else "获取失败"
            elif fresh:
                status = "有效"
            elif snapshot:
                status = "已过期 · 待刷新"
            else:
                status = "待获取"
            item = self.sources_table.item(row, 3)
            if item is not None:
                item.setText(status)
                item.setToolTip(error or f"资料获取后 {max_age} 秒内可自动加入当前标的分析。")
                item.setForeground(QColor(colors["up"] if fresh else colors["muted"]))
        if self.auto_attach_checkbox.isChecked():
            self.context_label.setText(f"当前有 {len(self.context_for_analysis())} 份有效资料自动加入分析 · "
                                       f"有效期 {max_age} 秒 · 来源、交易所、标的与周期保持一致。")
        else:
            self.context_label.setText("自动加入已关闭。手动选定的分析资料保持原有设置。")

    def shutdown(self) -> None:
        self._stopped = True
        self._pending_refresh = False
        self._pending_retry_paused = False
        self._timer.stop()
        self._deferred_refresh.stop()
        self._freshness_timer.stop()
        worker = self._worker
        if worker is not None:
            worker.cancel_token.set()
            worker.completed.disconnect(self._receive)
            worker.finished.disconnect(self._finished)
            self._worker = None
            retire_worker(worker)
