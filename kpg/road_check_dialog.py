"""도면 창에서 발행 자료 확인과 재개본 대조."""
from pathlib import Path

import ezdxf
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .road_check import check, compare_pair
from .road_plot import Options, caption
from .road_publication_dialog import line


ERRORS = (ValueError, OSError, TypeError, LookupError, AttributeError, ArithmeticError, ezdxf.DXFError)


def grid(labels):
    table = QTableWidget(0, len(labels))
    table.setHorizontalHeaderLabels(labels)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    table.setStyleSheet("QTableWidget {background:white;color:#102a42;font-size:15px;"
                        "selection-background-color:#145b91;selection-color:white;}"
                        "QHeaderView::section {background:#dae5ef;color:#102a42;padding:6px;}")
    return table


def fill(table, rows):
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            table.setItem(i, j, QTableWidgetItem(text))


def action(row, title, fn):
    b = QPushButton(title)
    b.setAutoDefault(False)
    b.clicked.connect(fn)
    row.addWidget(b)
    return b


class Review(QDialog):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.result = None
        self.setWindowTitle("발행 자료 확인   |   "+view.source.revision)
        self.resize(990, 476)
        layout = QVBoxLayout(self)
        entry = QHBoxLayout()
        layout.addLayout(entry)
        self.path = QLineEdit()
        self.path.setStyleSheet("padding:6px;font-size:15px;background:white;color:#102a42;")
        self.path.setPlaceholderText("cad.json이 있는 발행 폴더")
        entry.addWidget(self.path)
        action(entry, "폴더 선택", self.choose)
        action(entry, "다시 확인", self.load)
        self.status = line("발행 폴더에서 판번호·도면·측점표를 확인합니다. 원본은 변경하지 않습니다.")
        layout.addWidget(self.status)
        self.files = grid(("도면", "파일명", "단위", "축척 · 좌표", "표시 위치", "객체", "최장 직선 구간"))
        layout.addWidget(self.files, 1)
        self.files.itemSelectionChanged.connect(self.stations)
        self.ledger = line("")
        layout.addWidget(self.ledger)
        self.pair = line("외부 CAD에서 저장·재개한 DXF는 원본과 별도로 비교합니다.")
        layout.addWidget(self.pair)
        row = QHBoxLayout()
        layout.addLayout(row)
        action(row, "DXF 두 파일 대조", self.compare)
        row.addStretch()
        self.combo = QComboBox()
        self.combo.setMinimumWidth(175)
        row.addWidget(self.combo)
        self.go = action(row, "선택 측점으로", self.accept)
        action(row, "닫기", self.reject)
        self.go.setEnabled(False)
        self.path.textChanged.connect(self.clear)
        self.path.returnPressed.connect(self.load)
        if view.folder:
            self.path.setText(str(view.folder))
            self.load()

    def clear(self):
        self.result = None
        self.files.setRowCount(0)
        self.combo.clear()
        self.go.setEnabled(False)
        self.ledger.clear()
        self.status.setText("발행 폴더를 확인하세요.")

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "발행 폴더 선택", str(self.view.output))
        if folder:
            self.path.setText(folder)
            self.load()

    def load(self):
        self.clear()
        if not self.path.text().strip():
            return
        try:
            result = check(Path(self.path.text().strip()), self.view.source)
            report = result.report
            status = "같은 저장판 · 좌표와 표 대조" if result.same else "다른 판 또는 입력 · 파일 구성과 지문만 확인"
            self.status.setText(report["revision"]+"    /    "+status)
            if result.rows:
                table = report["table"]
                self.ledger.setText(f'{table["basis"]} {table["included"]} / {len(result.rows)}단면 포함'
                                    f'    ·    전 구간 절토 {table["totals"]["cut_m3"]:,.3f} ㎥'
                                    f'    ·    성토 {table["totals"]["fill_m3"]:,.3f} ㎥'
                                    f'    ·    검토 {len(table["review"])}건')
            else:
                self.ledger.setText("별도 표 없음 · 도면만 확인")
            self.result = result
            fill(self.files, result.details)
            kinds = [d[0] for d in result.details]
            self.files.selectRow(kinds.index(self.view.kind) if self.view.kind in kinds else 0)
        except ERRORS as exc:
            self.clear()
            self.status.setText("확인 보류    "+str(exc))

    def stations(self):
        self.combo.clear()
        self.go.setEnabled(False)
        if not self.result or not self.result.same or self.files.currentRow() < 0:
            return
        self.kind = self.result.details[self.files.currentRow()][0]
        data = self.result.report["drawings"][self.kind]
        self.cfg = Options(**data["options"])
        points = {(p["station"], p.get("face")) for p in data["positions"]}
        for i, r in enumerate(self.view.source.rows):
            if (r["station_m"], r["face"]) in points or (r["station_m"], None) in points:
                self.combo.addItem(caption(r), i)
        self.combo.setCurrentIndex(max(0, self.combo.findData(self.view.stations.currentData())))
        self.go.setEnabled(self.combo.count() > 0)

    def accept(self):
        if self.go.isEnabled():
            super().accept()

    def compare(self):
        paths = []
        for title in ("원래 DXF 사본", "재개한 DXF 사본"):
            path, _ = QFileDialog.getOpenFileName(self, title, str(self.view.output), "도면 (*.dxf)")
            if not path:
                return
            paths.append(Path(path))
        try:
            if paths[0].samefile(paths[1]):
                raise ValueError("서로 다른 DXF 사본을 선택하세요.")
            self.pair.setText(" → ".join(p.name for p in paths)+"\n"+compare_pair(*paths))
        except ERRORS as exc:
            self.pair.setText("대조 보류    "+str(exc))
