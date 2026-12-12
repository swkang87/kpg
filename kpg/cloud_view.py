"""LAS/LAZ 미리보기. 원본의 좌표와 색은 그대로 두고 표시용 표본만 회전한다."""
from collections import deque
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass
from math import cos, floor, log10, pi, radians, remainder, sin, tau
from pathlib import Path
from threading import Event

import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QTransform
from PySide6.QtWidgets import QWidget

from .cloud_index import PointIndex, open_index, sample_indices
from .cloud_query import Camera, pick, projected_bounds, visible
from .gl_points import PointsRenderer

# 작업 스레드에서 Qt 객체를 만지지 않는다. 창이 닫혀도 살아 있는 신호 수신자가 필요 없다.
_QUERIES = ThreadPoolExecutor(max_workers=2, thread_name_prefix="kpg-cloud")


MAX_POINTS = 450_000
MOTION_POINTS = 90_000
RAMP = [(45, 98, 198), (41, 173, 220), (54, 208, 172),
        (209, 223, 116), (253, 173, 65), (222, 80, 71)]


@dataclass
class Cloud:
    count: int
    xyz: np.ndarray
    crs: str
    rgb: np.ndarray | None = None
    index: PointIndex | None = None


def load_cloud(path: Path, *, cancel=None, log=lambda line: None, source_hash=None) -> Cloud:
    index = open_index(path, memory_limit=MAX_POINTS, cancel=cancel, log=log, source_hash=source_hash)
    xyz, rgb = index.overview.xyz, index.overview.rgb
    if len(xyz) > MAX_POINTS:
        sample = sample_indices(len(xyz), MAX_POINTS)
        xyz = xyz[sample]
        if rgb is not None:
            rgb = rgb[sample]
    return Cloud(index.count, xyz, index.crs, rgb, index)


def elevation_colors(heights, low, high):
    """일부 이상점이 전체 색상 범위를 차지하지 않도록 양 끝을 제한한다."""
    if high == low:
        return np.tile(np.array([83, 197, 186], dtype=np.uint8), (len(heights), 1))
    levels = np.linspace(low, high, len(RAMP))
    return np.column_stack([np.interp(heights, levels, channel) for channel in zip(*RAMP)]).astype(np.uint8)


def view_axes(yaw, pitch):
    """직교 투영. 위에서 보면 동쪽이 오른쪽, 북쪽이 위다. 화면 y는 아래로 증가한다."""
    c, s = cos(yaw), sin(yaw)
    up, across = sin(pitch), cos(pitch)
    return np.array([[c, -s, 0], [-s * up, -c * up, -across],
                     [-s * across, -c * across, up]], dtype=np.float32)


def framing_bounds(points, initial):
    # 첫 화면만 고립된 이상점의 영향을 줄인다. '전체 보기'에서는 표본 전체를 포함한다.
    if initial and len(points) >= 10000:
        return np.percentile(points, [0.05, 99.95], axis=0)
    return points.min(axis=0), points.max(axis=0)


def rasterize(xyz, colors, axes, center, scale, width, height, point_size=2):
    """같은 화소에 투영된 점은 깊이가 가장 가까운 점의 ARGB를 쓴다."""
    x, y, depth = np.einsum("ij,kj->ik", axes, xyz)
    x = np.rint(x * scale + center.x()).astype(np.int32)
    y = np.rint(y * scale + center.y()).astype(np.int32)
    visible = (x >= 0) & (x < width) & (y >= 0) & (y < height)
    # 상위 32비트는 깊이, 하위 32비트는 불투명한 색이다. 빈 화소는 투명하다.
    z = (depth - depth.min()) / max(float(np.ptp(depth)), 1e-6)
    packed = (z * 2**30).astype(np.uint64) << 32 | colors
    buffer = np.zeros((height, width), dtype=np.uint64)
    np.maximum.at(buffer, (y[visible], x[visible]), packed[visible])
    # 원래 화소를 기준으로 오른쪽과 아래로 넓힌다. 깊이 순서는 유지한다.
    for _ in range(point_size - 1):
        np.maximum(buffer[:, 1:], buffer[:, :-1], out=buffer[:, 1:])
        np.maximum(buffer[1:], buffer[:-1], out=buffer[1:])
    return buffer.astype(np.uint32)


