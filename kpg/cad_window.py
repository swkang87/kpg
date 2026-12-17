"""도로 설계 홈과 편집기에서 같은 독립 도면 창을 사용한다."""
from pathlib import Path

import ezdxf
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMenuBar, QMessageBox, QPushButton, QVBoxLayout)

from .cad_canvas import CadCanvas
from .cad_edit import OPERATIONS, SNAPS
from . import cad_design
from .cad_drawing import Drawing
from .road_workspace import MENU_STYLE


def choose_drawing(parent):
    path, _ = QFileDialog.getOpenFileName(parent, "도면 열기", "", "DXF 도면 (*.dxf)")
    if path:
        try:
            return Drawing(path)
        except (ezdxf.DXFError, OSError, ValueError, ArithmeticError) as exc:
            QMessageBox.warning(parent, "도면 열기", str(exc))


def add_cad_menu(menu, parent, *, editor=None):
    group = menu.addMenu("캐드파일")
    def start(open_existing):
        model = choose_drawing(parent) if open_existing else Drawing()
        if model is not None:
            dialog = CadWindow(parent, model, editor=editor)
            dialog.exec()
            dialog.deleteLater()

    new = group.addAction("새 도면", lambda: start(False))
    group.addAction("도면 열기...", lambda: start(True))
    return new


COMMANDS = {
    "line": ("선", "L"), "arc": ("호", "A"), "circle": ("원", "C"),
    "pline": ("연결선", "PL"), "distance": ("거리 계산", "DI"), "select": ("도형 선택", "SEL"),
    "erase": (OPERATIONS["erase"], "E"), "move": (OPERATIONS["move"], "M"),
    "copy": (OPERATIONS["copy"], "CO"),
    "rotate": (OPERATIONS["rotate"], "RO"), "scale": (OPERATIONS["scale"], "SC"),
}


class CadChoice(QComboBox):
    def showPopup(self):
        super().showPopup()
        # Windows 테두리가 목록 높이에 포함되어 마지막 줄이 잘리는 경우를 보정한다.
        if 0 < self.count() <= self.maxVisibleItems():
            view = self.view()
            popup = view.window()
            bottom = view.visualRect(self.model().index(self.count()-1, 0)).bottom()+1
            extra = bottom-view.viewport().height()
            if extra > 0:
                available = popup.screen().availableGeometry()
                popup.resize(popup.width(), min(available.height(), popup.height()+extra))
                if popup.geometry().bottom() > available.bottom():
                    popup.move(popup.x(), available.bottom()-popup.height()+1)


