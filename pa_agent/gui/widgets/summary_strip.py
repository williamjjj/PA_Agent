"""5-metric summary card strip for the AI panel header."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from pa_agent.gui.theme import tokens

_DEFAULT_METRICS = [
    ("当前趋势", "—"),
    ("当前市场周期", "—"),
    ("下一个市场周期", "—"),
    ("支撑区", "—"),
    ("阻力区", "—"),
]



class _MetricCard(QFrame):
    """A label/value column on the shared summary surface."""

    def __init__(
        self,
        title: str,
        value: str = "—",
        *,
        primary: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("summaryMetric")
        self._primary = primary
        self.setMinimumWidth(0)
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QFrame#summaryMetric { background: transparent; border: none; }"
            "QFrame#summaryMetric QLabel { background: transparent; border: none; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(1)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self._title = QLabel(title)
        self._title.setStyleSheet(f"font-size: 12px; color: {tokens.MUTED};")
        self._title.setWordWrap(False)
        layout.addWidget(self._title)

        self._value = QLabel(value)
        self._value.setWordWrap(False)
        self._value.setMinimumWidth(0)
        self._value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self._value.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {tokens.TEXT};")
        layout.addWidget(self._value)
        self.set_value(value)

    def set_value(self, text: str) -> None:
        """Update the displayed value."""
        self._value.setText(text)
        self._value.setToolTip(text)
        self.setAccessibleName(f"{self._title.text()}：{text}")
        color = tokens.TEXT
        if self._primary:
            if any(word in text for word in ("上涨", "上行", "多头")):
                color = tokens.UP
            elif any(word in text for word in ("下跌", "下行", "空头")):
                color = tokens.DOWN
        self._value.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {color};")


class SummaryStrip(QWidget):
    """Five compact, unboxed metrics on one aligned surface.

    Parameters
    ----------
    parent:
        Optional parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("summaryStrip")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(48)
        self.setStyleSheet(
            f"QWidget#summaryStrip {{ background-color: {tokens.PANEL}; "
            f"border-bottom: 1px solid {tokens.BORDER}; }}"
        )

        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setHorizontalSpacing(6)
        self._layout.setVerticalSpacing(0)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self._cards: list[_MetricCard] = []
        for idx, (title, value) in enumerate(_DEFAULT_METRICS):
            card = _MetricCard(title, value, primary=(idx == 0))
            self._cards.append(card)
        self._columns = 0
        self._relayout()
        self.hide()

    def set_metrics(self, metrics: dict[str, str]) -> None:
        """Update card values from a mapping.

        Parameters
        ----------
        metrics:
            Dict of ``{title: value}``. Only keys that match a card title are
            applied.
        """
        for card in self._cards:
            title = card._title.text()
            if title in metrics:
                card.set_value(metrics[title])
        self.setVisible(any(card._value.text().strip() not in {"", "—"} for card in self._cards))

    def reset(self) -> None:
        """Reset every card value to the default em-dash."""
        for card in self._cards:
            card.set_value("—")
        self.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def _target_columns(self) -> int:
        return 5

    def _relayout(self) -> None:
        columns = self._target_columns()
        if columns == self._columns and self._layout.count() == len(self._cards):
            return
        self._columns = columns
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget() is not None:
                item.widget().setParent(None)
        for idx, card in enumerate(self._cards):
            row = idx // columns
            col = idx % columns
            self._layout.addWidget(card, row, col)
        for col in range(5):
            self._layout.setColumnStretch(col, 1 if col < columns else 0)
