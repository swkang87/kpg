"""미터 좌표계의 지형 평면·경사 투영과 단면/영역 입력."""
from math import cos, sin, radians, ceil, floor, log10

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QLinearGradient
from PySide6.QtWidgets import QWidget

from .surface_model import runs


PALETTE = ("#225575", "#32858a", "#64ae8c", "#bdc779", "#e7bc77", "#be7859", "#f3e1cd")
RGB = np.array([QColor(c).getRgb()[:3] for c in PALETTE])
LUT = np.column_stack([np.interp(np.linspace(0, len(RGB)-1, 256), np.arange(len(RGB)), c)
                       for c in RGB.T]).astype("uint8")
YELLOW = "#ffe48c"
MINT = "#59efd4"
BACKGROUND = "#101a21"


def tint(z):
    """원본 셀마다 색을 지정한다. 큰 지형도 중간 배열을 한꺼번에 만들지 않는다."""
    valid = np.isfinite(z)
    if valid.any():
        low, high = float(np.nanmin(z)), float(np.nanmax(z))
    else:
        low = high = 0.
    rgba = np.zeros((*z.shape, 4), dtype=np.uint8)
    batch = max(1, min(128, 500_000//z.shape[1]))
    for i in range(0, len(z), batch):
        block = z[i:i+batch]
        mask = valid[i:i+batch]
        index = ((block[mask] - low) / (high - low or 1.) * 255).astype("uint8")
        rgba[i:i+batch][mask, :3] = LUT[index if high > low else np.full_like(index, 100)]
        rgba[i:i+batch, :, 3] = mask * 255
    return rgba, low, high


class SurfaceView(QWidget):
    added = Signal(object)
    dragging = Signal(object)
    finished = Signal(object)
    pointer = Signal(str)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumSize(380, 235)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.source = self.z = self.cursor_point = self.section = None
        self.profile = None
        self.draft = []
        self.edits = ()
        self.tool = "section"
        self.is_3d = False
        self.azimuth, self.tilt, self.exaggeration = -28., 38., 2.
        self.zoom = 1.
        self.pan = QPointF()
        self._drag = self._mesh = self._cache = None

    def set_grid(self, source, z, colors):
        self.source, self.z = source, z
        self.colors, self.low, self.high = colors
        self.image = QImage(self.colors.data, source.width, source.height,
                            QImage.Format.Format_RGBA8888)
        self.mid = np.mean([source.xy((0, 0)), source.xy((source.width, source.height))], axis=0)
        self._invalidate()

    def _invalidate(self):
        self._mesh = self._cache = None
        self.update()

    def resizeEvent(self, event):
        self._invalidate()

    def set_3d(self, enabled):
        self.is_3d = enabled
        self.fit()

    def fit(self):
        self.zoom, self.pan = 1., QPointF()
        self._invalidate()

    def _camera(self):
        w, h = self.source.width * self.source.dx, self.source.height * self.source.dy
        a = radians(self.azimuth if self.is_3d else 0.)
        b = radians(self.tilt if self.is_3d else 90.)
        self.c, self.s = cos(a), sin(a)
        self.vertical = cos(b)*self.exaggeration if self.is_3d else 0.
        self.depth = sin(b)
        wide = abs(self.c)*w + abs(self.s)*h
        tall = (abs(self.s)*w + abs(self.c)*h)*self.depth + (self.high-self.low)*self.vertical
        self.scale = self.zoom * min((self.width()-80)/wide, (self.height()-66)/tall)
        self.center = QPointF(self.width()/2, self.height()/2-5) + self.pan

    def height_at(self, xy):
        col, row = self.source.pixel(xy)
        col = max(0, min(self.source.width - 1, floor(col)))
        row = max(0, min(self.source.height - 1, floor(row)))
        return self.z[row, col]

    def _project(self, east, north, height):
        x, y = east - self.mid[0], north - self.mid[1]
        dz = height - (self.high+self.low)*.5
        return (self.center.x() + self.scale*(x*self.c - y*self.s),
                self.center.y() - self.scale*((x*self.s + y*self.c)*self.depth + dz*self.vertical))

    def screen(self, xy):
        self._camera()
        height = self._mesh_height(xy[:2]) if self.is_3d else 0.
        if not np.isfinite(height):
            height = (self.high+self.low)*.5
        return QPointF(*self._project(*xy[:2], height))

    def _mesh_height(self, xy):
        """손잡이의 표고도 클릭 판정에 사용한 표시 삼각형에서 구한다."""
        if self._mesh is None:
            self._render_mesh()
        col, row = self.source.pixel(xy)
        rows, cols, z = self._grid
        c = min(len(cols)-2, max(0, np.searchsorted(cols, col)-1))
        r = min(len(rows)-2, max(0, np.searchsorted(rows, row)-1))
        u = (col-cols[c])/(cols[c+1]-cols[c])
        v = (row-rows[r])/(rows[r+1]-rows[r])
        if u > v:
            return (1-u)*z[r, c]+(u-v)*z[r, c+1]+v*z[r+1, c+1]
        return (1-v)*z[r, c]+(v-u)*z[r+1, c]+u*z[r+1, c+1]

    def _render_mesh(self):
        """표시용 삼각망. 화면상의 삼각형과 대응하는 실제 좌표를 함께 보존한다."""
        src = self.source
        stride = max(1, ceil(max(src.width, src.height)/130))
        rows = np.r_[np.arange(0, src.height, stride), src.height]
        cols = np.r_[np.arange(0, src.width, stride), src.width]
        r, c = np.meshgrid(rows, cols, indexing="ij")
        east = src.transform.c + c*src.dx
        north = src.transform.f - r*src.dy
        # 표고는 셀 중심에 있다. 꼭짓점 표고를 좌상단 셀로 대체하면 경사가 반 칸 이동한다.
        neighbors = np.array([self.z[(r+j).clip(0, src.height-1), (c+i).clip(0, src.width-1)]
                              for i in (-1, 0) for j in (-1, 0)])
        count = np.isfinite(neighbors).sum(axis=0)
        z = np.divide(np.nansum(neighbors, axis=0), count, out=np.full(r.shape, np.nan), where=count>0)
        self._grid = rows, cols, z
        x, y = self._project(east, north, z)
        grid = np.stack([x, y, east, north], axis=-1)
        quad = np.stack([grid[:-1, :-1], grid[:-1, 1:], grid[1:, 1:], grid[1:, :-1]], axis=2)
        row = ((rows[1:] + rows[:-1])//2)[:, None]
        col = ((cols[1:] + cols[:-1])//2)[None, :]
        rgb = self.colors[row, col]
        ok = np.isfinite(quad).all(axis=(2, 3)) & (rgb[..., 3] > 0)
        depth = self.s*(east[:-1, :-1]-self.mid[0])+self.c*(north[:-1, :-1]-self.mid[1])
        order = np.argsort(-depth[ok])
        quads = quad[ok][order]
        # 서북쪽 광원. 색 범례는 밝기 보정 전의 높이 기준이다.
        slope_x = np.diff(z[:-1], axis=1) / (np.diff(cols)*src.dx)
        slope_y = np.diff(z[:, :-1], axis=0) / (np.diff(rows)[:, None]*src.dy)
        shade = 1 + .34*np.tanh((slope_x + slope_y)*2)
        colors = np.clip(rgb[ok][order, :3]*shade[ok][order, None], 0, 255).astype(int)
        self._cache = QImage(self.size(), QImage.Format.Format_ARGB32_Premultiplied)
        self._cache.fill(Qt.GlobalColor.transparent)
        painter = QPainter(self._cache)
        painter.setPen(Qt.PenStyle.NoPen)
        try:
            for poly, color in zip(quads[:, :, :2].tolist(), colors.tolist()):
                painter.setBrush(QColor(*color))
                painter.drawPolygon(QPolygonF([QPointF(*p) for p in poly]))
        finally:
            painter.end()
        self._mesh = quads[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 4)
        self._minimum = self._mesh[:, :, :2].min(axis=1)
        self._maximum = self._mesh[:, :, :2].max(axis=1)

    def world(self, point):
        """경사 보기에서는 맨 앞에 그린 삼각형의 무게중심 좌표로 위치를 되찾는다."""
        self._camera()
        if self.is_3d:
            if self._mesh is None:
                self._render_mesh()
            p = np.array([point.x(), point.y()])
            candidates = np.flatnonzero(((self._minimum <= p) & (p <= self._maximum)).all(axis=1))
            for i in candidates[::-1]:
                tri = self._mesh[i]
                edges = tri[1:] - tri[0]
                try:
                    uv = np.linalg.solve(edges[:, :2].T, p - tri[0, :2])
                except np.linalg.LinAlgError:
                    continue
                if min(uv) >= -1e-8 and uv.sum() <= 1+1e-8:
                    return tuple(map(float, tri[0, 2:] + uv @ edges[:, 2:]))
            return None
        xy = (float(self.mid[0] + (point.x()-self.center.x())/self.scale),
              float(self.mid[1] - (point.y()-self.center.y())/self.scale))
        x, y = self.source.pixel(xy)
        return xy if 0 <= x < self.source.width and 0 <= y < self.source.height else None

    def _stroke(self, p, points, color, width=2, closed=False):
        poly = QPolygonF([self.screen(xy) for xy in points])
        if closed and len(points) > 2:
            poly.append(poly[0])
        p.setBrush(Qt.BrushStyle.NoBrush)
        for ink, size in (("#16242a", width+2), (color, width)):
            p.setPen(QPen(QColor(ink), size))
            p.drawPolyline(poly)
        return poly

    def _section(self, p):
        f = self.profile
        if f is None:
            return self._stroke(p, self.section, MINT, 2.3)
        x, y = self._project(f.east, f.north, f.after)
        p.setBrush(Qt.NoBrush)
        # 구간 안의 누락을 단순한 직선으로 건너뛰지 않는다. A와 B는 결측이어도 옮길 수 있다.
        for i, j in runs(f.after, f.after_grade):
            step = max(1, (j-i)//max(1, self.width()*2))
            points = [QPointF(x[k], y[k]) for k in range(i, j-1, step)]
            points.append(QPointF(x[j-1], y[j-1]))
            if len(points) == 1:
                p.setPen(QPen(QColor(MINT), 3.))
                p.drawPoint(points[0])
            else:
                poly = QPolygonF(points)
                for color, width in ((BACKGROUND, 4.), (MINT, 2.2)):
                    p.setPen(QPen(QColor(color), width))
                    p.drawPolyline(poly)
        return [self.screen(point) for point in self.section]

    def _middle(self):
        return self.screen(tuple((a+b)*.5 for a, b in zip(*self.section)))

    def _scale(self, p):
        rect = QRectF(16, self.height()-26, 125, 8)
        gradient = QLinearGradient(rect.topLeft(), rect.topRight())
        for i, color in enumerate(PALETTE):
            gradient.setColorAt(i/(len(PALETTE)-1), QColor(color))
        p.fillRect(rect, gradient)
        p.setPen(QColor("#dce9ef"))
        p.drawText(151, self.height()-17, f"{self.low:.2f} ~ {self.high:.2f} m")
        if self.is_3d:
            txt = f"방향 {self.azimuth%360:.0f}°   고도각 {self.tilt:.0f}°   높이 ×{self.exaggeration:g}"
            p.drawText(self.rect().adjusted(0, 0, -16, -12), Qt.AlignRight | Qt.AlignBottom, txt)
        else:
            size = 10**floor(log10(100/self.scale))
            length = max(v*size for v in (1, 2, 5, 10) if v*size*self.scale <= 100.00001)
            x, y = self.width()-18, self.height()-17
            p.drawLine(QPointF(x-length*self.scale, y), QPointF(x, y))
            p.drawText(x-65, y-6, f"{length:g} m")
        delta = QPointF(-self.s, -self.c*self.depth)
        start = QPointF(self.width()-43, 43)
        end = start + delta*25
        p.setPen(QPen(QColor("#dce9ef"), 2))
        p.drawLine(start, end)
        p.drawText(end + delta*10 + QPointF(-4, 4), "N")

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor(BACKGROUND))
            if self.source is None:
                return
            self._camera()
            if self.is_3d:
                if self._cache is None:
                    self._render_mesh()
                p.drawImage(0, 0, self._cache)
                if not len(self._mesh):
                    p.setPen(QColor("#dce9ef"))
                    p.drawText(self.rect(), Qt.AlignCenter, "이어진 표시 격자가 없습니다. 평면에서 확인하세요.")
            else:
                rect = QRectF(self.screen(self.source.xy((0, 0))),
                              self.screen(self.source.xy((self.source.width, self.source.height))))
                p.drawImage(rect, self.image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for edit in self.edits:
                self._stroke(p, edit.vertices, "#ff9972", 1.3, edit.kind != "breakline")
            if self.section:
                poly = self._section(p)
                for xy, name in zip(poly, ("A", "B")):
                    p.setPen(QPen(QColor(BACKGROUND), 1.8))
                    p.setBrush(QColor(MINT))
                    p.drawEllipse(xy, 10, 10)
                    p.drawText(QRectF(xy.x()-10, xy.y()-10, 20, 20), Qt.AlignCenter, name)
                if self.tool == "section" and (poly[0]-poly[1]).manhattanLength() > 65:
                    mid = self._middle()
                    p.drawRect(QRectF(mid.x()-5, mid.y()-5, 10, 10))
                if self.cursor_point:
                    p.setBrush(QColor("#ffffff"))
                    p.drawEllipse(self.screen(self.cursor_point), 5, 5)
            if self.draft:
                poly = self._stroke(p, self.draft, YELLOW, 2, self.tool == "polygon")
                p.setBrush(QColor(YELLOW))
                for point in poly:
                    p.drawEllipse(point, 3, 3)
            self._scale(p)
        finally:
            p.end()

    def magnify(self, ratio, point=None):
        target = min(48., max(.2, self.zoom*ratio))
        offset = QPointF(self.width()/2, self.height()/2-5)
        anchor = (point if point is not None else offset) - offset
        self.pan = anchor + (self.pan-anchor)*(target/self.zoom)
        self.zoom = target
        self._invalidate()

    def wheelEvent(self, event):
        self.magnify(1.2**(event.angleDelta().y()/120), event.position())
        event.accept()

    def mousePressEvent(self, event):
        if self.source is None or self._drag:
            return
        self.setFocus()
        point = event.position()
        if event.button() in (Qt.RightButton, Qt.MiddleButton):
            self._drag = ("pan", point, self.pan)
        elif event.button() != Qt.LeftButton:
            return
        elif self.is_3d and (self.tool == "pan" or event.modifiers() & Qt.ShiftModifier):
            self._drag = ("orbit", point, (self.azimuth, self.tilt))
        elif self.tool == "pan":
            self._drag = ("pan", point, self.pan)
        else:
            if self.tool == "section" and self.section and not self.draft:
                for i, xy in enumerate(self.section):
                    if (self.screen(xy)-point).manhattanLength() < 17:
                        self._drag = ("end", point, (i, self.section))
                        return
            xy = self.world(point)
            if xy is None:
                self.failed.emit("지형 안쪽을 선택하세요. 빈 칸은 평면에서 확인할 수 있습니다.")
            elif self.tool == "section" and not self.draft:
                if self.section and (self._middle()-point).manhattanLength() < 13:
                    self._drag = ("move", point, (xy, self.section))
                else:
                    self._drag = ("new", point, xy)
            else:
                self.added.emit(xy)

    def _candidate(self, point):
        kind, start, value = self._drag
        xy = self.world(point)
        if xy is None:
            return None
        if kind == "new":
            return (value, xy) if (point-start).manhattanLength() >= 4 else None
        if kind == "move":
            # 두 끝을 따로 자르면 길이와 방향이 변하므로 공통 변위만 제한한다.
            origin, endpoints = value
            src = self.source
            limits = np.array([src.xy((0, src.height)), src.xy((src.width, 0))])
            old = np.array(endpoints)
            shift = np.clip(np.subtract(xy, origin), limits[0]-old.min(axis=0), limits[1]-old.max(axis=0))
            return tuple(map(tuple, np.clip(old+shift, *limits)))
        index, old = value
        return (old[0], xy) if index else (xy, old[1])

    def mouseMoveEvent(self, event):
        if self.source is None:
            return
        point = event.position()
        if self._drag:
            kind, start, value = self._drag
            delta = point - start
            if kind == "pan":
                self.pan = value + delta
                self._invalidate()
            elif kind == "orbit":
                self.azimuth = value[0] + delta.x()*.35
                self.tilt = np.clip(value[1] - delta.y()*.25, 12., 82.)
                self._invalidate()
            else:
                self.dragging.emit(self._candidate(point))
            return
        xy = self.world(point)
        text = ""
        if xy:
            z = self.height_at(xy)
            height = f"{z:.3f} m" if np.isfinite(z) else "결측"
            text = f"E {xy[0]:.3f}   N {xy[1]:.3f}   Z {height}"
        self.pointer.emit(text)

    def mouseReleaseEvent(self, event):
        if not self._drag:
            return
        kind, start, value = self._drag
        if kind in ("new", "end", "move"):
            section = self._candidate(event.position())
            self._drag = None
            if kind == "new" and (event.position()-start).manhattanLength() < 4:
                self.dragging.emit(None)
                self.added.emit(value)
            elif kind != "new" and (event.position()-start).manhattanLength() < 1:
                self.dragging.emit(None)
            else:
                self.finished.emit(section)
        self._drag = None