class CadWindow(QDialog):
    def __init__(self, parent=None, model=None, *, editor=None):
        super().__init__(parent)
        self.editor = editor
        self.resize(1260, 790)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setStyleSheet("""
            QDialog {background:#e5edf5;}
            QLabel {color:#102840; font-size:15px; padding:3px;}
            QPushButton {background:#fff;color:#102840;border:1px solid #96aabd;
                         padding:5px 10px;font-size:14px;border-radius:2px;}
            QPushButton:hover, QPushButton:checked {background:#0965a3;color:#fff;}
            QLineEdit {background:white;color:#102840;border:1px solid #3982b3;
                       font-size:16px;padding:4px;}
            QComboBox, QComboBox QAbstractItemView {color:#102840;background:white;
                        font-size:14px;selection-background-color:#146395;selection-color:white;}
            QComboBox {padding:4px;border:1px solid #96aabd;combobox-popup:0;}
            QComboBox QAbstractItemView {padding:0px;border:1px solid #7893ad;}
            QComboBox QAbstractItemView::item {height:27px;padding:0px 4px;}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(3, 2, 3, 2)
        outer.setSpacing(3)
        self.menu = menu = QMenuBar(self)
        menu.setStyleSheet(MENU_STYLE)
        outer.addWidget(menu)
        self.view = v = CadCanvas(self)
        files = menu.addMenu("파일(&F)")
        files.addAction("새 도면", lambda: self.switch(Drawing())).setShortcut("Ctrl+N")
        files.addAction("도면 열기...", lambda: self.switch(choose_drawing(self))).setShortcut("Ctrl+O")
        files.addAction("DXF 출력...   새 이름으로 저장", self.save).setShortcut("Ctrl+S")
        files.addSeparator()
        files.addAction("도면 닫기", self.reject).setShortcut("Ctrl+F4")
        view = menu.addMenu("보기(&V)")
        view.addAction("전체 보기", v.fit).setShortcut("Home")
        draw = menu.addMenu("벡터제도")
        edit = menu.addMenu("벡터수정")
        edit.addAction("실행 취소", self.undo).setShortcut("Ctrl+Z")
        edit.addAction("명령 복구", lambda: self.undo(True)).setShortcut("Ctrl+Y")
        bar = QHBoxLayout()
        bar.setSpacing(3)
        outer.addLayout(bar)
        self.tool(bar, "열기", lambda: self.switch(choose_drawing(self)))
        self.tool(bar, "DXF 출력", self.save)
        self.tool(bar, "전체 보기", v.fit)
        for cmd, (label, key) in COMMANDS.items():
            group = edit if cmd in OPERATIONS or cmd == "select" else view if cmd == "distance" else draw
            action = group.addAction(f"{label}   {key}", lambda checked=False, c=cmd: v.start(c))
            self.tool(bar, label.removeprefix("도형 ") if cmd in OPERATIONS else label, action.trigger)
        self.tool(bar, "취소", v.cancel)
        bar.addStretch()
        self.tool(bar, "닫기", self.reject)
        aux = menu.addMenu("벡터제도보조")
        aux.addAction("도면층 설정...", self.new_layer)
        osnap = aux.addMenu("도형특징점 선택")
        options = QHBoxLayout()
        outer.addLayout(options)
        options.addWidget(QLabel("도면층"))
        self.layers = CadChoice()
        self.layers.setMinimumWidth(150)
        self.layers.setMaximumWidth(220)
        self.layers.currentTextChanged.connect(self.set_layer)
        options.addWidget(self.layers)
        self.tool(options, "새 도면층", self.new_layer)
        options.addSpacing(12)
        options.addWidget(QLabel("도형특징점"))
        self.snaps = CadChoice()
        self.snaps.addItems(SNAPS)
        self.snaps.currentTextChanged.connect(self.set_snap)
        options.addWidget(self.snaps)
        for mode in SNAPS:
            osnap.addAction(mode, lambda checked=False, m=mode: self.snaps.setCurrentText(m))
        self.ortho = self.tool(options, "직각 이동  F8", self.set_ortho)
        self.ortho.setCheckable(True)
        aux.addAction("커서 직각이동", self.ortho.click).setShortcut("F8")
        options.addStretch()
        self.tool(options, "실행 취소", self.undo)
        self.tool(options, "명령 복구", lambda: self.undo(True))
        if editor is not None:
            self.connection(outer)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("background:#fff1cf;color:#863408;")
        outer.addWidget(self.notice)
        outer.addWidget(v, 1)
        self.hint = QLabel()
        self.hint.setStyleSheet("background:white;color:#004f88;font-weight:bold;")
        outer.addWidget(self.hint)
        row = QHBoxLayout()
        row.addWidget(QLabel("명령"))
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("명령 또는 X,Y   ·   상대좌표 @X,Y   ·   Enter 완료   ·   Esc 취소")
        row.addWidget(self.entry, 1)
        self.status = QLabel()
        row.addWidget(self.status)
        self.xy = QLabel()
        self.xy.setMinimumWidth(246)
        row.addWidget(self.xy)
        outer.addLayout(row)
        self.entry.returnPressed.connect(self.submit)
        v.typed.connect(self.type_text)
        escape = QShortcut("Esc", self.entry, context=Qt.WidgetShortcut)
        escape.activated.connect(self.cancel)
        v.message.connect(self.hint.setText)
        v.coords.connect(self.xy.setText)
        v.changed.connect(self.refresh)
        self.switch(model or Drawing())

    def connection(self, outer):
        menu = self.menu.addMenu("설계 연결")
        row = QHBoxLayout()
        outer.addLayout(row)
        self.road = QLabel()
        self.road.setTextFormat(Qt.PlainText)
        self.road.setMinimumWidth(0)
        self.road.setStyleSheet("color:#074b78;font-weight:bold;")
        row.addWidget(self.road, 1)
        self.domain = CadChoice()
        for kind, (title, axes) in cad_design.SPACES.items():
            self.domain.addItem(f"{title}   ·   {axes} (m)", kind)
        row.addWidget(self.domain)
        for label, action in (("설계 → 새 도면", self.from_design), ("선택선 → 설계 검토", self.to_design)):
            self.tool(row, label, action)
            menu.addAction(label, action)
        try:
            current = cad_design.current(self.editor)
            self.road.setText(cad_design.target(self.editor.state, current))
        except ValueError as exc:
            self.road.setText(str(exc))
        self.road.setToolTip(self.road.text())

    def from_design(self):
        try:
            row = cad_design.current(self.editor)
            self.switch(cad_design.extract(self.editor.state, row, self.domain.currentData()))
        except (ValueError, OSError, ArithmeticError) as exc:
            self.hint.setText(str(exc))

    def to_design(self):
        v, editor = self.view, self.editor
        if v.command not in ("", "select") or v.pending or v.corner is not None or self.entry.text():
            self.hint.setText("현재 명령을 완료한 뒤 반영할 선을 선택하세요.")
            return
        try:
            version, key = editor.version, editor.selected_key
            change, summary = cad_design.preview(editor, self.domain.currentData(), v.model, v.selected)
            if not self.confirm(summary):
                self.hint.setText("설계 반영 취소   ·   도면과 설계 유지")
                return
            cad_design.current(editor)
            if version != editor.version or key != editor.selected_key:
                raise ValueError("대상 설계가 변경됐습니다. 다시 확인하세요.")
            editor._change(change)
            v.cancel()
            self.hint.setText("설계에 반영했습니다. 도면을 닫고 설계에서 결과를 확인한 뒤 새 판으로 저장하세요.")
        except (ValueError, OSError, ArithmeticError) as exc:
            self.hint.setText(str(exc))

    def confirm(self, summary):
        box = QMessageBox(QMessageBox.Question, "선택선 설계 반영 검토", "", parent=self)
        box.setTextFormat(Qt.PlainText)
        box.setText(summary)
        yes = box.addButton("설계에 적용", QMessageBox.AcceptRole)
        no = box.addButton("취소", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    @staticmethod
    def tool(bar, label, slot):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        bar.addWidget(button)
        return button

    def set_snap(self, mode):
        self.view.snap = mode
        self.view.setFocus()
        self.view.update()

    def set_ortho(self, checked):
        self.view.ortho = checked
        self.view.setFocus()
        self.view.update()

    def set_layer(self, name):
        self.view.layer = name
        self.view.setFocus()
        self.refresh()

    def list_layers(self):
        model = self.view.model
        self.layers.blockSignals(True)
        self.layers.clear()
        for name in model.layers:
            self.layers.addItem(name)
            if name in model.locked:
                item = self.layers.model().item(self.layers.count()-1)
                item.setEnabled(False)
                item.setToolTip("숨김" if name in model.hidden else "잠금")
        if self.view.layer not in model.layers or self.view.layer in model.locked:
            self.view.layer = next((n for n in model.layers if n not in model.locked), "0")
        self.layers.setCurrentText(self.view.layer)
        self.layers.blockSignals(False)

    def new_layer(self):
        name, ok = QInputDialog.getText(self, "도면층 설정", "새 도면층 이름")
        if not ok:
            return
        color, ok = QInputDialog.getInt(self, "도형 색상", "색 번호  1 빨강, 2 노랑, 3 초록, 4 하늘, 7 흰색", 7, 1, 255)
        if not ok:
            return
        try:
            self.view.model.add_layer(name, color)
        except ValueError as exc:
            self.hint.setText(str(exc))
            return
        self.view.layer = name.strip()
        self.list_layers()
        self.refresh()

    def type_text(self, text):
        if text:
            self.entry.setFocus()
            self.entry.insert(text)
        else:
            self.submit()

    def submit(self):
        v = self.view
        cmd = self.entry.text().strip().upper()
        self.entry.clear()
        v.setFocus()
        try:
            if not v.command and not v.method and v.corner is None:
                for name, (label, alias) in COMMANDS.items():
                    if cmd in (alias, name.upper(), label, "DIST" if name == "distance" else name.upper()):
                        v.start(name)
                        return
                if cmd in ("Z", "ZOOM"):
                    v.fit()
                    return
                if cmd in ("U", "UNDO", "REDO"):
                    self.undo(cmd == "REDO")
                    return
            v.submit(cmd)
        except (ValueError, ArithmeticError) as exc:
            self.hint.setText(str(exc))

    def cancel(self):
        self.entry.clear()
        self.view.cancel()
        self.view.setFocus()

    def undo(self, redo=False):
        self.cancel()
        self.view.model.undo(redo)
        self.list_layers()
        self.refresh()
        self.hint.setText("명령 복구" if redo else "실행 취소")

    def switch(self, drawing):
        if drawing is None or (self.view.model is not None and not self.leave()):
            return
        self.entry.clear()
        self.path = drawing.source
        self.view.load(drawing)
        self.list_layers()
        self.view.setFocus()
        self.hint.setText("명령 대기   ·   휠 확대/축소   ·   휠 버튼 이동   ·   도형 선택 또는 작도 명령")
        self.notice.setVisible(bool(drawing.issues) or not drawing.units)
        self.notice.setText(("읽기 전용   ·   표시 또는 보존 미지원   " + ", ".join(drawing.issues[:6]))
                            if drawing.issues else "단위 미지정   ·   CAD에서 열 때 단위가 달라질 수 있습니다. 실거리를 확인하세요.")
        self.notice.setToolTip("\n".join(drawing.issues))
        self.refresh()
        QTimer.singleShot(0, self.view.fit)

    def refresh(self):
        v = self.view
        d = v.model
        name = self.path.name if self.path else "새 도면"
        self.setWindowTitle(f"KPG 캐드  -  {name}" + (" *" if d.dirty else ""))
        self.status.setText(f"모델  |  {d.unit}  |  도면층 {v.layer}  |  도형 {len(d.objects)}  선택 {len(v.selected)}")
        v.update()

    def save(self):
        if self.view.model.issues:
            self.hint.setText("읽기 전용 도면입니다. 미지원 객체를 확인하세요.")
            return False
        if self.view.points:
            self.hint.setText("Enter로 작도를 완료하거나 Esc로 취소한 후 저장하세요.")
            return False
        path, _ = QFileDialog.getSaveFileName(self, "DXF 출력 · 새 이름으로 저장", "", "DXF 도면 (*.dxf)",
                                              options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        try:
            self.path = self.view.model.save_copy(path if Path(path).suffix else path+".dxf")
        except (ezdxf.DXFError, OSError, ValueError, ArithmeticError) as exc:
            QMessageBox.warning(self, "DXF 출력 보류", str(exc))
            return False
        self.refresh()
        self.hint.setText(f"사본 저장 완료   {self.path.name}")
        return True

    def leave(self):
        d = self.view.model
        if not d.dirty and not self.view.points:
            return True
        reply = QMessageBox.question(self, "도면 전환", "현재 도면의 변경을 새 DXF로 저장하시겠습니까?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                                     QMessageBox.Cancel)
        return reply == QMessageBox.Discard or (reply == QMessageBox.Save and self.save())

    def reject(self):
        if self.view.command or self.view.corner is not None or self.view.selected or self.entry.text():
            self.cancel()
        elif self.leave():
            super().reject()
