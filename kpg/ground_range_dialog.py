"""기존 지반선 확인 창에서 측선 범위를 정하고 원래 위치로 돌아간다."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .desktop_widgets import button, label
from .ground_range import compare, section_name
from .ground_book import publish


class _Quantity(QTableWidgetItem):
    def __lt__(self, other):
        return self.data(Qt.UserRole+1) < other.data(Qt.UserRole+1)


class RangeDialog(QDialog):
    job = result = target = None

    def __init__(self, ground):
        super().__init__(ground)
        self.setWindowTitle("KPG   |   구간 지반 대조")
        self.ground = ground
        self.resize(1120, 620)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(label("구간 지반 대조", "title"))
        bar.addStretch()
        names = [section_name(r) for r in ground.rows]
        self.start, self.end = QComboBox(), QComboBox()
        for text, combo, index in (("시작", self.start, 0), ("끝", self.end, len(names)-1)):
            bar.addWidget(label(text, "muted"))
            combo.addItems(names)
            combo.setCurrentIndex(index)
            combo.currentIndexChanged.connect(self.reset)
            bar.addWidget(combo)
        bar.addWidget(button("전체", "", self.all_rows))
        bar.addWidget(button("대조", "play", self.run, "primary"))
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        titles = ("측선", "공통 폭\n(m)", "망 결측\n(m)", "현황 결측\n(m)", "공통점", "망 최대차\n(m)",
                  "현황 최대차\n(m)", "망 절토\n(㎥)", "망 성토\n(㎥)", "확인할 항목")
        self.table = QTableWidget(0, len(titles))
        self.table.setHorizontalHeaderLabels(titles)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultSectionSize(91)
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 130)
        self.table.cellDoubleClicked.connect(self.jump)
        layout.addWidget(self.table, 1)
        self.caption = label("", "muted")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.export = button("엑셀 저장", "file-excel-outline", self.save)
        self.open_file = button("결과 폴더", "folder-open-outline", self.open_folder)
        self.go = button("이 측선 보기", "arrow-right", self.jump, "primary")
        for w in (self.export, self.open_file):
            footer.addWidget(w)
        footer.addStretch()
        footer.addWidget(button("닫기", "", self.reject))
        footer.addWidget(self.go)
        self.reset()

    def all_rows(self):
        self.start.setCurrentIndex(0)
        self.end.setCurrentIndex(self.end.count()-1)
        self.run()

    def reset(self):
        self.result = None
        self.table.setRowCount(0)
        self.export.setEnabled(False)
        self.go.setEnabled(False)
        self.open_file.setVisible(False)
        self.status.setText("두 측선 사이의 물량만 합산합니다. 첫 행에는 구간량이 없습니다.")
        self.caption.clear()

    def _begin(self, mode, task):
        from .desktop import Job
        self.mode = mode
        self.setEnabled(False)
        self.status.setText("검토 자료를 확인하고 있습니다..." if mode == "review" else "엑셀을 만들고 있습니다...")
        self.job = Job(task, self)
        self.job.finished.connect(self._completed)
        self.job.start()

    def run(self):
        self.reset()
        first, last = self.start.currentIndex(), self.end.currentIndex()
        if last < first:
            self.status.setText("끝 측선이 시작 측선보다 앞에 있습니다.")
            return
        ground = self.ground

        def execute(job):
            ground.verify()
            result = compare(ground.engine, ground.rows, first, last, ground.ref, ground.points, job.cancel)
            ground.verify()
            return result
        self._begin("review", execute)

    def save(self):
        parent = QFileDialog.getExistingDirectory(self, "구간 검토 자료를 저장할 상위 폴더")
        if parent:
            info = self.ground.sources()
            protected = (self.ground.editor.saved_folder, self.ground.history_path)
            self._begin("save", lambda job: publish(parent, self.result, info, protected=protected,
                                                    verify=self.ground.verify, cancel=job.cancel))

    def _completed(self):
        job, self.job = self.job, None
        self.setEnabled(True)
        job.deleteLater()
        if job.error:
            self.status.setText("검토 보류   "+str(job.error))
            return
        if self.mode == "save":
            self.folder = job.result
            self.open_file.show()
            self.status.setText("저장 완료   "+str(self.folder))
            return
        self.result = job.result
        self.show_rows()

    def show_rows(self):
        from .ground_review_dialog import number
        rows = self.result["sections"]
        self.table.setRowCount(len(rows))
        self.table.setSortingEnabled(False)
        for i, r in enumerate(rows):
            for j, key in enumerate(("label", "common_m", "tin_gap_m", "dxf_gap_m", "count",
                                     "tin_max_m", "dxf_max_m", "tin_cut_m3", "tin_fill_m3", "note")):
                v = r[key]
                if 1 <= j <= 8:
                    cell = _Quantity(str(v) if j == 4 else number(v) if v is not None else "")
                    cell.setData(Qt.UserRole+1, v if v is not None else -1)
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    cell = QTableWidgetItem(v)
                    if j == 9 and v:
                        cell.setForeground(QColor("#ffbd71"))
                cell.setData(Qt.UserRole, r["index"])
                cell.setToolTip(str(v) if v is not None else "해당 없음 또는 미산정")
                self.table.setItem(i, j, cell)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.selectRow(max(0, min(len(rows)-1, self.ground.index-self.result["first"])))
        t = self.result["totals"]
        self.status.setText(f'{len(rows)}단면   /   중복 제외 공통 {self.result["count"]}점     '
                            f'절토 (㎥)   망 {number(t["tin_cut_m3"])}   현황 {number(t["dxf_cut_m3"])}     '
                            f'성토 (㎥)   망 {number(t["tin_fill_m3"])}   현황 {number(t["dxf_fill_m3"])}')
        history = "지정 이력 대조" if self.ground.history_path else "이력 미연결 · 예비 검토"
        self.caption.setText(history+"    /    과업 기준 미검토    /    최대차는 공통점 절대오차입니다. "
                             "열 제목으로 정렬한 뒤 측선을 두 번 누르면 해당 횡단이 열립니다.")
        self.export.setEnabled(True)
        self.go.setEnabled(True)

    def jump(self, *_):
        index = self.table.currentRow()
        if self.result and index >= 0:
            self.target = self.table.item(index, 0).data(Qt.UserRole)
            self.accept()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def done(self, result):
        if not self.job:
            super().done(result)
