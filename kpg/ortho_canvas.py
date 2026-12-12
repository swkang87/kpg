"""원본 화소 좌표와 화면 좌표를 분리하는 정사사진 편집 캔버스."""
from math import ceil, floor, hypot

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .ortho_model import State, preview


COLORS = {"point": "#ffc661", "line": "#6effe3", "polygon": "#ffe36c"}


class Canvas(QWidget):
    add_pixel = Signal(object)
    move_pixel = Signal(int, object)
    crop_set = Signal(tuple)
    pointer = Signal(str)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, source):
        super().__init__()
        self.source = source
        self.state = State()
        self.active = -1
        self.tool = "pan"
        self.hidden = set()
        self.draft = []
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.zoom = 1.
        self.center = QPointF(source.width/2, source.height/2)
        self.tile = None
        self._drag = None
        self._press = None
        self._cursor = None
        self._refresh = QTimer(self, singleShot=True, interval=60)
        self._refresh.timeout.connect(self._read)

    @property
    def scale(self):
        return self.zoom * min(max(1, self.width()-16)/self.source.width,
                               max(1, self.height()-16)/self.source.height)

    def screen(self, pixel):
        return ((QPointF(*pixel) - self.center) * self.scale
                + QPointF(self.width()/2, self.height()/2))

    def pixel(self, screen, clamp=False):
        p = self.center + (screen - QPointF(self.width()/2, self.height()/2)) / self.scale
        w, h = self.source.width, self.source.height
        if not clamp and not (0 <= p.x() <= w and 0 <= p.y() <= h):
            return None
        return min(w, max(0., p.x())), min(h, max(0., p.y()))

    def _rect(self, bounds):
        return QRectF(self.screen(bounds[:2]), self.screen(bounds[2:]))

    def _changed(self):
        self._refresh.start()
        self.update()

    def resizeEvent(self, event):
        self._changed()

    def set_state(self, state):
        if (state.brightness, state.contrast) != (self.state.brightness, self.state.contrast):
            self._changed()
        self.state = state
        self.update()

    def _read(self):
        # 이동 중에는 이전 타일을 늘려 표시하고 멈춘 뒤 보이는 구역을 다시 읽는다.
        x0, y0 = self.pixel(QPointF(), True)
        x1, y1 = self.pixel(QPointF(self.width(), self.height()), True)
        bounds = floor(x0), floor(y0), ceil(x1), ceil(y1)
        try:
            rgba = preview(self.source, self.state, bounds)
            h, w, _ = rgba.shape
            self.tile = bounds, QImage(rgba.data, w, h, 4*w, QImage.Format.Format_RGBA8888).copy()
        except Exception as exc:
            self.tile = None
            self.failed.emit(f"정사사진을 읽지 못했습니다. {exc}")
        self.update()

    def fit(self):
        self.center = QPointF(self.source.width/2, self.source.height/2)
        self.zoom = 1.
        self._changed()

    def _clip_center(self):
        self.center.setX(min(self.source.width, max(0., self.center.x())))
        self.center.setY(min(self.source.height, max(0., self.center.y())))

    def magnify(self, factor, anchor=None):
        before = self.scale
        self.zoom = max(1., min(self.zoom * factor, max(1., 24*self.zoom/before)))
        if anchor is not None:
            offset = anchor - QPointF(self.width()/2, self.height()/2)
            self.center += offset * (1/before - 1/self.scale)
            self._clip_center()
        self._changed()

    def wheelEvent(self, event):
        self.magnify(1.2 ** (event.angleDelta().y()/120), event.position())
        event.accept()

    def _vertex(self, pos):
        if 0 <= self.active < len(self.state.features):
            feature = self.state.features[self.active]
            if feature.layer not in self.hidden:
                for i, vertex in enumerate(feature.vertices):
                    delta = pos - self.screen(vertex)
                    if hypot(delta.x(), delta.y()) <= 8:
                        return i
        return None

    @property
    def dragging(self):
        return self._drag is not None

    def mousePressEvent(self, event):
        if self._drag:
            return
        pos = event.position()
        self._press = pos
        pixel = self.pixel(pos)
        left = event.button() == Qt.MouseButton.LeftButton
        if event.button() == Qt.MouseButton.RightButton or left and self.tool == "pan":
            node = self._vertex(pos) if left else None
            self._drag = ("vertex", node) if node is not None else ("pan", pos)
        elif left and pixel is not None:
            if self.tool == "crop":
                self._drag = "crop", pixel
            else:
                self.add_pixel.emit(pixel)
        self._cursor = pixel
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.tool in ("line", "polygon"):
            self.finished.emit()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag and self._drag[0] == "pan":
            self.center -= (pos - self._drag[1]) / self.scale
            self._clip_center()
            self._drag = "pan", pos
            self._changed()
        self._cursor = self.pixel(pos, bool(self._drag))
        if self._cursor:
            e, n = self.source.xy(self._cursor)
            self.pointer.emit(f"E  {e:.3f}    N  {n:.3f}    ·    {self.zoom:.1f}배")
        else:
            self.pointer.emit("")
        if self._drag or self.draft:
            self.update()

    def mouseReleaseEvent(self, event):
        drag, self._drag = self._drag, None
        if not drag:
            return
        end = self.pixel(event.position(), True)
        if drag[0] == "crop":
            (x0, y0), (x1, y1) = drag[1], end
            if x0 != x1 and y0 != y1:
                self.crop_set.emit((floor(min(x0, x1)), floor(min(y0, y1)),
                                    ceil(max(x0, x1)), ceil(max(y0, y1))))
        elif drag[0] == "vertex" and event.position() != self._press:
            self.move_pixel.emit(drag[1], end)
        self.update()

    def _draw(self, p, kind, vertices, selected=False, draft=False):
        color = QColor("#f98270" if selected else COLORS[kind])
        positions = [self.screen(pt) for pt in vertices]
        if selected and self._drag and self._drag[0] == "vertex" and self._cursor:
            positions[self._drag[1]] = self.screen(self._cursor)
        if draft and self._cursor:
            positions.append(self.screen(self._cursor))
        points = QPolygonF(positions)
        if len(points) > 1:
            p.setBrush(Qt.BrushStyle.NoBrush)
            for ink, width in ((QColor(16, 28, 38, 205), 5), (color, 2)):
                p.setPen(QPen(ink, width))
                if kind == "polygon" and len(points) >= 3:
                    if width == 2:
                        fill = QColor(color)
                        fill.setAlpha(50)
                        p.setBrush(fill)
                    p.drawPolygon(points)
                else:
                    p.drawPolyline(points)
        if selected or draft or kind == "point":
            p.setPen(QPen(QColor("#18212b"), 1.5))
            p.setBrush(color)
            for pt in points:
                p.drawEllipse(pt, 4.5, 4.5)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#121b22"))
        if self.tile:
            bounds, image = self.tile
            p.drawImage(self._rect(bounds), image)
        box = self.state.crop
        if self._drag and self._drag[0] == "crop" and self._cursor:
            box = self._drag[1] + self._cursor
        if box:
            path = QPainterPath()
            path.addRect(self._rect(self.source.bounds))
            frame = self._rect(box).normalized()
            path.addRect(frame)
            p.fillPath(path, QColor(4, 12, 19, 166))
            p.setPen(QPen(QColor("#8bdaf7"), 2, Qt.PenStyle.DashLine))
            p.drawRect(frame)
        for n, feature in enumerate(self.state.features):
            if feature.layer not in self.hidden:
                self._draw(p, feature.kind, feature.vertices, selected=n == self.active)
        if self.draft:
            self._draw(p, self.tool, self.draft, draft=True)
        p.end()
