"""도로 주창의 메뉴와 지반 측점. 원 설계와 공종별 판의 작업을 혼동하지 않는다."""
from copy import deepcopy
from math import isfinite
import re

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, Qt, QSignalBlocker
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QLineEdit,
                               QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QRadioButton, QStyledItemDelegate,
                               QMenuBar, QMessageBox, QPushButton, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from .desktop_widgets import label
from .design_section import MODES, SIDES, boundary_controls_width, mode
from .ground_levels import SCOPES, change_level

MENU_STYLE = """
QMenuBar, QMenu {background:#f6f8fb; color:#112638; font-size:15px; border:1px solid #afbecb;}
QMenuBar::item {padding:5px 10px; background:transparent;}
QMenu::item {padding:7px 28px 7px 16px;}
QMenu::separator {background:#bccbd8;}
QMenuBar::item:selected, QMenu::item:selected {background:#095b99; color:white;}
QMenu::item:disabled, QMenuBar::item:disabled {color:#6b7b89;}
"""
PAPER = """
QTableView, QTableWidget {background:white; color:#112638; gridline-color:#b9c8d5;
    font-size:15px; alternate-background-color:#eef5fb; border:1px solid #99adbe;
    selection-background-color:#075c9e; selection-color:white;}
QHeaderView, QTableCornerButton::section {background:#e2ebf3;}
QHeaderView::section {background:#dae5f0; color:#142f46; font-size:14px; font-weight:bold;
    padding:4px; border:0; border-right:1px solid #aebecd; border-bottom:1px solid #aebecd;}
QTableView::item:selected {background:#075c9e; color:white;}
QTableView QLineEdit, QTableWidget QComboBox {background:#fff4cc; color:#121e2e;
    selection-background-color:#145a91; selection-color:white; font-size:15px;
    border:2px solid #1666a7; padding:0px; min-height:0px;}
"""


def level(value):
    return "미확인" if value is None else f"{value:.3f}"


class GroundRows(QAbstractTableModel):
    headers = ("누가거리 (m)", "지반고 (m)", "출처", "구분", "단면")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.extra = set()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, index, orientation, role):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[index]

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 1:
            row = self.rows[index.row()]
            if (not row.get("issue") and row.get("ground_z_m") is not None
                    and (row.get("ground_level") or not row.get("feature_ids"))):
                flags |= Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        row = self.rows[index.row()]
        entry = row.get("ground_level")
        if role == Qt.EditRole and index.column() == 1:
            return level(row.get("ground_z_m"))
        if role == Qt.ToolTipRole and entry:
            return (f'직접 입력 · {SCOPES[entry["scope"]]} / 원지형 {level(entry["terrain_z_m"])} m'
                    f' / 좌우 이동 {entry["side_shift_m"]:+.3f} m')
        if role == Qt.DisplayRole:
            s = row["station_m"]
            source = ("횡단" if entry and entry["scope"] == "cross" else "직접" if entry else "보완" if row.get("feature_ids")
                      else "지형" if row.get("ground_z_m") is not None else "결측")
            return (level(s), level(row.get("ground_z_m")),
                    source,
                    "추가" if s in self.extra else row["kind"].replace("점|정규", "점"),
                    {"single": "일반", "before": "직전", "after": "직후"}[row["face"]])[index.column()]


class LevelDelegate(QStyledItemDelegate):
    """한 칸 입력을 닫고 나서 적용 범위를 묻는다. Esc는 입력을 버린다."""
    def createEditor(self, parent, option, index):
        field = QLineEdit(parent)
        field.setAccessibleName("직접 입력 지반고 (m)")
        field.setAlignment(Qt.AlignCenter)
        field.setMaxLength(32)
        return field

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            obj.advance = True
        return super().eventFilter(obj, event)

    def setModelData(self, field, model, index):
        if index.isValid() and not hasattr(field, "submission"):
            field.submission = (index.row(), field.text().strip(), getattr(field, "advance", False))


