"""도로의 평면, 종단과 횡단을 한 측점으로 묶어 표시한다. 편집은 손을 뗄 때 요청한다."""
from dataclasses import dataclass
from math import ceil, floor, hypot, isfinite, log10

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QPushButton, QWidget

from designcore.road import build_profile
from .design_section import boundary_controls_width
from .road_review import current_heights, difference, profile_pairs


_BG, _HEAD, _GRID = "#131d25", "#1c2933", "#273541"
_INK, _FAINT, _GOLD = "#f5faff", "#c3d3e0", "#ffcd57"
_PLAN, _GROUND, _PAVE, _BED = "#56dfcc", "#8fd89b", "#ff867b", "#68afff"
_STRIP, _TANGENT = "#e7aa67", "#b3a4f5"
_FACES = {"before": " 직전", "after": " 직후"}
_NAMES = ("평면", "종단", "횡단")


def _points(pairs):
    return [(x, y) for x, y in pairs if x is not None and y is not None and isfinite(x) and isfinite(y)]


def _path(points):
    path = QPainterPath()
    first = True
    for x, y in points:
        if x is None or y is None or not isfinite(x) or not isfinite(y):
            first = True
        elif first:
            path.moveTo(x, y)
            first = False
        else:
            path.lineTo(x, y)
    return path


def _bounds(points):
    if not points:
        return None
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _ticks(low, high, target):
    if low >= high:
        return
    unit = 10. ** floor(log10((high-low)/target))
    step = next(v*unit for v in (1, 2, 2.5, 5, 10, 20) if v*unit >= (high-low)/target)
    decimals = max(0, 1-floor(log10(step))) if step < 10 else 0
    for i in range(ceil(low/step), floor(high/step)+1):
        text = f"{i*step:.{decimals}f}"
        yield i*step, text.rstrip("0").rstrip(".") if decimals else text


@dataclass
class _Plot:
    rect: QRectF
    x: float
    y: float
    sx: float
    sy: float

    @classmethod
    def fit(cls, rect, bounds, equal):
        left, bottom, right, top = bounds
        sx = (rect.width()-54)/max(right-left, 1.)
        sy = (rect.height()-35)/max(top-bottom, 1. if equal else .15)
        if equal:
            sx = sy = min(sx, sy)
        return cls(rect, (left+right)/2, (bottom+top)/2, sx, sy)

    def point(self, x, y):
        center = self.rect.center()
        return QPointF(center.x()+(x-self.x)*self.sx, center.y()-(y-self.y)*self.sy)

    def axes(self, p):
        r = self.rect
        span = r.width()/2/self.sx
        for x, label in _ticks(self.x-span, self.x+span, r.width()/88):
            u = self.point(x, self.y).x()
            p.setPen(QColor(_GRID if x else "#435666"))
            p.drawLine(QPointF(u, r.top()), QPointF(u, r.bottom()))
            _text(p, u, r.bottom()+12, label, _FAINT, 13, center=True)
        span = r.height()/2/self.sy
        for y, label in _ticks(self.y-span, self.y+span, r.height()/30):
            v = self.point(self.x, y).y()
            p.setPen(QColor(_GRID))
            p.drawLine(QPointF(r.left(), v), QPointF(r.right(), v))
            _text(p, r.left()-9, v, label, _FAINT, 13 if len(label) <= 8 else 11, right=True)

    def line(self, p, path, color, width=2, dashed=False):
        p.save()
        pen = QPen(QColor(color), width)
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.RoundJoin)
        if dashed:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.translate(self.rect.center())
        p.scale(self.sx, -self.sy)
        p.translate(-self.x, -self.y)
        p.drawPath(path)
        p.restore()


def _text(p, x, y, text, color=_INK, size=12, *, right=False, center=False, bold=False):
    font = p.font()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))
    metrics = p.fontMetrics()
    w = metrics.horizontalAdvance(text)
    start = x-w if right else x-w/2 if center else x
    p.drawText(QPointF(start, y+(metrics.ascent()-metrics.descent())/2), text)
    return w


def _level(value):
    return "결측" if value is None else f"{value:.3f}"


