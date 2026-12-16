"""횡단지반고 입력. 좌우를 중심선에서 바깥으로 읽고 적용 전까지 편집을 분리한다."""
from math import isfinite

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, Qt, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHeaderView, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QStyledItemDelegate, QTableView, QVBoxLayout)

from .design_section import FACE
from .ground_levels import change_sides, side_points
from .road_workspace import PAPER


def _side(col):
    return "left" if col < 4 else "right"


class CrossRows(QAbstractTableModel):
    headers = ("거리 (m)", "지반고 (m)", "토공", "용지") * 2

    def __init__(self, parent):
        super().__init__(parent)
        self.values = {"left": [], "right": []}
        self.enabled = False

    def load(self, values, enabled=True):
        self.beginResetModel()
        self.values = values
        self.enabled = enabled
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else max(map(len, self.values.values())) + 1

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 8

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.headers[section] if orientation == Qt.Horizontal else str(section+1)

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and self.enabled and index.column() % 4 < 2:
            if index.row() <= len(self.values[_side(index.column())]):
                flags |= Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        col = index.column()
        part = col % 4
        rows = self.values[_side(col)]
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.BackgroundRole:
            return QColor("#e7eef4" if part >= 2 else "#fff" if col < 4 else "#edf7f6")
        if role == Qt.ToolTipRole and part >= 2:
            return "RP 토공·용지 분류는 이 표에서 입력하거나 계산하지 않습니다."
        if index.row() >= len(rows):
            return
        if part >= 2:
            return "—" if role == Qt.DisplayRole else None
        value = rows[index.row()][part]
        if role == Qt.DisplayRole:
            return value if isinstance(value, str) else f"{value:.{3 if part else 2}f}"
        if role in (Qt.EditRole, Qt.ToolTipRole):
            return str(value)

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not self.flags(index) & Qt.ItemIsEditable:
            return False
        rows = self.values[_side(index.column())]
        value = value.strip()
        if index.row() == len(rows):
            if not value:
                return False
            extra = index.row() == self.rowCount()-1
            if extra:
                self.beginInsertRows(QModelIndex(), index.row()+1, index.row()+1)
            rows.append(["", ""])
            if extra:
                self.endInsertRows()
        try:
            parsed = float(value)
            if isfinite(parsed):
                value = parsed
        except ValueError:
            pass  # 미완성 값은 적용 전에 행 번호와 함께 알린다.
        rows[index.row()][index.column() % 4] = value
        self.dataChanged.emit(index, index)
        return True

    def points(self):
        result = {}
        for side, rows in self.values.items():
            result[side] = []
            for i, pair in enumerate(rows, 1):
                try:
                    values = [float(v) for v in pair]
                    if not all(map(isfinite, values)):
                        raise ValueError
                except ValueError:
                    name = "좌측" if side == "left" else "우측"
                    raise ValueError(f"{name} {i}행의 거리와 지반고에 유효한 숫자를 입력하세요") from None
                result[side].append(values)
        return result