class GroundInput(QDialog):
    """현황 메뉴와 종단 표에서 같은 변경안과 경고를 보여 준다."""
    def __init__(self, editor, regenerate):
        super().__init__(editor)
        self.ed = editor
        self.setWindowTitle("자동 종횡단 입력")
        self.resize(615, 374)
        self.setStyleSheet("""
            QDialog {background:#f4f7fa;}
            QLabel, QRadioButton {color:#112638; font-size:15px; padding:3px;}
            QRadioButton:checked {font-weight:bold; color:#064d86;}
            QLineEdit, QPlainTextEdit {color:#112638; background:white; font-size:15px;
                border:1px solid #9aafc1; padding:5px;}
            QLineEdit:disabled {background:#e5eaf0; color:#43576c;}
            QPushButton {background:white; color:#12344c; padding:6px 16px; border:1px solid #8cabbf;}
            QPushButton:enabled#applyGround {background:#075c9e; color:white;}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 18, 16)
        box.addWidget(QLabel("종단지반고 및 측점 생성 기준"))
        bar = QHBoxLayout()
        self.chain = QRadioButton("정체인 간격으로 읽기 (현재 측점 교체)")
        self.height_only = QRadioButton("지반고만 다시 읽기")
        self.chain.setEnabled("stations" not in editor.state.project)
        self.chain.setChecked(regenerate and self.chain.isEnabled())
        self.height_only.setChecked(not self.chain.isChecked())
        self.interval = QLineEdit()
        self.interval.setAccessibleName("정체인 간격 (m)")
        self.interval.setMaximumWidth(94)
        axis = editor.state.alignment
        self.interval.setText(str(axis["station_interval_m"] if axis else editor.doc.interval))
        bar.addWidget(self.chain)
        bar.addStretch()
        bar.addWidget(QLabel("정체인 간격"))
        bar.addWidget(self.interval)
        bar.addWidget(QLabel("m"))
        box.addLayout(bar)
        box.addWidget(self.height_only)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setAccessibleName("적용 전에 확인할 변경 내용")
        box.addWidget(self.summary)
        box.addWidget(QLabel("저장판은 유지됩니다. 적용 후 새 판 저장으로 결과를 보관하세요."))
        buttons = QDialogButtonBox()
        self.apply = buttons.addButton("편집판에 적용", QDialogButtonBox.AcceptRole)
        self.apply.setObjectName("applyGround")
        self.apply.setAutoDefault(False)
        buttons.addButton("취소", QDialogButtonBox.RejectRole).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.chain.toggled.connect(self.preview)
        self.interval.textChanged.connect(self.preview)
        self.preview()

    def preview(self):
        from .ground_update import plan_update
        ed = self.ed
        regen = self.chain.isChecked()
        self.interval.setEnabled(regen and ed.state.alignment is not None)
        self.updated = None
        try:
            step = ed.doc.interval
            if self.interval.isEnabled():
                try:
                    step = float(self.interval.text())
                except ValueError:
                    raise ValueError("정체인 간격을 m 단위로 입력하세요.") from None
            self.updated, text = plan_update(ed.state, ed.model.rows, ed.doc.line, step, regenerate=regen)
        except ValueError as exc:
            text = "적용 보류   " + str(exc)
        self.apply.setEnabled(self.updated is not None)
        self.summary.setPlainText(text)



class GroundPage(QWidget):
    def __init__(self):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(7, 6, 7, 6)
        body.setSpacing(4)
        bar = QHBoxLayout()
        self.distance = QLineEdit()
        self.distance.setPlaceholderText("누가거리 (m)")
        self.distance.setAccessibleName("추가 측점 누가거리 (m)")
        self.distance.setObjectName("fieldValue")
        self.add = QPushButton("측점 추가")
        self.remove = QPushButton("추가점 삭제")
        bar.addWidget(self.distance, 1)
        bar.addWidget(self.add)
        bar.addWidget(self.remove)
        body.addLayout(bar)
        self.table = QTableView()
        self.table.setAccessibleName("종단 지반고와 측점")
        self.data = GroundRows(self.table)
        self.table.setModel(self.data)
        delegate = LevelDelegate(self.table)
        self.table.setItemDelegateForColumn(1, delegate)
        # 먼저 표의 편집기를 닫아야 범위 창으로 초점이 옮겨갈 때 재적용되지 않는다.
        delegate.closeEditor.connect(self.finish_height)
        self.table.setEditTriggers(QAbstractItemView.EditKeyPressed | QAbstractItemView.AnyKeyPressed)
        self.table.clicked.connect(self.edit_height)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(27)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        for i in (0, 1):
            header.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        header.setMinimumSectionSize(61)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setMinimumHeight(102)
        self.table.setStyleSheet(PAPER)
        body.addWidget(self.table, 1)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        body.addWidget(self.hint)
        footer = QHBoxLayout()
        self.refresh = QPushButton("지반고만 다시 읽기")
        self.restore = QPushButton("지형값 복원")
        self.restore.setToolTip("현재 측점의 직접 입력과 좌우 이동을 해제합니다.")
        self.reset = QPushButton("정체인 재생성...")
        footer.addWidget(self.refresh)
        footer.addWidget(self.restore)
        body.addLayout(footer)
        # 좁은 측점 표에서도 세 명령이 잘리지 않도록 재생성을 분리한다.
        body.addWidget(self.reset)
        self.next_cell = None

    def connect_editor(self, editor):
        self.editor = editor
        self.distance.returnPressed.connect(self.add.click)
        self.add.clicked.connect(self.insert)
        self.remove.clicked.connect(self.discard)
        self.reset.clicked.connect(lambda: self.read_ground(True))
        self.refresh.clicked.connect(lambda: self.read_ground(False))
        self.restore.clicked.connect(self.restore_height)
        self.table.selectionModel().currentRowChanged.connect(self.selected)

    def edit_height(self, index):
        if index.column() == 1 and self.table.state() != QAbstractItemView.EditingState:
            if index.flags() & Qt.ItemIsEditable:
                self.table.edit(index)
            else:
                self.hint.setText("보완 지반과 미산정 단면은 직접 입력할 수 없습니다.")

    def finish_height(self, field, hint):
        if getattr(field, "submission", None):
            args, field.submission = field.submission, None
            self.submit(*args)

    def choose_scope(self, row, height):
        dialog = QDialog(self)
        dialog.setWindowTitle("지반고 변경")
        dialog.setStyleSheet("""
            QDialog {background:#f4f7fa;}
            QLabel, QRadioButton {color:#112638; font-size:15px; padding:5px;}
            QRadioButton:checked {font-weight:bold; color:#064d86;}
            QPushButton {background:white; color:#12344c; padding:7px 20px; border:1px solid #8cabbf;}
            QPushButton:default {background:#075c9e; color:white;}
        """)
        body = QVBoxLayout(dialog)
        body.setContentsMargins(20, 15, 20, 18)
        body.addWidget(QLabel(f'{row["station_m"]:g} m 지반고    {level(row["ground_z_m"])} → {level(height)} m'))
        center = QRadioButton("중심선 지반고만 변경")
        section = QRadioButton("중심선 지반고에 따라 횡단지반고 변경")
        section.setChecked(True)
        body.addWidget(center)
        body.addWidget(section)
        effect = QLabel()

        def explain():
            change = height - row["ground_z_m"]
            side = f"좌우 지반도 {change:+.3f} m 이동합니다." if section.isChecked() else "좌우 지반점은 유지합니다."
            effect.setText(side + "\n계획고는 유지하고 수량을 다시 계산합니다.")
        section.toggled.connect(explain)
        explain()
        body.addWidget(effect)
        buttons = QDialogButtonBox()
        buttons.addButton("확인", QDialogButtonBox.AcceptRole).setDefault(True)
        buttons.addButton("취소", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        body.addWidget(buttons)
        try:
            if dialog.exec() == QDialog.Accepted:
                return "section" if section.isChecked() else "center"
        finally:
            dialog.deleteLater()

    def submit(self, index, text, advance):
        rows, ed = self.data.rows, self.editor
        if not 0 <= index < len(rows) or not self.isEnabled():
            return
        row = rows[index]
        try:
            if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]{0,3})?|\.[0-9]{1,3})", text):
                raise ValueError
            height = float(text)
        except ValueError:
            self.hint.setText("입력하지 않았습니다. 지반고는 m 단위로 소수 셋째 자리까지 입력하세요.")
            return
        target = min(index + int(advance), len(rows)-1)
        if level(height) == level(row["ground_z_m"]):
            if advance:
                self.table.setCurrentIndex(self.data.index(target, 0))
            return
        scope = self.choose_scope(row, height)
        if not scope:
            return
        selected = rows[target]
        ed.selected_key = None, selected["station_m"], selected["face"]
        self.next_cell = 0 if advance else 1
        ed._change(change_level(ed.state, row, height, scope))

    def restore_height(self):
        ed = self.editor
        row = self.data.rows[ed.index]
        entry = row["ground_level"]
        if QMessageBox.question(self, "지형값 복원",
                f'{row["station_m"]:g} m의 중심과 좌우 직접 입력을 모두 해제합니다.\n'
                f'중심 지반고   {level(row["ground_z_m"])} → {level(entry["terrain_z_m"])} m',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            ed._change(change_level(ed.state, row))

    def selected(self, current, previous):
        if current.isValid() and current.row() != self.editor.index:
            self.editor.select(current.row())

    def fill(self, rows, project):
        self.data.beginResetModel()
        self.data.rows = rows
        self.data.extra = set(project.get("additional_stations_m", []))
        self.data.endResetModel()
        self.default_hint = ("고정 측점 목록입니다. 추가·재생성을 지원하지 않습니다." if "stations" in project
                             else "지반고 칸을 눌러 입력하세요. Enter 적용 · Esc 취소")
        self.hint.setText(self.default_hint)

    def update_actions(self, enabled):
        ed = self.editor
        self.setEnabled(enabled)
        allow = enabled and "stations" not in ed.state.project
        self.distance.setEnabled(allow)
        self.add.setEnabled(allow)
        self.reset.setEnabled(allow)
        self.remove.setEnabled(allow and ed.selected_key is not None and ed.selected_key[1] in self.data.extra)
        self.restore.setEnabled(False)
        if enabled and 0 <= ed.index < len(self.data.rows):
            entry = self.data.rows[ed.index].get("ground_level")
            self.restore.setEnabled(bool(entry))
            if self.table.currentIndex().row() != ed.index or self.next_cell is not None:
                self.table.setCurrentIndex(self.data.index(ed.index, self.next_cell or 0))
                if self.next_cell is not None:
                    self.next_cell = None
                    self.table.setFocus()
            self.hint.setText(self.data.index(ed.index, 1).data(Qt.ToolTipRole) if entry else self.default_hint)

    def insert(self):
        ed = self.editor
        try:
            s = float(self.distance.text().strip())
        except ValueError:
            s = None
        rows = self.data.rows
        if s is None or not isfinite(s) or not rows[0]["station_m"] < s < rows[-1]["station_m"]:
            self.hint.setText("시점과 종점 사이의 누가거리를 m 단위로 입력하세요.")
            return
        if any(level(s) == level(row["station_m"]) for row in rows):
            self.hint.setText("같은 누가거리로 표시되는 측점이 있습니다. 소수 셋째 자리까지 확인하세요.")
            return
        state = deepcopy(ed.state)
        state.project["additional_stations_m"] = sorted(self.data.extra | {s})
        ed.selected_key = (None, s, "single")
        self.distance.clear()
        ed._change(state)

    def read_ground(self, regenerate):
        ed = self.editor
        ed._commit_focus()
        if not self.isEnabled() or not ed.record:
            return
        dialog = GroundInput(ed, regenerate)
        try:
            if dialog.exec() == QDialog.Accepted and dialog.updated is not None:
                if dialog.updated == ed.state:
                    ed._queue()
                else:
                    ed._change(dialog.updated)
        finally:
            dialog.deleteLater()

    def discard(self):
        ed = self.editor
        points = {ed.selected_key[1]}
        data = ed.state.project
        for key in ("changes", "overrides", "section_edits", "removal_by_station", "ground_levels",
                    "section_lines"):
            if any(row["station_m"] in points for row in data.get(key, [])):
                self.hint.setText("지반고·단면·보조선 또는 철거 입력이 연결된 추가점이 있어 삭제를 중단했습니다.")
                return
        if QMessageBox.question(self, "추가점 삭제",
                f"추가 측점 {ed.selected_key[1]:.3f} m의 지정을 해제합니다.\n"
                "정체인과 설계 경계점은 유지됩니다. 기존 저장판은 바뀌지 않습니다. 계속하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        state = deepcopy(ed.state)
        keep = self.data.extra - points
        if keep:
            state.project["additional_stations_m"] = sorted(keep)
        else:
            state.project.pop("additional_stations_m")
        ed._change(state)

class RoadBar(QWidget):
    """같은 버튼과 편집 상태를 상단 메뉴, 측점 이동 및 화면 전환에서 공유한다."""
    def __init__(self, editor):
        super().__init__()
        self.ed = editor
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.menu = menu = QMenuBar(self)
        menu.setStyleSheet(MENU_STYLE)
        outer.addWidget(menu)
        self.links = []

        def link(group, name, button, slot=None):
            action = group.addAction(name, slot or button.click)
            self.links.append((action, button))

        self.project = project = menu.addMenu("프로젝트(&F)")
        self.switch = project.addAction("횡단/캐드메뉴전환(&C)", self.show_cad)
        self.line_edit = menu.addMenu("횡단선편집(&A)")
        self.plan_only = self.line_edit.addAction("계획선만 수정(&P)", lambda: self.start_cad("width"))
        self.plan_only.setShortcut("Ctrl+Shift+F3")
        self.line_edit.addAction("사용자요소만 수정(&U)", self.show_cad).setShortcut("Ctrl+F2")
        project.addAction("저장판 열기...", self.choose_folder)
        link(project, "설계 입력 열기...", editor.open)
        link(project, "새 판 저장", editor.save)
        link(project, "판 이력", editor.history_button)
        link(project, "저장 폴더", editor.explore)
        project.addSeparator()
        project.addAction("닫기", editor.reject)
        from .cad_window import add_cad_menu
        add_cad_menu(menu, editor, editor=editor)
        terrain = menu.addMenu("현황(&E)")
        self.reload_ground = terrain.addAction("자동종횡단 입력(&G)", self.read_ground)
        link(terrain, "지반선 확인...", editor.ground_button)
        basic = menu.addMenu("기본자료(&B)")
        basic.addAction("표준횡단", lambda: self.show_view(2))
        from .road_plot_dialog import show_drawing
        plan = menu.addMenu("평면(&P)")
        plan.addAction("선형계획(&P)", lambda: self.show_view(0))
        link(plan, "선형도(&A)", editor.book, lambda: show_drawing(editor, "선형도"))
        profile = menu.addMenu("종단(&R)")
        profile.addAction("지반고/측점(&G)", lambda: self.show_view(4))
        profile.addAction("선형계획(&V)", lambda: self.show_view(1))
        link(profile, "종단면도(&D)", editor.book, lambda: show_drawing(editor, "종단면도"))
        banking = menu.addMenu("편경사/확폭(&S)")
        self.detail = banking.addAction("편경사 계획 · 포장/측구/사면...", self.edit_detail)
        self.cross = cross = menu.addMenu("횡단(&C)")
        base = cross.addMenu("기본자료입력(&B)")
        self.cross_ground = base.addAction("횡단지반고입력(&G)", self.edit_ground)
        base.addSeparator()
        base.addAction("횡단계획기초자료(&B)   구간별 표준횡단", lambda: self.show_view(3))
        planning = cross.addMenu("횡단계획(&C)")
        planning.addAction("횡단계획/토공량계산(&D)", lambda: self.show_view(2))
        link(planning, "횡단토공량계산(&D)", editor.mass_button, lambda: editor.open_mass(command="all"))
        self.station_info = planning.addAction("측점정보 보기(&V)", self.show_station_info)
        planning.addSeparator()
        link(planning, "단면 편집...", editor.section_button)
        link(cross.addMenu("토공량조정/계산(&E)"), "토공량조정(&A)...", editor.mass_button,
             lambda: editor.open_mass(command="sheet"))
        drawings = cross.addMenu("계산서/도면(&R)")
        link(drawings, "토공량계산서(&M)", editor.mass_button, lambda: editor.open_mass(command="forms"))
        drawings.addSeparator()
        link(drawings, "횡단면도(&C)", editor.book, lambda: show_drawing(editor, "횡단면도"))
        link(drawings, "계획평면출력(&P)", editor.book, lambda: show_drawing(editor, "계획평면도"))
        drawings.addSeparator()
        link(drawings, "도로 설계도서...", editor.book, lambda: editor.open_book(sections=True))
        link(drawings, "토적표 열기...", editor.ledger_button)
        link(drawings, "DXF 열기...", editor.drawing)
        from .earthwork_dialog import commands
        self.earth_menu, self.earth_actions = commands(menu, lambda key: editor.open_mass(command=key))
        self.paving = menu.addMenu("도로폭/포장(&P)")
        self.adjust = self.paving.addAction("도로폭 조정(&W)", self.adjust_width)
        self.paving.addAction(self.detail)
        self.adjust.setShortcut("Ctrl+W")
        analysis = menu.addMenu("설계분석/규칙참조(&A)")
        link(analysis, "기준 검토...", editor.review_button)
        link(analysis, "수량 검토...", editor.warning_button)
        window = menu.addMenu("창(&W)")
        window.addAction("이전 횡단", editor.prev.click)
        window.addAction("다음 횡단", editor.next.click)
        self.cad_menu = cad = QMenuBar(self)
        cad.setStyleSheet(MENU_STYLE)
        outer.addWidget(cad)
        cad.hide()
        files = cad.addMenu("파일(&F)")
        files.addAction("도로/캐드메뉴전환(&C)", self.return_to_road)
        link(files, "새 판 저장", editor.save)
        cad.addMenu("보기(&V)").addAction("거리 계산(&T)", lambda: self.start_cad("distance"))
        cad.addMenu("벡터제도(&D)").addAction("선(&L)", lambda: self.start_cad("line"))
        edit = cad.addMenu("벡터수정(&M)")
        link(edit, "실행 취소(&U)", editor.back)
        link(edit, "명령 복구(&R)", editor.forward)
        self.move_line = edit.addAction("도형 이동(&M)", lambda: self.start_cad("move"))
        self.copy_line = edit.addAction("도형 복사(&C)", lambda: self.start_cad("copy"))
        aids = cad.addMenu("벡터제도보조(&A)")
        self.snap = aids.addAction("도형특징점 선택(&O) · 끝점")
        self.snap.setCheckable(True)
        self.snap.setChecked(True)
        self.ortho = aids.addAction("커서 직각이동(&H)")
        self.ortho.setCheckable(True)
        self.ortho.setShortcut("F8")
        strip = QWidget()
        strip.setObjectName("roadStrip")
        strip.setStyleSheet("""
            #roadStrip {background:#e5edf5; border-bottom:1px solid #9fafbe;}
            #roadStrip QLabel {color:#112c41; font-size:15px; font-weight:bold;}
            #roadStrip QLabel#gh {color:#006736;}
            #roadStrip QLabel#fh {color:#a82e1e;}
            #roadStrip QComboBox, #roadStrip QPushButton {background:white; color:#0e2c45;
                border:1px solid #8ca2b6; border-radius:3px; font-size:14px; padding:5px 10px;}
            #roadStrip QComboBox {font-weight:bold;font-size:16px;}
            #roadStrip QComboBox QAbstractItemView {color:#132a43; background:white;
                selection-background-color:#075c9e; selection-color:white;}
            #roadStrip QPushButton:hover {background:#cae1f8;}
            #roadStrip QPushButton:checked {color:white;background:#075c9e; border-color:#054679;}
            #roadStrip QPushButton:disabled {color:#758697;background:#e0e8ee;}
        """)
        outer.addWidget(strip)
        row = QHBoxLayout(strip)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(5)
        row.addWidget(label("측점 (m)"))
        self.picker = QComboBox()
        self.picker.setFixedWidth(142)
        self.picker.setAccessibleName("현재 측점 (m)")
        self.picker.setModel(editor.model)
        self.picker.activated.connect(self.navigate)
        row.addWidget(self.picker)
        for source, title in ((editor.prev, "◀ 이전"), (editor.next, "다음 ▶")):
            btn = QPushButton(title)
            btn.clicked.connect(source.click)
            self.links.append((btn, source))
            row.addWidget(btn)
        row.addSpacing(9)
        self.gh, self.fh = label("", "gh"), label("", "fh")
        row.addWidget(self.gh)
        row.addSpacing(12)
        row.addWidget(self.fh)
        self.widths = QLabel()
        self.widths.setMinimumWidth(0)
        self.widths.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.widths.setStyleSheet("color:#27425a;font-weight:bold;padding-left:6px;")
        row.addWidget(self.widths, 1)
        self.plans = {}
        for side, title in SIDES.items():
            box = self.plans[side] = QComboBox()
            box.setAccessibleName(title+" 횡단계획")
            box.setToolTip(title+" 계획 · 구간기초 / 측점기초 / 수동")
            for key, text in MODES.items():
                box.addItem(title[0]+" "+text, key)
            box.activated.connect(lambda i, s=side: self.change_plan(s, i))
            row.addWidget(box)
        self.modes = {}
        for index, text in ((None, "전체"), (0, "평면"), (1, "종단"), (2, "횡단")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, i=index: self.show_view(i))
            self.modes[index] = b
            row.addWidget(b)
            window.addAction(text+" 보기", b.click)

    def show_cad(self):
        if not self.switch.isEnabled():
            return
        self.menu.hide()
        self.cad_menu.show()
        self.ed._message("사용자요소   |   현재 횡단 보조선 편집   |   토공량 유지")

    def return_to_road(self):
        self.cad_menu.hide()
        self.menu.show()

    def start_cad(self, command):
        if self.switch.isEnabled() and self.ed.views.focus_plot == 2:
            self.ed.views.cad.begin(command)

    def change_plan(self, side, index):
        key = self.plans[side].itemData(index)
        self.sync()
        self.ed.edit_section(side_change=(side, key))

    def edit_detail(self):
        from .road_detail_dialog import DetailDialog
        ed = self.ed
        ed._commit_focus()
        if not self.detail.isEnabled() or not ed.record or ed.doc.site:
            return
        dialog = DetailDialog(ed)
        try:
            if dialog.exec():
                self.show_view(2)
                ed._change(dialog.updated)
        finally:
            dialog.deleteLater()

    def adjust_width(self):
        ed = self.ed
        if not self.adjust.isEnabled() or not ed.record:
            return
        row = ed.model.rows[ed.index]
        if all(mode(row, side) == "manual" for side in SIDES):
            ed._message("횡단계획 양측 수동상태에서는 도로폭을 수정할 수 없습니다. 바꿀 쪽을 측점기초로 전환하세요.", True)
        elif boundary_controls_width(ed.state.project):
            ed._message("포장 경계 DXF로 정한 도로폭입니다.", True)
        else:
            ed.edit_section()

    def _width_label(self):
        text = self.widths.toolTip()
        need = self.widths.fontMetrics().horizontalAdvance(text) + 12
        self.widths.setText(text if self.widths.width() >= need else text.partition(" ")[0])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._width_label()

    def show_station_info(self):
        from .station_info import StationInfo
        ed = self.ed
        ed._commit_focus()
        if not self.station_info.isEnabled() or not ed.record or ed.doc.site:
            return
        dialog = StationInfo(ed, ed.state.project, ed.model.rows, ed.index)
        try:
            if dialog.exec():
                self.show_view(2)
                ed.select(dialog.grid.currentIndex().row())
        finally:
            dialog.deleteLater()

    def edit_ground(self):
        from .cross_ground_dialog import CrossGroundDialog
        ed = self.ed
        ed._commit_focus()
        if not self.cross_ground.isEnabled() or not ed.record or ed.doc.site:
            return
        dialog = CrossGroundDialog(ed)
        try:
            if dialog.exec() == QDialog.Accepted:
                self.show_view(2)
                ed.select(dialog.index)
                ed._change(dialog.updated)
        finally:
            dialog.deleteLater()

    def choose_folder(self):
        from PySide6.QtWidgets import QFileDialog
        from pathlib import Path
        folder = QFileDialog.getExistingDirectory(self, "설계 저장판 폴더 선택")
        if folder:
            self.ed.load(Path(folder)/"history.json")

    def read_ground(self):
        self.show_view(4)
        self.ed.form.ground.read_ground(True)

    def navigate(self, index):
        if self.picker.isEnabled() and self.ed.record and not self.ed.syncing and self.ed.index != index:
            self.ed.select(index)

    def show_view(self, tab):
        ed = self.ed
        if tab is not None:
            ed.form.setCurrentIndex(tab)
        focus = {4: 1, 3: 2}.get(tab, tab)
        ed.views.focus_on(focus)
        if tab == 4:
            ed.form.ground.distance.setFocus()
        self.sync()

    def tab_changed(self, tab):
        # 좁은 창에서도 측점 입력줄, 표와 복원 버튼이 겹치지 않게 한다.
        form = self.ed.form
        if hasattr(form, "ground"):
            form.setMinimumHeight(255 if tab == 4 else 0)
        if self.ed.views.focus_plot is not None:
            self.ed.views.focus_on({4: 1, 3: 2}.get(tab, tab))
            self.sync()

    def sync(self):
        ed = self.ed
        road = ed.doc is not None and not ed.doc.site
        self.setVisible(road)
        if not road:
            self.return_to_road()
            return
        ready = bool(ed.record and ed.model.rows and not ed.job and not ed.invalid and not ed.timer.isActive())
        self.setEnabled(not ed.loading)
        self.picker.setEnabled(ready)
        self.reload_ground.setEnabled(ready)
        self.cross_ground.setEnabled(ready)
        self.station_info.setEnabled(ready)
        self.detail.setEnabled(ready)
        planning = ed.views.focus_plot == 2
        can_draw = planning and ready and not ed.views._overlay
        if not can_draw:
            self.return_to_road()
        self.project.setTitle("파일(&F)" if planning else "프로젝트(&F)")
        self.switch.setVisible(planning)
        self.switch.setEnabled(can_draw)
        self.line_edit.menuAction().setVisible(planning)
        self.line_edit.setEnabled(can_draw)
        has_lines = bool(can_draw and ed.views._row.get("cad_lines"))
        self.move_line.setEnabled(has_lines)
        self.copy_line.setEnabled(has_lines)
        self.paving.menuAction().setVisible(planning)
        self.adjust.setEnabled(planning and ready)
        for side, box in self.plans.items():
            box.setVisible(planning)
            box.setEnabled(ready)
            if ready and 0 <= ed.index < len(ed.model.rows):
                box.setCurrentIndex(box.findData(mode(ed.model.rows[ed.index], side)))
        self.cross.setTitle("횡단" if planning else "횡단(&C)")
        self.earth_menu.menuAction().setVisible(planning)
        self.earth_menu.setEnabled(planning and ready and ed.mass_button.isEnabled())
        for action, button in self.links:
            action.setEnabled(button.isEnabled() and (button in (ed.prev, ed.next) or not button.isHidden()))
        for index, b in self.modes.items():
            b.setChecked(ed.views.focus_plot == index)
        if ed.record and 0 <= ed.index < len(ed.model.rows):
            r = ed.model.rows[ed.index]
            self.gh.setText(f"지반고  {level(r.get('ground_z_m'))} m")
            self.fh.setText(f"계획고  {level(r.get('design_z_m'))} m")
            override = any(p["station_m"] == r["station_m"] for p in ed.state.project.get("overrides", []))
            scope = "개별" if r.get("section_edit") else "지정" if override else "구간"
            details = f'{scope} 반폭    좌 {r["left_width_m"]:.3f}    우 {r["right_width_m"]:.3f} m'
            self.widths.setToolTip(details)
            self._width_label()
            with QSignalBlocker(self.picker):
                self.picker.setCurrentIndex(ed.index)
        else:
            self.gh.clear()
            self.fh.clear()
            self.widths.setToolTip("")
            self.widths.clear()
        ed.form.ground.update_actions(ready)
