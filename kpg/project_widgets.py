"""KPG 시작 화면과 작업 목록."""
from math import cos, pi, sin
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QSize, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QWidget


class Banner(QWidget):
    """시작 화면의 등고선 무늬. 현장 자료는 사용하지 않는다."""
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        gradient = QLinearGradient(0, 0, width, height)
        gradient.setColorAt(0, QColor("#203742"))
        gradient.setColorAt(1, QColor("#123c40"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(self.rect(), 12, 12)
        painter.setClipRect(self.rect().adjusted(6, 0, -6, 0))
        for ring in range(1, 27):
            color = QColor("#71e6d1" if ring % 5 == 0 else "#59bcb5")
            color.setAlpha(min(105, 164 - ring * 6))
            painter.setPen(QPen(color, 1.2 if ring % 5 == 0 else 0.8))
            curve = QPolygonF()
            for step in range(161):
                angle = pi * step / 80
                r = ring * 13 * (1 + .12 * sin(3 * angle + ring * .1) + .05 * cos(6 * angle))
                curve.append(QPointF(.82 * width + r * cos(angle),
                                     height * .43 + r * (.73 * sin(angle) - .35 * cos(angle))))
            painter.drawPolyline(curve)
        painter.end()


class LinkList(QListWidget):
    """한 번 클릭하거나 키보드로 선택한 뒤 Enter를 눌러 자료를 연다."""
    selected = Signal(int)

    def __init__(self, name):
        super().__init__()
        self.setObjectName(name)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setIconSize(QSize(20, 20))
        self.setSpacing(2)
        self.itemClicked.connect(lambda item: self.selected.emit(self.row(item)))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentRow() >= 0:
            self.selected.emit(self.currentRow())
            return
        super().keyPressEvent(event)

    def add_link(self, icon, title, path: Path, description=""):
        item = QListWidgetItem(icon, title)
        item.setToolTip(f"{description}\n{path}" if description else str(path))
        self.addItem(item)