def draw_peak_markers(p, point, info):
    """공통 횡거리에서 편집 전·후 표고차가 가장 큰 두 점을 연결한다."""
    for role in ("ground", "design"):
        if info.get(role+"_max_abs_dz_m", 0) < .00005:
            continue
        x = info[role+"_peak_offset_m"]
        a, b = (point(x, info[role+"_peak_"+side+"_z_m"]) for side in ("ref", "road"))
        p.setPen(QPen(QColor(_GOLD), 2))
        p.setBrush(QColor(_BG))
        p.drawLine(a, b)
        for endpoint in (a, b):
            p.drawEllipse(endpoint, 3., 3.)


def _curve(profile, default):
    """편집점은 접선 교점이다. 종곡선 위의 계획고는 엔진에서 별도로 구한다."""
    if not profile or not default:
        return default
    try:
        model = build_profile(profile)
        # 여유 있게 입력한 종단 접선은 끝까지 편집하되 계획선은 생성 단면 범위에 맞춘다.
        start, end = default[0][0], default[-1][0]
        samples = {start, end}
        for row in profile:
            at = row["station_m"]
            length = row.get("curve_length_m", 0)
            samples.add(at)
            if length:
                samples.update(at+length*(j/64-.5) for j in range(65))
        return [(x, model.at(x)) for x in sorted(samples) if start <= x <= end]
    except (TypeError, ValueError, ArithmeticError):
        return default


