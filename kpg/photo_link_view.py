"""한 사진의 원본 화소와 투영 십자선을 함께 이동한다. 위치는 읽기 전용이다."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .desktop_style import ACCENT


class PhotoTile(QWidget):
    activated = Signal(int)

    def __init__(self, row, candidate, image, error=""):
        super().__init__()
        self.row = row
        self.candidate = candidate
        self.image = image
        self.error = error
        self.selected = False
        self.crosshair = True
        self._drag = None
        self.setMinimumSize(228, 165)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(candidate.image)
        self.focus_point()

    @property
    def frame(self):
        return QRectF(self.rect()).adjusted(1, 32, -1, -28)

    @property
    def scale(self):
        if self._fit:
            return min(self.frame.width()/self.candidate.width, self.frame.height()/self.candidate.height)
        return self._scale

    def screen(self, x, y):
        """원본 첫 화소의 중심인 (0, 0)을 영상 경계 기준으로 옮긴다."""
        return self.frame.center() + (QPointF(x+.5, y+.5) - self.center) * self.scale

    def focus_point(self):
        self._fit = False
        self._scale = 1.
        self.center = QPointF(self.candidate.x + .5, self.candidate.y + .5)
        self.update()

    def fit(self):
        self._fit = True
        self.center = QPointF(self.candidate.width/2, self.candidate.height/2)
        self.update()

    def _bound(self):
        self.center.setX(min(self.candidate.width, max(0., self.center.x())))
        self.center.setY(min(self.candidate.height, max(0., self.center.y())))
        self.update()

    def magnify(self, factor, anchor=None):
        if self.image is None:
            return
        before = self.scale
        self._fit = False
        self._scale = max(.01, min(32., before * factor))
        if anchor is not None:
            self.center += (anchor - self.frame.center()) * (1/before - 1/self._scale)
        self._bound()

    def wheelEvent(self, event):
        self.magnify(1.25 ** (event.angleDelta().y()/120), event.position())
        event.accept()

    def mousePressEvent(self, event):
        self.activated.emit(self.row)
        if self.image is not None and self.frame.contains(event.position()):
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._scale = self.scale
            self._fit = False
            self.center -= (event.position() - self._drag) / self.scale
            self._drag = event.position()
            self._bound()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, event):
        if self.frame.contains(event.position()):
            self.magnify(2, event.position())

    def _paint_photo(self, painter):
        c = self.candidate
        frame = self.frame
        if self.image is None:
            painter.setPen(QColor("#ffc18f"))
            painter.drawText(frame.adjusted(10, 10, -10, -10),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.error)
            return
        painter.save()
        painter.setClipRect(frame)
        # 확대 시에도 화면에 걸친 부분만 그린다. 십자선의 길이는 배율과 무관하다.
        corner = self.screen(-.5, -.5)
        rect = QRectF(corner, self.screen(c.width-.5, c.height-.5)).intersected(frame)
        if not rect.isEmpty():
            source = QRectF((rect.topLeft()-corner) / self.scale, (rect.bottomRight()-corner) / self.scale)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 1)
            painter.drawImage(rect, self.image, source)
        target = self.screen(c.x, c.y)
        if self.crosshair and frame.adjusted(-20, -20, 20, 20).contains(target):
            painter.translate(target)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for color, width in (("#11212b", 4), ("#ffec52", 2)):
                painter.setPen(QPen(QColor(color), width))
                painter.drawEllipse(QPointF(), 10, 10)
                for angle in range(4):
                    painter.drawLine(5, 0, 21, 0)
                    painter.rotate(90)
        painter.restore()

    def paintEvent(self, event):
        c = self.candidate
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#24323f"))
            painter.fillRect(self.frame, QColor("#10171e"))
            self._paint_photo(painter)
            painter.setPen(QColor(ACCENT if self.selected else "#e5edf1"))
            text = painter.fontMetrics().elidedText(f"{self.row+1}   {c.image}",
                                                   Qt.TextElideMode.ElideMiddle, self.width()-100)
            painter.drawText(QPointF(12, 21), text)
            if self.image is not None:
                painter.drawText(QRectF(self.width()-81, 0, 70, 32),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 f"{100*self.scale:.0f}%")
            info = f"x  {c.x:.2f}     y  {c.y:.2f}   px"
            if not c.verified:
                info += "    ·    이름·크기만 대조"
            painter.setPen(QColor("#b7c9d3" if c.verified else "#ffbf72"))
            painter.drawText(QPointF(12, self.height()-10), info)
            if self.selected:
                painter.setPen(QPen(QColor(ACCENT), 2))
                painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
