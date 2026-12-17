"""설계 편집기의 단면별 변경, 구간 경고와 저장한 판의 조회."""
from datetime import datetime

from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout,
                               QHBoxLayout, QHeaderView, QTableView, QVBoxLayout)

from designcore.quantity_warnings import validate_limits
from .design_forms import _Field
from .design_section import FACE, FIELDS, MODES, SIDES, boundary_controls_width, mode, standard, with_edit
from .design_tools_dialog import _Results
from .desktop_widgets import button, label


def _layout(dialog, heading, tip):
    dialog.setWindowTitle("KPG   |   " + heading)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(20, 16, 20, 16)
    box.setSpacing(12)
    box.addWidget(label(heading, "hero"))
    hint = label(tip, "muted")
    hint.setWordWrap(True)
    box.addWidget(hint)
    return box


def _table(parent):
    table = QTableView()
    model = _Results(table)
    table.setModel(model)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    parent.addWidget(table, 1)
    return table, model


def _buttons(layout, *actions):
    bar = QHBoxLayout()
    for item in actions:
        if item is None:
            bar.addStretch()
        else:
            item.setAutoDefault(False)
            bar.addWidget(item)
    layout.addLayout(bar)


class SectionDialog(QDialog):
    def __init__(self, editor, side_change=None):
        super().__init__(editor)
        self.state = editor.state
        self.row = editor.model.rows[editor.index]
        self.updated = None
        row = self.row
        self.resize(568, 560)
        caption = f'{row["station_m"]:g} m  {FACE[row["face"]]}    /    {row["template"]}'
        layout = _layout(self, "선택 단면 편집", "변경한 값만 이 단면에 적용합니다. 나머지는 표준횡단을 따릅니다.")
        layout.addWidget(label(caption, "reading"))
        modes = QHBoxLayout()
        layout.addLayout(modes)
        self.modes = {}
        self.slopes = {}
        for side, title in SIDES.items():
            modes.addWidget(label(title + " 계획"))
            box = self.modes[side] = QComboBox()
            box.setAccessibleName(title + " 횡단계획")
            for key, text in MODES.items():
                box.addItem(text, key)
            box.setCurrentIndex(box.findData(mode(row, side)))
            modes.addWidget(box, 1)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.fields = {}
        self.base = standard(self.state.project, row)
        for col, title in enumerate(("항목", "표준횡단", "선택한 단면")):
            grid.addWidget(label(title, "accent"), 0, col)
        for i, (key, title) in enumerate(FIELDS.items(), 1):
            grid.addWidget(label(title), i, 0)
            grid.addWidget(label(str(self.base[key]), "muted"), i, 1)
            value = row.get("section_edit", {}).get(key, self.base[key])
            locked = boundary_controls_width(self.state.project) and key.endswith("width_m")
            field = _Field(title, row[key] if locked else value)
            field.setEnabled(not locked)
            if locked:
                field.setToolTip("포장 경계 DXF의 반폭을 사용합니다.")
            grid.addWidget(field, i, 2)
            self.fields[key] = field
            if key != "pavement_m":
                field.textEdited.connect(lambda _, s=key.split("_")[0]: self._individual(s))
        grid.setColumnStretch(2, 1)
        grades = QGridLayout()
        layout.addLayout(grades)
        for i, title in enumerate(("측점 사면", "절토 (수평/수직)", "성토 (수평/수직)", "탐색 폭 (m)")):
            grades.addWidget(label(title, "accent"), 0, i)
        for i, (side, title) in enumerate(SIDES.items(), 1):
            slope = row.get("planning", {}).get(side, {}).get("slope")
            values = slope or {"cut_hv": 1.2, "fill_hv": 1.5, "max_width_m": 6}
            check = QCheckBox(title + " 지정")
            check.setChecked(bool(slope))
            grades.addWidget(check, i, 0)
            fields = {}
            for j, key in enumerate(("cut_hv", "fill_hv", "max_width_m"), 1):
                field = _Field(title + (" 절토비", " 성토비", " 탐색 폭")[j-1], values[key])
                grades.addWidget(field, i, j)
                fields[key] = field
            self.slopes[side] = check, fields
            check.toggled.connect(self._sync)
            self.modes[side].currentIndexChanged.connect(self._sync)
        self.info = label("횡단경사는 중심에서 바깥으로 내려가면 음수입니다.", "muted")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.reset = button("표준값 복원", "restore", self._reset)
        self.apply = button("단면 적용", "check", self._apply, "primary")
        _buttons(layout, self.reset, None, button("취소", "", self.reject), self.apply)
        if side_change:
            side, key = side_change
            self.modes[side].setCurrentIndex(self.modes[side].findData(key))
        self._sync()

    def _individual(self, side):
        box = self.modes[side]
        if box.currentData() == "range":
            box.setCurrentIndex(box.findData("station"))

    def _sync(self):
        locked = boundary_controls_width(self.state.project)
        notes = []
        for side, box in self.modes.items():
            kind = box.currentData()
            width = self.fields[side+"_width_m"]
            width.setEnabled(not locked and kind != "manual")
            check, fields = self.slopes[side]
            check.setEnabled(kind == "station")
            if kind == "manual":
                check.setChecked("slope" in self.row.get("planning", {}).get(side, {}))
            for field in fields.values():
                field.setEnabled(check.isEnabled() and check.isChecked())
            if kind == "manual":
                notes.append(SIDES[side]+" 수동 · 반폭 고정")
                if not locked:
                    key = side+"_width_m"
                    width.load(self.row.get("section_edit", {}).get(key, self.base[key]))
            elif kind == "range":
                for key in (side+"_width_m", side+"_slope_pct"):
                    if self.fields[key].isEnabled():
                        self.fields[key].load(self.base[key])
            elif check.isChecked():
                notes.append(SIDES[side]+" 사면 · 지반 교점까지 계산")
        self.info.setText((" / ".join(notes) or "구간기초는 해당 쪽의 개별 폭과 경사를 표준으로 복원합니다.")
                          + "\n현재 단면과 앞뒤 구간량이 바뀝니다. 다른 측점의 형상은 유지합니다.")

    def _reset(self):
        for side, box in self.modes.items():
            box.setCurrentIndex(box.findData("range"))
            self.slopes[side][0].setChecked(False)
        for key, field in self.fields.items():
            if field.isEnabled():
                field.load(self.base[key])

    def _apply(self):
        try:
            values = {k: f.value() for k, f in self.fields.items() if f.isEnabled()}
            plans = {}
            for side, box in self.modes.items():
                kind = box.currentData()
                if kind != "range":
                    plans[side] = dict(mode=kind)
                    check, fields = self.slopes[side]
                    if kind == "manual" and "slope" in self.row.get("planning", {}).get(side, {}):
                        plans[side]["slope"] = self.row["planning"][side]["slope"]
                    elif check.isChecked():
                        plans[side]["slope"] = {k: f.value() for k, f in fields.items()}
            self.updated = with_edit(self.state, self.row, values, planning=plans)
        except ValueError as exc:
            self.info.setText(str(exc))
            self.info.setStyleSheet("color:#ffbf70")
            return
        self.accept()


