"""Fixed native navigation for the desktop research workbench."""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from pa_agent.gui.theme import palette, theme_manager


def navigation_icon(kind: str) -> QIcon:
    """Small authored geometric icons with one stroke grammar, no font glyphs."""
    icon = QIcon()
    colors = palette()
    for scale in (1, 2):
        pixmap = QPixmap(20 * scale, 20 * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.scale(scale, scale)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors['muted']), 1.5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if kind == 'home':
            path = QPainterPath(QPointF(2, 9))
            for x, y in ((10, 2), (18, 9), (16, 9), (16, 17), (12, 17), (12, 12), (8, 12), (8, 17), (4, 17), (4, 9)):
                path.lineTo(x, y)
            painter.drawPath(path)
        elif kind == 'chart':
            for x, top, bottom in ((5, 4, 13), (10, 7, 17), (15, 2, 11)):
                painter.drawLine(QPointF(x, top), QPointF(x, bottom))
                painter.drawRect(QRectF(x-1.8, top+2, 3.6, max(2, bottom-top-4)))
        elif kind == 'research':
            path = QPainterPath(QPointF(7, 3))
            for x, y in ((13, 3), (12, 3), (12, 8), (17, 16), (16, 17), (4, 17), (3, 16), (8, 8), (8, 3)):
                path.lineTo(x, y)
            painter.drawPath(path)
            painter.drawLine(QPointF(6, 12), QPointF(14, 12))
        elif kind == 'news':
            painter.drawRoundedRect(QRectF(3, 3, 14, 14), 1.5, 1.5)
            for y, end in ((7, 14), (10, 14), (13, 11)):
                painter.drawLine(QPointF(6, y), QPointF(end, y))
        elif kind == 'export':
            painter.drawLine(QPointF(10, 2), QPointF(10, 12))
            painter.drawLine(QPointF(6, 8), QPointF(10, 12))
            painter.drawLine(QPointF(14, 8), QPointF(10, 12))
            path = QPainterPath(QPointF(3, 12))
            path.lineTo(3, 17)
            path.lineTo(17, 17)
            path.lineTo(17, 12)
            painter.drawPath(path)
        elif kind == 'review':
            painter.drawEllipse(QRectF(3, 3, 14, 14))
            painter.drawLine(QPointF(10, 6), QPointF(10, 10))
            painter.drawLine(QPointF(10, 10), QPointF(13, 12))
        elif kind == 'help':
            painter.drawEllipse(QRectF(3, 3, 14, 14))
            path = QPainterPath(QPointF(7, 7))
            path.cubicTo(7, 4, 14, 5, 12, 9)
            path.lineTo(10, 11)
            painter.drawPath(path)
            painter.drawPoint(QPointF(10, 14))
        elif kind == 'source':
            painter.drawEllipse(QRectF(3, 3, 14, 5))
            painter.drawLine(QPointF(3, 5.5), QPointF(3, 15))
            painter.drawLine(QPointF(17, 5.5), QPointF(17, 15))
            painter.drawArc(QRectF(3, 12, 14, 5), 180*16, 180*16)
            painter.drawArc(QRectF(3, 7, 14, 5), 180*16, 180*16)
        elif kind == 'model':
            painter.drawRoundedRect(QRectF(5, 5, 10, 10), 2, 2)
            for offset in (7, 10, 13):
                painter.drawLine(QPointF(offset, 2), QPointF(offset, 5))
                painter.drawLine(QPointF(offset, 15), QPointF(offset, 18))
                painter.drawLine(QPointF(2, offset), QPointF(5, offset))
                painter.drawLine(QPointF(15, offset), QPointF(18, offset))
        else:
            for x, y in ((5, 7), (10, 13), (15, 9)):
                painter.drawLine(QPointF(x, 3), QPointF(x, 17))
                painter.setBrush(QColor(colors['panel']))
                painter.drawEllipse(QPointF(x, y), 2, 2)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        icon.addPixmap(pixmap)
    return icon


class WorkbenchNavigation(QWidget):
    def __init__(self, actions, parent=None):
        super().__init__(parent)
        self.setObjectName('workbenchNavigation')
        self.setFixedWidth(132)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 18, 10, 12)
        layout.setSpacing(6)
        brand = QLabel('PA Agent')
        brand.setObjectName('workbenchBrand')
        layout.addWidget(brand)
        layout.addSpacing(18)
        self.buttons = {}
        for index, (key, text, callback) in enumerate(actions):
            if index == 4:
                layout.addStretch(1)
            button = QPushButton(navigation_icon(key), text)
            button.setObjectName('navigationButton')
            button.setIconSize(QSize(20, 20))
            button.setMinimumHeight(40)
            button.setAccessibleName(text)
            button.setToolTip(text)
            button.clicked.connect(callback)
            layout.addWidget(button)
            self.buttons[key] = button
        theme_manager().changed.connect(self._refresh_icons)

    def set_current(self, key):
        for name, button in self.buttons.items():
            button.setProperty('current', name == key)
            button.style().unpolish(button)
            button.style().polish(button)
        if key in self.buttons:
            self.buttons[key].setFocus(Qt.FocusReason.OtherFocusReason)

    def _refresh_icons(self, *_):
        for name, button in self.buttons.items():
            button.setIcon(navigation_icon(name))
