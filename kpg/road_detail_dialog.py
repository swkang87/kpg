"""한 도로의 측점별 편경사와 L형 측구를 기존 설계 편집 이력에 적용한다."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QGridLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from designcore.alignment import build_road_alignment
from designcore.superelevation import automatic, calculate, ratio_limit
from designcore.road_detail import read_detail
from .design_forms import _number
from .design_road import _template
from .road_workspace import PAPER


def _value(text):
    return _number(text, "편경사 계획", None)


class Rates(QTableWidget):
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Paste):
            row, col = self.currentRow(), max(1, self.currentColumn())
            cells = [s.split("\t") for s in QApplication.clipboard().text().splitlines()]
            if (not cells or row < 0 or row+len(cells) > self.rowCount() or
                    any(len(r) != len(cells[0]) or col+len(r) > 5 for r in cells)):
                self.parent().error.setText("붙여넣을 행 수와 차로·노견 네 열의 범위를 확인하세요.")
                return
            for j, values in enumerate(cells, row):
                for k, text in enumerate(values, col):
                    self.item(j, k).setText(text.strip())
            self.parent().error.clear()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow()+1 < self.rowCount():
            self.setCurrentCell(self.currentRow()+1, self.currentColumn())
        else:
            super().keyPressEvent(event)


class DetailDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.state = editor.state
        self.updated = None
        project, rows = self.state.project, editor.model.rows
        spec = project["templates"][project["template"]]
        raw = project.get("cross_detail", {})
        self.setWindowTitle("편경사 계획  /  도로폭·포장과 L형 측구 1")
        self.resize(850, 650)
        layout = QVBoxLayout(self)
        self.active = QCheckBox("전 구간에 상세 횡단 적용   ·   L형 측구 1과 좌우 사면")
        self.active.setChecked(True)
        layout.addWidget(self.active)
        self.auto_gutter = QCheckBox("길어깨 끝이 지반보다 높으면 측구 생략  ·  성토사면은 라운딩 제외")
        self.auto_gutter.setChecked(raw.get("auto_gutter", not raw))
        self.active.toggled.connect(self.auto_gutter.setEnabled)
        layout.addWidget(self.auto_gutter)
        fields = QGridLayout()
        layout.addLayout(fields)
        self.inputs = {}

        def add(key, title, value):
            r, c = divmod(len(self.inputs), 3)
            fields.addWidget(QLabel(title), r, c*2)
            widget = QLineEdit(str(value))
            widget.setAccessibleName(title)
            fields.addWidget(widget, r, c*2+1)
            self.inputs[key] = widget

        add("median_half_m", "중분대 반폭 (m)", raw.get("median_half_m", .5))
        add("shoulder_m", "노견 폭 (m)", raw.get("shoulder_m", 2))
        add("pavement_m", "포장 두께 (m)", spec["pavement_m"] or .8)
        for name, title in (("left", "좌측"), ("right", "우측")):
            slope = spec.get("edges", {}).get(name, {}).get("slope", {})
            add(name+"cut_hv", title+" 절토 H/V", slope.get("cut_hv", 1.2))
            add(name+"fill_hv", title+" 성토 H/V", slope.get("fill_hv", 1.5))
            add(name+"max_width_m", title+" 탐색 폭 (m)", slope.get("max_width_m", 6))
        add("rounding_m", "라운딩 길이 (m)", raw.get("rounding_m", 0))
        fields.addWidget(QLabel("경사 지반은 0 m   /   측대 0.25 m, 사면 시작까지 1.79 m"), 3, 2, 1, 4)
        layout.addWidget(QLabel("중심에서 외측으로 내려가면 음수입니다. 차로와 노견 열에 표를 붙여넣을 수 있습니다."))
        detail = read_detail(raw) if raw else None
        self.stations = sorted({r["station_m"] for r in rows} | {r[0] for r in raw.get("rates", [])})
        table = self.table = Rates(len(self.stations), 5, self)
        table.setStyleSheet(PAPER)
        table.setHorizontalHeaderLabels(["누가거리 (m)", "차로 좌 (%)", "차로 우 (%)", "노견 좌 (%)", "노견 우 (%)"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setAlternatingRowColors(True)
        layout.addWidget(table, 1)
        default = [spec["left"]["slope_pct"], spec["right"]["slope_pct"], -4., -4.]
        for i, s in enumerate(self.stations):
            rates = detail.at(s) if detail else default
            for j, v in enumerate([s, *rates]):
                cell = QTableWidgetItem(f"{v:.12g}" if j else f"{s:.4f}")
                cell.setData(Qt.UserRole, v)
                cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if not j:
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                table.setItem(i, j, cell)
        table.setCurrentCell(self.stations.index(rows[editor.index]["station_m"]), 1)
        self.calc = QPushButton("편경사 계산(F4)   ·   IP별 계획에서 차로·노견 산정")
        self.calc.setShortcut("F4")
        self.calc.setAutoDefault(False)
        self.calc.clicked.connect(self.plan)
        self.active.toggled.connect(self.calc.setEnabled)
        layout.addWidget(self.calc)
        self.plan_inputs = {}
        self.by_radius = True
        shoulder = QPushButton("차로에서 노견 경사 계산   ·   기본 -4%, 경사차 7%p 이내")
        shoulder.setAutoDefault(False)
        shoulder.clicked.connect(self.shoulders)
        self.active.toggled.connect(shoulder.setEnabled)
        layout.addWidget(shoulder)
        layout.addWidget(QLabel("기존 측점기초·수동 값이 우선합니다. 적용 시 형상과 토량을 다시 계산합니다."))
        layout.addWidget(QLabel("적용 해제 시 편경사 표와 측구를 제외하고 표준횡단의 포장과 사면을 유지합니다."))
        self.error = QLabel()
        self.error.setStyleSheet("color:#dd6633")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("적용")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.active.toggled.connect(table.setEnabled)
        for field in self.inputs.values():
            self.active.toggled.connect(field.setEnabled)

    def plan(self):
        try:
            axis = self.state.alignment or self.state.project["alignment"]
            line = build_road_alignment(axis["ips"], axis["start_sta_m"])
            project = self.state.project
            template = project["templates"][project["template"]]
            half = template["left"]["width_m"]
            if (half != template["right"]["width_m"] or project.get("changes")
                    or any({"left_width_m", "right_width_m"} & row["values"].keys()
                           for row in project.get("section_edits", []))):
                raise ValueError("자동 산정은 좌우 동폭 단일 표준 구간에서 사용하세요.")
            width = half - sum(_value(self.inputs[k].text()) for k in ("median_half_m", "shoulder_m"))
            if not 1 <= len(line.curves) <= 2:
                raise ValueError("원곡선 한 개 또는 반향곡선 한 쌍이 필요합니다.")
        except (ValueError, KeyError) as exc:
            self.error.setText(str(exc))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("IP별 편경사 계획")
        form = QGridLayout(dlg)
        for i, c in enumerate(line.curves):
            turn = "우" if c.direction == "right" else "좌"
            form.addWidget(QLabel(f"IP {c.ip_index}   {turn}회전   R {c.radius_m:g} m    "
                                  f"BC {c.bc_m:.4f}    EC {c.ec_m:.4f}"), i, 0, 1, 2)
        by_radius = QCheckBox("반경별 편경사 자동 산정   ·   도로설계기준 2016 표 3.22~24")
        by_radius.setChecked(self.by_radius)
        form.addWidget(by_radius, form.rowCount(), 0, 1, 2)
        fields = {}
        for key, label, value in (("speed", "설계속도 (km/h)", "20"), ("width", "적용 도로폭 (m)", f"{width:.12g}"),
                                  ("ratio", "접속설치율 1 /", "85"),
                                  ("second_ratio", "두 번째 IP 접속설치율 1 /", ""),
                                  ("peak", "적용 최대 편경사 (%)", "6"),
                                  ("normal", "표준 차로 (%)", "-2"), ("shoulder", "표준 길어깨 (%)", "-4"),
                                  ("difference", "구배차 (%p)", "7"), ("pivot", "반향곡선 0% 누가거리 (m)", "")):
            if key in ("second_ratio", "pivot") and len(line.curves) == 1:
                continue
            widget = fields[key] = QLineEdit(self.plan_inputs.get(key, value))
            widget.setAccessibleName(label)
            widget.setReadOnly(key == "width")
            if key == "second_ratio":
                widget.setPlaceholderText("첫 IP와 같음")
            form.addWidget(QLabel(label), form.rowCount(), 0)
            form.addWidget(widget, form.rowCount()-1, 1)
        form.addWidget(QLabel("자동은 최대 6·7·8% 표를 사용합니다. 해제하면 직접 입력합니다.\n"
                              "접속설치율은 설계속도에 따라 채웁니다(제21조, 2차로 이하). 3차로 이상은 보정계수를 곱하세요.\n"
                              "반향곡선 0% 위치를 비우면 겹침 구간을 추정합니다.\n"
                              "계산하면 측점별 네 열을 바꿉니다. 적용 전 취소할 수 있습니다."), form.rowCount(), 0, 1, 2)
        preview = QLabel()
        preview.setStyleSheet("font-weight:bold")
        form.addWidget(preview, form.rowCount(), 0, 1, 2)
        message = QLabel()
        message.setWordWrap(True)
        form.addWidget(message, form.rowCount(), 0, 1, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("편경사 계산")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        form.addWidget(buttons, form.rowCount(), 0, 1, 2)

        def suggested():
            try:
                return f"{ratio_limit(_value(fields['speed'].text())):g}"
            except ValueError:
                return None

        standard = suggested()

        def follow_speed():
            # 직접 고친 설치율은 그대로 두고, 앞 속도의 기준값일 때만 새 기준값으로 바꾼다.
            nonlocal standard
            value = suggested()
            if value and value != standard:
                if fields["ratio"].text().strip() == standard:
                    fields["ratio"].setText(value)
                standard = value

        def steep():
            limit = suggested()
            names = [k for k in ("ratio", "second_ratio") if k in fields and fields[k].isEnabled()
                     and fields[k].text().strip() and limit and _value(fields[k].text()) < float(limit)]
            return (f"접속설치율이 {fields['speed'].text()} km/h의 최대값 1/{limit}보다 급합니다. "
                    "규칙 제21조와 과업 기준을 확인하세요.") if names else ""

        def compute():
            values = {k: _value(v.text()) for k, v in fields.items()
                      if (k not in ("speed", "second_ratio") or by_radius.isChecked())
                      and (k not in ("pivot", "second_ratio") or v.text().strip())}
            if by_radius.isChecked():
                plan = automatic(line, self.stations, **values)
                text = "    ".join(f"IP {c.ip_index}   {str(v)+'%' if v else 'NC'}"
                                   for c, v in zip(line.curves, plan.peaks))
                if plan.pivot is not None:
                    mode = "지정" if values.get("pivot") is not None else "추정"
                    text += f"    0% {mode}   {plan.pivot:.4f} m"
                    start, stop = plan.transition
                    text += f"\n전환 구간   {start:.4f} ~ {stop:.4f} m"
                    if stop > line.end_sta_m:
                        text += f"\n종점 {line.end_sta_m:.4f} m 이후에 두 번째 전 경사에 도달합니다."
                preview.setText(text)
                return plan.rows
            preview.setText("최대 편경사 직접 적용")
            return calculate(line, self.stations, **values)

        def refresh():
            if "second_ratio" in fields:
                fields["second_ratio"].setEnabled(by_radius.isChecked())
            message.clear()
            preview.clear()
            try:
                compute()
                message.setText(steep())
            except ValueError as exc:
                message.setText(str(exc))

        fields["speed"].textChanged.connect(follow_speed)
        for widget in fields.values():
            widget.textChanged.connect(refresh)
        by_radius.toggled.connect(refresh)
        refresh()

        def fill():
            try:
                rows = compute()
            except ValueError as exc:
                message.setText(str(exc))
                return
            for i, row in enumerate(rows):
                for j, v in enumerate(row[1:], 1):
                    cell = self.table.item(i, j)
                    cell.setData(Qt.UserRole, v)
                    cell.setText(f"{v:.12g}")
            self.by_radius = by_radius.isChecked()
            self.plan_inputs = {k: v.text() for k, v in fields.items() if k != "width"}
            self.error.clear()
            dlg.accept()

        buttons.accepted.connect(fill)
        buttons.rejected.connect(dlg.reject)
        dlg.exec()

    def shoulders(self):
        values = []
        for i in range(self.table.rowCount()):
            try:
                for j in (1, 2):
                    lane = _value(self.table.item(i, j).text())
                    values.append((i, j+2, min(lane, max(-4., lane-7.))))
            except ValueError:
                self.error.setText(f"{i+1}행 차로 편경사를 먼저 확인하세요.")
                return
        for i, j, value in values:
            self.table.item(i, j).setText(f"{value:.12g}")
        self.error.clear()

    def values(self):
        state = deepcopy(self.state)
        project = state.project
        if not self.active.isChecked():
            project.pop("cross_detail", None)
            return state
        if len(project["templates"]) != 1:
            raise ValueError("상세 횡단은 표준횡단 한 종류의 도로에 적용할 수 있습니다.")
        spec = project["templates"][project["template"]]
        values = {}
        for key, field in self.inputs.items():
            try:
                values[key] = _value(field.text())
            except ValueError:
                field.setFocus()
                raise ValueError(field.accessibleName()+" 숫자를 확인하세요.") from None
        spec["pavement_m"] = values.pop("pavement_m")
        for side in ("left", "right"):
            edge = spec.setdefault("edges", {}).setdefault(side, {})
            edge["slope"] = {k: values.pop(side+k) for k in ("cut_hv", "fill_hv", "max_width_m")}
        _template(spec)

        def read_cell(cell):
            original = cell.data(Qt.UserRole)
            return original if cell.text() == f"{original:.12g}" else _value(cell.text())

        rates = []
        for i, s in enumerate(self.stations):
            try:
                rates.append([s, *(read_cell(self.table.item(i, j)) for j in range(1, 5))])
            except ValueError:
                raise ValueError(f"{i+1}행 편경사 네 칸의 숫자를 확인하세요.") from None
        # 편집하지 않은 보간 측점을 새 제어점으로 고정하지 않는다.
        original = project.get("cross_detail")
        if original and not self.plan_inputs:
            previous = read_detail(original)
            controls = {row[0] for row in previous.rates}
            rates = [row for row in rates if row[0] in controls or tuple(row[1:]) != previous.at(row[0])]
        project["cross_detail"] = dict(values, rates=rates)
        if self.auto_gutter.isChecked():
            project["cross_detail"]["auto_gutter"] = True
        read_detail(project["cross_detail"])
        return state

    def accept(self):
        try:
            self.updated = self.values()
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        super().accept()
