"""기본 창과 측량 패널에서 함께 쓰는 Qt 위젯."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
import qtawesome as qta

from .desktop_style import ACCENT


def icon(name, color="#b7c9d3"):
    return qta.icon("mdi6." + name, color=color, color_active=color,
                    color_disabled="#687984", color_on=ACCENT)


def label(text="", name=""):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    return item


def button(text, glyph, fn, name="", tooltip=""):
    item = QPushButton(text)
    if glyph:
        item.setIcon(icon(glyph, "#103934" if name == "primary" else "#b7c9d3"))
        item.setIconSize(QSize(18, 18))
    item.setObjectName(name)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        item.setToolTip(tooltip)
    if fn is not None:
        item.clicked.connect(fn)
    return item


def panel(name, horizontal=False, margin=12, gap=8):
    item = QWidget()
    item.setObjectName(name)
    layout = QHBoxLayout(item) if horizontal else QVBoxLayout(item)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return item, layout


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line