_LIMITS = {"cut_m3": "구간 절토량 (㎥)", "fill_m3": "구간 성토량 (㎥)",
           "max_gap_m": "측점 간격 (m)", "area_jump_m2": "단면적 변화 (㎡)"}


class QuantityDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.resize(820, 506)
        self.editor = editor
        self.limits = editor.limits
        self.choice = None
        layout = _layout(self, "수량 검토",
                         "입력한 값을 초과한 구간을 표시합니다. 공란은 한계 미설정입니다. "
                         "단면 누락과 계산 이상은 설정과 관계없이 검사합니다.")
        grid = QGridLayout()
        self.fields = {}
        for col, (key, title) in enumerate(_LIMITS.items()):
            field = _Field(title, self.limits.get(key, ""))
            field.setPlaceholderText("미설정")
            grid.addWidget(label(title, "muted"), 0, col)
            grid.addWidget(field, 1, col)
            self.fields[key] = field
        self.refresh = button("검사", "refresh", self._scan)
        grid.addWidget(self.refresh, 1, len(self.fields))
        layout.addLayout(grid)
        self.info = label("", "value")
        layout.addWidget(self.info)
        self.table, self.model = _table(layout)
        self.table.doubleClicked.connect(self._jump)
        self.apply = button("설정 적용", "check", self._apply, "primary")
        self.jump = button("단면으로 이동", "crosshairs-gps", self._jump)
        _buttons(layout, self.jump, None, button("취소", "", self.reject), self.apply)
        for field in self.fields.values():
            field.textChanged.connect(self._dirty)
            field.returnPressed.connect(self._scan)
        self._scan()

    def _dirty(self):
        self.jump.setEnabled(False)
        self.model.reset({}, [])
        self.info.setText("검사를 누르면 새 경고값으로 목록을 갱신합니다.")

    def _scan(self):
        try:
            limits = validate_limits({k: f.value() for k, f in self.fields.items() if f.text().strip()})
        except ValueError as exc:
            self.info.setText(str(exc))
            self.info.setStyleSheet("color:#ffc58a")
            return False
        self.limits = limits
        view = self.editor
        self.findings = view.doc.warnings(view.state, view.record, limits)
        rows = []
        for w in self.findings:
            rows.append(dict(station=view.model.data(view.model.index(w["index"], 0)),
                             kind=_LIMITS.get(w["code"], "단면 미산정" if w["code"] == "missing" else "계산 확인"),
                             issue=w["message"]))
        self.model.reset(dict(station="측점 (m)", kind="항목", issue="검토 사유"), rows)
        self.table.setColumnWidth(0, 132)
        self.table.setColumnWidth(1, 145)
        self.info.setStyleSheet("color:#ffc58a" if rows else "color:#65e1ce")
        self.info.setText(f"확인할 항목 {len(rows)}건   ·   적용 후 새 판을 저장하면 검산표에 기록됩니다.")
        self.jump.setEnabled(bool(rows))
        if rows:
            self.table.selectRow(0)
        return True

    def _apply(self):
        if self._scan():
            self.accept()

    def _jump(self):
        current = self.table.currentIndex()
        if self.jump.isEnabled() and current.isValid():
            self.choice = self.findings[current.row()]["index"]
            self.accept()


class HistoryDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.resize(888, 456)
        self.path = None
        layout = _layout(self, "저장한 판 이력",
                         "최신판부터 표시합니다. 다른 판을 복원하려면 그 판의 폴더에서 history.json을 선택하세요. "
                         "설계 원본과 변경 상태를 함께 불러와 다시 계산합니다.")
        self.table, model = _table(layout)
        entries = editor.doc.history_entries if editor.doc else []
        rows = []
        for entry in reversed(entries):
            stamp = datetime.fromisoformat(entry["saved_at"]).astimezone()
            rows.append({**entry, "time": stamp.strftime("%Y-%m-%d %H:%M"),
                         "cut_m3": entry["cut_m3"] if entry["cut_m3"] is not None else "미산정",
                         "fill_m3": entry["fill_m3"] if entry["fill_m3"] is not None else "미산정"})
        model.reset(dict(time="저장 시각", revision="판번호", cut_m3="절토 (㎥)",
                         fill_m3="성토 (㎥)", note="변경 사유"), rows)
        for i, width in enumerate((144, 222, 116, 116)):
            self.table.setColumnWidth(i, width)
        layout.addWidget(label(f"저장 이력 {len(rows)}건   ·   원본 입력과 자동 사본은 별도로 보관합니다.", "muted"))
        _buttons(layout, None, button("닫기", "", self.reject),
                 button("저장한 판 불러오기", "folder-open-outline", self._choose, "primary"))

    def _choose(self):
        path = QFileDialog.getOpenFileName(self, "저장한 설계 복원", "", "저장 이력 (history.json)")[0]
        if path:
            self.path = path
            self.accept()
