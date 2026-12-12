"""점군에 겹쳐 그리는 측정 도형과 종·횡단 그래프."""
from math import ceil, floor, log10

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from .config import InputError
from .desktop_style import ACCENT
from .measure import area, distance


def _clip(points, frame, *, polygon=False):
    """확대 시 Qt 래스터 좌표 범위를 넘는 선과 다각형을 화면 경계에서 자른다."""
    for axis, limit, sign in ((0, frame.left(), 1), (0, frame.right(), -1),
                              (1, frame.top(), 1), (1, frame.bottom(), -1)):
        if not len(points):
            break
        clipped = []
        start = points[-1] if polygon else points[0]
        inside = (start[axis] - limit) * sign >= 0
        for end in points:
            keep = (end[axis] - limit) * sign >= 0
            if inside != keep:
                fraction = (limit - start[axis]) / (end[axis] - start[axis])
                hit = start + (end - start) * fraction
                hit[axis] = limit
                clipped.append(hit)
            if keep:
                clipped.append(end)
            start, inside = end, keep
        points = clipped
    return QPolygonF([QPointF(*point) for point in points])


def _label(painter, text, point, shifts, frame, occupied, color):
    metrics = painter.fontMetrics()
    width = max(21, metrics.horizontalAdvance(text) + 12)
    box = QRectF(0, 0, width, max(21, metrics.height() + 4))
    for dx, dy in shifts:
        box.moveCenter(point + QPointF(dx, dy))
        if frame.contains(box) and not any(box.intersects(other) for other in occupied):
            occupied.append(box.adjusted(-3, -3, 3, 3))
            painter.setPen(QPen(color, 1))
            painter.setBrush(QColor(13, 26, 35, 237))
            painter.drawRoundedRect(box, 5, 5)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            return


def draw_measurement(painter, camera, vertices, mode, *, complete=False):
    """번호는 찍은 순서다. 선분은 경사거리, 면적·체적 경계는 수평면적을 표시한다."""
    if not len(vertices):
        return
    try:
        points = camera.project(vertices)[:, :2]
    except InputError:
        return
    frame = QRectF(0, 0, camera.width, camera.height)
    ink = QColor(ACCENT if mode == "profile" else "#ffdc72")
    dark = QColor("#0d1a23")
    closed = mode in ("area", "volume") and len(vertices) >= 3
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipRect(frame, Qt.ClipOperation.IntersectClip)
        font = painter.font()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        if closed:
            polygon = _clip(points, frame, polygon=True)
            fill = QColor(ink)
            fill.setAlpha(51 if complete else 27)
            painter.setBrush(fill)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(polygon)

        lines = []
        for i in range(len(points) - 1 + int(closed)):
            segment = _clip([points[i], points[(i + 1) % len(points)]], frame)
            if len(segment) == 2:
                line = QLineF(segment[0], segment[1])
                dashed = i == len(points) - 1 and not complete
                painter.setPen(QPen(dark, 4))
                painter.drawLine(line)
                painter.setPen(QPen(ink, 2, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine))
                painter.drawLine(line)
                if mode == "distance":
                    lines.append((i, line))

        # 3차원 위치는 작은 원으로 표시하고 번호와 수치가 그 원을 가리지 않게 한다.
        locations = (QPointF(*point) for point in points)
        visible = [(i, point) for i, point in enumerate(locations, 1) if frame.contains(point)]
        occupied = [QRectF(point.x() - 6, point.y() - 6, 12, 12) for _, point in visible]
        painter.setPen(QPen(dark, 2))
        painter.setBrush(ink)
        for _, point in visible:
            painter.drawEllipse(point, 4.5, 4.5)
        for i, point in visible:
            _label(painter, str(i), point, [(17, -17), (-17, -17), (17, 17), (-17, 17)], frame, occupied, ink)
        if closed and complete and len(polygon):
            try:
                text = f"수평면적  {area(vertices).area:,.3f} ㎡"
            except InputError:
                return
            _label(painter, text, polygon.boundingRect().center(), [(0, 0), (0, -25), (0, 25)], frame, occupied, ink)
        for i, line in lines:
            try:
                text = f"{distance(vertices[i:i + 2]).slope_length:,.3f} m"
            except InputError:
                continue
            _label(painter, text, line.center(), [(0, -17), (0, 17), (0, 0)], frame, occupied, ink)
    finally:
        painter.restore()


