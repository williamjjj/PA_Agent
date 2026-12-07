"""Saved instrument selection; persistence belongs to the main window."""
# ruff: noqa: RUF001 -- Chinese interface punctuation is intentional.
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

SOURCE_LABELS = {
    "tradingview": "TradingView", "binance": "Binance", "mt5": "MT5",
    "ashare": "A 股行情", "tushare": "Tushare", "yfinance": "Yahoo Finance",
    "unknown": "来源未记录",
}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source, source or "来源未记录")


def instrument_caption(entry: dict) -> str:
    parts = [source_label(str(entry.get("source", ""))), entry.get("exchange"),
             entry.get("timeframe")]
    return " · ".join(str(part) for part in parts if part)


class WatchlistPanel(QWidget):
    selected = pyqtSignal(dict)
    add_current_requested = pyqtSignal()
    remove_requested = pyqtSignal(str)
    changed = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("watchlistPanel")
        self._entries: list[dict] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("自选标的")
        title.setObjectName("dashboardSectionTitle")
        heading.addWidget(title)
        heading.addStretch()
        self.add_button = QPushButton("添加当前")
        self.add_button.setToolTip("保存分析工作区当前的标的、来源、交易所和周期")
        self.add_button.clicked.connect(self.add_current_requested)
        heading.addWidget(self.add_button)
        layout.addLayout(heading)
        self.list = QTreeWidget()
        self.list.setObjectName("watchlistEntries")
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        self.list.setIndentation(0)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setAccessibleName("已保存的自选标的，选择后可进入分析工作区")
        self.list.itemSelectionChanged.connect(self._select)
        layout.addWidget(self.list, 1)
        self.empty_label = QLabel("保存常用标的后，可直接恢复其行情来源和分析周期。")
        self.empty_label.setObjectName("dashboardMuted")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)
        self.remove_button = QPushButton("移除所选自选")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self._remove)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignLeft)

    def set_entries(self, entries: list[dict]) -> None:
        current = self.list.currentItem()
        selected_id = current.data(0, Qt.ItemDataRole.UserRole).get("id") if current else None
        self._entries = [dict(entry) for entry in entries]
        self.list.blockSignals(True)
        self.list.clear()
        for entry in self._entries:
            title = str(entry.get("label") or entry.get("symbol") or "未命名标的")
            symbol = str(entry.get("symbol") or "")
            if symbol and symbol != title:
                title = f"{title}  {symbol}"
            item = QTreeWidgetItem([f"{title}\n{instrument_caption(entry)}"])
            item.setData(0, Qt.ItemDataRole.UserRole, dict(entry))
            item.setToolTip(0, f"{title}\n{instrument_caption(entry)}")
            self.list.addTopLevelItem(item)
            if entry.get("id") == selected_id:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self.empty_label.setVisible(not self._entries)
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def set_active_instrument(self, instrument: dict) -> None:
        self.list.blockSignals(True)
        self.list.clearSelection()
        for index in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(index)
            entry = item.data(0, Qt.ItemDataRole.UserRole)
            if all(str(entry.get(key, "")) == str(instrument.get(key, ""))
                   for key in ("symbol", "source", "exchange", "timeframe")):
                self.list.setCurrentItem(item)
                break
        self.list.blockSignals(False)
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def _select(self) -> None:
        items = self.list.selectedItems()
        self.remove_button.setEnabled(bool(items))
        if items:
            self.selected.emit(dict(items[0].data(0, Qt.ItemDataRole.UserRole)))

    def _remove(self) -> None:
        items = self.list.selectedItems()
        if not items:
            return
        entry = items[0].data(0, Qt.ItemDataRole.UserRole)
        identifier = str(entry.get("id", ""))
        remaining = [item for item in self._entries if item != entry]
        self.set_entries(remaining)
        self.remove_requested.emit(identifier)
        self.changed.emit([dict(item) for item in remaining])
