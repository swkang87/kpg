"""LAS/LAZ 미리보기. 원본의 좌표와 색은 그대로 두고 표시용 표본만 회전한다."""
from dataclasses import dataclass
from math import cos, floor, log10, pi, radians, remainder, sin, tau
from pathlib import Path

import laspy
import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QTransform
from PySide6.QtWidgets import QWidget

from .config import InputError


MAX_POINTS = 450_000
RAMP = [(45, 98, 198), (41, 173, 220), (54, 208, 172),
        (209, 223, 116), (253, 173, 65), (222, 80, 71)]


@dataclass
class Cloud:
    count: int
    xyz: np.ndarray
    crs: str
    rgb: np.ndarray | None = None


def load_cloud(path: Path) -> Cloud:
    """파일 전체를 조각으로 검사하되, 각 구간에서 한 점씩 뽑아 메모리 사용을 제한한다."""
    try:
        with laspy.open(path) as source:
            count = source.header.point_count
            if not count:
                raise InputError("점군이 비어 있습니다")
            crs = source.header.parse_crs()
            if crs and (crs.is_geographic or any(axis.unit_conversion_factor != 1 for axis in crs.axis_info)):
                raise InputError("점군을 미터 단위의 투영 좌표계로 변환한 뒤 열어 주세요")
            label = "미지정"
            if crs:
                epsg = crs.to_epsg()
                label = f"EPSG:{epsg}" if epsg else crs.name

            size = min(count, MAX_POINTS)
            # 일정한 간격으로 건너뛰면 행 단위로 저장된 점군에 줄무늬가 생긴다.
            edges = np.linspace(0, count, size + 1, dtype=np.int64)
            indices = np.random.default_rng(0).integers(edges[:-1], edges[1:])
            xyz = np.empty((size, 3), dtype=np.float64)
            has_rgb = {"red", "green", "blue"}.issubset(source.header.point_format.dimension_names)
            colors = np.empty((size, 3), dtype=np.uint16) if has_rgb else None
            read = start = 0
            for chunk in source.chunk_iterator(250_000):
                end = indices.searchsorted(read + len(chunk))
                selected = chunk[indices[start:end] - read]
                xyz[start:end] = np.column_stack((selected.x, selected.y, selected.z))
                if has_rgb:
                    colors[start:end] = np.column_stack((selected.red, selected.green, selected.blue))
                read += len(chunk)
                start = end
            if read != count:
                raise InputError(f"점군 파일이 잘렸습니다. 머리글 {count}점, 실제 {read}점")
            if not np.isfinite(xyz).all():
                raise InputError("점군 좌표에 유효하지 않은 값이 있습니다")
    except InputError:
        raise
    except Exception as exc:  # laspy와 LAZ 압축 해제기에서 서로 다른 예외가 발생한다.
        raise InputError(f"점군을 읽지 못했습니다. {path.name} ({exc})") from exc

    rgb = None
    if colors is not None and colors.any():
        # LAS 색은 16비트이나 8비트 값을 그대로 넣는 프로그램도 있다.
        if colors.max() > 255:
            colors >>= 8
        rgb = colors.astype(np.uint8)
    return Cloud(count, xyz, label, rgb)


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


def rasterize(xyz, colors, axes, center, scale, width, height):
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
    # 점을 2 x 2 화소로 그릴 때에도 앞뒤 관계를 유지한다.
    np.maximum(buffer[:, 1:], buffer[:, :-1], out=buffer[:, 1:])
    np.maximum(buffer[1:], buffer[:-1], out=buffer[1:])
    return buffer.astype(np.uint32)


class CloudView(QWidget):
    """왼쪽 끌기로 회전, 오른쪽·가운데 끌기로 이동, 휠로 확대, 두 번 눌러 전체 보기."""

    view_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._points = None
        self._drag = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(180, 150)

    def set_cloud(self, cloud: Cloud | None):
        self._cloud = cloud
        self._points = None
        self._colors = None
        if cloud is not None:
            # 큰 현장 좌표에서 mm 차이를 보존하도록 원점 이동은 float64에서 먼저 한다.
            low, high = framing_bounds(cloud.xyz, initial=True)
            center = (low + high) * 0.5
            self._points = (cloud.xyz - center).astype(np.float32)
            self._floor = low[2] - center[2]
            self.set_elevation(cloud.rgb is None)
            self._yaw, self._pitch = radians(-26), radians(48)
            self.fit(initial=True)
        self.update()

    def set_elevation(self, enabled: bool):
        if self._points is None:
            return
        rgb = self._cloud.rgb
        self._legend = None
        if enabled or rgb is None:
            heights = self._cloud.xyz[:, 2]
            low, high = np.percentile(heights, [1, 99])
            rgb = elevation_colors(heights, low, high)
            if high > low:
                self._legend = (low, high)
        r, g, b = rgb.T.astype(np.uint32)
        self._colors = 0xFF000000 | (r << 16) | (g << 8) | b
        self.update()

    def fit(self, *, initial=False):
        if self._points is None:
            return
        axes = view_axes(self._yaw, self._pitch)
        projection = np.einsum("ij,kj->ki", axes[:2], self._points)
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
                    width=self._frame_width, height=self._frame_height)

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
        self._yaw, self._pitch, self._zoom = state["yaw"], state["pitch"], state["zoom"]
        self._frame_width, self._frame_height = state["width"], state["height"]
        self._offset = QPointF(state["x"], state["y"])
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

    def mousePressEvent(self, event):
        self._drag = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._points is None or self._drag is None:
            return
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
        self._drag = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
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
            pixels = rasterize(self._points, self._colors, axes, center, self._scale, self.width(), self.height())
            image = QImage(pixels.data, self.width(), self.height(), QImage.Format.Format_ARGB32)
            painter.drawImage(0, 0, image)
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
