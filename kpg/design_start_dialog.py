"""현황과 지형을 보고 새 단지·도로를 여는 화면."""
from math import hypot, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PySide6.QtCore import Qt, QPointF, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)
from shapely import Point, Polygon

from . import design_start as start
from .desktop_widgets import button, label, panel, rule
from .plan_base import BaseMap
from .plan_canvas import PlanCanvas


class SurveyCanvas(PlanCanvas):
    def __init__(self):
        super().__init__()
        self.mode = "draw"
        self.outlines = []
        self.axis = None
        self.levels = []
        self.route = None
        self.plan_path = []

    def paintEvent(self, event):
        if self.base or not self.plan_path:
            return super().paintEvent(event)
        # 직접 입력은 현황도 없이도 측점의 진행 방향과 지형 위치를 확인한다.
        east, north = zip(*self.plan_path)
        self.anchor = QPointF((min(east)+max(east))/2, (min(north)+max(north))/2)
        self.scale = min((self.width()-100)/max(1, max(east)-min(east)),
                         (self.height()-80)/max(1, max(north)-min(north)))
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#111c27"))
            painter.setRenderHint(QPainter.Antialiasing)
            self._draw(painter)

    def _draw(self, painter):
        if self.base:
            super()._draw(painter)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#81b2cc"))
        for x, y, _ in self.levels:
            painter.drawEllipse(self.screen((x, y)), 1.65, 1.65)
        for i, vertices in enumerate(self.outlines):
            painter.setPen(QPen(QColor("#67e6cf"), 2))
            painter.setBrush(QColor(52, 193, 165, 46))
            painter.drawPolygon(QPolygonF([self.screen(pt) for pt in vertices]))
            poly = Polygon(vertices)
            at = self.screen(poly.representative_point().coords[0])
            painter.drawText(at+QPointF(8, -16), f"B{i+1}   {poly.area:,.1f} ㎡")
        if self.axis:
            axis = self.axis
            a, b = axis["start"], axis["end"]
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = hypot(dx, dy)
            painter.setPen(QPen(QColor("#709db5"), 1., Qt.DashLine))
            step = axis["interval_m"]
            if step > 0 and length/step <= 500:
                for i in range(int(length/step)+1):
                    x, y = a[0]+dx*i*step/length, a[1]+dy*i*step/length
                    painter.drawLine(*(self.screen((x+t*dy/length, y-t*dx/length))
                                       for t in (-axis["left_m"], axis["right_m"])))
            painter.setPen(QPen(QColor("#ffd16a"), 2))
            painter.drawLine(self.screen(a), self.screen(b))
            painter.drawText(self.screen(a)+QPointF(-31, -5), "시점")
            painter.drawText(self.screen(b)+QPointF(7, -5), "종점")
        if self.plan_path:
            painter.setPen(QPen(QColor("#ffce5c"), 3))
            painter.drawPolyline(QPolygonF([self.screen(p) for p in self.plan_path]))
            for code, pos in (("BP", self.plan_path[0]), ("EP", self.plan_path[-1])):
                painter.drawText(self.screen(pos)+QPointF(5, -8), code)
        if self.route:
            painter.setPen(QPen(QColor("#ffd16a"), 2.2))
            for f in self.base.features:
                if f.layer == self.route and f.kind in ("LINE", "LWPOLYLINE", "ARC"):
                    painter.drawPolyline(QPolygonF([self.screen(p) for p in f.shape.coords]))


def _input(hint="", value=""):
    obj = QLineEdit(value)
    obj.setObjectName("fieldValue")
    obj.setPlaceholderText(hint)
    obj.setClearButtonEnabled(True)
    return obj


def _number(edit, title):
    try:
        value = float(edit.text())
        if isfinite(value):
            return value
    except ValueError:
        pass
    raise ValueError(title+" 값을 숫자로 입력하세요.")


def _pair(*items):
    bar = QHBoxLayout()
    for item in items:
        bar.addWidget(item)
    return bar


class StartDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KPG   |   단지·도로 빠른 시작")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(1260, screen.width()-28), min(840, screen.height()-58))
        self.base = self.surface = self.job = self.document = self.restored = None
        self.plan = None
        self.example_root = None
        self.started = perf_counter()
        self.chosen, self.candidates = {}, {}
        self.basics = QVBoxLayout(self)
        self.basics.setContentsMargins(16, 14, 16, 13)
        header = QHBoxLayout()
        header.addWidget(label("설계 시작", "hero"))
        header.addWidget(label("현황과 지형에서 종횡단·토공량까지", "muted"))
        header.addStretch()
        self.sample = button("단지 예제 열기", "map-outline", self.demo)
        self.sample_road = button("도로 예제 열기", "map-outline", lambda: self.demo(road=True))
        self.resume = button("저장판 이어 열기", "folder-open-outline", self.reopen)
        header.addWidget(self.sample)
        header.addWidget(self.sample_road)
        header.addWidget(self.resume)
        self.basics.addLayout(header)
        self.basics.addWidget(rule())
        main = QHBoxLayout()
        self.basics.addLayout(main, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setFixedWidth(366)
        main.addWidget(scroll)
        fields, form = panel("work", margin=6, gap=9)
        scroll.setWidget(fields)
        self.mode = QComboBox()
        self.mode.addItems(["단지   /   블록과 계획고", "도로   /   중심선과 종단"])
        self.mode.setMinimumHeight(36)
        self.name = _input("설계명")
        form.addWidget(self.mode)
        form.addWidget(self.name)
        form.addWidget(label("01     현황과 지형", "accent"))
        self.map_file = button("현황 DXF 선택", "folder-outline", self.pick_map)
        self.terrain_file = button("지형 선택   ·   CSV / KPGTIN / DXF", "terrain", self.pick_terrain)
        for w in (self.map_file, self.terrain_file):
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            form.addWidget(w)
        self.metric_units = QCheckBox("단위 미지정 DXF의 1단위가 1 m임을 확인")
        form.addWidget(self.metric_units)
        self.crs = _input("평면 좌표계")
        self.datum = _input("표고 기준")
        form.addLayout(_pair(self.crs, self.datum))
        self.tin, a = self._group(form)
        self.max_edge, self.max_slope = _input("", "30"), _input("", "70")
        a.addRow("최대 변 m / 경사 °", _pair(self.max_edge, self.max_slope))
        self.link, a = self._group(form)
        self.stage = QComboBox()
        self.stage.addItem("측량 시점 선택", None)
        self.stage.addItem("철거 전", "pre_demo")
        self.stage.addItem("철거 후", "post_demo")
        self.reviewer, self.reason = _input("선택자"), _input("지형 선택 근거")
        a.addRow("설계 삼각망", _pair(self.stage, self.reviewer))
        a.addRow(self.reason)
        self.lines, a = self._group(form)
        self.ground_layer = QComboBox()
        self.gap = _input("최대 간격 m")
        a.addRow("지형선 레이어", self.ground_layer)
        a.addRow("최대 간격 m", self.gap)
        form.addWidget(rule())
        form.addWidget(label("02     계획 입력    /    m 단위", "accent"))
        self.interval = _input("", "10")
        form.addLayout(_pair(label("측점 간격"), self.interval))
        self.site, a = self._group(form)
        self.boundary = QComboBox()
        self.boundary.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.boundary.setMinimumContentsLength(10)
        self.axis = QComboBox()
        for key, caption in (("east", "서 → 동"), ("north", "남 → 북"), ("draw", "두 점 지정")):
            self.axis.addItem(caption, key)
        self.margin = _input("", "0")
        self.level = _input("모든 블록의 초기 계획고")
        a.addRow("블록 경계", self.boundary)
        a.addRow(_pair(button("경계 담기", "plus", self.add_block),
                       button("하나 빼기", "undo", self.undo)))
        a.addRow("기선 방향", self.axis)
        a.addRow("양쪽 여유폭", self.margin)
        a.addRow("계획고", self.level)
        self.road, a = self._group(form)
        self.layer = QComboBox()
        self.layer.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.reverse = QCheckBox("중심선 진행 방향 반전")
        self.start_z, self.end_z = _input("시점"), _input("종점")
        self.left, self.right = _input("", "3"), _input("", "3")
        self.cross, self.pavement = _input("횡단경사 %", "0"), _input("포장 두께")
        self.remove = QCheckBox("기존 포장 철거량 별도 산정")
        self.strip_width, self.depth = _input("중심 기준 전폭"), _input("깊이")
        a.addRow("중심선", self.layer)
        self.plan_button = button("선형계획   ·   BP / IP / EP", "", self.plan_edit)
        a.addRow(self.plan_button)
        a.addRow(self.reverse)
        a.addRow("계획고", _pair(self.start_z, self.end_z))
        a.addRow("좌 / 우 반폭", _pair(self.left, self.right))
        a.addRow("횡단경사 %", self.cross)
        a.addRow("계획 포장 두께", self.pavement)
        a.addRow(self.remove)
        self.strip, line = panel("options", horizontal=True, margin=0)
        line.addWidget(self.strip_width)
        line.addWidget(self.depth)
        self.strip.hide()
        self.remove.toggled.connect(self.strip.setVisible)
        a.addRow(self.strip)
        form.addStretch()
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        form.addWidget(self.hint)
        display, layout = panel("bottom", margin=10, gap=7)
        main.addWidget(display, 1)
        self.figures = label("현황 평면", "reading")
        self.figures.setMinimumWidth(0)
        self.level_range = label("", "muted")
        headings = _pair(self.figures, self.level_range)
        headings.setStretch(0, 1)
        layout.addLayout(headings)
        self.canvas = SurveyCanvas()
        layout.addWidget(self.canvas, 1)
        self.help = label("", "value")
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.coords = label("휠 확대   ·   끌어서 이동   ·   우클릭 전체 보기", "muted")
        self.snap = QCheckBox("꼭짓점 맞춤")
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda value: setattr(self.canvas, "snap", value))
        layout.addLayout(_pair(self.coords, self.snap, button("점 취소", "undo", self.pop_point),
                               button("전체 보기", "fit-to-screen-outline", lambda: self.canvas.fit())))
        self.basics.addWidget(rule())
        self.status = label("현황 DXF와 같은 좌표계의 지형을 선택하세요. 입력 원본은 그대로 보존됩니다.")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.run = button("계산하고 편집하기", "arrow-right", self.begin, "primary")
        footer = _pair(self.status, button("닫기", "", self.reject), self.run)
        footer.setStretch(0, 1)
        self.basics.addLayout(footer)
        self.mode.currentIndexChanged.connect(self.set_mode)
        self.boundary.currentIndexChanged.connect(self.boundary_changed)
        self.axis.currentIndexChanged.connect(self.reset_points)
        self.layer.currentIndexChanged.connect(self.reset_points)
        self.reverse.toggled.connect(self.refresh)
        self.interval.textChanged.connect(self.refresh)
        self.margin.textChanged.connect(self.refresh)
        self.canvas.picked.connect(self.clicked)
        self.canvas.coordinate.connect(self.coords.setText)
        self.set_mode()
        self.show_surface()
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

    @staticmethod
    def _group(parent):
        group = QWidget()
        grid = QFormLayout(group)
        grid.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(8)
        parent.addWidget(group)
        return group, grid

    def set_mode(self):
        site = self.mode.currentIndex() == 0
        self.run.setText("계산하고 편집하기" if site else "자동 종횡단 입력")
        self.site.setVisible(site)
        self.road.setVisible(not site)
        self.hint.setText("경계는 서로 겹치지 않는 볼록 다각형으로 지정하세요. 블록별 계획고·구배와 사면은 편집기에서 바꿀 수 있습니다."
                          if site else "도로 계획고는 포장 상면입니다. 시종점 사이를 직선으로 연결합니다. 계획 포장 두께와 기존 포장 철거 깊이는 별도입니다.")
        self.reset_points()

    def boundary_changed(self):
        if self.axis.currentData() != "draw" and self.mode.currentIndex() == 0:
            self.canvas.points = []
        self.refresh()

    def reset_points(self):
        self.canvas.points = []
        self.refresh()

    def plan_edit(self):
        from .design_plan_dialog import PlanDialog
        seed = self.plan or {}
        if len(self.canvas.points) == 2:
            seed = dict(ips=[dict(e_m=e, n_m=n) for e, n in self.canvas.points])
        if seed and self.reverse.isChecked():
            seed = dict(seed, ips=seed["ips"][::-1])
        dialog = PlanDialog(self, seed, self.interval.text().strip() or "10")
        try:
            if dialog.exec():
                self.use_plan(dialog.plan)
        finally:
            dialog.deleteLater()

    def use_plan(self, plan):
        self.plan = plan
        self.reverse.setChecked(False)
        self.interval.setText(str(plan["station_interval_m"]))
        title = "선형계획 · IP 직접 입력"
        if self.layer.findText(title) < 0:
            self.layer.addItem(title, None)
        self.layer.setCurrentIndex(self.layer.findText(title))
        self.reset_points()

    def direct_plan(self):
        return self.mode.currentIndex() == 1 and self.layer.currentData() is None and self.plan is not None

    def pick_map(self):
        path = QFileDialog.getOpenFileName(self, "현황 평면 선택", "", "현황 DXF (*.dxf)")[0]
        if path:
            self._start("map", lambda: BaseMap(path))

    def pick_terrain(self):
        path = QFileDialog.getOpenFileName(self, "지형 선택", "", "표고점·설계 삼각망·지형선 (*.csv *.kpgtin *.dxf)")[0]
        if path:
            self._start("terrain", lambda: start.read_surface(path))

    def demo(self, *, road=False):
        if not self.example_root:
            self.example_root = TemporaryDirectory(prefix="kpg-demo-")

        def example():
            p, t = start.example(self.example_root.name)
            return BaseMap(p), start.read_surface(t)

        self._start("sample_road" if road else "sample", example)

    def reopen(self):
        folder = QFileDialog.getExistingDirectory(self, "다른 PC에서 받은 설계 또는 저장한 판의 폴더 선택")
        if folder:
            self.resume_folder(Path(folder))

    def resume_folder(self, folder):
        from .design_history import open_folder
        self._start("reopen", lambda: (folder, open_folder(folder)))

    def _start(self, action, fn):
        from .desktop import Job
        if self.job:
            return
        self.action = action
        self.setEnabled(False)
        self.status.setText("자료를 읽고 있습니다..." if action != "create" else "지형을 자르고 단면과 구간량을 계산하고 있습니다...")
        self.job = Job(lambda job: fn(), self)
        self.job.finished.connect(self.finished_job)
        self.job.start()

    def finished_job(self):
        job, self.job = self.job, None
        self.setEnabled(True)
        job.deleteLater()
        if job.error:
            self.status.setText("입력을 확인하세요. "+str(job.error))
            return
        if self.action in ("create", "reopen"):
            if self.action == "reopen":
                self.restored = job.result
                self.document = self.restored[1][0]
            else:
                self.document = job.result
            self.accept()
            return
        if self.example_root and self.action in ("map", "terrain"):
            # 예제 뒤에 직원의 첫 입력을 열면 양쪽의 예제 경로와 계획고를 모두 비운다.
            self.base = self.surface = self.canvas.base = None
            self.plan = None
            self.chosen.clear()
            self.candidates.clear()
            self.boundary.clear()
            self.layer.clear()
            self.canvas.points = []
            self.map_file.setText("현황 DXF 선택")
            self.terrain_file.setText("지형 선택   ·   CSV / KPGTIN / DXF")
            self.map_file.setToolTip("")
            self.terrain_file.setToolTip("")
            for edit in (self.name, self.level, self.start_z, self.end_z, self.crs, self.datum,
                         self.pavement, self.strip_width, self.depth, self.reviewer, self.reason, self.gap):
                edit.clear()
            self.remove.setChecked(False)
            self.reverse.setChecked(False)
            self.stage.setCurrentIndex(0)
            for edit, value in ((self.left, "3"), (self.right, "3"), (self.cross, "0"),
                                (self.interval, "10"), (self.max_edge, "30"), (self.max_slope, "70")):
                edit.setText(value)
            self.example_root.cleanup()
            self.example_root = None
        if self.action in ("sample", "sample_road"):
            road = self.action == "sample_road"
            self.mode.setCurrentIndex(1 if road else 0)
            self.set_map(job.result[0])
            self.surface = job.result[1]
            self.name.setText("연습 단지   2,400 ㎡")
            self.crs.setText("합성 직교좌표")
            self.datum.setText("임의 표고")
            self.interval.setText("10")
            self.axis.setCurrentIndex(0)
            self.margin.setText("0")
            self.level.setText("29.5")
            self.max_edge.setText("30")
            self.max_slope.setText("70")
            self.boundary.setCurrentIndex(self.boundary.findData(next(iter(self.candidates))))
            if road:
                self.name.setText("연습 도로   원곡선")
                self.start_z.setText("29")
                self.end_z.setText("29")
                self.cross.setText("0")
                self.pavement.setText("0")
                self.left.setText("3")
                self.right.setText("3")
                self.remove.setChecked(False)
                self.use_plan(dict(start_sta_m=0, station_interval_m=10,
                                   ips=[dict(e_m=0, n_m=0), dict(e_m=40, n_m=0, radius_m=10),
                                        dict(e_m=40, n_m=40)]))
            else:
                self.add_block()
        elif self.action == "map":
            pending = self.plan if self.base is None and self.direct_plan() else None
            reverse = self.reverse.isChecked()
            self.set_map(job.result)
            if pending:
                interval = self.interval.text()
                self.use_plan(pending)
                self.interval.setText(interval)
                self.reverse.setChecked(reverse)
        elif self.action == "terrain":
            if not self.surface or self.surface.digest != job.result.digest:
                self.stage.setCurrentIndex(0)
                self.reason.clear()
            self.surface = job.result
            self.crs.setText(self.surface.crs)
            self.datum.setText(self.surface.datum)
        self.show_surface()
        self.status.setText("설계 연습   /   지반고 30 m. 계획고를 바꿔 물량을 비교해 보세요." if self.action in ("sample", "sample_road")
                            else "현황도와 지형의 단위·위치, 사용 범위를 확인하세요.")

    def set_map(self, base):
        self.base = base
        self.plan = None
        self.chosen.clear()
        self.canvas.load(base)
        self.canvas.points = []
        self.metric_units.setVisible(base.doc.units == 0)
        self.metric_units.setChecked(False)
        self.map_file.setText(base.path.name[:34])
        self.map_file.setToolTip(str(base.path))
        self.candidates = {f.handle: (f, vs, Polygon(vs)) for f, vs in start.boundaries(base)}
        self.boundary.clear()
        self.boundary.addItem("직접 그리기", "")
        for handle, (f, _, poly) in self.candidates.items():
            self.boundary.addItem(f"{f.layer}  ·  {poly.area:,.1f} ㎡  [{handle}]", handle)
        if self.candidates:
            self.boundary.setCurrentIndex(1)
        self.layer.clear()
        self.layer.addItem("두 점으로 직선 지정", "")
        for layer in sorted(base.candidates - base.hidden):
            self.layer.addItem(layer, layer)
        self.refresh()

    def show_surface(self):
        v = self.surface
        self.metric_units.setChecked(False)
        self.metric_units.setVisible(bool(self.base and self.base.doc.units == 0 or v and v.unit_missing))
        self.tin.setVisible(bool(v and v.path.suffix.lower() == ".csv"))
        self.link.setVisible(bool(v and v.crs))
        self.lines.setVisible(bool(v and v.layers))
        self.crs.setReadOnly(bool(v and v.crs))
        self.datum.setReadOnly(bool(v and v.datum))
        self.ground_layer.clear()
        if v:
            self.ground_layer.addItems(v.layers)
            self.terrain_file.setText(v.path.name[:34])
            self.terrain_file.setToolTip(str(v.path))
        self.level_range.setText(v.summary if v else "")
        self.canvas.levels = v.points if v else []
        self.refresh()

    def clicked(self, pt):
        if self.direct_plan():
            return
        site = self.mode.currentIndex() == 0
        if site and self.axis.currentData() != "draw" and self.boundary.currentData():
            near = [(poly.area, h) for h, (_, _, poly) in self.candidates.items()
                    if poly.covers(Point(pt))]
            if near:
                handle = min(near)[1]
                self.boundary.setCurrentIndex(self.boundary.findData(handle))
                if handle in self.chosen:
                    del self.chosen[handle]
                else:
                    self.add_block()
        elif not site and self.layer.currentData():
            self.layer.setCurrentIndex(self.layer.findData(pt.layer))
        else:
            points = self.canvas.points
            if (not site or self.axis.currentData() == "draw") and len(points) == 2:
                points.clear()
            points.append(pt)
        self.refresh()

    def add_block(self):
        handle = self.boundary.currentData()
        if handle:
            vertices = self.candidates[handle][1]
        elif self.axis.currentData() == "draw":
            self.status.setText("기선 시종점과 경계점을 구분하세요. 경계를 먼저 담고 기선을 지정하세요.")
            return
        else:
            vertices = self.canvas.points[:]
            handle = "manual"+str(len(self.chosen))
            while handle in self.chosen:
                handle += "_"
        if len(vertices) < 3:
            self.status.setText("평면에서 경계 꼭짓점을 3개 이상 찍어 주세요.")
            return
        poly = Polygon(vertices)
        if not poly.is_valid or not poly.equals(poly.convex_hull):
            self.status.setText("자기 교차를 확인하고 오목한 경계는 볼록 블록으로 나눠 주세요.")
            return
        self.chosen[handle] = vertices
        if not self.boundary.currentData():
            self.canvas.points = []
        self.refresh()

    def pop_point(self):
        if self.canvas.points:
            self.canvas.points.pop()
            self.refresh()

    def undo(self):
        if self.chosen:
            self.chosen.popitem()
        self.refresh()

    def refresh(self):
        site = self.mode.currentIndex() == 0
        c = self.canvas
        c.outlines = list(self.chosen.values()) if site else []
        c.axis = c.route = None
        c.plan_path = []
        c.handles = [self.boundary.currentData()] if site and self.boundary.currentData() else []
        c.mode = "draw" if site or not self.layer.currentData() else "select"
        if site:
            total = sum(Polygon(v).area for v in c.outlines)
            title = f"단지   {len(self.chosen)}블록     /     {total:,.1f} ㎡"
            draw = self.axis.currentData() == "draw"
            hint = ("기선의 시점과 종점을 찍으세요. 모든 블록의 앞뒤를 포함해야 합니다." if draw else
                    "경계 안쪽을 클릭하면 블록을 추가하거나 뺍니다." if c.handles else
                    "경계 꼭짓점을 찍고 ‘경계 담기’를 누르세요.")
            try:
                c.axis = start.site_axis(self.blocks(0), float(self.interval.text()), self.axis.currentData(),
                                         c.points, float(self.margin.text()))
                if not all(isfinite(v) for v in (c.axis["interval_m"], c.axis["left_m"], c.axis["right_m"])):
                    c.axis = None
            except (ValueError, OverflowError):
                pass
        else:
            c.route = self.layer.currentData()
            title = "도로   /   "+(c.route or "직선 지정")
            hint = "중심선 전용 레이어를 선택하세요." if c.route else "현황에서 시점과 종점을 차례로 찍으세요."
            if self.direct_plan():
                from designcore.alignment import build_road_alignment
                from .design_plan_dialog import trace
                line = build_road_alignment(self.plan["ips"], self.plan["start_sta_m"])
                c.plan_path = trace(line)
                if self.reverse.isChecked():
                    c.plan_path.reverse()
                c.mode = "pan"
                title = f"선형계획   /   연장 {line.end_sta_m-line.start_sta_m:,.3f} m"
                hint = "선형계획에서 교점과 곡선 반경을 조정하세요. 계획고와 좌우는 진행 방향 기준입니다."
        self.figures.setText(title[:32])
        self.help.setText(hint)
        c.update()

    def blocks(self, z):
        return [dict(id=f"B{i+1}", boundary=vertices, elevation_m=z, grade_e_pct=0, grade_n_pct=0)
                for i, vertices in enumerate(self.chosen.values())]

    def config(self):
        if self.surface is None or (self.base is None and not self.direct_plan()):
            raise ValueError("지형과 현황 DXF를 선택하거나 도로 선형계획을 직접 입력하세요.")
        if self.surface.crs:
            terrain = dict(kind="tin_link", stage=self.stage.currentData(), reviewer=self.reviewer.text().strip(),
                           reason=self.reason.text().strip())
        elif self.surface.layers:
            terrain = dict(kind="lines", layer=self.ground_layer.currentText(), max_gap_m=_number(self.gap, "최대 간격"))
        else:
            terrain = dict(kind="tin", max_edge_m=_number(self.max_edge, "최대 변"), max_slope_deg=_number(self.max_slope, "경사"))
        cfg = dict(site=self.mode.currentIndex() == 0, metric=self.metric_units.isChecked(),
                   name=self.name.text().strip(), crs=self.crs.text().strip(), datum=self.datum.text().strip(),
                   terrain=terrain, interval=_number(self.interval, "측점 간격"), points=self.canvas.points[:])
        if cfg["site"]:
            if self.axis.currentData() != "draw" and self.canvas.points:
                raise ValueError("그리던 블록을 경계에 담거나 점을 취소하세요.")
            margin = _number(self.margin, "여유폭")
            if margin < 0:
                raise ValueError("여유폭은 0 이상이어야 합니다.")
            cfg.update(direction=self.axis.currentData(), margin=margin, blocks=self.blocks(_number(self.level, "계획고")))
        else:
            cfg.update(layer=self.layer.currentData() or "", reverse=self.reverse.isChecked(),
                       plan=self.plan if self.direct_plan() else None,
                       start_z=_number(self.start_z, "시점 계획고"), end_z=_number(self.end_z, "종점 계획고"),
                       left=_number(self.left, "좌측 반폭"), right=_number(self.right, "우측 반폭"),
                       pavement=_number(self.pavement, "포장 두께"), cross=_number(self.cross, "횡단경사"))
            if self.remove.isChecked():
                w = _number(self.strip_width, "철거 폭")/2
                cfg["removal"] = dict(left_m=w, right_m=w, depth_m=_number(self.depth, "철거 깊이"))
        return cfg

    def begin(self):
        try:
            cfg = self.config()
            if cfg["site"] and not cfg["blocks"]:
                raise ValueError("평면에서 경계를 선택하거나 담아 주세요.")
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        root = QFileDialog.getExistingDirectory(self, "설계와 결과를 저장할 상위 폴더")
        if root:
            self._start("create", lambda: start.create(root, self.base, self.surface, cfg))

    def done(self, result):
        if not self.job:
            super().done(result)