class CellEditor(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        field = QLineEdit(parent)
        field.setAlignment(Qt.AlignCenter)
        field.setMaxLength(32)
        return field

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.commitData.emit(obj)
            self.closeEditor.emit(obj)
            self.parent().advance()
            return True
        return super().eventFilter(obj, event)


class GroundTable(QTableView):
    def advance(self):
        current = self.currentIndex()
        i, col = current.row(), current.column()
        if col % 4 == 3:
            if i+1 >= self.model().rowCount():
                return
            i, col = i+1, col-3
        else:
            col += 1
        self.setCurrentIndex(self.model().index(i, col))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.advance()
        else:
            super().keyPressEvent(event)


class CrossGroundDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle("횡단지반고 입력")
        self.resize(860, 488)
        self.rows = editor.model.rows
        self.updated = editor.state
        self.index = editor.index
        self.setStyleSheet(PAPER + """
            QDialog {background:#f2f6f9;}
            QLabel {color:#143448; font-size:14px;}
            QPushButton,QComboBox {background:white; color:#122f42; padding:6px 12px;
                border:1px solid #95aab8; border-radius:3px; font-size:15px;}
            QPushButton:hover {background:#deefff;}
            QPushButton:disabled {color:#95a1ab;}
            QPushButton#apply {background:#095b99; color:white; font-weight:bold;}
            QLabel#info {background:#153448; color:white; padding:9px; font-size:15px; font-weight:bold;}
        """)
        layout = QVBoxLayout(self)
        nav = QHBoxLayout()
        layout.addLayout(nav)
        nav.addWidget(QLabel("측점 (m)"))
        self.station = QComboBox()
        self.station.setAccessibleName("횡단지반고 측점")
        self.station.addItems([f'{r["station_m"]:.3f}  {FACE[r["face"]]}' for r in self.rows])
        self.station.activated.connect(self.move_to)
        nav.addWidget(self.station)

        def button(bar, text, slot):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        self.prev = button(nav, "◀ 이전", lambda: self.move_to(self.index-1))
        self.next = button(nav, "다음 ▶", lambda: self.move_to(self.index+1))
        nav.addStretch()
        nav.addWidget(QLabel("입력방식    절대거리 · 절대지반고"))
        self.info = QLabel()
        self.info.setObjectName("info")
        layout.addWidget(self.info)
        sides = QHBoxLayout()
        sides.setSpacing(1)
        layout.addLayout(sides)
        self.titles = {}
        for name, color in (("left", "#245378"), ("right", "#08695f")):
            item = QLabel()
            item.setAlignment(Qt.AlignCenter)
            item.setStyleSheet(f"background:{color};color:white;padding:5px;font-weight:bold;")
            self.titles[name] = item
            sides.addWidget(item, 1)
        self.table = GroundTable()
        self.table.setAccessibleName("횡단지반고 좌측 우측 거리 및 지반고")
        self.model = CrossRows(self.table)
        self.table.setModel(self.model)
        self.model.dataChanged.connect(self.edited)
        self.table.setItemDelegate(CellEditor(self.table))
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditKeyPressed | QAbstractItemView.AnyKeyPressed)
        self.table.clicked.connect(self.edit_cell)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.verticalHeader().setFixedWidth(37)
        sides.setContentsMargins(38, 0, 1, 0)
        layout.addWidget(self.table, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addWidget(QLabel("회색 칸은 RP 토공·용지 분류 위치입니다. KPG 수량에는 연결되지 않습니다."))
        foot = QHBoxLayout()
        layout.addLayout(foot)
        self.insert = button(foot, "점 삽입", lambda: self.modify(True))
        self.remove = button(foot, "점 삭제", lambda: self.modify(False))
        self.restore = button(foot, "좌우 지형값 복원", self.reset)
        foot.addStretch()
        button(foot, "취소", self.reject)
        self.apply = button(foot, "변경 적용", self.finish)
        self.apply.setObjectName("apply")
        self.load(editor.index)

    def edit_cell(self, index):
        if index.flags() & Qt.ItemIsEditable and self.table.state() != QAbstractItemView.EditingState:
            self.table.edit(index)

    def edited(self, index):
        side = _side(index.column())
        name = "좌측" if side == "left" else "우측"
        self.titles[side].setText(f"{name}     ·     편집 중")

    def load(self, i):
        row = self.rows[i]
        self.index = i
        with QSignalBlocker(self.station):
            self.station.setCurrentIndex(i)
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(i+1 < len(self.rows))
        entry = next((e for e in self.updated.project.get("ground_levels", [])
                      if (e["station_m"], e["face"]) == (row["station_m"], row["face"])), None)
        self.row = dict(row, ground_level=entry or {})
        if not entry and row.get("ground_level"):
            self.row.update(feature_ids=[], ground=row["original_ground"])
        enabled = not (row.get("issue") or row.get("ground_z_m") is None
                       or row.get("feature_ids") and not row.get("ground_level"))
        for b in (self.insert, self.remove, self.restore):
            b.setEnabled(enabled)
        gh = "미산정" if row.get("ground_z_m") is None else f'{row["ground_z_m"]:.3f} m'
        self.info.setText(f'누가거리   {row["station_m"]:.3f} m       지반고   {gh}       계획고   {row["design_z_m"]:.3f} m')
        self.model.load(side_points(self.row), enabled)
        for side, name in (("left", "좌측"), ("right", "우측")):
            source = "직접" if side in (entry or {}).get("sides", {}) else "지형"
            if not enabled:
                source = "읽기 전용"
            elif entry and entry["side_shift_m"]:
                source = "중심 연동" if source == "지형" else "직접 · 중심 연동"
            self.titles[side].setText(f"{name}     ·     {source}")
        self.table.setCurrentIndex(self.model.index(0, 4))
        self.note.setStyleSheet("color:#234b64;")
        self.note.setText("양쪽 모두 중심에서 바깥으로 양수를 입력하세요. 측점을 이동해도 변경 적용 전까지 취소할 수 있습니다."
                          if enabled else "미산정 또는 보완 지반입니다. 이 측점은 조회만 가능합니다.")

    def modify(self, insert):
        idx = self.table.currentIndex()
        values = self.model.values
        points = values[_side(idx.column())]
        i = min(idx.row(), len(points))
        if insert:
            points.insert(i, ["", ""])
        elif i < len(points):
            points.pop(i)
        self.model.load(values)
        self.edited(idx)
        self.table.setCurrentIndex(self.model.index(i, idx.column()//4*4))
        self.table.setFocus()

    def reset(self):
        self.model.load(side_points(self.row, terrain=True))
        for side, name in (("left", "좌측"), ("right", "우측")):
            self.titles[side].setText(f"{name}     ·     복원 예정")
        self.table.setCurrentIndex(self.model.index(0, 4))
        self.note.setText("좌우 직접 지정을 해제합니다. 종단에서 지정한 이동량은 유지합니다. 변경 적용 전에는 취소할 수 있습니다.")

    def stage(self):
        if self.model.enabled:
            try:
                values = self.model.points()
                if values != side_points(self.row):
                    self.updated = change_sides(self.updated, self.row, values)
            except ValueError as exc:
                self.note.setStyleSheet("color:#a4201a;font-weight:bold;")
                self.note.setText(str(exc))
                self.station.setCurrentIndex(self.index)
                return False
        return True

    def move_to(self, i):
        if 0 <= i < len(self.rows) and self.stage():
            self.load(i)

    def finish(self):
        if self.stage():
            self.accept()
