"""대응 가능한 횡단의 표고차와 면적 차이를 서로 다른 열에서 찾는다."""
from time import monotonic

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableView, QVBoxLayout,
)


from .design_overlay import signed_value


_HEADERS = ("측점 (m)", "비교 범위", "지반 (m)", "토공선 (m)", "지반 단차 (m)", "토공 단차 (m)",
            "공통폭 (m)", "절토 (㎡)", "성토 (㎡)")
_FIELDS = ("ground_peak_dz_m", "design_peak_dz_m", "ground_delta_step_m", "design_delta_step_m",
           "area_width_m", "delta_cut_m2", "delta_fill_m2")
_MODES = (("지반 표고차", 2), ("토공선 표고차", 3), ("지반 단차 차이", 4), ("토공선 단차 차이", 5),
          ("절토 단면적 차이", 7), ("성토 단면적 차이", 8), ("면적 미산정 먼저", 1), ("측점 순서", 0))


class _Differences(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.order = []

    def rearrange(self, column):
        def key(i):
            if column == 0:
                return i
            if column == 1:
                return self.rows[i][7] is not None
            value = self.rows[i][column]
            return -abs(value) if value is not None else 1

        self.beginResetModel()
        self.order = sorted(range(len(self.rows)), key=key)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.order)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return _HEADERS[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        col = index.column()
        value = self.rows[self.order[index.row()]][col]
        if role == Qt.TextAlignmentRole:
            return Qt.AlignVCenter | (Qt.AlignRight if col > 1 else Qt.AlignLeft)
        if role == Qt.ForegroundRole and col > 1 and value is not None and col != 6 and abs(value) >= .00005:
            return QColor("#ffb78a" if value > 0 else "#86c9ff")
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            if col < 2:
                return value
            if value is None:
                return "-"
            if role == Qt.ToolTipRole:
                return str(value)
            return f"{value:.3f}" if col == 6 else signed_value(value)


class DifferenceDialog(QDialog):
    """휴대용 실행판에서도 UI를 막지 않도록 계산을 짧게 끊고 닫을 때 중단한다."""

    def __init__(self, comparison, rows, route, mode, parent):
        super().__init__(parent)
        self.setWindowTitle("KPG    |    횡단 차이가 큰 측점 찾기")
        self.resize(1050, 575)
        self.comparison, self.rows, self.route, self.mode = comparison, rows, route, mode
        self.choice = None
        self.missing = 0
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        source = "기준 야장" if mode == "reference" else "편집 전"
        top.addWidget(QLabel("현재 - "+source+"     /     절댓값이 큰 순서"))
        self.sorter = QComboBox()
        for name, col in _MODES:
            self.sorter.addItem(name, col)
        self.sorter.setCurrentIndex(0 if mode == "reference" else 1)
        self.sorter.setEnabled(False)
        top.addWidget(self.sorter)
        top.addStretch()
        self.state = QLabel("비교 준비 중")
        top.addWidget(self.state)
        layout.addLayout(top)
        self.table = QTableView()
        self.table.setStyleSheet("""
            QTableView { background:#152129; alternate-background-color:#1e2d37; gridline-color:#344854;
                selection-background-color:#1b5758; selection-color:white; border:1px solid #415360; }
            QHeaderView::section { background:#314452; color:#e3eff8; padding:5px; border:none; }
        """)
        self.model = _Differences(self.table)
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setMinimumSectionSize(86)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 162)
        layout.addWidget(self.table)
        self.detail = QLabel()
        self.detail.setStyleSheet("background:#17232d; padding:9px; color:#93e5da;")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.PlainText)
        self.table.selectionModel().currentRowChanged.connect(self._describe)
        layout.addWidget(self.detail)
        note = QLabel("표고·단차는 최대 차이 위치의 부호 있는 값입니다. 단차는 오른쪽 높이에서 왼쪽 높이를 뺍니다.\n"
                      "절토·성토는 네 선이 겹치는 폭의 단면적 차이입니다. '-'는 대조 불가 또는 단차 없음입니다.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("닫기")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        self.go = QPushButton("선택한 측점 보기")
        self.go.setObjectName("primary")
        self.go.setEnabled(False)
        self.go.setDefault(True)
        self.go.clicked.connect(self._accept)
        self.table.doubleClicked.connect(self._accept)
        self.sorter.currentIndexChanged.connect(self._sort)
        buttons.addWidget(close)
        buttons.addWidget(self.go)
        layout.addLayout(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._read)
        self.finished.connect(lambda *_: self.timer.stop())
        self.timer.start(1)

    def _read(self):
        deadline = monotonic()+.017
        while len(self.model.rows) < len(self.rows):
            row = self.rows[len(self.model.rows)]
            result, _ = self.comparison.at(row, self.route, self.mode, with_paths=False)
            name = f'{row["station_m"]:.3f}'+{"before": " 전", "after": " 후"}.get(row["face"], "")
            status = result["status"]+(" · 측선 변경" if result.get("axis_changed") else "")
            self.model.rows.append((name, status, *(result.get(field) for field in _FIELDS)))
            if "delta_cut_m2" not in result:
                self.missing += 1
            if monotonic() >= deadline:
                self.state.setText(f"{len(self.model.rows):,} / {len(self.rows):,} 계산 중")
                return
        self.timer.stop()
        self.state.setText(f"현재 {len(self.rows):,}단면   ·   면적 미산정 {self.missing:,}")
        self.sorter.setEnabled(True)
        self._sort()

    def _sort(self):
        self.model.rearrange(self.sorter.currentData())
        self.go.setEnabled(bool(self.model.rows))
        if self.model.rows:
            self.table.selectRow(0)
            self.table.scrollToTop()

    def _describe(self, index, previous):
        if not index.isValid():
            return
        row = self.rows[self.model.order[index.row()]]
        result, _ = self.comparison.at(row, self.route, self.mode, with_paths=False)
        lines = []
        for role, title in (("ground_", "지반"), ("design_", "토공선")):
            if role+"status" not in result:
                continue
            text = title+"   "+result[role+"status"]
            for field, name in (("ref_", "기준"), ("road_", "현재")):
                if role+field+"left_m" in result:
                    text += (f'    {name} {result[role+field+"left_m"]:+.3f}'
                             f' ~ {result[role+field+"right_m"]:+.3f} m')
            if role+"peak_offset_m" in result:
                text += f'    최대차 위치 {result[role+"peak_offset_m"]:+.3f} m ({result[role+"peak_side"]} 접근)'
            if result.get(role+"step_count"):
                text += f'    단차 {result[role+"step_count"]}곳 · 최대차 위치 {result[role+"step_offset_m"]:+.3f} m'
            lines.append(text)
        if result.get("axis_changed"):
            lines.append("평면 위치 또는 방향이 변경되었습니다. 같은 누가거리의 횡단 형상 비교입니다.")
        self.detail.setText("\n".join(lines) or result["status"])

    def _accept(self):
        index = self.table.currentIndex()
        if index.isValid():
            self.choice = self.model.order[index.row()]
            self.accept()