def _ticks(low, high, count):
    """1·2·5의 배수로 눈금 간격을 정하고, 소수점 표기는 간격에 맞춘다."""
    step = (high - low) / count
    power = floor(log10(step))
    unit = 10.0 ** power
    step = next(n * unit for n in (1, 2, 5, 10) if n * unit >= step)
    digits = max(0, -power)
    for i in range(ceil(low / step - 1e-9), floor(high / step + 1e-9) + 1):
        yield i * step, f"{i * step:,.{digits}f}"


def _runs(x, y):
    """표시용으로만 화소 열마다 양 끝과 최저·최고점을 남긴다. 결측은 반드시 끊는다."""
    valid = np.isfinite(y)
    indices = np.flatnonzero(valid)
    if not len(indices):
        return
    if len(indices) > 4 * (x[-1] - x[0] + 1):
        cuts = np.flatnonzero(np.diff(x[indices].astype(int))) + 1
        keep = []
        for column in np.split(indices, cuts):
            heights = y[column]
            keep.extend((column[0], column[heights.argmin()], column[heights.argmax()], column[-1]))
        indices = np.unique(keep)
    missing = np.cumsum(~valid)
    yield from np.split(indices, np.flatnonzero(np.diff(missing[indices])) + 1)


class ProfileChart(QWidget):
    """마우스의 가로 위치와 가장 가까운 측정 구간의 원래 값을 보여 준다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 190)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.set_profile(None)

    def sizeHint(self):
        return QSize(780, 350)

    def set_profile(self, profile):
        self.profile = profile
        self._x = self._y = None
        self._graph = self._hover = self._plot = None
        self.update()

    def resizeEvent(self, event):
        self._graph = self._hover = self._plot = None

    def mouseMoveEvent(self, event):
        index = None
        if self._plot is not None and self._plot.contains(event.position()):
            x = event.position().x()
            index = min(len(self._x) - 1, self._x.searchsorted(x))
            if index and x - self._x[index - 1] < self._x[index] - x:
                index -= 1
        if self._hover != index:
            self._hover = index
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def paintEvent(self, event):
        # 마우스 이동 때마다 전체 단면을 만들지 않도록 축과 지반선을 함께 보관한다.
        ratio = self.devicePixelRatioF()
        if self._graph is None or self._graph.devicePixelRatio() != ratio:
            self._graph = QPixmap(self.size() * ratio)
            self._graph.setDevicePixelRatio(ratio)
            self._graph.fill(QColor("#141c23"))
            with QPainter(self._graph) as painter:
                self._draw_graph(painter)
        with QPainter(self) as painter:
            painter.drawPixmap(0, 0, self._graph)
            if self._hover is not None:
                self._draw_readout(painter, self._hover)

    def _draw_graph(self, painter):
        profile = self.profile
        painter.setPen(QColor("#a1b3bf"))
        if profile is None or not len(profile.offsets):
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "표시할 단면이 없습니다")
            return
        heights = profile.heights
        valid = heights[np.isfinite(heights)]
        if not len(valid):
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "이 단면에는 측정된 높이가 없습니다")
            return
        x0, x1 = float(profile.offsets[0]), float(profile.offsets[-1])
        if x1 == x0:
            x0, x1 = x0 - 0.5, x1 + 0.5
        low, high = float(valid.min()), float(valid.max())
        pad = max((high - low) * 0.12, 0.05)
        low, high = low - pad, high + pad
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        ticks = list(_ticks(low, high, max(2, (self.height() - 100) // 37)))
        left = max(52, max(painter.fontMetrics().horizontalAdvance(text) for _, text in ticks) + 22)
        plot = self._plot = QRectF(left, 54, self.width() - left - 26, self.height() - 108)
        sx = plot.width() / (x1 - x0)
        sy = plot.height() / (high - low)
        self._x = plot.left() + (profile.offsets - x0) * sx
        self._y = plot.bottom() - (heights - low) * sy
        grid = QPen(QColor("#31404b"), 1)
        label = QColor("#b2c2cb")
        for value, text in ticks:
            y = plot.bottom() - (value - low) * sy
            painter.setPen(grid)
            painter.drawLine(QPointF(left, y), QPointF(plot.right(), y))
            painter.setPen(label)
            painter.drawText(QRectF(0, y - 10, left - 10, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
        for value, text in _ticks(x0, x1, max(2, int(plot.width() // 75))):
            x = left + (value - x0) * sx
            painter.setPen(grid)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(label)
            painter.drawText(QRectF(min(x - 34, self.width() - 68), plot.bottom() + 4, 68, 20),
                             Qt.AlignmentFlag.AlignCenter, text)
        longitudinal = profile.station is None
        if not longitudinal and x0 <= 0 <= x1:
            painter.setPen(QPen(QColor("#a2b5c0"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(left - x0 * sx, plot.top()), QPointF(left - x0 * sx, plot.bottom()))
        painter.setPen(label)
        axis = "누가거리 (m)" if longitudinal else "중심선 기준 거리 (m)   ·   왼쪽(-) / 오른쪽(+)"
        painter.drawText(QRectF(left, plot.bottom() + 26, plot.width(), 20), Qt.AlignmentFlag.AlignCenter, axis)
        painter.drawText(QPointF(14, 43), "높이 (m)")
        top = self.rect().adjusted(14, 6, -14, 0)
        painter.drawText(top, Qt.AlignmentFlag.AlignRight, f"세로 배율 ×{sy / sx:.3g}")
        font.setBold(True)
        font.setPixelSize(14)
        painter.setFont(font)
        painter.setPen(QColor("#e2e8ed"))
        painter.drawText(top, Qt.AlignmentFlag.AlignLeft,
                         "종단면" if longitudinal else f"횡단면  ·  측점 {profile.station:,.3f} m")
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QLinearGradient(0, plot.top(), 0, plot.bottom())
        gradient.setColorAt(0, QColor(88, 223, 200, 80))
        gradient.setColorAt(1, QColor(88, 223, 200, 5))
        color = QColor(ACCENT)
        for indices in _runs(self._x, self._y):
            points = QPolygonF([QPointF(self._x[i], self._y[i]) for i in indices])
            if len(points) > 1:
                shape = QPolygonF(points)
                shape.append(QPointF(points.last().x(), plot.bottom()))
                shape.append(QPointF(points.first().x(), plot.bottom()))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawPolygon(shape)
                painter.setPen(QPen(color, 2))
                painter.drawPolyline(points)
            if len(points) == 1 or len(self._x) < plot.width() / 9:
                painter.setBrush(color)
                painter.setPen(Qt.PenStyle.NoPen)
                for point in points:
                    painter.drawEllipse(point, 2.5, 2.5)

    def _draw_readout(self, painter, index):
        plot = self._plot
        x, y = self._x[index], self._y[index]
        marker = QColor("#ffdc72")
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(marker, 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        if np.isfinite(y):
            painter.setPen(QPen(QColor("#10212c"), 2))
            painter.setBrush(marker)
            painter.drawEllipse(QPointF(x, y), 5, 5)
            height = f"{self.profile.heights[index]:,.3f} m"
        else:
            height = "미측정"
        values = [f"거리   {self.profile.offsets[index]:,.3f} m", f"높이   {height}",
                  f"점 수   {self.profile.counts[index]:,}개"]
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        width = max(painter.fontMetrics().horizontalAdvance(text) for text in values) + 24
        left = x + 14 if x + 14 + width < self.width() else x - width - 14
        box = QRectF(max(5, left), plot.top() + 2, width, 74)
        painter.setBrush(QColor(14, 25, 33, 240))
        painter.setPen(QPen(QColor("#52727b"), 1))
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(QColor("#ecf6f8"))
        for row, text in enumerate(values):
            painter.drawText(box.topLeft() + QPointF(12, 21 + row * 19), text)
