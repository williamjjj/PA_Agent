"""Application theme controller with event-driven system preference tracking."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QWidget

from pa_agent.gui.theme.palette import palette, set_resolved_mode, themed_stylesheet

_QSS_PATH = Path(__file__).with_name("dark.qss")


class ThemeManager(QObject):
    changed = pyqtSignal(str)

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.app = app
        self.mode = "dark"
        self.resolved_mode = "dark"
        self._updating = False
        self._applied = False
        self._system_scheme = app.styleHints().colorScheme()
        app.styleHints().colorSchemeChanged.connect(self._system_changed)
        app.installEventFilter(self)

    def _system_changed(self, scheme) -> None:
        self._system_scheme = scheme
        if self.mode == "system":
            self.apply("system")

    def apply(self, mode: str) -> None:
        self.mode = mode if mode in {"dark", "light", "system"} else "system"
        resolved = self.mode
        if resolved == "system":
            resolved = "dark" if self._system_scheme == Qt.ColorScheme.Dark else "light"
        if self._applied and resolved == self.resolved_mode:
            return
        self.resolved_mode = resolved
        self._applied = True
        set_resolved_mode(resolved)
        self._updating = True
        try:
            self.app.setStyle("Fusion")
            colors = palette()
            qt_palette = QPalette()
            roles = {"Window": "canvas", "Base": "canvas", "AlternateBase": "panel",
                     "WindowText": "text", "Text": "text", "Button": "raised",
                     "ButtonText": "text", "ToolTipBase": "raised", "ToolTipText": "text",
                     "Highlight": "accent", "HighlightedText": "on_accent", "Link": "blue",
                     "PlaceholderText": "muted"}
            for role, key in roles.items():
                qt_palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[key]))
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
                qt_palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["disabled"]))
            self.app.setPalette(qt_palette)
            stylesheet = themed_stylesheet(_QSS_PATH.read_text(encoding="utf-8"))
            if resolved == "light":
                stylesheet = stylesheet.replace("selection-color: #ffffff;", f"selection-color: {colors['text']};")
            self.app.setStyleSheet(stylesheet)
            for widget in self.app.allWidgets():
                self._refresh_inline_style(widget)
        finally:
            self._updating = False
        self.changed.emit(resolved)

    def _refresh_inline_style(self, widget: QWidget) -> None:
        current = widget.styleSheet()
        previous = getattr(widget, "_pa_themed_stylesheet", None)
        if current != previous:
            widget._pa_source_stylesheet = current
        source = getattr(widget, "_pa_source_stylesheet", current)
        rendered = themed_stylesheet(source, self.resolved_mode)
        widget._pa_themed_stylesheet = rendered
        if rendered != current:
            widget.setStyleSheet(rendered)

    def eventFilter(self, watched, event):
        if (not self._updating and isinstance(watched, QWidget)
                and event.type() in {QEvent.Type.StyleChange, QEvent.Type.Polish, QEvent.Type.Show}):
            self._updating = True
            try:
                self._refresh_inline_style(watched)
            finally:
                self._updating = False
        return False


def theme_manager(app: QApplication | None = None) -> ThemeManager:
    app = app or QApplication.instance()
    if app is None:
        raise RuntimeError("A QApplication is required before applying a theme")
    manager = getattr(app, "_pa_theme_manager", None)
    if manager is None:
        manager = app._pa_theme_manager = ThemeManager(app)
    return manager


def apply_theme(app: QApplication, mode: str = "dark") -> None:
    """Apply dark, light or the operating system preference without restarting."""
    theme_manager(app).apply(mode)
