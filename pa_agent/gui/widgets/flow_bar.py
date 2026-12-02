"""5-step horizontal flow indicator."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from pa_agent.gui.theme import tokens


_COLORS = {
    "idle": {"bg": tokens.BORDER, "border": tokens.MUTED},
    "done": {"bg": tokens.UP, "border": tokens.UP},
    "active": {"bg": tokens.ACCENT, "border": tokens.ACCENT},
    "error": {"bg": tokens.DOWN, "border": tokens.DOWN},
}
_STATUS_NAMES = {"idle": "等待", "done": "完成", "active": "进行中", "error": "失败"}

_DEFAULT_NAMES = ["数据", "快照", "诊断", "决策", "追问"]
_DEFAULT_CAPTIONS = ["待连接", "待获取", "待诊断", "待决策", "待完成"]


class _StepWidget(QFrame):
    """Single step panel: dot + name + caption."""

    def __init__(
        self,
        name: str,
        caption: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("flowStep")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.setStyleSheet(
            "QFrame#flowStep { background: transparent; border: none; }"
            "QFrame#flowStep QLabel { background: transparent; border: none; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        title_row.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        # Retain the marker container; it no longer paints a halo.
        self._glow = QFrame(self)
        self._glow.setFixedSize(10, 10)
        self._glow.setStyleSheet("background: transparent; border: none;")
        glow_layout = QHBoxLayout(self._glow)
        glow_layout.setContentsMargins(0, 0, 0, 0)
        glow_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Dot
        self._dot = QLabel(self._glow)
        self._dot.setFixedSize(7, 7)
        glow_layout.addWidget(self._dot)

        title_row.addWidget(self._glow)

        self._name = QLabel(name)
        self._name.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {tokens.TEXT};")
        self._name.setMinimumWidth(0)
        title_row.addWidget(self._name)
        outer.addLayout(title_row)

        self._caption = QLabel(caption)
        self._caption.setStyleSheet(f"font-size: 12px; color: {tokens.MUTED};")
        self._caption.setMinimumWidth(0)
        self._caption.setWordWrap(False)
        self._caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        outer.addWidget(self._caption)
        self._status = "idle"
        self.set_status("idle")
        self.set_caption(caption)

    def set_status(self, status: str) -> None:
        """Update dot appearance for the given status."""
        spec = _COLORS.get(status, _COLORS["idle"])
        self._status = status if status in _COLORS else "idle"
        dot_ss = (
            f"background-color: {spec['bg']}; "
            f"border: 1px solid {spec['border']}; "
            "border-radius: 3px;"
        )
        self._dot.setStyleSheet(dot_ss)

        state = _STATUS_NAMES[self._status]
        self.setAccessibleName(f"{self._name.text()}：{state}")
        self.setToolTip(f"{self._name.text()} · {state}\n{self._caption.text()}")

    def set_caption(self, text: str) -> None:
        """Update the caption label."""
        self._caption.setText(text)
        self._caption.setToolTip(text)
        self.setAccessibleDescription(text)
        self.setToolTip(f"{self._name.text()} · {_STATUS_NAMES[self._status]}\n{text}")


class FlowBar(QWidget):
    """5-step horizontal flow indicator.

    Parameters
    ----------
    parent:
        Optional parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("flowBar")
        self.setFixedHeight(36)
        self.setStyleSheet(f"QWidget#flowBar {{ background: {tokens.PANEL}; border: none; }}")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self._steps: list[_StepWidget] = []
        for name, caption in zip(_DEFAULT_NAMES, _DEFAULT_CAPTIONS, strict=True):
            step = _StepWidget(name, caption)
            layout.addWidget(step, stretch=1)
            self._steps.append(step)

    def set_step_status(self, index: int, status: str) -> None:
        """Set the visual status of a step.

        Parameters
        ----------
        index:
            Zero-based step index.
        status:
            One of ``"idle"``, ``"done"``, ``"active"``, ``"error"``.
        """
        if 0 <= index < len(self._steps):
            self._steps[index].set_status(status)

    def set_step_caption(self, index: int, text: str) -> None:
        """Update the caption text of a step.

        Parameters
        ----------
        index:
            Zero-based step index.
        text:
            New caption string.
        """
        if 0 <= index < len(self._steps):
            self._steps[index].set_caption(text)

    def reset_all(self) -> None:
        """Reset every step to *idle* and restore default captions."""
        for step, caption in zip(self._steps, _DEFAULT_CAPTIONS, strict=True):
            step.set_status("idle")
            step.set_caption(caption)
