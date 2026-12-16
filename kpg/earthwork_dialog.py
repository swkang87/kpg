"""횡단계획의 토공 명령을 원 도로와 공종별 계산판에서 공유한다."""
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QRadioButton, QVBoxLayout)
from . import mass_scope
from .mass_adjust import caption


def commands(bar, run):
    menu = bar.addMenu("토공(&C)")
    actions = {}

    def add(group, key, title, keys=()):
        action = group.addAction(title, lambda: run(key))
        if keys:
            action.setShortcuts([QKeySequence(k) for k in keys])
            action.setAutoRepeat(False)
        actions[key] = action

    add(menu, "current", "현재횡단토공량 자동계산(&A)", ("Shift+Enter", "Shift+Return"))
    add(menu, "display", "토공량화면확인(&S)", ("Ctrl+Enter", "Ctrl+Return"))
    menu.addSeparator()
    add(menu, "edit", "토공량조정(&M)", ("Ctrl+E",))
    add(menu, "boundary", "토공경계선지정(&D)...", ("Shift+F7",))
    clear = menu.addMenu("토공경계선해제(&C)\tShift+F8")
    shortcut = QShortcut(QKeySequence("Shift+F8"), bar)
    shortcut.activated.connect(lambda: clear.popup(bar.mapToGlobal(bar.actionGeometry(menu.menuAction()).bottomLeft())))
    shortcut.setAutoRepeat(False)
    menu.menuAction().changed.connect(lambda: shortcut.setEnabled(menu.isEnabled() and menu.menuAction().isVisible()))
    add(clear, "left", "좌측(&L)")
    add(clear, "right", "우측(&R)")
    menu.addSeparator()
    add(menu, "range", "선택 구간 토사절토 자동값 복원...   (KPG)")
    add(menu, "pavement", "기존 아스콘 철거...   (KPG)")
    return menu, actions