def launch(window, *, terrain=None, expected=None, base=None, folder=None, road_sample=False, plan_first=False):
    from .design_editor import DesignEditor
    start_dialog = StartDialog(window)
    try:
        if plan_first:
            start_dialog.mode.setCurrentIndex(1)
            QTimer.singleShot(0, start_dialog.plan_edit)
        elif road_sample:
            start_dialog.demo(road=True)
        elif folder is not None:
            start_dialog.resume_folder(folder)
        elif terrain is not None:
            def read_linked():
                if base:
                    base.verify()
                return start.read_surface(terrain, expected=expected)

            if base:
                start_dialog.set_map(base)
            start_dialog._start("terrain", read_linked)
        if not start_dialog.exec():
            return None
        editor = DesignEditor(window)
        try:
            editor._mount(start_dialog.document, start_dialog.restored)
            editor.quick_start = (start_dialog.started, perf_counter())
            editor.note.setPlaceholderText("변경 사유와 막힌 점 (선택)")
            if not start_dialog.restored:
                editor.quick_output = start_dialog.document.source.parent
            else:
                editor.quick_output = editor.saved_folder.parent
            editor.exec()
            return editor.saved_folder
        finally:
            editor.deleteLater()
    finally:
        if start_dialog.example_root:
            start_dialog.example_root.cleanup()
        start_dialog.deleteLater()
