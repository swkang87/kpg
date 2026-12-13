"""측점의 입력 순서는 유지하고 화면의 우선 확인 순서만 바꾼다."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView


def signed(value):
    if value is None:
        return "미산정"
    return "0.000" if abs(value) < .0005 else f"{value:+.3f}"


def station_title(station, face):
    return station + {"before": " 직전", "after": " 직후", "single": ""}[face]


class Ranking(QAbstractTableModel):
    headings = ("측점", "최대 |차| m", "결측", "절토 차 ㎡", "성토 차 ㎡", "구간 절토 차 ㎥", "구간 성토 차 ㎥", "확인 사항")

    def __init__(self, parent):
        super().__init__(parent)
        self.items = []
        self.indexes = {}

    def set_rows(self, items):
        self.beginResetModel()
        self.items = items
        self.indexes = {(r["station"], r["face"]): i for i, r in enumerate(items)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headings[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        row = self.items[index.row()]
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.ForegroundRole and row["status"]:
            return QColor("#ffcb82")
        if role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return
        peak = row["peak_m"]
        return (station_title(row["station"], row["face"]), f"{peak:.3f}" if peak is not None else "미산정",
                row["missing"], signed(row["delta_cut_m2"]), signed(row["delta_fill_m2"]),
                signed(row["delta_cut_m3"]) if row["has_previous"] else "",
                signed(row["delta_fill_m3"]) if row["has_previous"] else "",
                row["status"])[index.column()]


def station_table(parent):
    table = QTableView(parent)
    table.setModel(Ranking(table))
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
    table.setColumnWidth(2, 56)
    table.verticalHeader().setDefaultSectionSize(26)
    table.verticalHeader().hide()
    table.setShowGrid(False)
    table.setMinimumHeight(102)
    table.setMaximumHeight(180)
    table.setAlternatingRowColors(True)
    table.setStyleSheet("""
        QTableView { background: #17232d; alternate-background-color:#1d2b36; border:0; }
        QTableView::item:selected { background:#146864; color:white; }
        QHeaderView::section { background:#304451; padding:5px 1px; border:none; color:#d7e8ee; }
    """)
    return table
