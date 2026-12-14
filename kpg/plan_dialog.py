"""현황도 위 도로 계획. 화면에 나온 판을 재검산하고 독립 사본으로 발행한다."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QHeaderView, QLineEdit, QScrollArea, QTabWidget,
                               QTableWidget, QTableWidgetItem, QWidget)

from .desktop_widgets import button, label, panel, rule
from .plan_base import BaseMap, ROLES
from .plan_canvas import PlanCanvas
from .plan_layout import widths
from .plan_review import review
from .plan_sample import sample, sample_section
from .plan_task import publish, read

_SECTION = dict(layer="지형선 레이어", datum="표고 기준", start_z_m="시점 계획고 (m)",
                end_z_m="종점 계획고 (m)", max_gap_m="지형선 최대 간격 (m)", slope_pct="양측 횡단경사 (%)",
                pavement_m="계획 포장 두께 (m)", removal_m="기존 철거 두께 (m)", cut_hv="절토 사면 (H/V)",
                fill_hv="성토 사면 (H/V)", max_width_m="사면 탐색 폭 (m)")


def _field(hint=""):
    item = QLineEdit()
    item.setObjectName("fieldValue")
    item.setPlaceholderText(hint)
    item.setMinimumWidth(30)
    return item


def _line(*widgets):
    row = QHBoxLayout()
    row.setSpacing(6)
    for item in widgets:
        row.addWidget(item)
    return row


def _table(headers):
    item = QTableWidget(0, len(headers))
    item.setHorizontalHeaderLabels(headers)
    item.setEditTriggers(QAbstractItemView.NoEditTriggers)
    item.setSelectionBehavior(QAbstractItemView.SelectRows)
    item.setSelectionMode(QAbstractItemView.SingleSelection)
    item.setShowGrid(False)
    item.verticalHeader().hide()
    item.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    item.setStyleSheet("QTableWidget { background:#18232c; border:none; selection-background-color:#285460; }"
                       "QHeaderView::section { background:#2a3946; padding:5px; border:none; color:#bbcedb; }")
    return item


def _number(field, title):
    try:
        return float(field.text())
    except ValueError:
        raise ValueError(f"{title}에 숫자를 입력하세요") from None


class PlanDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KPG   |   현황도 위 도로 계획")
        self.resize(1280, 830)
        self.base = self.job = self.result = self.folder = self.temporary = None
        self.cache = {}
        self.locked = True
        self.version = 0
        self.mode = "select"
        self.road = self.digest = None
        self.timer = QTimer(self, interval=150, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.body, main = panel("home", True, margin=0, gap=0)
        box.addWidget(self.body)
        left, side = panel("left", margin=14)
        left.setFixedWidth(356)
        main.addWidget(left)
        title = _line(label("현황도 위 도로 계획", "hero"))
        title.addStretch()
        title.addWidget(button("합성 예제", None, self.example))
        side.addLayout(title)
        side.addLayout(_line(button("현황 DXF 열기", "folder-open-outline", self._open_base),
                             button("설정 열기", "file-document-outline", self._open_plan)))
        self.source = label("현황도를 먼저 선택하세요", "muted")
        side.addWidget(self.source)
        self.name = _field("공사명")
        self.crs = _field("평면 좌표계 · 예) EPSG 5186")
        self.unit = QCheckBox("모형 공간 1단위 = 1 m 확인")
        for item in (self.name, self.crs, self.unit):
            side.addWidget(item)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QTabWidget::pane {border:none;} QTabBar::tab {background:#293843; padding:9px 21px;}"
                                "QTabBar::tab:selected {background:#21534f; color:#91ffec;}")
        side.addWidget(self.tabs, 1)
        self._plan_tab()
        layers, body = panel("work", margin=2)
        self.tabs.addTab(layers, "레이어")
        hint = label("표시를 꺼도 지정한 역할은 계속 검사합니다.\n배경으로 두면 간섭 검사에서 제외합니다.", "muted")
        body.addWidget(hint)
        self.layers = _table(["표시", "현황 레이어", "역할"])
        self.layers.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.layers.setColumnWidth(0, 44)
        self.layers.verticalHeader().setDefaultSectionSize(38)
        body.addWidget(self.layers)
        self._section_tab()
        side.addWidget(rule())
        self.message = label("원본은 유지하고 새 폴더에 저장합니다.", "muted")
        self.message.setWordWrap(True)
        self.message.setMaximumHeight(68)
        side.addWidget(self.message)
        self.widen = button("관측 폭으로 확장 대안 비교", "compare-horizontal", self._widen)
        side.addLayout(_line(self.widen,button("확장 예제",None,self._widen_example)))
        self.save = button("계획 및 합성 DXF 저장", "content-save-outline", self._save, "primary")
        side.addWidget(self.save)
        self.open_folder = button("결과 폴더", None, lambda: self._open(""))
        self.open_dxf = button("합성 DXF", None, lambda: self._open("combined.dxf"))
        self.edit = button("설계 편집", None, self._edit)
        side.addLayout(_line(self.open_folder, self.open_dxf, self.edit))
        self.last_book = None
        self.mass = button("공종별 토적표로 이어가기", "table", self._mass)
        side.addWidget(self.mass)
        self._workspace(main)
        for field in self.findChildren(QLineEdit):
            field.textChanged.connect(self.changed)
        for field in (self.unit, self.reverse, self.section, self.fixed_edges):
            field.toggled.connect(self.changed)
        self.layer.currentIndexChanged.connect(self._layer)
        self.side.currentIndexChanged.connect(self.changed)
        self.layers.itemChanged.connect(self._visibility)
        for b in self.findChildren(type(self.save)):
            b.setAutoDefault(False)
        self.locked = False
        self.changed()

    def _page(self, title):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        pane, body = panel("work", margin=5)
        area.setWidget(pane)
        self.tabs.addTab(area, title)
        return body

    def _plan_tab(self):
        body = self._page("계획")
        self.layer = QComboBox()
        self.layer.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.radius, self.start, self.interval = _field(), _field(), _field()
        self.reverse = QCheckBox("진행 방향 반전")
        self.side = QComboBox()
        for title, key in (("양측 균등 확장", "both"), ("좌측만 확장", "left"), ("우측만 확장", "right"),
                           ("계획 좌우 폭 직접 지정", None)):
            self.side.addItem(title, key)
        self.left, self.right, self.target = _field("좌측"), _field("우측"), _field()
        self.width_title = label("기존 좌 · 우 (m)")
        self.axis_summary = label("", "muted")
        self.total = label("", "reading")
        self.params = QWidget()
        form = QFormLayout(self.params)
        form.setContentsMargins(0, 4, 0, 4)
        form.setVerticalSpacing(8)
        form.addRow("중심 레이어", self.layer)
        form.addRow("신규 곡선 R (m)", self.radius)
        form.addRow("", self.reverse)
        form.addRow("시점 · 간격 (m)", _line(self.start, self.interval))
        form.addRow("폭 설정", self.side)
        form.addRow(self.width_title, _line(self.left, self.right))
        form.addRow("목표 전폭 (m)", self.target)
        body.addWidget(self.params)
        body.addWidget(self.total)
        body.addWidget(self.axis_summary)
        body.addStretch()
        body.addWidget(button("기존 도로 설계판 연결", "link-variant", self._link))
        note = label("연결 시 저장된 선형과 단면을 그대로 사용합니다.", "muted")
        note.setWordWrap(True)
        body.addWidget(note)

    def _section_tab(self):
        body = self._page("종횡단")
        self.section = QCheckBox("자동 종횡단 입력")
        self.section.setToolTip("현재 선형과 진행 방향을 유지하고 선택한 지형에서 종횡단을 계산합니다.")
        self.terrain_spec = None
        self.terrain_info = label("현황 DXF 지형선", "muted")
        self.terrain_info.setWordWrap(True)
        self.fixed_edges = QCheckBox("고정 단부 · 사면 없음")
        body.addWidget(self.section)
        body.addLayout(_line(button("삼각망 선택", None, self._select_terrain),
                             button("DXF 지형선", None, lambda: self._terrain(None))))
        body.addWidget(self.terrain_info)
        body.addWidget(self.fixed_edges)
        hint = label("단일 종단경사와 좌우 동일 횡단경사로 시작합니다. 세부 설계는 저장 후 편집할 수 있습니다.", "muted")
        hint.setWordWrap(True)
        body.addWidget(hint)
        self.details = QWidget()
        form = QFormLayout(self.details)
        form.setContentsMargins(0, 4, 0, 4)
        self.section_fields = {}
        for key, title in _SECTION.items():
            field = self.section_fields[key] = _field()
            form.addRow(title, field)
        body.addWidget(self.details)
        body.addStretch()

    def _terrain(self, item):
        self.terrain_spec = item
        for key in ("layer", "max_gap_m"):
            self.section_fields[key].setEnabled(not item)
        if item:
            when = "철거 전" if item["stage"] == "pre_demo" else "철거 후"
            self.terrain_info.setText(f'{when} · {Path(item["path"]).name} · {item["sha256"][:12]}')
        else:
            self.terrain_info.setText("현황 DXF 지형선")
        self.changed()

    def _select_terrain(self):
        from .terrain_select import select
        path, _ = QFileDialog.getOpenFileName(self, "설계 삼각망", "", "KPG 삼각망 (*.kpgtin)")
        if not path:
            return
        stage, ok = QInputDialog.getItem(self, "철거 전후", "지형 측량 시점", ["철거 전", "철거 후"], 0, False)
        if not ok:
            return
        reviewer, ok = QInputDialog.getText(self, "지형 확인", "선택 담당자")
        if not ok:
            return
        reason, ok = QInputDialog.getText(self, "지형 확인", "원본 선택 근거")
        if ok:
            try:
                item = select(path, "pre_demo" if stage == "철거 전" else "post_demo", reviewer, reason)
            except (OSError, ValueError) as exc:
                self._message(str(exc), True)
                return
            self._terrain(item)
            self.section.setChecked(True)

    def _workspace(self, main):
        right, work = panel("home", margin=0, gap=0)
        main.addWidget(right, 1)
        top, bar = panel("header", True, margin=10)
        work.addWidget(top)
        self.group = QButtonGroup(self)
        self.modes = {}
        for key, title, glyph in (("select", "도형 선택", "cursor-default-outline"),
                                  ("draw", "직접 그리기", "vector-polyline")):
            b = button(title, glyph, lambda checked, m=key: self.set_mode(m), "measure")
            self.group.addButton(b)
            b.setCheckable(True)
            self.modes[key] = b
            bar.addWidget(b)
        self.modes["select"].setChecked(True)
        self.undo = button("한 단계 취소", "undo", self._undo, "tool")
        self.clear = button("초기화", None, self._clear, "tool")
        self.snap = QCheckBox("정점 스냅")
        self.snap.setChecked(True)
        for item in (self.undo, self.clear, self.snap):
            bar.addWidget(item)
        bar.addStretch()
        self.canvas = PlanCanvas()
        self.snap.toggled.connect(lambda checked: setattr(self.canvas, "snap", checked))
        self.canvas.picked.connect(self._pick)
        bar.addWidget(button("계획 맞춤", None, lambda: self.canvas.fit(True), "tool"))
        bar.addWidget(button("전체", "fit-to-screen-outline", lambda: self.canvas.fit(), "tool"))
        info, line = panel("bar", True, margin=11)
        self.hint = label("", "muted")
        self.position = label("", "muted")
        line.addWidget(self.hint)
        line.addStretch()
        line.addWidget(self.position)
        self.canvas.coordinate.connect(self.position.setText)
        work.addWidget(info)
        work.addWidget(self.canvas, 1)
        strip, legend = panel("bar", True, margin=10, gap=16)
        for title, color in (("→  중심선", "#ffe09b"), ("━  포장 끝", "#52ead3"), ("━  사면 끝", "#cc96ff"),
                             ("●  간섭 후보", "#ff9962")):
            item = label(title, "value")
            item.setStyleSheet("color:"+color)
            legend.addWidget(item)
        legend.addStretch()
        self.totals = label("", "value")
        legend.addWidget(self.totals)
        work.addWidget(strip)
        bottom, body = panel("bottom", margin=12)
        self.summary = label("간섭 검토", "title")
        body.addWidget(self.summary)
        self.hits = _table(["번호", "대상", "현황 레이어", "구간 (m)", "계획 범위", "판정"])
        self.hits.setMinimumHeight(108)
        self.hits.setMaximumHeight(184)
        self.hits.verticalHeader().setDefaultSectionSize(29)
        self.hits.currentCellChanged.connect(self._locate)
        body.addWidget(self.hits)
        work.addWidget(bottom)

    def _message(self, text, error=False):
        self.message.setStyleSheet("color:"+("#ffb883" if error else "#a9c0cc"))
        self.message.setToolTip(text)
        self.message.setText(text[:105]+("…" if len(text) > 105 else ""))

    def _open_base(self):
        path = QFileDialog.getOpenFileName(self, "현황도 선택", "", "현황도 (*.dxf *.DXF)")[0]
        if path:
            self.load(Path(path))

    def _open_plan(self):
        path = QFileDialog.getOpenFileName(self, "현황도 설계 설정", "", "설정 (*.json)")[0]
        if path:
            if Path(path).name.lower() == "widen.json":
                from .widen_dialog import reopen
                try:
                    reopen(Path(path),self)
                except (OSError,ValueError) as exc:
                    self._message(str(exc),True)
            else:
                self.load(Path(path))

    def _link(self):
        if not self.base:
            self._message("현황도를 먼저 여세요.", True)
            return
        path = QFileDialog.getOpenFileName(self, "도로 설계 또는 판 이력", "", "설계 (*.json)")[0]
        if path:
            self.road, self.digest = path, None
            self.set_mode("road")

    def example(self):
        if not self.temporary:
            self.temporary = TemporaryDirectory()
            sample(Path(self.temporary.name))
        self.load(Path(self.temporary.name)/"plan.json", demo=True)

    def load(self, path, demo=False):
        if self.job:
            self._message("현재 계산을 마친 후 다시 열어 주세요.", True)
            return
        self.timer.stop()

        def prepare(_):
            if path.suffix.lower() == ".dxf":
                return BaseMap(path), {}, False
            base, spec = read(path)
            review(base, spec, path.parent)
            return base, spec, demo
        self._start("load", prepare)

    def _mount(self, base, spec, demo):
        self.locked = True
        self.base = base
        self.last_book = None
        self.cache.clear()
        self.canvas.load(base)
        self.position.clear()
        self.source.setToolTip(str(base.path))
        self.source.setText(f"{base.path.name[:24]}    ·    {len(base.layers)}개 레이어")
        self.name.setText(spec.get("name", base.path.stem))
        self.crs.setText(spec.get("horizontal_crs", ""))
        self.unit.setChecked(spec.get("unit_m", False))
        self.layer.clear()
        self.layer.addItem("화면에서 선택", None)
        for name in sorted(base.candidates):
            self.layer.addItem(name, name)
        axis = spec.get("axis", {})
        self.layer.setCurrentIndex(max(0, self.layer.findData(axis.get("layer"))))
        self.canvas.points = axis.get("points", [])
        self.canvas.handles = axis.get("handles", [])
        self.road, self.digest = spec.get("road"), spec.get("road_sha256")
        self.mode = "road" if self.road else "draw" if self.canvas.points else "select"
        self.reverse.setChecked(spec.get("reverse", False))
        self.radius.setText(str(axis.get("radius_m", 0)))
        self.start.setText(str(spec.get("start_m", 0)))
        self.interval.setText(str(spec.get("interval_m", 20)))
        width = spec.get("width", {})
        self.side.setCurrentIndex(self.side.findData(width.get("side")) if "side" in width else 3)
        for key, field in (("left_m", self.left), ("right_m", self.right), ("target_m", self.target)):
            field.setText(str(width.get(key, "")))
        self._terrain(spec.get("terrain"))
        self.fixed_edges.setChecked(spec.get("section", {}).get("fixed_edges", False))
        self.section.setChecked("section" in spec)
        section = spec.get("section", sample_section() if demo else {})
        for key, field in self.section_fields.items():
            field.setText(str(section.get(key, "")))
        from .widen_map import suggestions
        self.layers.setRowCount(0)
        self.layers.setRowCount(len(base.layers))
        for i, name in enumerate(sorted(base.layers)):
            check = QTableWidgetItem()
            check.setCheckState(Qt.Unchecked if name in base.hidden else Qt.Checked)
            self.layers.setItem(i, 0, check)
            title = QTableWidgetItem(name)
            proposal = suggestions(name)
            hint = ", ".join(ROLES.get(k, {"axis":"중심선","existing_observed":"기존 포장",
                                 "terrain":"지형선","drain":"측구"}.get(k,k)) for k in proposal)
            title.setToolTip(f"{name}   ·   {base.layers[name]}개   ·   역할 후보 {hint or '없음'}")
            self.layers.setItem(i, 1, title)
            role = QComboBox()
            role.addItem("배경", None)
            for key, text in ROLES.items():
                role.addItem(text, key)
            role.setCurrentIndex(max(0, role.findData(spec.get("roles", {}).get(name))))
            role.currentIndexChanged.connect(self.changed)
            self.layers.setCellWidget(i, 2, role)
        self.locked = False
        self.set_mode(self.mode)
        self.tabs.setCurrentIndex(0)

    def _visibility(self, item):
        if not self.locked and item.column() == 0:
            name = self.layers.item(item.row(), 1).text()
            op = self.canvas.hidden.discard if item.checkState() == Qt.Checked else self.canvas.hidden.add
            op(name)
            self.canvas.update()

    def set_mode(self, mode):
        self.mode = self.canvas.mode = mode
        self.canvas.hover = None
        self.group.setExclusive(False)
        for key, b in self.modes.items():
            b.setChecked(key == mode)
        self.group.setExclusive(True)
        self.tabs.setCurrentIndex(0)
        self.changed()

    def _layer(self):
        if not self.locked:
            self.canvas.handles.clear()
            self.changed()

    def _pick(self, value):
        if self.mode == "draw":
            self.canvas.points.append(value)
        elif self.mode == "select":
            if value.layer != self.layer.currentData():
                self.layer.setCurrentIndex(self.layer.findData(value.layer))
            handles = self.canvas.handles
            if value.handle in handles:
                handles.remove(value.handle)
                if not handles:
                    self.layer.setCurrentIndex(0)
            else:
                handles.append(value.handle)
        self.changed()

    def _undo(self):
        items = self.canvas.points if self.mode == "draw" else self.canvas.handles
        if items:
            items.pop()
        if self.mode == "select" and not items:
            self.layer.setCurrentIndex(0)
        self.changed()

    def _clear(self):
        if self.mode == "draw":
            self.canvas.points.clear()
        else:
            self.canvas.handles.clear()
            self.layer.setCurrentIndex(0)
        self.changed()

    def changed(self):
        if self.locked:
            return
        self.version += 1
        self.timer.stop()
        self.result = self.canvas.result = self.folder = self.canvas.focus = None
        self.hits.clearSpans()
        self.hits.setRowCount(0)
        self.summary.setText("간섭 검토")
        self.total.clear()
        self.totals.clear()
        self.canvas.roles = {self.layers.item(i, 1).text(): self.layers.cellWidget(i, 2).currentData()
                             for i in range(self.layers.rowCount()) if self.layers.cellWidget(i, 2).currentData()}
        self.canvas.update()
        self._buttons()
        manual, linked = self.mode == "draw", self.mode == "road"
        self.params.setEnabled(not linked)
        self.section.setEnabled(not linked)
        self.details.setEnabled(not linked and self.section.isChecked())
        self.layer.setEnabled(self.mode == "select")
        self.radius.setEnabled(manual)
        self.snap.setEnabled(manual)
        direct = self.side.currentData() is None
        self.target.setEnabled(not direct)
        self.width_title.setText("계획 좌 · 우 (m)" if direct else "기존 좌 · 우 (m)")
        self.clear.setEnabled(not linked)
        self.undo.setEnabled(not linked and bool(self.canvas.points if manual else self.layer.currentData()))
        self.hint.setText(("시점부터 차례로 클릭" if manual else "기존 도로 설계판" if linked else
                           "중심선 클릭 · 같은 레이어에서 추가 선택") + "    |    휠 확대 · 드래그 이동 · 우클릭 전체")
        self.axis_summary.setToolTip("")
        if linked:
            self.axis_summary.setText("연결    "+Path(self.road).name[:29])
            self.axis_summary.setToolTip(self.road)
        elif manual:
            self.axis_summary.setText(f"지정점 {len(self.canvas.points)}개    ·    R = 0이면 꺾은선")
        else:
            n = len(self.canvas.handles)
            self.axis_summary.setText(f"선택 도형 {n}개" if n else "레이어 전체" if self.layer.currentData() else "중심선 미선택")
        if self.base:
            self._message("계획 검토 중…")
            self.timer.start()

    def _widen_example(self):
        from .widen_dialog import WidenDialog
        from .widen_sample import sample_widen
        with TemporaryDirectory() as folder:
            spec = sample_widen(Path(folder))
            child = WidenDialog(BaseMap(Path(folder)/"base.dxf"),spec,self)
            child.refresh()
            child.exec()
            child.deleteLater()

    def _widen(self):
        from .widen_dialog import WidenDialog
        try:
            spec = self.config(observing=True)
            if "road" in spec:
                raise ValueError("현황도에서 중심선을 선택하거나 그린 뒤 비교하세요")
            WidenDialog(self.base, spec, self).exec()
        except ValueError as exc:
            self._message(str(exc), True)

    def _buttons(self):
        self.widen.setEnabled(bool(self.base and self.mode != "road" and not self.job))
        self.save.setEnabled(self.result is not None and not self.job)
        self.open_folder.setEnabled(bool(self.folder))
        self.open_dxf.setEnabled(bool(self.folder))
        self.edit.setEnabled(bool(self.folder and (self.folder/"road.json").is_file()))
        self.mass.setEnabled(self.edit.isEnabled() and not self.job)
        self.mass.setToolTip("종횡단과 지형을 지정하고 계획을 저장하면 열 수 있습니다.")

    def config(self, observing=False):
        spec = dict(format="KPG-plan/1", base=str(self.base.path), name=self.name.text(),
                    horizontal_crs=self.crs.text(), unit_m=self.unit.isChecked(),
                    roles=self.canvas.roles.copy())
        if not spec["unit_m"] or not spec["horizontal_crs"].strip():
            raise ValueError("평면 좌표계를 입력하고 모형 공간의 m 단위를 확인하세요.")
        if self.mode == "road":
            spec["road"] = self.road
            if self.digest:
                spec["road_sha256"] = self.digest
            return spec
        if self.mode == "draw":
            axis = dict(points=self.canvas.points.copy(), radius_m=_number(self.radius, "반지름"))
        else:
            axis = dict(layer=self.layer.currentData())
            if not axis["layer"]:
                raise ValueError("화면에서 중심선을 선택하거나 중심 레이어를 지정하세요.")
            if self.canvas.handles:
                axis["handles"] = self.canvas.handles.copy()
        if self.section.isChecked():
            if self.terrain_spec:
                spec["terrain"] = dict(self.terrain_spec)
            spec["section"] = {k: f.text() if k in ("layer", "datum") else _number(f, _SECTION[k])
                               for k, f in self.section_fields.items()
                               if not self.terrain_spec or k not in ("layer", "max_gap_m")}
            if self.fixed_edges.isChecked():
                spec["section"]["fixed_edges"] = True
        if observing:
            spec.update(axis=axis, start_m=_number(self.start, "시점"), interval_m=_number(self.interval, "간격"),
                        reverse=self.reverse.isChecked(), target_m=self.target.text())
            return spec
        width = dict(left_m=_number(self.left, "좌측 폭"), right_m=_number(self.right, "우측 폭"))
        if self.side.currentData():
            width.update(target_m=_number(self.target, "목표 전폭"), side=self.side.currentData())
        a, b = widths(width)
        self.total.setText(f"좌 {a:g}    +    우 {b:g}    =    {a+b:g} m")
        spec.update(axis=axis, width=width, start_m=_number(self.start, "시점"),
                    interval_m=_number(self.interval, "측점 간격"), reverse=self.reverse.isChecked())
        return spec

    def refresh(self):
        if self.job or not self.base:
            return
        try:
            spec = self.config()
        except ValueError as exc:
            self._message(str(exc), True)
            return
        base = self.base
        self.spec = spec
        self._start("review", lambda _: review(base, spec, base.path.parent, self.cache))

    def _show(self, result):
        self.result = self.canvas.result = result
        self.canvas.update()
        data = result.layout
        n = len({h["handle"] for h in result.conflicts})
        self.summary.setText(f"간섭 후보   {n}개 객체   ·   구간별 {len(result.conflicts)}건      |      별도 확인 {len(result.issues)}건")
        title = f"측점 {len(data.rows)}개"
        if data.cut_m3 is not None and data.fill_m3 is not None:
            title += f"    절토 {data.cut_m3:,.2f}  /  성토 {data.fill_m3:,.2f}  ㎥"
        else:
            title += "    토량 미산정"
        self.totals.setText(title)
        self.hits.setRowCount(len(result.conflicts)+len(result.issues))
        for i, row in enumerate(result.conflicts):
            for j, value in enumerate((f"C{i+1:03}", row["role"], row["layer"],
                                        f'{row["start_m"]:g} ~ {row["end_m"]:g}', row["zone"], row["status"])):
                item = QTableWidgetItem(value)
                item.setToolTip(f'{value}   ·   #{row["handle"]}')
                item.setTextAlignment(Qt.AlignCenter)
                self.hits.setItem(i, j, item)
        for i, text in enumerate(result.issues, len(result.conflicts)):
            self.hits.setSpan(i, 0, 1, self.hits.columnCount())
            item = QTableWidgetItem("검토    "+text)
            item.setToolTip(text)
            self.hits.setItem(i, 0, item)
        self._message("평면 간섭은 검토 후보입니다. 목록을 클릭하면 해당 위치로 이동합니다." if n else
                      "레이어의 검사 역할과 보류 항목을 확인하세요." if result.issues else
                      "지정한 검사 범위에서 평면 간섭 후보가 없습니다.", bool(result.issues))
        self._buttons()

    def _locate(self, row, *args):
        if self.result and 0 <= row < len(self.result.conflicts):
            self.canvas.locate(self.result.conflicts[row])

    def _save(self):
        output = QFileDialog.getExistingDirectory(self, "새 결과 폴더를 만들 위치 선택")
        if output:
            self.write(Path(output))

    def write(self, output):
        if self.result and not self.job:
            base, spec, expected = self.base, self.spec, self.result
            self._start("save", lambda _: publish(base, spec, output, expected=expected))

    def _open(self, name):
        if self.folder and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder/name))):
            self._message("연결된 프로그램으로 열 수 없습니다.", True)

    def _mass(self):
        from .plan_mass import prepare
        source, digest = self.folder/"road.json", self.saved_digest
        self._start("mass", lambda _: prepare(source, digest))
        self._message("저장한 계획과 공종별 단면을 대조하고 있습니다…")

    def _continue_mass(self, transfer):
        from .plan_mass_dialog import PlanMassDialog
        from .design_road_dialog import RoadDialog
        preview = PlanMassDialog(self, transfer, self.last_book)
        try:
            if not preview.exec() or not preview.saved:
                return
            road = RoadDialog(self)
            try:
                road.project.setText(str(preview.saved))
                road.output.setText(str(self.folder.parent))
                station = transfer.result["sections"][preview.table.currentRow()]
                road.start(station=station, edition=preview.history.currentData(), reopen=True)
                road.exec()
                self.last_book = road.edition
                self._message("공종별 입력 사본    "+str(preview.saved))
            finally:
                if road.job:
                    road.job.wait()
                road.deleteLater()
        finally:
            preview.deleteLater()

    def _edit(self):
        from .design_editor import DesignEditor
        editor = DesignEditor(self)
        try:
            editor.load(self.folder/"road.json", background=(self.folder/"base.dxf", self.base.digest))
            editor.exec()
        finally:
            if editor.job:
                editor.job.wait()
            editor.deleteLater()

    def _start(self, kind, task):
        from .desktop import Job
        self.kind, self.pending = kind, self.version
        self.job = Job(task, self)
        if kind != "review":
            self.body.setEnabled(False)
            self._message("현황도 및 입력 확인 중…" if kind == "load" else "저장 후 도면과 입력 대조 중…")
        self._buttons()
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.body.setEnabled(True)
        if self.pending != self.version:
            self.timer.start()
        elif job.error:
            self._message(str(job.error), True)
        elif self.kind == "load":
            self._mount(*job.result)
        elif self.kind == "save":
            from .report import sha256
            self.folder = job.result[0]
            source = self.folder/"road.json"
            self.saved_digest = sha256(source) if source.is_file() else None
            self._message("저장 완료 · 공종별 토적표로 이어갈 수 있습니다." if self.saved_digest else
                          "평면 저장 완료 · 토공량은 종횡단과 지형을 지정한 후 계산하세요.")
        elif self.kind == "mass":
            self._message("계획과 공종별 단면 대조 완료")
            self._continue_mass(job.result)
        else:
            self._show(job.result)
        self._buttons()

    def done(self, result):
        if self.job:
            self._message("작업을 마친 뒤 창을 닫을 수 있습니다.", True)
        else:
            self.timer.stop()
            if self.temporary:
                self.temporary.cleanup()
            super().done(result)


def launch(window):
    dialog = PlanDialog(window)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
