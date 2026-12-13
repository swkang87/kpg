"""현황도 좌표에서 선택·작도·검토한다. 화면 배율은 설계 입력에 영향을 주지 않는다."""
from math import floor, hypot, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget
from shapely import Point, STRtree, box

from .plan_base import AXES
from .plan_image import bounds


class PlanCanvas(QWidget):
    picked = Signal(object)
    coordinate = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(440, 220)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.base = self.result = self.press = self.focus = None
        self.anchor = self.hover = None
        self.scale = 1.
        self.hidden, self.roles = set(), {}
        self.handles, self.points = [], []
        self.mode, self.snap = "select", True
        self.auto_fit = True

    def load(self, base):
        self.base = base
        self.tree = STRtree([f.shape for f in base.features])
        self.result = self.hover = self.focus = None
        self.hidden = set(base.hidden)
        self.fit()

    def fit(self, plan=False):
        if not self.base:
            return
        self.auto_fit = not plan
        self.focus = None
        a, b, c, d = bounds(self.result.layout) if plan and self.result else self.base.bounds
        self.scale = min((self.width()-86)/max(1., c-a), (self.height()-72)/max(1., d-b))
        self.anchor = QPointF((a+c)/2, (b+d)/2)
        self.update()

    def locate(self, hit):
        self.auto_fit = False
        self.focus = (hit["e_m"], hit["n_m"])
        self.anchor = QPointF(*self.focus)
        self.scale = max(self.scale, min(self.width()/28, self.height()/14))
        self.update()

    def screen(self, point):
        return QPointF(self.width()/2+(point[0]-self.anchor.x())*self.scale,
                       self.height()/2-(point[1]-self.anchor.y())*self.scale)

    def world(self, point):
        return self.anchor + QPointF(point.x()-self.width()/2, self.height()/2-point.y())/self.scale

    def resizeEvent(self, event):
        if self.auto_fit:
            self.fit()

    def wheelEvent(self, event):
        if self.base:
            self.auto_fit = False
            point = event.position()
            old = self.world(point)
            self.scale = min(1e6, max(1e-8, self.scale*1.25**(event.angleDelta().y()/120)))
            self.anchor += old-self.world(point)
            self.update()

    def _near(self, pt):
        a = self.world(pt)
        q = Point(a.x(), a.y())
        radius = 9/self.scale
        items = self.tree.query(box(q.x-radius, q.y-radius, q.x+radius, q.y+radius))
        best = None
        for i in sorted(items):
            f = self.base.features[i]
            if f.layer in self.hidden or f.label:
                continue
            if self.mode == "select":
                if f.kind in AXES and not f.closed and (d := q.distance(f.shape)) < radius:
                    radius, best = d, f
            elif self.mode == "draw" and self.snap:
                for x, y in f.vertices:
                    d = ((x-q.x)**2+(y-q.y)**2)**.5
                    if d < radius:
                        radius, best = d, [x, y]
        return best

    def mousePressEvent(self, event):
        if self.base and event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self.press = event.position(), self.anchor, False
        if event.button() == Qt.RightButton:
            self.fit()

    def mouseMoveEvent(self, event):
        if not self.base:
            return
        p = event.position()
        if self.press:
            start, origin, moved = self.press
            delta = p-start
            if moved or delta.manhattanLength() > 4:
                self.auto_fit = False
                self.press = start, origin, True
                self.anchor = origin + QPointF(-delta.x(), delta.y())/self.scale
                self.hover = None
        elif self.mode in ("select", "draw"):
            self.hover = self._near(p)
        point = self.world(p)
        self.coordinate.emit(f"E   {point.x():.3f}      N   {point.y():.3f}   m")
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def mouseReleaseEvent(self, event):
        if not self.press:
            return
        _, _, moved = self.press
        self.press = None
        if not moved and event.button() == Qt.LeftButton:
            p = event.position()
            pick = self._near(p)
            if self.mode == "draw" and pick is None:
                pt = self.world(p)
                pick = [pt.x(), pt.y()]
            if pick is not None:
                self.picked.emit(pick)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#111c27"))
            p.setRenderHint(QPainter.Antialiasing)
            if self.base:
                self._draw(p)
            else:
                p.setPen(QColor("#a4bac9"))
                p.drawText(self.rect(), Qt.AlignCenter, "현황 DXF를 열거나 합성 예제로 시작하세요")
        finally:
            p.end()

    def _draw(self, p):
        def line(points, color, weight=1., fill=None, dashed=False):
            pts = QPolygonF([self.screen(v) for v in points])
            p.setPen(QPen(QColor(color), weight, Qt.DashLine if dashed else Qt.SolidLine))
            p.setBrush(QColor(fill) if fill else Qt.NoBrush)
            if len(pts) == 1:
                p.drawEllipse(pts[0], 2., 2.)
            elif fill:
                p.drawPolygon(pts)
            else:
                p.drawPolyline(pts)

        def dot(point, color, size=4., fill="#111c27"):
            p.setPen(QPen(QColor(color), 2.))
            p.setBrush(QColor(fill))
            p.drawEllipse(self.screen(point), size, size)

        a = self.world(QPointF(-60, self.height()+20))
        b = self.world(QPointF(self.width()+20, -20))
        visible = self.tree.query(box(a.x(), a.y(), b.x(), b.y()))
        hits = self.result.conflicts if self.result else []
        marked = {hit["handle"] for hit in hits}
        texts = []
        for i in sorted(visible):
            f = self.base.features[i]
            if f.layer in self.hidden:
                continue
            if f.label:
                texts.append(f)
                continue
            role = self.roles.get(f.layer)
            color = {"building": "#7995a9", "wall": "#c2c6d7", "parcel": "#ac946b"}.get(role, "#394d5e")
            fill = "#273c4f" if role == "building" and f.closed else None
            if f.handle in marked:
                color, fill = "#ff9962", "#563930" if fill else None
            if f.handle in self.handles or self.hover is f:
                color = "#f8d47b"
            line(f.shape.coords, color, 2. if f.handle in marked or self.hover is f else 1., fill)
        p.setPen(QColor("#d5e1ed"))
        for f in texts[:1000]:
            p.drawText(self.screen(f.shape.coords[0]), f.label)
        if self.result:
            plan = self.result.layout.plan
            for seg in plan["segments"]:
                if seg["left_edge"] and seg["right_edge"]:
                    line([*seg["left_edge"], *reversed(seg["right_edge"])], "#00000000", 0., "#6038c4ac")
                for k, pts in seg.items():
                    if not pts:
                        continue
                    color = "#ffe09b" if k == "axis" else "#52ead3" if k.endswith("edge") else "#cc96ff"
                    line(pts, color, 1.8 if k == "axis" else 2.2, dashed=k == "axis")
            from .terrain_span import outlines
            for boundary in outlines(self.result.layout.rows):
                line(boundary, "#ff4455", 2., "#95f13c51")
            # 진행 방향에 따라 편측 확장의 좌우가 바뀐다. 중심선 위에 진행 화살표를 놓는다.
            prev = None
            for seg in plan["segments"]:
                if not seg["axis"]:
                    continue
                start, end = (self.screen(seg["axis"][k]) for k in (0, -1))
                mid = (start+end)/2
                delta = end-start
                length = hypot(delta.x(), delta.y())
                if length > 42 and len(seg["axis"]) == 2 and (prev is None or (mid-prev).manhattanLength() > 185):
                    v = delta/length
                    n = QPointF(-v.y(), v.x())
                    p.setPen(QPen(QColor("#ffe09b"), 2.2))
                    p.drawPolyline(QPolygonF([mid-v*4+n*4, mid+v*4, mid-v*4-n*4]))
                    prev = mid
            prev = None
            for station, row in zip(plan["stations"], self.result.layout.rows):
                line([station[s+"_toe"] or station[s+"_edge"] for s in ("left", "right")], "#829eae")
                center = station["center"]
                pos = self.screen(center)
                if not self.rect().contains(pos.toPoint()):
                    continue
                if prev is None or (pos-prev).manhattanLength() > 57:
                    prev = pos
                    text = f'{row["station_m"]:.3f}'.rstrip("0").rstrip(".")
                    rect = QRectF(pos.x()-29, pos.y()-22, 58, 19)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor("#df132934"))
                    p.drawRoundedRect(rect, 4., 4.)
                    p.setPen(QColor("#effdfb"))
                    p.drawText(rect, Qt.AlignCenter, text)
                    dot(center, "#ffe09b", 2.7)
            for hit in hits:
                dot((hit["e_m"], hit["n_m"]), "#ffb17c", 5., "#cf4e25")
            if self.focus:
                dot(self.focus, "#ffffff", 12., "#00000000")
        if self.mode == "draw":
            if self.points and not self.result:
                line(self.points, "#ffe09b", 1.6, dashed=True)
            for point in self.points:
                dot(point, "#ffd576")
            if isinstance(self.hover, list):
                dot(self.hover, "#ffffff", 7.)
        x = self.width()-36
        p.setPen(QPen(QColor("#b0c6d2"), 1.6))
        p.drawText(x-5, 27, "N")
        p.drawLine(x, 35, x, 59)
        p.drawLine(x-6, 47, x, 35)
        p.drawLine(x+6, 47, x, 35)
        power = 10**floor(log10(115/self.scale))
        step = max(k*power for k in (1, 2, 5) if k*power*self.scale <= 115.001)
        y = self.height()-18
        end = 20+round(step*self.scale)
        p.drawLine(20, y, end, y)
        for x in (20, end):
            p.drawLine(x, y-5, x, y)
        p.drawText(20, y-10, f"{step:g} m")
