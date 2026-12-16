"""도로 주창의 메뉴와 지반 측점. 원 설계와 공종별 판의 작업을 혼동하지 않는다."""
from copy import deepcopy
from math import isfinite

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QSignalBlocker
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QLineEdit,
                               QMenuBar, QMessageBox, QPushButton, QTableView, QVBoxLayout, QWidget)

from .desktop_widgets import label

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
QTableWidget QLineEdit, QTableWidget QComboBox {background:#fff4cc; color:#121e2e;
    selection-background-color:#145a91; selection-color:white; font-size:15px;
    border:2px solid #1666a7; padding:0px; min-height:0px;}
"""


def level(value):
    return "미확인" if value is None else f"{value:.3f}"


class GroundRows(QAbstractTableModel):
    headers = ("누가거리 (m)", "지반고 (m)", "구분", "단면")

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

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.DisplayRole:
            row = self.rows[index.row()]
            s = row["station_m"]
            return (level(s), level(row.get("ground_z_m")),
                    "추가" if s in self.extra else row["kind"].replace("점|정규", "점"),
                    {"single": "일반", "before": "직전", "after": "직후"}[row["face"]])[index.column()]


class GroundPage(QWidget):
    def __init__(self):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(7, 6, 7, 6)
        body.setSpacing(6)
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
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setMinimumHeight(78)
        self.table.setStyleSheet(PAPER)
        body.addWidget(self.table, 1)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        body.addWidget(self.hint)
        footer = QHBoxLayout()
        self.refresh = QPushButton("지반고만 다시 읽기")
        self.reset = QPushButton("정체인 재생성...")
        footer.addWidget(self.refresh)
        footer.addWidget(self.reset)
        body.addLayout(footer)

    def connect_editor(self, editor):
        self.editor = editor
        self.distance.returnPressed.connect(self.add.click)
        self.add.clicked.connect(self.insert)
        self.remove.clicked.connect(self.discard)
        self.reset.clicked.connect(lambda: self.discard(all_extra=True))
        self.refresh.clicked.connect(self.recalculate)
        self.table.selectionModel().currentRowChanged.connect(self.selected)

    def selected(self, current, previous):
        if current.isValid() and current.row() != self.editor.index:
            self.editor.select(current.row())

    def fill(self, rows, project):
        self.data.beginResetModel()
        self.data.rows = rows
        self.data.extra = set(project.get("additional_stations_m", []))
        self.data.endResetModel()
        self.hint.setText("고정 측점 목록입니다. 추가·재생성을 지원하지 않습니다." if "stations" in project
                          else "지반고는 연결한 지형에서 읽습니다. 종단 계획고는 유지합니다.")

    def update_actions(self, enabled):
        ed = self.editor
        self.setEnabled(enabled)
        allow = enabled and "stations" not in ed.state.project
        self.distance.setEnabled(allow)
        self.add.setEnabled(allow)
        self.reset.setEnabled(allow and bool(self.data.extra))
        self.remove.setEnabled(allow and ed.selected_key is not None and ed.selected_key[1] in self.data.extra)
        if enabled and self.table.currentIndex().row() != ed.index:
            self.table.selectRow(ed.index)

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

    def recalculate(self):
        self.editor._queue()
        self.editor._message("추가 측점을 유지하고 저장판의 지형으로 지반고와 수량을 다시 계산합니다.")

    def discard(self, checked=False, *, all_extra=False):
        ed = self.editor
        points = self.data.extra if all_extra else {ed.selected_key[1]}
        desc = ", ".join(f"{s:.3f}" for s in sorted(points)[:8]) + (" 외" if len(points)>8 else "")
        data = ed.state.project
        for key in ("changes", "overrides", "section_edits", "removal_by_station"):
            if any(row["station_m"] in points for row in data.get(key, [])):
                self.hint.setText("단면 지정·개별 편집 또는 철거 입력이 연결된 추가점이 있어 삭제를 중단했습니다.")
                return
        title = "정체인 재생성" if all_extra else "추가점 삭제"
        if QMessageBox.question(self, title,
                f"추가 측점 {len(points)}곳의 지정을 해제합니다.\n누가거리(m)  {desc}\n"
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

        project = menu.addMenu("프로젝트(&F)")
        project.addAction("저장판 열기...", self.choose_folder)
        link(project, "설계 입력 열기...", editor.open)
        link(project, "새 판 저장", editor.save)
        link(project, "판 이력", editor.history_button)
        link(project, "저장 폴더", editor.explore)
        project.addSeparator()
        project.addAction("닫기", editor.reject)
        terrain = menu.addMenu("현황(&E)")
        self.reload_ground = terrain.addAction("지반고만 다시 읽기", self.read_ground)
        link(terrain, "지반선 확인...", editor.ground_button)
        basic = menu.addMenu("기본자료(&B)")
        basic.addAction("표준횡단", lambda: self.show_view(2))
        basic.addAction("구간별 표준횡단", lambda: self.show_view(3))
        menu.addMenu("평면(&P)").addAction("선형계획(&P)", lambda: self.show_view(0))
        profile = menu.addMenu("종단(&R)")
        profile.addAction("지반고/측점(&G)", lambda: self.show_view(4))
        profile.addAction("선형계획(&V)", lambda: self.show_view(1))
        cross = menu.addMenu("횡단(&C)")
        planning = cross.addMenu("횡단계획(&C)")
        planning.addAction("횡단계획/토공량계산(&D)", lambda: self.show_view(2))
        link(planning, "단면 편집...", editor.section_button)
        link(cross.addMenu("토공량조정/계산(&E)"), "토공량조정(&A)...", editor.mass_button)
        drawings = cross.addMenu("계산서/도면(&R)")
        link(drawings, "횡단면도(&C)...", editor.book, lambda: editor.open_book(sections=True))
        link(drawings, "토적표 열기...", editor.ledger_button)
        link(drawings, "DXF 열기...", editor.drawing)
        analysis = menu.addMenu("설계분석/규칙참조(&A)")
        link(analysis, "기준 검토...", editor.review_button)
        link(analysis, "수량 검토...", editor.warning_button)
        window = menu.addMenu("창(&W)")
        window.addAction("이전 횡단", editor.prev.click)
        window.addAction("다음 횡단", editor.next.click)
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
        row.addStretch()
        self.modes = {}
        for index, text in ((None, "전체"), (0, "평면"), (1, "종단"), (2, "횡단")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, i=index: self.show_view(i))
            self.modes[index] = b
            row.addWidget(b)
            window.addAction(text+" 보기", b.click)

    def choose_folder(self):
        from PySide6.QtWidgets import QFileDialog
        from pathlib import Path
        folder = QFileDialog.getExistingDirectory(self, "설계 저장판 폴더 선택")
        if folder:
            self.ed.load(Path(folder)/"history.json")

    def read_ground(self):
        self.show_view(4)
        self.ed.form.ground.refresh.click()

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
        if self.ed.views.focus_plot is not None:
            self.ed.views.focus_on({4: 1, 3: 2}.get(tab, tab))
            self.sync()

    def sync(self):
        ed = self.ed
        road = ed.doc is not None and not ed.doc.site
        self.setVisible(road)
        if not road:
            return
        ready = bool(ed.record and ed.model.rows and not ed.job and not ed.invalid and not ed.timer.isActive())
        self.setEnabled(not ed.loading)
        self.picker.setEnabled(ready)
        self.reload_ground.setEnabled(ready)
        for action, button in self.links:
            action.setEnabled(button.isEnabled() and (button in (ed.prev, ed.next) or not button.isHidden()))
        for index, b in self.modes.items():
            b.setChecked(ed.views.focus_plot == index)
        if ed.record and 0 <= ed.index < len(ed.model.rows):
            r = ed.model.rows[ed.index]
            self.gh.setText(f"지반고  {level(r.get('ground_z_m'))} m")
            self.fh.setText(f"계획고  {level(r.get('design_z_m'))} m")
            with QSignalBlocker(self.picker):
                self.picker.setCurrentIndex(ed.index)
        else:
            self.gh.clear()
            self.fh.clear()
        ed.form.ground.update_actions(ready)
