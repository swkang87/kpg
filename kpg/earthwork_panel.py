"""횡단도 옆 토공 물량 수정. 저장 전에는 원 계산판과 도면을 바꾸지 않는다."""
from copy import deepcopy

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from designcore.road_slopes import positive
from . import mass_scope
from .design_road import _label
from .mass_adjust import apply_edits, caption, preview
from .road_navigation import StationField

# RP에서 번호를 확인한 공종만 표기한다. 발파암은 KPG 합계이며 RP 세부 공종과 구분한다.
NAMES = {"soil": "1. 토사절토", "ripping": "2. 리핑암", "subgrade": "10. 노상",
         "embankment": "11. 노체", "blasting": "발파암 합계"}


class _Area(StationField):
    cancel = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and not self.composing:
            self.cancel.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.selectAll()


class AdjustmentPanel(QWidget):
    """속성창과 주창식 연속 입력은 표시만 다르고 같은 변경 목록과 적산기를 쓴다."""
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.project = view.state.project
        self.rows = view.record["sections"]
        self.one_digit = self.project["policy"].get("soil_manual_digits") == 1
        self.changes = {}
        self.unfinished = set()
        self.i = view.index
        self.sheet = False
        self.setObjectName("soilPanel")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("""
            #soilPanel {background:#f1f5f9; border:1px solid #abc0d2;}
            #soilPanel QLabel, #soilPanel QCheckBox {color:#133049; font-size:14px;}
            #soilPanel QLabel#band {background:#c7d8f3; color:#122f56; font-weight:bold; padding:5px;}
            #soilPanel QLabel#calc {background:#e1e9f8; color:#123d71; font-size:16px; padding:4px;}
            #soilPanel QLineEdit#area[changed="true"] {color:#a33112; font-weight:bold;}
            #soilPanel QLineEdit, #soilPanel QComboBox, #soilPanel QPushButton {
                background:white; color:#143048; font-size:15px; border:1px solid #91a9ba;
                border-radius:3px; padding:5px 7px;}
            #soilPanel QComboBox QAbstractItemView {background:white; color:#143048;
                selection-background-color:#125995; selection-color:white;}
            #soilPanel QLineEdit#area {background:#fffce7; font-size:16px;}
            #soilPanel QLineEdit#area:focus, #soilPanel QLineEdit:focus {
                background:#ffefab; border:2px solid #1468b3; padding:4px 6px;}
            #soilPanel QPushButton:hover {background:#dfedf9;}
            #soilPanel QPushButton#save {background:#075793; color:white; font-weight:bold;}
            #soilPanel QPushButton:disabled, #soilPanel QPushButton#save:disabled {
                background:#dce4eb; color:#546977;}
        """)
        layout = QVBoxLayout(self)
        layout.setSpacing(7)
        self.heading = QLabel()
        self.heading.setObjectName("band")
        layout.addWidget(self.heading)
        nav = QHBoxLayout()
        self.stations = QComboBox()
        self.stations.setAccessibleName("토공량조정 측점")
        self.stations.addItems([caption(r) for r in self.rows])
        self.stations.activated.connect(self.jump)
        nav.addWidget(self.stations, 1)
        for text, step in (("이전", -1), ("다음", 1)):
            b = QPushButton(text)
            b.clicked.connect(lambda _, d=step: self.jump(self.i+d))
            nav.addWidget(b)
        layout.addLayout(nav)
        self.series = QCheckBox("한 항목만 입력   F3")
        shortcut = QShortcut(QKeySequence("F3"), self)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(self.series.toggle)
        self.series.toggled.connect(self.switch)
        layout.addWidget(self.series)
        grid = QGridLayout()
        grid.setSpacing(3)
        self.heads = [QLabel(s) for s in ("항목", "계산값", "입력값")]
        for j, w in enumerate(self.heads):
            grid.addWidget(w, 0, j)
            grid.setColumnStretch(j, 1)
        self.fields, self.calcs = {}, {}
        for j, (key, text) in enumerate(NAMES.items(), 1):
            calc = self.calcs[key] = QLabel()
            calc.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            calc.setObjectName("calc")
            field = self.fields[key] = _Area()
            field.setMinimumWidth(82)
            field.setObjectName("area")
            field.setAlignment(Qt.AlignRight)
            field.setAccessibleName(text+" 입력값 ㎡")
            field.textEdited.connect(lambda _, k=key: self.mark(k))
            field.editingFinished.connect(lambda k=key: self.finish(k))
            field.advance.connect(lambda k=key: self.advance(k))
            field.step.connect(lambda d, k=key: self.jump(self.i+d, k))
            field.cancel.connect(lambda k=key: self.escape(k))
            grid.addWidget(QLabel(text), j, 0)
            grid.addWidget(calc, j, 1)
            grid.addWidget(field, j, 2)
        layout.addLayout(grid)
        row = QHBoxLayout()
        for title, handler in (("토사 자동값 복원", self.restore), ("현재 계산  Shift+Enter", lambda: view.execute("current"))):
            b = QPushButton(title)
            b.clicked.connect(handler)
            row.addWidget(b)
        layout.addLayout(row)
        self.reading = QLabel()
        self.reading.setObjectName("band")
        layout.addWidget(self.reading)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("수동 입력 사유")
        self.reason.setAccessibleName("수동 입력 사유")
        layout.addWidget(self.reason)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(46)
        layout.addWidget(self.message)
        layout.addStretch()
        row = QHBoxLayout()
        self.save = QPushButton("사본 저장 후 계산")
        self.save.setObjectName("save")
        self.save.clicked.connect(self.store)
        self.back = QPushButton("토적표 복귀")
        self.back.clicked.connect(view.leave_adjustment)
        row.addWidget(self.back)
        row.addWidget(self.save)
        layout.addLayout(row)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    @property
    def pending(self):
        return bool(self.changes or self.unfinished)

    def mark(self, key):
        self.unfinished.add(key)
        self.save.setEnabled(True)
        self.back.setText("변경 취소")

    def begin(self, sheet):
        self.i = self.view.index
        self.sheet = sheet
        self.changes.clear()
        self.unfinished.clear()
        self.revised = self.rows
        self.total = self.view.record["summaries"][0]
        self.reason.clear()
        with QSignalBlocker(self.series):
            self.series.setChecked(False)
        self.render()
        self.focus_field("soil")

    def focus_field(self, key):
        field = self.fields[key]
        field.setFocus()
        field.selectAll()

    def switch(self, checked):
        if not self.commit():
            with QSignalBlocker(self.series):
                self.series.setChecked(not checked)
            return
        self.render()
        self.focus_field("soil")

    def render(self):
        table = self.sheet or self.series.isChecked()
        self.heading.setText("토공량조정    /    절토·성토  ㎡" if table else "속성창    /    토공 물량 수정    /    절토·성토  ㎡")
        self.heads[1].setVisible(not table)
        self.heads[2].setText("값" if table else "입력값")
        self.stations.setCurrentIndex(self.i)
        row = self.revised[self.i]
        for k, field in self.fields.items():
            self.calcs[k].setVisible(not table)
            self.calcs[k].setText(f'{row["auto_m2"][k]:g}')
            manual = row["manual_m2"].get(k)
            adopted = row["area_m2"][k]
            pending = k in self.changes.get(self.i, {})
            value = manual if table and pending and manual is not None else adopted
            if k not in self.unfinished:
                field.setText(f"{value:.2f}" if table and round(value, 2) == value else str(value))
            changed = adopted != row["auto_m2"][k]
            if field.property("changed") != changed:
                field.setProperty("changed", changed)
                field.style().unpolish(field)
                field.style().polish(field)
            mode = "한 번 계산 · 수동 유지" if k == "soil" and row.get("hold_soil") else "자동"
            field.setToolTip(f'계산 {row["auto_m2"][k]:g}  /  입력 {manual if manual is not None else mode}  /  채택 {adopted:g} ㎡')
        raw = row["manual_m2"].get("soil")
        source = "한 번 계산 · 수동 유지" if row.get("hold_soil") else "입력 자동"
        if raw is not None:
            source = f"입력 {raw}"
        self.reading.setText(f'토사 {source}    채택 {row["area_m2"]["soil"]:g} ㎡\n'
                             f'절토 {self.total["cut_m3"]:,.3f} ㎥    변경 {len(self.changes)}단면')
        self.back.setText("변경 취소" if self.pending else "토적표 복귀")
        self.save.setEnabled(self.pending)
        self.message.setStyleSheet("")
        self.message.setText(("토사 수동 1자리 · 기존값 삭제는 0" if self.one_digit else "구판 · 수동 원값 유지, 공란은 자동")
                             + "\nEnter 다음 "+("측점" if self.series.isChecked() else "공종")+"    PgUp / PgDn 측점 이동")
        self.view.show_adjusted(self.revised, self.i, bool(self.changes))

    def error(self, text):
        self.message.setStyleSheet("color:#a42815; font-weight:bold;")
        self.message.setText(text)
        return False

    def change(self, key, value):
        changes = self.changes.copy()
        patch = changes[self.i] = dict(changes.get(self.i, {}))
        original = self.rows[self.i]
        if value == original["manual_m2"].get(key) and not (key == "soil" and original.get("hold_soil")):
            patch.pop(key, None)
        else:
            patch[key] = value
        if not patch:
            changes.pop(self.i)
        # 공제까지 검산한 뒤 교체하고 측점 이동에서는 다시 적산하지 않는다.
        if changes:
            revised, total = preview(self.project, self.rows, changes)
            for i, edit in changes.items():
                if "soil" in edit:
                    revised[i].pop("hold_soil", None)
        else:
            revised, total = self.rows, self.view.record["summaries"][0]
        self.changes, self.revised, self.total = changes, revised, total
        self.unfinished.discard(key)
        self.render()

    def finish(self, key):
        if key not in self.unfinished:
            return True
        field = self.fields[key]
        if field.composing:
            return False
        text = field.text().strip()
        try:
            value = positive(float(text), "면적", zero=True) if text else None
            old = self.rows[self.i]["manual_m2"].get(key)
            if value is None and key == "soil" and self.one_digit:
                if old is not None or self.changes.get(self.i, {}).get(key) is not None or self.rows[self.i].get("hold_soil"):
                    value = 0.
        except (ValueError, ArithmeticError):
            return self.error("0 이상의 유한한 면적을 입력하세요. Esc로 이 칸만 취소합니다.")
        try:
            self.change(key, value)
        except (ValueError, ArithmeticError) as exc:
            return self.error(str(exc))
        return True

    def commit(self):
        for key in self.fields:
            if not self.finish(key):
                self.focus_field(key)
                return False
        return True

    def advance(self, key):
        if not self.commit():
            return
        if self.series.isChecked():
            self.jump(self.i+1, key)
        else:
            keys = list(self.fields)
            self.focus_field(keys[min(keys.index(key)+1, len(keys)-1)])

    def jump(self, i, key="soil"):
        if not self.commit():
            self.stations.setCurrentIndex(self.i)
            return
        if 0 <= i < len(self.rows):
            self.i = i
            self.view.search(self.view.find.text(), i)
            self.render()
        self.focus_field(key)

    def escape(self, key):
        if key in self.unfinished:
            self.unfinished.remove(key)
            self.render()
            self.focus_field(key)
        else:
            self.view.leave_adjustment()

    def restore(self):
        for key in self.fields:
            if key != "soil" and not self.finish(key):
                self.focus_field(key)
                return
        try:
            self.change("soil", None)
            self.focus_field("soil")
        except (ValueError, ArithmeticError) as exc:
            self.error(str(exc))

    def data(self):
        modes = {i: False for i, patch in self.changes.items() if "soil" in patch and self.rows[i].get("hold_soil")}
        if any(v is not None for patch in self.changes.values() for v in patch.values()):
            note = _label(self.reason.text().strip(), "수동 입력 사유")
        else:
            note = self.reason.text().strip() or "토공량조정 자동값 복원"
        data = mass_scope.set_modes(self.project, self.rows, modes) if modes else deepcopy(self.project)
        return apply_edits(data, self.rows, self.changes, note, preserve_reason=True)

    def store(self):
        if not self.commit() or not self.changes:
            return
        try:
            data = self.data()
            self.view.check_change(data)
            self.view.store_change(data)
        except (OSError, ValueError, ArithmeticError, KeyError, TypeError) as exc:
            self.error(str(exc))
            if not self.reason.text().strip():
                self.reason.setFocus()
