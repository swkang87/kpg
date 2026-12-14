"""같은 발행판에서 단면을 골라 출력하고, 발췌 도면의 수정 사본을 검산한다."""
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from . import mass_selection
from .desktop_widgets import button, label


class SelectionDialog(QDialog):
    def __init__(self, parent, edition, data, current):
        super().__init__(parent)
        self.edition, self.rows = edition, data["stations"]
        self.job = self.output = self.link = self.return_station = None
        self.setWindowTitle("횡단면도    |    선택 단면 출력")
        self.resize(850, 645)
        box = QVBoxLayout(self)
        box.addWidget(label("횡단면도 선택 출력", "hero"))
        box.addWidget(label("원 도서의 순서와 축척을 유지해 다시 배치합니다. 사이에 빠진 단면이 있으면 앞 구간량은 제외합니다.", "muted"))
        bar = QHBoxLayout()
        box.addLayout(bar)
        bar.addWidget(label("시점부터 간격"))
        self.step = QDoubleSpinBox()
        self.step.setRange(0, 1000000)
        self.step.setDecimals(3)
        self.step.setSuffix(" m")
        self.step.setSpecialValueText("전체")
        bar.addWidget(self.step)
        bar.addWidget(button("간격 선택", "", self.by_interval))
        bar.addStretch()
        self.changed = {r["sheet_id"]:r["status"] for r in data["changes"] if r["sheet_id"]}
        select = button("변경·영향 단면", "", lambda: self.select_ids(set(self.changed)))
        select.setEnabled(bool(self.changed))
        bar.addWidget(select)
        bar.addWidget(button("해제", "", lambda: self.select_ids(set())))
        self.table = grid = QTableWidget(len(self.rows), 5)
        grid.setHorizontalHeaderLabels(("출력", "원 단면", "측점", "원 횡단", "이전 판 대조"))
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        grid.setColumnWidth(0, 60)
        grid.verticalHeader().hide()
        grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        grid.setStyleSheet("QTableWidget {background:#17232d;color:white;gridline-color:#39515c;}"
                            "QHeaderView::section {background:#294453;color:white;padding:6px;border:0;}")
        box.addWidget(grid, 1)
        for n, row in enumerate(self.rows):
            sid = row["sheet_id"]
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            check.setCheckState(Qt.Unchecked)
            grid.setItem(n,0,check)
            for j, text in enumerate((sid, row["sheet_label"], row["section_page"], self.changed.get(sid, "")),1):
                grid.setItem(n,j,QTableWidgetItem(text))
            if sid == current:
                grid.selectRow(n)
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.status)
        foot = QHBoxLayout()
        box.addLayout(foot)
        self.reopen = button("발췌 폴더 열기", "folder-open-outline", self.pick_folder,
                             tooltip="이 도서에서 이전에 선택 출력한 폴더를 엽니다.")
        foot.addWidget(self.reopen)
        self.open = button("저장 폴더", "", self.open_folder)
        foot.addWidget(self.open)
        self.audit = button("수정 사본 검산", "compare", self.verify_copy)
        foot.addWidget(self.audit)
        foot.addStretch()
        foot.addWidget(button("닫기", "", self.reject))
        self.apply = button("선택 DXF · PDF 출력", "play", self.run, "primary")
        foot.addWidget(self.apply)
        grid.itemChanged.connect(self.count)
        self.select_ids({current})
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

    def by_interval(self):
        self.select_ids(mass_selection.interval_ids(self.rows, self.step.value()))

    def select_ids(self, ids):
        with QSignalBlocker(self.table):
            for n,r in enumerate(self.rows):
                self.table.item(n,0).setCheckState(Qt.Checked if r["sheet_id"] in ids else Qt.Unchecked)
        self.count()

    def count(self):
        self.ids = [r["sheet_id"] for n,r in enumerate(self.rows)
                    if self.table.item(n,0).checkState() == Qt.Checked]
        self.apply.setEnabled(bool(self.ids))
        self.status.setText(f"출력 {len(self.ids)} / 전체 {len(self.rows)}단면    ·    전체 토량은 원 도서를 확인하세요.")
        self.link = self.output = None
        self.open.setEnabled(False)
        self.audit.setEnabled(False)

    def run(self):
        from .desktop import Job
        if self.job or not self.ids:
            return
        self.count()
        ids = tuple(self.ids)
        edition = self.edition
        self.job = Job(lambda _: mass_selection.publish(edition,ids,edition.path.parent.parent), self)
        self.job.finished.connect(self.finished_job)
        self.status.setText("도서를 대조하고 선택한 횡단면도를 작성합니다.")
        self.setEnabled(False)
        self.job.start()

    def finished_job(self):
        job, self.job = self.job, None
        self.setEnabled(True)
        job.deleteLater()
        if job.error:
            self.status.setText("출력 보류    "+str(job.error))
            return
        folder, info = job.result
        self.load_folder(folder, f"{info['pages']}장  /  확인 {len(info['issues'])}건")

    def pick_folder(self):
        name = QFileDialog.getExistingDirectory(self, "선택 출력한 발췌 폴더", str(self.edition.path.parent.parent))
        if name:
            self.load_folder(Path(name))

    def load_folder(self, folder, detail="이전 발췌본"):
        try:
            link = mass_selection.link(self.edition, folder)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.count()
            self.status.setText(f"연결 보류    {exc}    발췌 폴더 열기에서 원래 폴더를 고르세요.")
            return
        self.select_ids({s["sheet_id"] for s in link.stations.values()})
        i = self.table.currentRow()
        if i < 0 or self.rows[i]["sheet_id"] not in self.ids:
            self.table.selectRow(next(n for n,s in enumerate(self.rows) if s["sheet_id"] == self.ids[0]))
        self.link, self.output = link, folder
        self.open.setEnabled(True)
        self.audit.setEnabled(True)
        self.status.setText(f"선택 {len(self.ids)}단면  /  {detail}    {folder}")

    def verify_copy(self):
        from .sheet_dialog import SheetDialog
        if not self.link or self.job:
            return
        path = QFileDialog.getOpenFileName(self, "수정한 발췌 DXF 사본 선택", str(self.output), "DXF (*.dxf)")[0]
        if not path:
            return
        dialog = SheetDialog(self)
        try:
            dialog.connect_book(self.parent(), None, selection=self.link)
            dialog.drawing.setText(path)
            dialog.start()
            dialog.exec()
            if dialog.return_station:
                self.return_station = dialog.return_station
                self.accept()
        finally:
            dialog.deleteLater()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output)))

    def done(self, result):
        if not self.job:
            super().done(result)