class Options(QDialog):
    def __init__(self, view, mode):
        super().__init__(view)
        self.view, self.mode, self.data = view, mode, None
        self.rows, self.project = view.record["sections"], view.state.project
        self.i = view.index
        self.setWindowTitle({"boundary": "토공 경계선 지정", "range": "선택 구간 토사절토 자동값 복원",
                             "pavement": "기존 아스콘 철거"}[mode])
        self.setMinimumWidth(450)
        self.setStyleSheet("""
          QDialog {background:#f4f7fa;}
          QLabel,QRadioButton,QCheckBox {color:#112c40; font-size:15px;}
          QLineEdit,QComboBox,QPushButton {background:white; color:#10283b; font-size:15px;
            border:1px solid #92a6b7; border-radius:3px; padding:6px 9px; min-width:65px;}
          QLineEdit:focus {background:#fff5ce; border:1px solid #145b9a;}
          QLineEdit:disabled, QPushButton:disabled {background:#dce6ef; color:#536a7b;}
          QPushButton:default {background:#075793; color:white;}
          QComboBox QAbstractItemView {background:white; color:#10283b; selection-background-color:#075793;
            selection-color:white;}
        """)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.form = QFormLayout()
        self.form.setSpacing(12)
        layout.addLayout(self.form)
        row = self.rows[self.i]
        self.form.addRow("현재 측점", QLabel(caption(row)))
        if mode == "boundary":
            self.distance = QLineEdit("0.00")
            self.form.addRow("중심으로부터의 거리 (m)", self.distance)
            group = QHBoxLayout()
            self.sides = {}
            for k, title in (("left", "좌측(&L)"), ("right", "우측(&R)"), ("both", "양측(&B)")):
                self.sides[k] = b = QRadioButton(title)
                group.addWidget(b)
            self.sides["left"].setChecked(True)
            self.form.addRow("설치방향", group)
            ends = row.get("full_design", row["design"])
            layout.addWidget(QLabel(f"토공선 끝    좌 {-ends[0][0]:.3f} m    우 {ends[-1][0]:.3f} m"))
            self.distance.selectAll()
        else:
            self.start, self.end = QComboBox(), QComboBox()
            for title, box in (("시작 단면", self.start), ("끝 단면", self.end)):
                box.addItems([caption(r) for r in self.rows])
                box.setCurrentIndex(self.i)
                self.form.addRow(title, box)
            if mode == "pavement":
                self.clear = QCheckBox("기존 철거 공제 해제")
                self.layers = []
                for name in ("좌측 철거 폭 (m)", "우측 철거 폭 (m)", "기존 아스콘 두께 (m)"):
                    field = QLineEdit()
                    self.form.addRow(name, field)
                    self.layers.append(field)
                    self.clear.toggled.connect(field.setDisabled)
                stations = self.project.get("stations")
                strips = stations[self.i].get("removal", []) if stations else []
                if len(strips) == 1 and strips[0]["start_m"] <= 0 <= strips[0]["end_m"]:
                    s = strips[0]
                    for field, n in zip(self.layers, (-s["start_m"], s["end_m"], s["depth_m"])):
                        field.setText(str(n))
                self.form.addRow(self.clear)
                self.clear.toggled.connect(self.describe)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(50)
        layout.addWidget(self.info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("확인")
        self.ok.setDefault(True)
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.accepted.connect(self.finish)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if mode != "boundary":
            for box in (self.start, self.end):
                box.currentIndexChanged.connect(self.describe)
        self.describe()

    def describe(self):
        self.info.setStyleSheet("color:#155775")
        if self.mode == "boundary":
            self.info.setText("현재 단면의 경계만 바꿉니다. 수동 상태에서는 파일값을 유지합니다. "
                              "해제하면 원래 사면까지 계산합니다.")
            return
        a, b = self.start.currentIndex(), self.end.currentIndex()
        if a > b:
            self.info.setText("시작 단면이 끝 단면보다 뒤에 있습니다.")
            self.ok.setEnabled(False)
            return
        self.ok.setEnabled(True)
        if self.mode == "pavement":
            if self.clear.isChecked():
                self.info.setText(f"선택한 {b-a+1}단면의 철거 공제를 해제합니다. 수동값은 유지합니다.")
                return
            self.info.setText(f"선택한 {b-a+1}단면의 기존 철거 조건을 바꿉니다. 수동값은 유지합니다. "
                              "철거 전 지반에서 한 번만 공제하고 폐기물을 별도 집계합니다.")
            return
        try:
            changes, rows, total = mass_scope.restore_plan(self.project, self.rows, a, b)
            self.info.setText(f"선택 {b-a+1}단면   /   수동 토사절토 {len(changes)}건 해제\n"
                              f"절토 합계 {self.view.record['summaries'][0]['cut_m3']:.3f} → {total['cut_m3']:.3f} ㎥")
        except (ValueError, ArithmeticError) as exc:
            self.info.setText(str(exc))
            self.ok.setEnabled(False)

    def finish(self):
        try:
            if self.mode == "boundary":
                key = next(k for k, button in self.sides.items() if button.isChecked())
                try:
                    value = float(self.distance.text())
                except ValueError:
                    raise ValueError("중심에서 경계까지 양의 거리를 입력하세요.") from None
                self.data = mass_scope.boundary(self.project, self.rows, self.i, key, value)
            else:
                a, b = self.start.currentIndex(), self.end.currentIndex()
                if self.mode == "range":
                    self.data = mass_scope.restore(self.project, self.rows, a, b)
                else:
                    try:
                        strip = None if self.clear.isChecked() else tuple(float(f.text()) for f in self.layers)
                    except ValueError:
                        raise ValueError("좌우 폭과 기존 아스콘 두께를 숫자로 입력하세요.") from None
                    self.data = mass_scope.pavement(self.project, self.rows, a, b, strip)
            self.view.check_change(self.data)
            self.accept()
        except (ValueError, OSError, ArithmeticError, KeyError, TypeError) as exc:
            self.info.setStyleSheet("color:#aa311c")
            self.info.setText(str(exc))
