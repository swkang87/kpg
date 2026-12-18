"""도로 설계 초안 편집기. 유효하지 않은 입력도 사용자가 고칠 때까지 보존한다."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from math import isfinite
import re

from PySide6.QtCore import QSignalBlocker, Signal, Qt
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
    QLineEdit, QScrollArea, QSizePolicy, QStackedWidget, QStyledItemDelegate,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from designcore.alignment import build_road_alignment
from designcore.road import build_profile
from .design_section import boundary_controls_width
from .design_road import _label, _template
from .desktop_widgets import button, label, panel


def _hint(text):
    item = label(text, "muted")
    item.setWordWrap(True)
    return item


def _action(text, slot):
    item = button(text, "", slot)
    item.setAutoDefault(False)
    return item


def _number(text, where, original):
    text = text.strip()
    try:
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
            raise ValueError
        value = float(text)
        if not isfinite(value) or (not value and Decimal(text)):
            raise ValueError
    except (ValueError, InvalidOperation):
        raise ValueError(f"{where}에 유효한 숫자를 입력하세요") from None
    if type(original) in (int, float) and str(original) == text:
        return original
    return value


class _Field(QLineEdit):
    edited = Signal()

    def __init__(self, title, value=""):
        super().__init__()
        self.setObjectName("fieldValue")
        self.setAccessibleName(title)
        self.setMinimumWidth(36)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.load(value)
        self.editingFinished.connect(self._commit)

    def load(self, value):
        self._last = str(value)
        self.setText(self._last)

    def _commit(self):
        if self.text() != self._last:
            self._last = self.text()
            self.edited.emit()

    def value(self, old=None):
        return _number(self.text(), self.accessibleName(), old)


class _Names(QStyledItemDelegate):
    """구간 편집을 시작할 때 새로 추가한 표준횡단 이름까지 읽는다."""

    def createEditor(self, parent, option, index):
        choice = QComboBox(parent)
        choice.addItems(self.names())
        choice.activated.connect(lambda: self.commitData.emit(choice))
        return choice

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(editor.findText(index.data()))

    def setModelData(self, editor, model, index):
        if editor.currentIndex() >= 0:
            model.setData(index, editor.currentText())


class _Rows(QWidget):
    edited = Signal()

    def __init__(self, title, columns, names=None):
        super().__init__()
        self.title, self.columns, self.names = title, columns, names
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        bar = QHBoxLayout()
        bar.addWidget(label(title), 1)
        self.add_row = _action("행 추가", self.add)
        self.delete_row = _action("삭제", self.remove)
        bar.addWidget(self.add_row)
        bar.addWidget(self.delete_row)
        layout.addLayout(bar)
        self.table = table = QTableWidget(0, len(columns))
        table.setAccessibleName(title)
        table.setHorizontalHeaderLabels([v for k, v in columns])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setDefaultSectionSize(28)
        table.setSelectionMode(table.SelectionMode.SingleSelection)
        table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        table.itemChanged.connect(lambda: self.edited.emit())
        if names:
            self.delegate = _Names(table)
            self.delegate.names = names
            table.setItemDelegateForColumn(1, self.delegate)
        layout.addWidget(table)
        self.raw = []

    def _fill(self, i, row):
        for j, (key, _) in enumerate(self.columns):
            self.table.setItem(i, j, QTableWidgetItem(str(row.get(key, ""))))

    def load(self, rows):
        self.raw = deepcopy(rows)
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                self._fill(i, row)

    def add(self):
        i = self.table.currentRow()
        i = len(self.raw) if i < 0 else i + 1
        row = {}
        self.raw.insert(i, row)
        with QSignalBlocker(self.table):
            self.table.insertRow(i)
            self._fill(i, row)
            self.table.setCurrentCell(i, 0)
        self.edited.emit()
        self.table.setFocus()

    def remove(self):
        i = self.table.currentRow()
        if i >= 0:
            with QSignalBlocker(self.table):
                self.table.removeRow(i)
                self.raw.pop(i)
            self.edited.emit()

    def values(self):
        result = deepcopy(self.raw)
        for i, row in enumerate(result):
            for j, (key, title) in enumerate(self.columns):
                text = self.table.item(i, j).text()
                where = f"{self.title} {i+1}행 {title}"
                if key == "template":
                    if text not in self.names():
                        raise ValueError(f"{where} 이름을 선택하세요")
                    row[key] = text
                elif not text.strip() and key in ("radius_m", "curve_length_m", "spiral_a_m", "spiral_exit"):
                    row.pop(key, None)
                else:
                    row[key] = _number(text, where, row.get(key))
        return result


class PlanIPs(_Rows):
    """RP의 X(북), Y(동) 순서로 표시하고 내부 좌표는 E,N을 유지한다."""
    def __init__(self):
        super().__init__("교점 IP", (("e_m", "Y · E (m)"), ("n_m", "X · N (m)"), ("radius_m", "R (m)"),
                                    ("spiral_a_m", "A1 (m)"), ("spiral_exit", "A2 (m)")))
        self.table.horizontalHeader().moveSection(1, 0)
        self.add_row.setText("IP 삽입")
        self.add_row.setToolTip("선택한 점 다음에 삽입합니다. EP는 마지막에 유지합니다.")
        self.edited.connect(self._names)
        paste = QShortcut(QKeySequence.StandardKey.Paste, self.table)
        paste.setContext(Qt.WidgetShortcut)
        paste.activated.connect(self._paste)

    def _fill(self, i, row):
        super()._fill(i, dict(row, spiral_exit=row.get("spiral_a_m", "")))

    def _paste(self):
        # 선택한 셀에서 시작한다. 표의 경계를 넘는 자료는 일부만 입력하지 않는다.
        table = self.table
        r = table.currentRow()
        c = table.visualColumn(table.currentColumn())
        cells = [line.split("\t") for line in QApplication.clipboard().text().splitlines()]
        if r < 0 or c < 0 or not cells:
            return
        if r+len(cells) > table.rowCount() or any(c+len(row) > table.columnCount() for row in cells):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "교점 입력", "붙여넣을 행과 열을 확인하세요. 필요한 IP를 먼저 삽입하세요.")
            return
        with QSignalBlocker(table):
            for i, row in enumerate(cells, r):
                for j, value in enumerate(row, c):
                    table.item(i, table.horizontalHeader().logicalIndex(j)).setText(value.strip())
        self.edited.emit()

    def shortcuts(self):
        for keys, slot in (("Ctrl+N", self.add), ("Ctrl+Y", self.remove)):
            action = QShortcut(QKeySequence(keys), self)
            action.setContext(Qt.WidgetWithChildrenShortcut)
            action.activated.connect(slot)

    def _names(self):
        n = len(self.raw)
        with QSignalBlocker(self.table):
            self.table.setVerticalHeaderLabels([
                "BP" if not i else "EP" if i == n-1 else f"IP{i}" for i in range(n)])

    def load(self, rows):
        super().load(rows)
        self._names()

    def add(self):
        if len(self.raw) >= 2 and self.table.currentRow() in (-1, len(self.raw)-1):
            self.table.setCurrentCell(len(self.raw)-2, 1)
        super().add()
        self.table.setCurrentCell(self.table.currentRow(), 1)

    def remove(self):
        if 0 < self.table.currentRow() < len(self.raw)-1:
            super().remove()

    def values(self):
        rows = super().values()
        for i, row in enumerate(rows):
            if row.pop("spiral_exit", 0) != row.get("spiral_a_m", 0):
                raise ValueError(f"{i+1}행은 대칭 완화곡선만 지원합니다. A1과 A2를 같게 입력하세요.")
            if not row.get("spiral_a_m"):
                row.pop("spiral_a_m", None)
            if row.get("radius_m") == 0:
                row.pop("radius_m")
        return rows


class _Template(QWidget):
    edited = Signal()

    def __init__(self, spec, *, detailed=False):
        super().__init__()
        self.spec = spec
        self.detailed = detailed
        self.fields, self.slopes = {}, {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(5)
        layout.addLayout(grid)
        titles = {1: "반폭 (m)", 2: "횡단경사 (%)", 3: "연장 폭 (m)",
                  4: "포장 두께 (m)", 6: "철거 폭 (m)", 7: "철거 깊이 (m)",
                  8: "사면 적용", 9: "절토 (H/V)", 10: "성토 (H/V)", 11: "최대 폭 (m)"}
        for row, title in titles.items():
            grid.addWidget(label(title), row, 0)

        def field(row, col, data, key, side=""):
            item = _Field((side + " " + titles[row]).strip(), data.get(key, ""))
            item.edited.connect(self.edited)
            grid.addWidget(item, row, col, 1, 1 if side else 2)
            return item

        self.pavement = field(4, 1, spec, "pavement_m")
        self.removal = QCheckBox("기존 포장 철거")
        self.removal.setChecked("removal" in spec)
        grid.addWidget(self.removal, 5, 0, 1, 3)
        removal = spec.get("removal", {})
        self.strip = {"depth_m": field(7, 1, removal, "depth_m")}
        paths = []
        for col, (side, title) in enumerate((("left", "좌측"), ("right", "우측")), 1):
            grid.setColumnStretch(col, 1)
            grid.addWidget(label(title, "accent"), 0, col)
            self.fields[side] = {
                key: field(i, col, spec.get(side, {}), key, title)
                for i, key in enumerate(("width_m", "slope_pct", "extension_m"), 1)
            }
            if detailed:
                grade = self.fields[side]["slope_pct"]
                grade.setReadOnly(True)
                grade.load("측점별")
                grade.setToolTip("선택한 측점의 차로 경사입니다. 편경사 계획에서 수정하세요.")
            self.strip[side + "_m"] = field(6, col, removal, side + "_m", title)
            edge = spec.get("edges", {}).get(side, {})
            if edge.get("path"):
                paths.append(f"{title} {len(edge['path'])}점")
            check = QCheckBox(title)
            check.setChecked("slope" in edge)
            grid.addWidget(check, 8, col)
            slope = {key: field(i, col, edge.get("slope", {}), key, title)
                     for i, key in enumerate(("cut_hv", "fill_hv", "max_width_m"), 9)}
            self.slopes[side] = check, slope
            self._bind(check, slope)
        self._bind(self.removal, self.strip)
        if detailed:
            layout.insertWidget(1, _hint("차로 경사는 선택한 측점의 값입니다. 편경사 계획에서 수정하세요."))
        if paths:
            layout.addWidget(_hint("구조물 상대좌표 유지 · " + ", ".join(paths)))
        layout.addWidget(_hint("경사는 중심에서 바깥으로 내려가면 음수입니다. 사면은 높이 1당 수평 거리입니다."))
        layout.addStretch()

    def _bind(self, check, fields):
        for item in fields.values():
            item.setEnabled(check.isChecked())
            check.toggled.connect(item.setEnabled)
        check.toggled.connect(lambda: self.edited.emit())

    def values(self):
        spec = deepcopy(self.spec)
        spec["pavement_m"] = self.pavement.value(spec.get("pavement_m"))
        if self.removal.isChecked():
            old = spec.get("removal", {})
            spec["removal"] = {k: v.value(old.get(k)) for k, v in self.strip.items()}
        else:
            spec.pop("removal", None)
        for side, fields in self.fields.items():
            data = spec.setdefault(side, {})
            for key, field in fields.items():
                if key == "slope_pct" and self.detailed:
                    continue
                if key == "extension_m" and not field.text().strip():
                    data.pop(key, None)
                else:
                    data[key] = field.value(data.get(key))
            check, slope = self.slopes[side]
            edge = spec.get("edges", {}).get(side, {})
            if check.isChecked():
                old = edge.get("slope", {})
                edge["slope"] = {k: v.value(old.get(k)) for k, v in slope.items()}
                spec.setdefault("edges", {})[side] = edge
            elif "slope" in edge:
                edge.pop("slope")
                if not edge:
                    spec["edges"].pop(side)
                if not spec["edges"]:
                    spec.pop("edges")
        _template(spec)
        return spec


def _combo():
    item = QComboBox()
    item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return item


class RoadForms(QTabWidget):
    """원본을 건드리지 않고 적용 가능한 설정의 복사본을 반환한다."""
    edited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("roadForms")
        self.setStyleSheet("""
            QTabWidget#roadForms, #roadForms QStackedWidget, #roadForms QHeaderView,
            #roadForms QTableCornerButton::section { background:#202931; border:0; }
            QTabWidget#roadForms::pane { border: 1px solid #394a57; }
            #roadForms QTabBar::tab {background:#dce6f1; color:#14334b; padding:7px 11px; font-size:14px;}
            #roadForms QTabBar::tab:selected {background:#075c9e; color:white; font-weight:bold;}
            #roadForms QTableWidget {background:#192229; color:#e2e8ed; gridline-color:#364450;
                selection-background-color:#29625d; selection-color:white;}
            #roadForms QHeaderView::section {background:#2c3b46; color:#c5d9e5; padding:3px; border:0;}
            #roadForms QTableWidget QLineEdit, #roadForms QTableWidget QComboBox {
                background:#12252d; color:white; padding:0; min-height:0; border:1px solid #54cabc;}
            #roadForms QPushButton {padding:4px 8px;}
            #roadForms QScrollArea {border:0; background:#202931;}
            #roadForms QLineEdit#fieldValue {padding:3px 6px;}
            #roadForms QLineEdit#fieldValue:disabled {color:#758898; background:#25313a;}
            #roadForms QLineEdit#fieldValue:focus {border-color:#54cabc;}
        """)
        self._project = self._alignment = None
        self._specs, self._pages = {}, {}

        def tab(name):
            widget, layout = panel("", margin=8, gap=6)
            self.addTab(widget, name)
            return layout

        plan = tab("평면")
        self.plan_note = _hint("")
        plan.addWidget(self.plan_note)
        bar = QHBoxLayout()
        self.start, self.interval = _Field("시점 누가거리"), _Field("측점 간격")
        for name, item in (("시점 (m)", self.start), ("간격 (m)", self.interval)):
            item.edited.connect(self.edited)
            bar.addWidget(label(name))
            bar.addWidget(item, 1)
        plan.addLayout(bar)
        self.ips = PlanIPs()
        plan.addWidget(self.ips, 1)
        self.plan_length = _hint("")
        plan.addWidget(self.plan_length)
        self.direction = _action("진행 방향 반전", self.reverse_plan)
        plan.addWidget(self.direction)
        vertical = tab("종단계획")
        vertical.addWidget(_hint("계획고를 편집합니다. 측량 지점은 지반고/측점에서 추가하세요."))
        self.profile = _Rows("종단 교점 VPI", (("station_m", "거리 (m)"), ("elevation_m", "계획고 (m)"),
                                            ("curve_length_m", "VCL (m)")))
        vertical.addWidget(self.profile, 1)
        cross = tab("횡단")
        bar = QHBoxLayout()
        bar.addWidget(label("구간 표준"))
        self.selector = _combo()
        self.selector.currentTextChanged.connect(self._choose)
        bar.addWidget(self.selector, 1)
        for title, clone in (("신규", False), ("복제", True)):
            bar.addWidget(_action(title, lambda checked=False, copy=clone: self._create(copy)))
        cross.addLayout(bar)
        self.error = _hint("")
        self.error.setObjectName("soon")
        self.error.hide()
        cross.addWidget(self.error)
        self.boundary = _hint("포장 경계 도면의 측점별 폭을 우선 적용합니다.")
        cross.addWidget(self.boundary)
        self.stack = QStackedWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.stack)
        cross.addWidget(scroll, 1)
        schedule = tab("구간")
        bar = QHBoxLayout()
        bar.addWidget(label("시점 기본 단면"))
        self.default = _combo()
        self.default.currentIndexChanged.connect(lambda: self.edited.emit())
        bar.addWidget(self.default, 1)
        schedule.addLayout(bar)
        columns = (("station_m", "거리 (m)"), ("template", "표준횡단"))
        self.changes = _Rows("변경점 · 이후 구간", columns, lambda: self._specs.keys())
        self.overrides = _Rows("지정점 · 한 곳만", columns, lambda: self._specs.keys())
        schedule.addWidget(self.changes, 1)
        schedule.addWidget(self.overrides, 1)
        for group in (self.ips, self.profile, self.changes, self.overrides):
            group.edited.connect(self.edited)
        from .road_workspace import GroundPage
        self.ground = GroundPage()
        self.addTab(self.ground, "지반고/측점")
        self.setEnabled(False)

    def set_data(self, project, alignment):
        chosen = self.selector.currentText()
        with QSignalBlocker(self):
            self._load(project, alignment, chosen)

    def _load(self, project, alignment, chosen):
        self._project, self._alignment = deepcopy(project), deepcopy(alignment)
        self._specs = self._project["templates"].copy()
        editable = alignment is not None
        axis = alignment if editable else project["alignment"]
        note = "선형계획   /   X는 북쪽, Y는 동쪽입니다. 꺾이는 IP에 R을 입력하세요." if editable else (
            "DXF 중심선은 읽기 전용입니다. 새 도로에서 선형계획으로 직접 입력할 수 있습니다.")
        if "stations" in project:
            note += " 지정 측점이 정규 간격에 우선합니다."
        self.plan_note.setText(note)
        for item, key in ((self.start, "start_sta_m"), (self.interval, "station_interval_m")):
            item.load(axis.get(key, ""))
            item.setReadOnly(not editable)
        self.ips.setEnabled(editable)
        self.ips.setVisible(editable)
        self.ips.load(axis.get("ips", []))
        self.plan_length.setText("" if editable else "DXF 중심선의 좌표는 오른쪽 평면에서 확인하세요.")
        self.linked_bounds = None
        self.direction.setVisible(editable)
        self.direction.setEnabled(editable and not any(project.get(k) for k in (
            "changes", "overrides", "stations", "additional_stations_m", "section_edits",
            "work_items", "pavement_boundary", "ground_features", "ground_levels", "cross_detail"))
            and len(project["profile"]) == 2)
        self.direction.setToolTip("구간 지정이나 추가 공종이 없는 단순 도로에만 적용합니다.")
        if editable:
            line = build_road_alignment(axis["ips"], axis["start_sta_m"])
            self._show_length(line)
            bounds = line.start_sta_m, line.end_sta_m
            if tuple(r["station_m"] for r in project["profile"]) == bounds:
                self.linked_bounds = bounds
        for key in ("profile", "changes", "overrides"):
            getattr(self, key).load(project.get(key, []))
        self.error.hide()
        self.boundary.setVisible(boundary_controls_width(project))
        for page in self._pages.values():
            self.stack.removeWidget(page)
            page.deleteLater()
        self._pages.clear()
        for combo, key in ((self.default, project["template"]), (self.selector, chosen)):
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItems(list(self._specs))
                combo.setCurrentText(key if key in self._specs else project["template"])
        self._choose(self.selector.currentText())
        self.setEnabled(True)

    def _show_length(self, line):
        self.plan_length.setText(f"연장 {line.end_sta_m-line.start_sta_m:,.3f} m    /    "
                                 f"종점 {line.end_sta_m:,.3f} m    /    원곡선 {len(line.curves)}개")

    def reverse_plan(self):
        from PySide6.QtWidgets import QMessageBox
        try:
            data, axis = self.values()
            if not axis or len(data["profile"]) != 2 or any(data.get(k) for k in ("changes", "overrides")):
                raise ValueError("구간과 종단을 확인하세요. 단순 도로에서만 진행 방향을 바꿀 수 있습니다.")
        except ValueError as exc:
            self.plan_length.setText(str(exc))
            return
        if QMessageBox.question(self, "진행 방향 반전",
                "BP와 EP를 바꾸고 교점을 역순으로 배치합니다.\n"
                "시종점 계획고와 좌우 반폭은 입력한 순서대로 새 방향에 적용됩니다. 계속하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.ips.load(axis["ips"][::-1])
            self.edited.emit()

    def _choose(self, name):
        if name not in self._specs:
            return
        if name not in self._pages:
            page = _Template(self._specs[name], detailed="cross_detail" in self._project)
            page.edited.connect(self.edited)
            self._pages[name] = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(self._pages[name])

    def select(self, row):
        if row.get("template") in self._specs:
            self.selector.setCurrentText(row["template"])
            if "cross_detail" in row:
                page = self._pages[row["template"]]
                for side, value in zip(("left", "right"), row["cross_detail"]["rates"]):
                    page.fields[side]["slope_pct"].load(f"{value:.6f}")

    def _create(self, clone):
        name, ok = QInputDialog.getText(self, "표준횡단 복제" if clone else "새 표준횡단", "표준횡단 이름")
        if not ok:
            return
        try:
            _label(name, "표준횡단 이름")
            if name in self._specs:
                raise ValueError("이미 사용 중인 표준횡단 이름입니다.")
            spec = self.stack.currentWidget().values() if clone else {}
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.error.hide()
        self._specs[name] = spec
        self.selector.addItem(name)
        self.default.addItem(name)
        self.selector.setCurrentText(name)
        self.edited.emit()

    def values(self):
        if self._project is None:
            raise ValueError("먼저 도로 설계를 여세요")
        data, axis = deepcopy(self._project), deepcopy(self._alignment)
        if axis is not None:
            self.plan_length.clear()
            axis["start_sta_m"] = self.start.value(axis["start_sta_m"])
            axis["station_interval_m"] = self.interval.value(axis["station_interval_m"])
            if axis["station_interval_m"] <= 0:
                raise ValueError("측점 간격은 양수여야 합니다")
            axis["ips"] = self.ips.values()
            line = build_road_alignment(axis["ips"], axis["start_sta_m"])
            self._show_length(line)
        data["profile"] = self.profile.values()
        if self.linked_bounds and tuple(r["station_m"] for r in data["profile"]) == self.linked_bounds:
            bounds = line.start_sta_m, line.end_sta_m
            if bounds != self.linked_bounds:
                for r, station in zip(data["profile"], bounds):
                    r["station_m"] = station
                self.profile.load(data["profile"])
                self.linked_bounds = bounds
                self.plan_length.setText(self.plan_length.text()+"   ·   종단 시종점 연동")
        build_profile(data["profile"])
        for name, page in self._pages.items():
            try:
                data["templates"][name] = page.values()
            except ValueError as exc:
                raise ValueError(f"표준횡단 ‘{name}’ · {exc}") from exc
        data["template"] = self.default.currentText()
        bounds = marks = None
        if "stations" in data:
            marks = set(data["stations"])
            bounds = data["stations"][0], data["stations"][-1]
        elif axis is not None:
            bounds = line.start_sta_m, line.end_sta_m
        assigned = set()
        for key in ("changes", "overrides"):
            rows = getattr(self, key).values()
            if rows or key in data:
                data[key] = rows
            for row in rows:
                at = row["station_m"]
                if at < 0 or at in assigned:
                    raise ValueError("표준횡단 지정 거리는 0 이상이며 변경점과 지정점에서 중복될 수 없습니다")
                if bounds and not bounds[0] <= at <= bounds[1]:
                    raise ValueError(f"표준횡단 지정 거리 {at} m가 설계 범위를 벗어납니다")
                if bounds and key == "changes" and at in bounds:
                    raise ValueError("변경점은 시점과 종점 사이에 지정하세요")
                if marks is not None and at not in marks:
                    raise ValueError(f"표준횡단 지정 거리 {at} m가 지정 측점 목록에 없습니다")
                assigned.add(at)
        return data, axis