class CloudView(QWidget):
    """왼쪽 끌기로 회전, 오른쪽·가운데 끌기로 이동, 휠로 확대, 두 번 눌러 전체 보기."""

    view_changed = Signal()
    detail_changed = Signal()
    message = Signal(str)
    vertex_picked = Signal(object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cloud = self._points = self._drag = None
        self._renderer = PointsRenderer()
        self._detail = None
        self._pending = {}
        self._clicks = deque()
        self.measure_mode = None
        self.measured_vertices = ()
        self.measure_complete = self.measure_locked = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(150)
        self._settle.timeout.connect(self._redraw)
        self._motion = QTimer(self)
        self._motion.setSingleShot(True)
        self._motion.setInterval(120)
        self._motion.timeout.connect(self._finish_motion)
        self._preview = self._base_color = None
        self._poll = QTimer(self)
        self._poll.setInterval(25)
        self._poll.timeout.connect(self._receive)
        self.hit = None
        self.selecting = False
        self.point_size = 2
        self.view_changed.connect(self._moved)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(180, 150)

    @property
    def pending(self):
        return self._motion.isActive() or self._settle.isActive() or bool(self._pending)

    @property
    def rendered_count(self):
        if self._preview is not None:
            return len(self._preview[2])
        return 0 if self._points is None else len(self._points)

    @property
    def display_mode(self):
        if self._preview is not None:
            return "이동 표본"
        if self._detail is not None:
            return "영역 표시"
        if self._cloud and self._cloud.count > len(self._base):
            return "전체 표본"
        return "표시"

    @property
    def backend(self):
        return "OpenGL" if self._renderer.renderer and not self._renderer.reason else "CPU"

    @property
    def backend_info(self):
        return self._renderer.reason or self._renderer.renderer

    def release(self):
        self._cancel()
        self._renderer.close()

    def set_cloud(self, cloud: Cloud | None):
        self.release()
        self.set_measurement(None)
        self._cloud = cloud
        self._points = self._colors = self._base = self._detail = None
        self._base_color = None
        self.hit = None
        self._drag = None
        self.point_size = 2
        if cloud is not None:
            low, high = framing_bounds(cloud.xyz, initial=True)
            self._origin = (low + high) * 0.5
            self._base = (cloud.xyz - self._origin).astype(np.float32)
            self._points = self._base
            self._floor = low[2] - self._origin[2]
            self._range = np.percentile(cloud.xyz[:, 2], [1, 99])
            self.set_elevation(cloud.rgb is None)
            self._yaw, self._pitch = radians(-26), radians(48)
            self.fit(initial=True)
            self._moved()
        self.update()

    def set_elevation(self, enabled: bool):
        if self._points is None:
            return
        self._height = enabled
        if self._detail is None and self._base_color and self._base_color[0] == enabled:
            _, self._colors, self._legend = self._base_color
            self.update()
            return
        batch = self._detail.points if self._detail is not None else self._cloud
        rgb = batch.rgb
        self._legend = None
        if enabled or rgb is None:
            low, high = self._range
            rgb = elevation_colors(batch.xyz[:, 2], low, high)
            if high > low:
                self._legend = low, high
        r, g, b = rgb.T.astype(np.uint32)
        self._colors = 0xFF000000 | (r << 16) | (g << 8) | b
        if self._detail is None:
            self._base_color = enabled, self._colors, self._legend
        self.update()

    def camera(self):
        center = self._center() + self._offset * self._scale
        return Camera(self._origin, view_axes(self._yaw, self._pitch), (center.x(), center.y()),
                      self._scale, self.width(), self.height())

    def _cancel(self, kind=None):
        if not kind:
            self._motion.stop()
            self._preview = None
        if not kind or kind == "view":
            self._settle.stop()
        if not kind or kind == "vertex":
            self._clicks.clear()
        for key in list(self._pending):
            if kind is None or key == kind:
                future, stop = self._pending.pop(key)
                stop.set()
                future.cancel()
        if not self._pending:
            self._poll.stop()

    def _moved(self):
        if "pick" in self._pending:
            self.message.emit("시점이 바뀌어 원본 점 검색을 취소했습니다")
        self._cancel("view")
        self._cancel("pick")
        if not self._cloud:
            return
        # 움직이는 동안 전역 표본을 사용하므로 직전 영역의 경계에 빈 띠가 생기지 않는다.
        if self._detail is not None:
            self._detail = None
            self._points = self._base
            self.set_elevation(self._height)
            self.detail_changed.emit()
        if self._drag is not None:
            self._preview_motion()
        if self.isVisible() and self._cloud.index is not None and self._cloud.count > len(self._base):
            self._settle.start()

    def _preview_motion(self):
        """연속 조작 동안 같은 층화 표본을 재사용해 GPU 업로드와 CPU 투영량을 줄인다."""
        if self._points is None or len(self._points) <= MOTION_POINTS:
            return
        self._motion.start()
        if self._preview is None or self._preview[0] is not self._points or self._preview[1] is not self._colors:
            rows = sample_indices(len(self._points), MOTION_POINTS)
            self._preview = self._points, self._colors, self._points[rows], self._colors[rows]
            self.detail_changed.emit()

    def _finish_motion(self):
        self._preview = None
        self.update()
        self.detail_changed.emit()

    def _submit(self, kind, fn, *args, camera=None):
        index = self._cloud.index
        camera = camera or self.camera()
        stop = Event()

        def work():
            index.check_source()
            result = fn(index, camera, *args, cancel=stop)
            index.check_source()
            return result

        self._pending[kind] = _QUERIES.submit(work), stop
        self._poll.start()

    def _redraw(self):
        if not self._cloud or not self.isVisible():
            return
        self._submit("view", visible, MAX_POINTS)

    def _receive(self):
        for kind, (future, stop) in list(self._pending.items()):
            if not future.done() or stop.is_set():
                continue
            del self._pending[kind]
            try:
                value = future.result()
            except CancelledError:
                continue
            except Exception as exc:
                if kind == "vertex":
                    self._clicks.clear()
                self.message.emit(f"점군 조회 실패   /   {exc}")
                continue
            if kind == "view":
                self._detail = value
                self._points = (value.points.xyz - self._origin).astype(np.float32)
                self.set_elevation(self._height)
            elif kind == "vertex":
                finish = self._clicks.popleft()[3]
                if value is None:
                    self._clicks.clear()
                    self.message.emit("이 위치에 원본 점이 없습니다. 확대해서 다시 선택하세요")
                else:
                    self.vertex_picked.emit(value, finish)
                    if self._clicks:
                        self._next_vertex()
            else:
                self.hit = value
                self.message.emit(self.hit_text() if value else "선택 범위 안에 원본 점이 없습니다")
            self.update()
            self.detail_changed.emit()
        if not self._pending:
            self._poll.stop()

    def set_selecting(self, enabled):
        self.selecting = enabled
        self._cursor()
        if not enabled:
            self.clear_hit()
            self.message.emit("점 선택을 해제했습니다")
        else:
            self.detail_changed.emit()
            self.message.emit("좌표를 확인할 점을 클릭하세요")

    def _cursor(self):
        picking = self.selecting or self.measure_mode
        self.setCursor(Qt.CursorShape.CrossCursor if picking else Qt.CursorShape.ArrowCursor)

    def set_measurement(self, mode, vertices=(), complete=False):
        if self.measure_mode != mode or complete:
            self.cancel_vertices()
        self.measure_mode = mode
        self.measured_vertices = tuple(vertices)
        self.measure_complete = complete
        self._cursor()
        self.update()

    def cancel_vertices(self):
        self._cancel("vertex")

    def undo_pending(self):
        if not self._clicks:
            return False
        if len(self._clicks) == 1:
            self.cancel_vertices()
        else:
            self._clicks.pop()
        return True

    def finish_pending(self):
        if not self._clicks:
            return False
        camera, x, y, _ = self._clicks.pop()
        self._clicks.append((camera, x, y, True))
        return True

    def _next_vertex(self):
        # 클릭한 순간의 시점으로 검색한다. 빠른 연속 클릭도 입력 순서대로 반영한다.
        camera, x, y, _ = self._clicks[0]
        self._submit("vertex", pick, x, y, 5, camera=camera)

    def set_point_size(self, size):
        if type(size) is int and 1 <= size <= 5 and size != self.point_size:
            self.point_size = size
            self.update()
            self.view_changed.emit()
            self.detail_changed.emit()

    def clear_hit(self):
        self._cancel("pick")
        self.hit = None
        self.detail_changed.emit()
        self.update()

    def select_point(self, x, y):
        if self._cloud and self._cloud.index is not None:
            self.clear_hit()
            self.message.emit("원본 점을 찾고 있습니다")
            self._submit("pick", pick, x, y, 5)

    def hit_text(self, multiline=False):
        if self.hit is None:
            return ""
        x, y, z = self.hit.xyz
        sep = "\n" if multiline else "   ·   "
        space = "\n" if multiline else "   "
        prefix = f"원본 #{self.hit.id + 1:,}{sep}분류 {self.hit.classification}{sep}"
        if self._cloud.crs == "미지정":
            return f"{prefix}X {x:.4f}{space}Y {y:.4f}{space}Z {z:.4f}{space}(좌표계 미지정)"
        return f"{prefix}E {x:.4f}{space}N {y:.4f}{space}Z {z:.4f} m"

    def focus_hit(self):
        if self.hit is None:
            return
        projected = self.camera().axes[:2] @ (self.hit.xyz - self._origin)
        self._offset = QPointF(*(-projected))
        self._zoom = min(200, self._zoom * 2)
        self.update()
        self.view_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self._moved()

    def hideEvent(self, event):
        self._cancel()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._moved()

    def closeEvent(self, event):
        self.release()
        super().closeEvent(event)

    def fit(self, *, initial=False):
        if self._points is None:
            return
        axes = view_axes(self._yaw, self._pitch)
        if not initial and self._cloud.index and self._cloud.count > len(self._base):
            # 전체 보기는 화면 밖의 원본점과 이상점까지 모두 포함한다.
            low, high = projected_bounds(self._cloud.index, self._origin, axes)
        else:
            projection = np.einsum("ij,kj->ki", axes[:2], self._base)
            low, high = framing_bounds(projection, initial)
        # 투영면 단위로 저장해야 창 크기가 바뀌어도 같은 지점을 본다.
        self._frame_width, self._frame_height = map(float, np.maximum(high - low, 0.001))
        self._offset = QPointF(*(-0.5 * (high + low)))
        self._zoom = 1.0
        self.update()
        if not initial:
            self.view_changed.emit()

    @property
    def _scale(self):
        return 0.9 * self._zoom * min(self.width() / self._frame_width, self.height() / self._frame_height)

    def view_state(self) -> dict:
        if self._points is None:
            return {}
        return dict(yaw=self._yaw, pitch=self._pitch, zoom=self._zoom,
                    x=self._offset.x(), y=self._offset.y(),
                    width=self._frame_width, height=self._frame_height, size=self.point_size)

    def restore_view(self, state: dict) -> bool:
        limits = {"yaw": (-pi, pi), "pitch": (-pi / 2, pi / 2), "zoom": (0.1, 200),
                  "width": (0.001, 1e8), "height": (0.001, 1e8), "x": (-1e8, 1e8), "y": (-1e8, 1e8)}
        if self._points is None or not isinstance(state, dict):
            return False
        for key, (low, high) in limits.items():
            if type(state.get(key)) not in (float, int) or not low <= state[key] <= high:
                return False
        if max(abs(state["x"]), abs(state["y"])) > 100 * max(state["width"], state["height"]):
            return False
        size = state.get("size", 2)
        if type(size) is not int or not 1 <= size <= 5:
            return False
        self._yaw, self._pitch, self._zoom = state["yaw"], state["pitch"], state["zoom"]
        self._frame_width, self._frame_height = state["width"], state["height"]
        self._offset = QPointF(state["x"], state["y"])
        self.point_size = size
        self._moved()
        self.detail_changed.emit()
        self.update()
        return True

    def top_view(self):
        self._yaw, self._pitch = 0, radians(90)
        self.fit()

    def zoom(self, factor: float, anchor=None):
        if self._points is None:
            return
        target = min(200.0, max(0.1, self._zoom * factor))
        if target == self._zoom:
            return
        old_scale = self._scale
        self._zoom = target
        # 커서 아래의 점이 같은 화면 위치에 남도록 확대 중심을 옮긴다.
        if anchor is not None:
            self._offset += (anchor - self._center()) * (1 / self._scale - 1 / old_scale)
        self.update()
        self.view_changed.emit()

    def _center(self):
        return QPointF(self.width() / 2, self.height() / 2)

    def wheelEvent(self, event):
        self.zoom(1.2 ** (event.angleDelta().y() / 120), event.position())
        self._preview_motion()

    def mousePressEvent(self, event):
        self._drag = self._press = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._points is None or self._drag is None:
            return
        if (self.selecting or self.measure_mode) and self._press is not None:
            if (event.position() - self._press).manhattanLength() < 4:
                return
            self._press = None
        move = event.position() - self._drag
        self._drag = event.position()
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._yaw = remainder(self._yaw + radians(move.x() * 0.4), tau)
            self._pitch = max(radians(-90), min(radians(90), self._pitch + radians(move.y() * 0.4)))
        else:
            self._offset += move / self._scale
        self.update()
        self.view_changed.emit()

    def mouseReleaseEvent(self, event):
        if (self._drag is not None and self._press is not None
                and (event.position() - self._press).manhattanLength() < 4):
            x, y = event.position().x(), event.position().y()
            left = event.button() == Qt.MouseButton.LeftButton
            right = event.button() == Qt.MouseButton.RightButton
            if self.measure_mode and not self.measure_locked and (left or right):
                self._clicks.append((self.camera(), x, y, right))
                if len(self._clicks) == 1:
                    self._next_vertex()
            elif self.selecting and left:
                self.select_point(x, y)
        self._drag = None
        self._cursor()

    def mouseDoubleClickEvent(self, event):
        if not self.measure_mode:
            self.fit()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#141c23"))
            if self._points is None:
                return
            axes = view_axes(self._yaw, self._pitch)
            center = self._center() + self._offset * self._scale
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._grid(painter, axes, center)
            if len(self._points):
                points, colors = self._points, self._colors
                if self._preview and self._preview[0] is points and self._preview[1] is colors:
                    points, colors = self._preview[2:]
                args = points, colors, axes, center, self._scale, self.width(), self.height()
                backend = self.backend_info
                image = self._renderer.render(*args, point_size=self.point_size)
                if backend != self.backend_info:
                    self.detail_changed.emit()
                if image is None:
                    pixels = rasterize(*args, point_size=self.point_size)
                    image = QImage(pixels.data, self.width(), self.height(), QImage.Format.Format_ARGB32)
                painter.drawImage(0, 0, image)
            if self.hit is not None:
                x, y = self.camera().project([self.hit.xyz])[0, :2]
                if 0 <= x < self.width() and 0 <= y < self.height():
                    pos = QPointF(x, y)
                    painter.setPen(QPen(QColor("#10212c"), 4))
                    painter.drawEllipse(pos, 8, 8)
                    painter.setPen(QPen(QColor("#ffe070"), 2))
                    painter.drawEllipse(pos, 8, 8)
                    painter.drawPoint(pos)
            if self.measure_mode and self.measured_vertices:
                from .measure_drawing import draw_measurement
                draw_measurement(painter, self.camera(), self.measured_vertices, self.measure_mode,
                                 complete=self.measure_complete)
            self._compass(painter, axes)
            if self._legend and self.width() >= 350:
                self._draw_legend(painter)

    def _draw_legend(self, painter):
        low, high = self._legend
        box = QRect(18, self.height() - 74, 190, 54)
        painter.setBrush(QColor(15, 24, 31, 220))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(box, 6, 6)
        bar = box.adjusted(12, 12, -12, -34)
        gradient = QLinearGradient(bar.topLeft(), bar.topRight())
        for i, color in enumerate(RAMP):
            gradient.setColorAt(i / (len(RAMP) - 1), QColor(*color))
        painter.fillRect(bar, gradient)
        painter.setPen(QColor("#e2e8ed"))
        labels = box.adjusted(12, 23, -12, -6)
        unit = "" if self._cloud.crs == "미지정" else " m"
        painter.drawText(labels, Qt.AlignmentFlag.AlignLeft, f"{low:.2f}{unit}")
        painter.drawText(labels, Qt.AlignmentFlag.AlignRight, f"{high:.2f}{unit}")

    def _grid(self, painter, axes, center):
        if sin(self._pitch) < 0.12:
            return
        # 지반과 나란한 격자를 투영한다. 확대하더라도 선 사이의 간격을 일정 범위에 둔다.
        step = 10 ** floor(log10(90 / self._scale))
        while step * self._scale < 35:
            step *= 2
        x, y = axes[:2, :2] * (step * self._scale)
        base = center.y() + axes[1, 2] * self._floor * self._scale
        transform = QTransform(x[0], y[0], x[1], y[1], center.x(), base)
        bounds = transform.inverted()[0].mapRect(self.rect()).adjusted(-1, -1, 1, 1)
        painter.save()
        painter.setTransform(transform)
        painter.setPen(QPen(QColor("#26323c"), 0))
        for col in range(bounds.left(), bounds.right() + 1):
            painter.drawLine(col, bounds.top(), col, bounds.bottom())
        for row in range(bounds.top(), bounds.bottom() + 1):
            painter.drawLine(bounds.left(), row, bounds.right(), row)
        painter.restore()

    def _compass(self, painter, axes):
        center = QPointF(self.width() - 58, self.height() - 58)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 24, 31, 183))
        painter.drawEllipse(center, 43, 43)
        for i in np.argsort(axes[2]):
            color = QColor(("#ff7975", "#69d39b", "#6bb7ff")[i])
            painter.setPen(QPen(color, 2))
            direction = QPointF(*axes[:2, i])
            tip = center + direction * 25
            painter.drawLine(center, tip)
            painter.setBrush(color)
            painter.drawEllipse(tip, 2, 2)
            if direction.manhattanLength() > 0.35:
                painter.drawText(center + direction * 35 + QPointF(-4, 4), "XYZ"[i])