class DesignViews(QWidget):
    stationSelected = Signal(int)
    ipMoved = Signal(int, float, float)
    profileMoved = Signal(int, float)
    widthMoved = Signal(str, float)
    referenceRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 410)
        self.focus_plot = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("평면·종단·횡단 연동 검토")
        self._editable = True
        self.cad = None
        self._comparison = None
        self.overlay_mode = QComboBox(self)
        self.overlay_mode.setAccessibleName("횡단 중첩 기준")
        self.overlay_mode.setStyleSheet("padding: 3px 5px; font-size: 12px;")
        self.overlay_mode.hide()
        self.ranking = QPushButton("차이 순위", self)
        self.ranking.setStyleSheet("padding: 3px 5px; font-size: 12px;")
        self.ranking.setAutoDefault(False)
        self.ranking.hide()
        self.attach = QPushButton("야장 연결", self)
        self.attach.setAutoDefault(False)
        self.attach.setStyleSheet(self.ranking.styleSheet())
        self.attach.setToolTip("계산에 반영하지 않고 이번 편집 동안만 기준 횡단 CSV를 겹쳐 봅니다.")
        self.attach.clicked.connect(self.referenceRequested)
        self.attach.hide()
        self.ranking.clicked.connect(self._rank)
        self.overlay_mode.currentIndexChanged.connect(self._mode_changed)
        self.clear()

    def sizeHint(self):
        return QSize(736, 680)

    def clear(self):
        self.set_data({}, None, {}, 0)

    def set_editable(self, enabled):
        self._editable = enabled
        self._cancel()

    def set_comparison(self, baseline: dict, reference=(), profile=()):
        from .design_overlay import Comparison

        self._comparison = Comparison(baseline, reference or ())
        self._old_profile = profile
        self.overlay_mode.blockSignals(True)
        self.overlay_mode.clear()
        self.overlay_mode.addItem("중첩 끄기", "")
        self.overlay_mode.addItem("편집 전 비교", "before")
        if reference:
            self.overlay_mode.addItem("기준 야장 비교", "reference")
        self.overlay_mode.blockSignals(False)
        self.overlay_mode.show()
        self.ranking.show()
        self.attach.show()
        self._mode_changed()

    def _mode_changed(self):
        self._profile_overlay()
        self.select(self._index)
        self._place_buttons()

    def _place_buttons(self):
        y = self.height()-(50 if self._overlay else 33)
        self.overlay_mode.setGeometry(2, y, 127, 29)
        self.ranking.setGeometry(135, y, 79, 29)
        self.attach.setGeometry(2 if self._overlay else 222, self.height()-33 if not self._overlay else y+26,
                                212 if self._overlay else 94, 25)
        if self._overlay:
            self.ranking.move(135, y-5)
            self.overlay_mode.move(2, y-5)

    def _rank(self):
        from .design_overlay_dialog import DifferenceDialog

        dialog = DifferenceDialog(self._comparison, self._rows, self._route, self.overlay_mode.currentData(), self)
        if dialog.exec() and dialog.choice is not None:
            self.select(dialog.choice)
            self.stationSelected.emit(dialog.choice)
        dialog.deleteLater()

    def set_data(self, record: dict, alignment: dict | None, project: dict, index: int):
        self._rows = record.get("sections") or []
        self._route = project.get("alignment_id", "")
        self._widths = not boundary_controls_width(project)
        ips = (alignment or {}).get("ips", ())
        self._ips = [(d["e_m"], d["n_m"]) for d in ips]
        profile = project.get("profile") or []
        self._vpis = [(d["station_m"], d["elevation_m"]) for d in profile]
        self._stations = [(s.get("e_m"), s.get("n_m")) for s in self._rows]
        self._ground = [(s.get("station_m"), s.get("ground_z_m")) for s in self._rows]
        self._levels = [(s.get("station_m"), s.get("design_z_m")) for s in self._rows]
        plan = record.get("plan_xy") or self._stations
        curve = _curve(profile, self._levels)
        self._paths = (_path(plan), _path(self._ground), _path(curve))
        self._tangents = (_path(self._ips), _path(self._vpis))
        self._bounds = [_bounds(_points(plan)+_points(self._stations)+self._ips),
                        _bounds(_points(self._ground)+_points(curve)+_points(self._levels)+self._vpis), None]
        self._profile_bounds = self._bounds[1]
        self._profile_overlay()
        self.select(index)

    def _profile_overlay(self):
        self._profile_lines = []
        self._bounds[1] = self._profile_bounds
        mode = self.overlay_mode.currentData()
        self.profile_reference = []
        if not mode or not self._rows:
            return
        self.profile_reference = list(profile_pairs(self._comparison, self._rows, self._route, mode))
        # 야장의 design은 포장 상면이 아닌 토공선이다. 같은 종류의 선끼리만 대조한다.
        series = [(self.profile_reference, 0, _STRIP, True),
                  (self.profile_reference, 1, "#ed9deb", True)]
        if mode == "reference":
            series.append(([current_heights(r, mode) for r in self._rows], 1, _BED, False))
        points = list(_points(self._ground+self._levels+self._vpis))
        for values, column, color, dashed in series:
            coords = [(r["station_m"], v[column]) for r, v in zip(self._rows, values)]
            if mode == "before" and column == 1 and all(y is not None for x, y in coords):
                coords = _curve(self._old_profile, coords)
            points.extend(_points(coords))
            self._profile_lines.append((_path(coords), color, dashed))
        if self._profile_bounds:
            x0, y0, x1, y1 = self._profile_bounds
            points.extend(((x0, y0), (x1, y1)))
        self._bounds[1] = _bounds(points)

    def _heights(self):
        mode = self.overlay_mode.currentData()
        old = self.profile_reference[self._index]
        new = current_heights(self._row, mode)
        return [(name, a, b, difference(b, a)) for name, a, b in
                zip(("지반", "토공" if mode == "reference" else "계획"), old, new)]

    def select(self, index: int):
        self._index = min(max(index, 0), len(self._rows)-1)
        self._row = self._rows[self._index] if self._rows else {}
        self._surface = self._row.get("surface") or []
        self._cross = []
        self._overlay = {}
        self.setToolTip("")
        mode = self.overlay_mode.currentData()
        self.ranking.setEnabled(bool(mode and self._rows))
        if mode and self._rows:
            from .design_overlay import comparison_summary

            self._overlay, paths = self._comparison.at(self._row, self._route, mode, full_width=mode == "before")
            source = "야장" if mode == "reference" else "이전"
            details = list(comparison_summary(self._overlay, reference=mode == "reference"))
            for name, a, b, dz in self._heights():
                gap = f"{dz:+.4f} m" if dz is not None else "비교 보류"
                details.append(f"중심 {name}고   {source} {_level(a)} / 현재 {_level(b)}   {gap}")
            details.append("네 선이 겹치는 폭에서 원지반을 기준으로 비교한 단면적입니다.")
            for key, name in (("design", "토공선"), ("ground", "지반선")):
                for prefix, label in (("ref", source), ("road", "현재")):
                    side = f"{key}_{prefix}_"
                    if side+"width_m" in self._overlay:
                        details.append(f'{label} {name}  {self._overlay[side+"left_m"]:+.3f} ~ '
                                       f'{self._overlay[side+"right_m"]:+.3f} m')
            if self._overlay.get("axis_changed"):
                details.append("측선 위치 또는 방향이 달라 같은 지점의 표고 변화로 해석할 수 없습니다.")
            self.setToolTip("\n".join(details))
            self._surface = []  # 대조 중에는 포장선을 그리지 않아 반폭 손잡이를 끈다.
            for key, color, name in (("ref_ground", _STRIP, source+" 지반"), ("ground", _GROUND, "현재 지반"),
                                     ("ref_design", "#ed9deb", source+" 토공"), ("design", _BED, "현재 토공")):
                if key in paths:
                    self._cross.append((color, name, _path(paths[key]), key.startswith("ref")))
            self._bounds[2] = _bounds([p for points in paths.values() for p in points])
            self._cancel()
            return
        for key, color, name in (("ground", _GROUND, "원지반"), ("stripped", _STRIP, "철거 후"),
                                 ("surface", _PAVE, "포장"), ("design", _BED, "토공선")):
            points = self._row.get(key)
            if key == "ground" and self._row.get("cross_detail"):
                points = self._row["full_ground"]
            if not points or key == "stripped" and points == self._row.get("ground"):
                continue
            dashed = key in ("surface", "stripped") or (key == "design" and bool(self._row.get("issue")))
            if key == "ground" and self._row.get("ground_level"):
                name = "입력 지반"
            self._cross.append((color, name, _path(points), dashed))
        if detail := self._row.get("cross_detail"):
            drains = _path(p for segment in detail["gutters"] for p in (*segment, (None, None)))
            self._cross.append(("#61e1f9", "L형측구", drains, False))
        points = _points(point for key in ("entered_ground", "full_ground", "ground", "stripped", "surface", "design")
                         for point in self._row.get(key) or ())
        points.extend(p for line in self._row.get("cad_lines", []) for p in line)
        self._bounds[2] = _bounds(points)
        self._cancel()

    def _cancel(self):
        if self.cad and self.cad.command:
            self.cad.reset()
        self._drag = self._press = self._hover = None
        self.unsetCursor()
        self.update()

    def focus_on(self, index):
        self.focus_plot = index
        self._cancel()
        if self._comparison:
            for control in (self.overlay_mode, self.ranking, self.attach):
                control.setVisible(index in (None, 2))

    def _panel(self, i):
        reserve = 0 if self._comparison is None else (72 if self._overlay else 37)
        if self.focus_plot is not None:
            return QRectF(.5, .5, self.width()-1, self.height()-1-(reserve if i == 2 else 0))
        h = (self.height()-12-reserve)/3
        return QRectF(.5, .5+i*(h+6), self.width()-1, h-1)

    def _plot(self, i):
        if self._bounds[i] is None or self.focus_plot not in (None, i):
            return None
        return _Plot.fit(self._panel(i).adjusted(72, 38, -35, -26), self._bounds[i], i == 0)

    def _anchors(self, i):
        if not self._editable or not self.isEnabled():
            return []
        if i == 0:
            return list(enumerate(self._ips))
        if i == 1:
            return list(enumerate(self._vpis))
        if self._widths and len(self._surface) >= 2:
            from .design_section import mode
            return [(side, self._surface[j]) for side, j in (("left", 0), ("right", -1))
                    if mode(self._row, side) != "manual"]
        return []

    def _header(self, p, i, plot):
        r = self._panel(i)
        y = r.top()+15
        p.fillRect(r, QColor(_BG))
        p.fillRect(r.adjusted(0, 0, 0, 30-r.height()), QColor(_HEAD))
        p.setPen(QColor("#324350"))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        _text(p, 13, y, _NAMES[i], size=14, bold=True)
        _text(p, 51, y, ("북거리 m", "표고 m", "표고 m")[i], _FAINT, 11)
        if not plot:
            message = "표시할 자료가 없습니다"
            if i == 2 and self._overlay:
                message = self._overlay.get("status")
                if "area_status" in self._overlay:
                    message = f'지반 {self._overlay["ground_status"]}    토공선 {self._overlay["design_status"]}'
            _text(p, r.center().x(), r.center().y()+14, message, _FAINT, center=True)
            return
        if i == 0:
            labels = [(_PLAN, "중심선"), (_GOLD, "선택 측점")]
            s = self._row.get("station_m")
            value = f"STA {s:.3f} m" + _FACES.get(self._row.get("face"), "") if s is not None else ""
        elif i == 1:
            gh, fh = self._row.get("ground_z_m"), self._row.get("design_z_m")
            labels = [(_GROUND, "지반 "+_level(gh)), (_PAVE, "계획 "+_level(fh))]
            value = f"높이 {plot.sy/plot.sx:.3g}배"
            if self.profile_reference:
                labels = []
                for name, a, b, dz in self._heights():
                    diff = f"{dz:+.3f}" if dz is not None else "보류"
                    levels = f"{_level(a)} → {_level(b)}" if r.width() >= 666 else _level(b)
                    color = _GROUND if name == "지반" else (_BED if name == "토공" else _PAVE)
                    labels.append((color,
                                   f"{name} {levels} ({diff})"))
                value = "점선 " + ("야장" if self.overlay_mode.currentData() == "reference" else "이전")
        else:
            labels = [(color, name) for color, name, _, _ in self._cross]
            if self._row.get("cad_lines") and not self._overlay:
                labels.append(("#ff6565", "사용자요소" if r.width() >= 620 else "보조"))
            value = f"높이 {plot.sy/plot.sx:.3g}배"
            if self._row.get("issue") and not self._overlay:
                value = "미산정    " + value
        editable = bool(self._anchors(i))
        if editable and not (i == 1 and self.profile_reference):
            labels.append((_TANGENT, ("IP 이동", "접선 교점", "반폭")[i]))
        elif i == 1 and self._vpis and not self.profile_reference:
            labels.append((_TANGENT, "접선"))
        compact = i == 2 and r.width() < 620
        x = 102 if compact else 118
        for j, (color, name) in enumerate(labels):
            dashed = (i == 2 and j < len(self._cross) and self._cross[j][3]) or (
                i == 1 and color == _PAVE and not self.profile_reference)
            if color == _TANGENT and editable:
                self._grip(p, QPointF(x+6, y))
            else:
                p.setPen(QPen(QColor(color), 2, Qt.DashLine if dashed else Qt.SolidLine))
                p.drawLine(QPointF(x, y), QPointF(x+16, y))
            if compact:
                name = name.replace("현재 ", "현 ").replace("이전 ", "전 ")
            x += _text(p, x+20, y, name, color if self._overlay and i == 2 else _INK,
                       12 if r.width() > 600 else 11) + (26 if compact else 34)
        _text(p, r.right()-13, y, value, _GOLD if i == 0 or self._row.get("issue") else _FAINT, 12, right=True)
        _text(p, 12, r.bottom()-13, ("동거리 m", "누가 m", "횡거리 m")[i], _FAINT, 11)
        plot.axes(p)
        if i == 0:
            x, y = r.right()-17, plot.rect.top()+7
            _text(p, x, y, "N", _FAINT, 11, center=True, bold=True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(_FAINT))
            p.drawPolygon(QPolygonF([QPointF(x, y+10), QPointF(x-6, y+28),
                                     QPointF(x, y+24), QPointF(x+6, y+28)]))

    def _station_marks(self, p, i, plot):
        points = self._stations if i == 0 else self._levels
        # 밀집 구간에서도 모든 측점이 클릭 대상이며 기호만 화면 해상도에 맞춰 줄인다.
        step = max(1, len(points)//max(1, self.width()//4))
        for j in range(0, len(points), step):
            x, y = points[j]
            if x is None or y is None:
                continue
            center = plot.point(x, y)
            if i == 0:
                row = self._rows[j]
                re, rn = row.get("right_e", 0), row.get("right_n", -1)
                delta = QPointF(re, -rn)*6
                p.setPen(QPen(QColor("#7ca69f"), 1))
                p.drawLine(center-delta, center+delta)
            p.setPen(QPen(QColor(_BG), 1))
            p.setBrush(QColor(_INK))
            p.drawEllipse(center, 2.6, 2.6)
        if self._index < 0:
            return
        x, y = points[self._index]
        if x is None or y is None:
            return
        center = plot.point(x, y)
        p.setPen(QPen(QColor(_GOLD), 1.5, Qt.DashLine))
        if i == 1:
            p.drawLine(QPointF(center.x(), plot.rect.top()), QPointF(center.x(), plot.rect.bottom()))
        else:
            re, rn = self._row.get("right_e", 0), self._row.get("right_n", -1)
            delta = QPointF(re, -rn)*21
            p.drawLine(center-delta, center+delta)
        p.setPen(QPen(QColor(_GOLD), 2))
        p.setBrush(QColor("#cf533b"))
        p.drawEllipse(center, 7., 7.)

    def _draw_lines(self, p, i, plot):
        if i == 0:
            plot.line(p, self._tangents[i], _TANGENT, 1.5, True)
            plot.line(p, self._paths[0], _PLAN, 2.5)
            self._station_marks(p, i, plot)
        elif i == 1:
            plot.line(p, self._tangents[i], _TANGENT, 1.5, True)
            plot.line(p, self._paths[1], _GROUND)
            plot.line(p, self._paths[2], _PAVE, 2.5, not self.profile_reference)
            for path, color, dashed in self._profile_lines:
                plot.line(p, path, color, 1.8, dashed)
            if self.profile_reference:
                for z, color in zip(self.profile_reference[self._index], (_STRIP, "#ed9deb")):
                    if z is not None:
                        p.setPen(QPen(QColor(color), 2))
                        p.setBrush(Qt.NoBrush)
                        p.drawEllipse(plot.point(self._row["station_m"], z), 4., 4.)
            self._station_marks(p, i, plot)
            for x, y in self._ground[::max(1, len(self._ground)//self.width())]:
                if x is not None and y is not None:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(_GROUND))
                    p.drawEllipse(plot.point(x, y), 2.6, 2.6)
        else:
            info = self._overlay
            if not info and self._row.get("entered_ground"):
                # 계산에 쓰지 않은 바깥쪽 지반은 점선으로 남기고 실제 계산 폭에서 끊는다.
                full = self._row["entered_ground"]
                ground = self._row["ground"]
                for sign, end in ((-1, ground[0]), (1, ground[-1])):
                    beyond = [pt for pt in full if (pt[0]-end[0])*sign > 0]
                    if beyond:
                        plot.line(p, _path(beyond+[end] if sign < 0 else [end]+beyond), _GROUND, 1.7, True)
                    x = plot.point(*end).x()
                    p.setPen(QPen(QColor("#4eb2bd"), 1.2, Qt.DashLine))
                    p.drawLine(QPointF(x, plot.rect.top()), QPointF(x, plot.rect.bottom()))
            if "area_left_m" in info:
                x = plot.point(info["area_left_m"], plot.y).x()
                x2 = plot.point(info["area_right_m"], plot.y).x()
                p.fillRect(QRectF(x, plot.rect.top(), x2-x, plot.rect.height()), QColor(63, 200, 174, 28))
            for color, _, path, dashed in self._cross:
                plot.line(p, path, color, 4 if info and dashed else 2, dashed)
            draw_peak_markers(p, plot.point, info)

    def _comparison_note(self, p):
        info = self._overlay
        if not info:
            if self.width() > 630:
                note = ("편집 전 또는 기준 야장과 횡단을 대조합니다." if self._comparison.reference
                        else "열 때의 횡단과 편집한 횡단을 대조합니다.")
                if self._row.get("entered_ground"):
                    note = "청록 세로선은 계산 끝, 녹색 점선은 바깥 지반입니다."
                _text(p, 326, self.height()-19, note, _FAINT, 12)
            return
        from .design_overlay import comparison_summary

        reference = self.overlay_mode.currentData() == "reference"
        title, peaks, areas = comparison_summary(info, reference=reference)
        p.fillRect(0, self.height()-72, self.width(), 72, QColor("#1b2e3a"))
        width = self.width()-238
        font = p.font()
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        metrics = p.fontMetrics()
        if metrics.horizontalAdvance(areas) > width:
            _, _, areas = comparison_summary(info, reference=reference, compact=True)
        if "area_left_m" in info:
            span = f'    ({info["area_left_m"]:+.2f} ~ {info["area_right_m"]:+.2f} m)'
            if not reference and info["area_status"] == "부분 폭":
                span = f'    토공폭 {info["design_ref_width_m"]:.2f} → {info["design_road_width_m"]:.2f} m'
            if metrics.horizontalAdvance(title+span) <= width:
                title += span
        for y, value, color in ((58, title, _GOLD), (36, peaks, _INK), (14, areas, _INK)):
            text = metrics.elidedText(value, Qt.ElideRight, width)
            _text(p, 226, self.height()-y, text, color, 12)


    @staticmethod
    def _grip(p, center):
        p.setPen(QPen(QColor(_TANGENT), 2))
        p.setBrush(QColor(_BG))
        p.drawRect(QRectF(center.x()-4, center.y()-4, 8., 8.))

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.rect(), QColor("#202931"))
            for i in range(3) if self.focus_plot is None else (self.focus_plot,):
                plot = self._plot(i)
                self._header(p, i, plot)
                if plot is None:
                    continue
                p.save()
                p.setClipRect(plot.rect)
                self._draw_lines(p, i, plot)
                if i == 2 and self.cad:
                    self.cad.draw(p, plot)
                for key, point in self._anchors(i):
                    center = plot.point(*point)
                    self._grip(p, center)
                    if i == 2 and self.focus_plot == 2:
                        side, sign = ("좌", 1) if key == "left" else ("우", -1)
                        text = f"{side} {abs(point[0]):.3f} m"
                        y = center.y() + (18 if center.y() < plot.rect.center().y() else -18)
                        _text(p, center.x()+sign*53, y, text, _TANGENT, 13, center=True)
                if self._drag and self._drag[0] == i:
                    self._preview(p, plot)
                elif self._hover and self._hover[0] == i:
                    self._hint(p, plot, self._hover)
                p.restore()
            if self._comparison and self.focus_plot in (None, 2):
                self._comparison_note(p)

    def _hit(self, position):
        for i in range(3):
            plot = self._plot(i)
            if not plot or not plot.rect.contains(position):
                continue
            found, radius = None, 10.
            for key, (x, y) in self._anchors(i):
                delta = plot.point(x, y)-position
                distance = hypot(delta.x(), delta.y())
                if distance < radius:
                    found, radius = (i, key, x, y), distance
            return found
        return None

    def _choose(self, position):
        for i, points in enumerate((self._stations, self._levels)):
            plot = self._plot(i)
            if not plot or not plot.rect.contains(position):
                continue
            candidates = []
            closest = 12.
            for index, (x, y) in enumerate(points):
                if x is None or y is None:
                    continue
                delta = plot.point(x, y)-position
                distance = hypot(delta.x(), delta.y()) if i == 0 else abs(delta.x())
                if distance < closest:
                    closest, candidates = distance, [index]
                elif distance == closest:
                    candidates.append(index)
            if candidates:
                # 직전과 직후가 같은 좌표일 때 반복 클릭으로 두 단면을 오간다.
                n = candidates.index(self._index)+1 if self._index in candidates else 0
                selected = candidates[n % len(candidates)]
                self.select(selected)
                self.stationSelected.emit(selected)
            break

    def _proposal(self, position):
        origin, (i, key, x, y) = self._press
        plot = self._plot(i)
        delta = position-origin
        if delta.manhattanLength() < 3 or not self._panel(i).contains(position):
            return None
        if i != 1:
            x += delta.x()/plot.sx
        if i != 2:
            y -= delta.y()/plot.sy
        if i == 2 and (x >= 0 if key == "left" else x <= 0):
            return None
        return i, key, x, y

    def _preview(self, p, plot, proposal=None):
        i, key, x, y = proposal or self._drag
        handle = key
        if i == 2:
            line = list(self._surface)
            key = 0 if key == "left" else -1
            # 포장 끝을 옮길 때 원래의 편경사를 유지한 예상 위치를 표시한다.
            center_z = next((z for offset, z in line if offset == 0), None)
            if center_z is not None and line[key][0]:
                y = center_z+(y-center_z)*x/line[key][0]
        else:
            line = [point for _, point in self._anchors(i)]
        line[key] = x, y
        plot.line(p, _path(line), _GOLD, 2, True)
        self._hint(p, plot, (i, handle, x, y))

    def _hint(self, p, plot, handle):
        i, key, x, y = handle
        if i == 0:
            label = f"IP {key+1}   동 {x:.3f}   북 {y:.3f} m"
        elif i == 1:
            label = f"접선 교점 {key+1}   표고 {y:.3f} m"
        else:
            label = ("좌측" if key == "left" else "우측")+f" 반폭 {abs(x):.3f} m"
        if not self._drag and not (self.cad and self.cad.command):
            label += ("    |    드래그", "    |    상하로 이동", "    |    현재 측점만 이동")[i]
        elif i == 2:
            label += "    |    Esc 취소"
        center = plot.point(x, y)
        p.setPen(QPen(QColor(_GOLD), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(center, 8., 8.)
        font = p.font()
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(label)+16
        left = min(max(center.x()-width/2, plot.rect.left()+3), plot.rect.right()-width-3)
        top = center.y()-40 if center.y() > plot.rect.center().y() else center.y()+16
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#253440"))
        p.drawRoundedRect(QRectF(left, top, width, 24), 3, 3)
        _text(p, left+8, top+12, label, _GOLD, 12)

    def mousePressEvent(self, event):
        if self.cad and self.cad.command:
            if event.button() == Qt.LeftButton:
                self.cad.click(event.position())
            elif event.button() == Qt.RightButton:
                self.cad.finish()
            return
        if event.button() == Qt.LeftButton:
            pos = event.position()
            self._press = pos, self._hit(pos)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.cad and self.cad.command:
            self.cad.current = self.cad.coordinate(event.position())
            self.update()
            return
        if self._press:
            if self._press[1]:
                self._drag = self._proposal(event.position())
                self.update()
            return
        hit = self._hit(event.position())
        if hit != self._hover:
            self._hover = hit
            self.update()
        if hit:
            self.setCursor((Qt.SizeAllCursor, Qt.SizeVerCursor, Qt.SizeHorCursor)[hit[0]])
        else:
            self.unsetCursor()

    def leaveEvent(self, event):
        if self.cad:
            self.cad.current = None
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def focusOutEvent(self, event):
        self._cancel()
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or not self._press:
            super().mouseReleaseEvent(event)
            return
        start, hit = self._press
        position = event.position()
        change = self._proposal(position) if hit else None
        self._cancel()
        if change is None:
            if (position-start).manhattanLength() < 3:
                self._choose(position)
            return
        i, key, x, y = change
        if i == 0:
            self.ipMoved.emit(key, x, y)
        elif i == 1 and y != hit[3]:
            self.profileMoved.emit(key, y)
        elif i == 2 and x != hit[2]:
            self.widthMoved.emit(key, abs(x))

    def keyPressEvent(self, event):
        if self.cad and self.cad.command:
            self.cad.key(event.key())
        elif event.key() == Qt.Key_Escape and self._press:
            self._cancel()
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        self._cancel()
        self._place_buttons()
        super().resizeEvent(event)
