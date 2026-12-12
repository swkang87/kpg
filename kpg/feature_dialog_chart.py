"""지형지물 검토용 횡단 그래프. 번호는 후보 표의 행 순서와 같다."""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget


STATUS = {
    "pending": ("미검토", "#ffc469"),
    "approve": ("승인", "#5fe1c0"),
    "correct": ("정정 승인", "#cda3ff"),
    "exclude": ("제외", "#ff9997"),
}


def decision(edit):
    return edit["decision"] if edit else "pending"


def location(row, edit=None):
    point = edit if decision(edit) == "correct" else row
    return point["offset_m"], point["elevation_m"]


class SectionChart(QWidget):
    selected = Signal(int)
    snapped = Signal(float, float)
    notice = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(540, 245)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.profile = np.empty((0, 2))
        self.rows, self.edits = [], {}
        self.current = -1
        self.hover = None
        self.zoom = self.picking = False
        self.draft = None
        self.markers = []
        self._cache = None

    def set_section(self, profile, gap, rows, edits):
        self.profile = np.asarray(profile, dtype=float).reshape((-1, 2))
        self.rows, self.edits = rows, edits
        self.breaks = np.flatnonzero(np.diff(self.profile[:, 0]) > gap + 1.e-9) + 1
        self._cache = None
        self.hover = None
        self._fit()

    def select(self, current, zoom):
        self.current, self.zoom = current, zoom
        self._fit()

    def _fit(self):
        self.markers.clear()
        self.hover = None
        if len(self.profile):
            xs = self.profile[:, 0]
            self.xmin, self.xmax = min(xs[0], 0.), max(xs[-1], 0.)
            if self.zoom and 0 <= self.current < len(self.rows):
                x = self.rows[self.current]["offset_m"]
                self.xmin, self.xmax = x-1.2, x+1.2
            else:
                # 좌우 폭이 거의 같으면 중심선과 거리 눈금의 0이 겹치도록 맞춘다.
                if abs(self.xmax+self.xmin) < (self.xmax-self.xmin)*.1:
                    self.xmax = max(self.xmax, -self.xmin)
                    self.xmin = -self.xmax
                pad = max((self.xmax-self.xmin)*.04, .12)
                self.xmin -= pad
                self.xmax += pad
            visible = (self.xmin <= xs) & (xs <= self.xmax)
            observed = self.profile[visible, 1]
            heights = [observed.min(), observed.max()] if len(observed) else []
            for row in self.rows:
                x, z = location(row, self.edits.get(row["id"]))
                if self.xmin <= x <= self.xmax:
                    heights.append(z)
            if not heights:
                heights = [0.]
            pad = max(.08, (max(heights) - min(heights))*.2)
            self.low, self.high = min(heights)-pad, max(heights)+pad
        self.update()

    def area(self):
        return QRectF(82, 62, self.width()-124, self.height()-122)

    def screen(self, x, z):
        box = self.area()
        return QPointF(box.left() + (x-self.xmin)/(self.xmax-self.xmin)*box.width(),
                       box.bottom() - (z-self.low)/(self.high-self.low)*box.height())

    def _axes(self, p):
        box = self.area()
        for i in range(5):
            y = box.top() + box.height()*i/4
            x = box.left() + box.width()*i/4
            p.setPen(QPen(QColor("#33444e")))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.setPen(QColor("#a6bdca"))
            p.drawText(QRectF(0, y-10, 74, 20), Qt.AlignRight | Qt.AlignVCenter,
                       f"{self.high - (self.high-self.low)*i/4:.3f}")
            tick = round(self.xmin + (self.xmax-self.xmin)*i/4, 2)
            p.drawText(QRectF(x-42, box.bottom()+4, 84, 20), Qt.AlignCenter, f"{tick or 0.:.2f}")
        if self.xmin < 0. < self.xmax:
            x = self.screen(0., 0.).x()
            p.setPen(QPen(QColor("#819bae"), 1., Qt.DashLine))
            p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.drawText(QPointF(x+5, box.top()+16), "중심")
        p.setPen(QColor("#a6bdca"))
        p.drawText(QRectF(0, self.height()-31, self.width(), 24), Qt.AlignCenter,
                   "중심선에서의 거리 (m)     좌측 (-)    /    우측 (+)")

    def _ground(self, p):
        box = self.area()
        p.save()
        p.setClipRect(box.adjusted(-3, -3, 3, 3))
        ink = QColor("#b7dbed")
        # 거리 간격이 기준을 넘는 구간은 채우기와 선 그리기 모두 나눈다.
        for run in np.split(self.profile, self.breaks):
            xs = run[:, 0]
            start = max(0, np.searchsorted(xs, self.xmin)-1)
            end = np.searchsorted(xs, self.xmax, side="right")+1
            if start >= end or xs[0] > self.xmax or xs[-1] < self.xmin:
                continue
            data = run[start:end]
            if len(data) > self.width()*4:
                # 같은 화면 열의 시작·끝과 최저·최고 표고를 남긴다.
                pixels = np.floor((data[:, 0]-self.xmin)/(self.xmax-self.xmin)*box.width())
                cuts = np.r_[0, np.flatnonzero(np.diff(pixels))+1, len(data)]
                selected = []
                for i, j in zip(cuts, cuts[1:]):
                    z = data[i:j, 1]
                    selected.extend(sorted({i, i+z.argmin(), i+z.argmax(), j-1}))
                data = data[selected]
            points = [self.screen(x, z) for x, z in data]
            if len(points) > 1:
                path = QPainterPath(points[0])
                for point in points[1:]:
                    path.lineTo(point)
                path.lineTo(points[-1].x(), box.bottom())
                path.lineTo(points[0].x(), box.bottom())
                p.fillPath(path, QColor(82, 155, 188, 34))
                p.setPen(QPen(ink, 2.))
                p.drawPolyline(QPolygonF(points))
            if len(points) == 1 or self.picking or self.zoom:
                p.setPen(Qt.NoPen)
                p.setBrush(ink)
                for point in points:
                    p.drawEllipse(point, 2.6, 2.6)
                p.setBrush(Qt.NoBrush)
        p.restore()

    def _background(self):
        scale = self.devicePixelRatioF()
        key = (self.size(), scale, self.xmin, self.xmax, self.low, self.high, self.zoom)
        if not self._cache or self._cache[0] != key:
            image = QPixmap(self.size()*scale)
            image.setDevicePixelRatio(scale)
            image.fill(QColor("#121e27"))
            p = QPainter(image)
            try:
                self._axes(p)
                p.setRenderHint(QPainter.Antialiasing)
                self._ground(p)
            finally:
                p.end()
            self._cache = key, image
        return self._cache[1]

    def _candidates(self, p):
        self.markers = []
        box = self.area()
        occupied = []
        # 같은 위치의 서로 다른 후보도 각각 고를 수 있도록 번호표를 서로 띄운다.
        for i, row in enumerate(self.rows):
            edit = self.edits.get(row["id"])
            color = QColor(STATUS[decision(edit)][1])
            point = self.screen(*location(row, edit))
            if not box.contains(point):
                continue
            if decision(edit) == "correct":
                old = self.screen(*location(row))
                p.setPen(QPen(color, 1.5, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawLine(old, point)
                p.drawEllipse(old, 4, 4)
            badge = QPointF(point.x(), box.top()-16)
            for _ in self.rows:
                overlaps = [pos for pos in occupied if abs(pos.x()-badge.x()) < 25]
                if not overlaps:
                    break
                badge.setX(max(pos.x() for pos in overlaps)+25)
            if badge.x() > box.right()+12:
                badge.setX(point.x())
                while any(abs(pos.x()-badge.x()) < 25 for pos in occupied):
                    badge.setX(badge.x()-25)
            occupied.append(badge)
            self.markers.append((i, badge, point))
            p.setPen(QPen(color, 1., Qt.DotLine))
            p.drawLine(badge, point)
            p.setPen(QPen(QColor("#101a21"), 1.5))
            p.setBrush(color)
            p.drawEllipse(point, 5, 5)
            p.drawEllipse(badge, 10.5, 10.5)
            p.drawText(QRectF(badge.x()-12, badge.y()-10, 24, 20), Qt.AlignCenter, str(i+1))
        p.setBrush(Qt.NoBrush)
        for i, badge, point in self.markers:
            if i == self.current:
                p.setPen(QPen(QColor("#ffffff"), 2.))
                p.drawEllipse(badge, 12.5, 12.5)
                p.drawEllipse(point, 9., 9.)
                if self.draft is not None:
                    x, z = self.draft
                    if self.xmin <= x <= self.xmax and self.low <= z <= self.high:
                        draft = self.screen(x, z)
                        p.setPen(QPen(QColor("#e0b9ff"), 2., Qt.DashLine))
                        p.drawLine(point, draft)
                        p.setPen(QPen(QColor("#e0b9ff"), 2.))
                        p.drawRect(QRectF(draft.x()-6, draft.y()-6, 12, 12))

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            if len(self.profile):
                p.drawPixmap(0, 0, self._background())
            else:
                p.fillRect(self.rect(), QColor("#121e27"))
            p.setPen(QColor("#d3e3eb"))
            p.drawText(16, 24, "횡단 지반선   /   표고 (m)")
            if not len(self.profile):
                p.drawText(self.rect(), Qt.AlignCenter, "이 측점에는 관측된 지반점이 없습니다.")
                return
            p.setRenderHint(QPainter.Antialiasing)
            self._candidates(p)
            if self.hover is not None:
                off, z = self.profile[self.hover]
                pos = self.screen(off, z)
                p.setPen(QPen(QColor("white"), 1.5))
                p.drawEllipse(pos, 4., 4.)
                text = f"지반점     거리 {off:+.3f} m     표고 {z:.3f} m"
            else:
                text = f"지반점 {len(self.profile):,}개    ·    간격 초과 {len(self.breaks):,}곳"
            p.setPen(QColor("#abc8d7"))
            p.drawText(QRectF(0, 4, self.width()-16, 30), Qt.AlignVCenter | Qt.AlignRight, text)
        finally:
            p.end()

    def _nearest(self, pos):
        area = self.area()
        if not len(self.profile) or not area.contains(pos):
            return None
        # 찾는 위치는 실제 횡단 표본으로 한정한다.
        scale = (self.xmax-self.xmin)/area.width()
        x = self.xmin+(pos.x()-area.left())*scale
        lo, hi = np.searchsorted(self.profile[:, 0], [x-16*scale, x+16*scale])
        if hi <= lo:
            return None
        offsets, z = self.profile[lo:hi].T
        delta_y = area.bottom() - (z-self.low)/(self.high-self.low)*area.height()-pos.y()
        distances = np.hypot((offsets-x)/scale, delta_y)
        local = distances.argmin()
        return int(lo+local) if distances[local] <= 16 else None

    def mouseMoveEvent(self, event):
        index = self._nearest(event.position())
        if index != self.hover:
            self.hover = index
            self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        if self.picking:
            index = self._nearest(pos)
            if index is None:
                self.notice.emit("단면의 실제 지반점 가까이에서 클릭하세요.")
            else:
                self.snapped.emit(*self.profile[index])
            return
        choices = [((target-pos).manhattanLength(), i)
                   for i, badge, point in self.markers for target in (badge, point)]
        if choices and min(choices)[0] <= 16:
            self.selected.emit(min(choices)[1])
