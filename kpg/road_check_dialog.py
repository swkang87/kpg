"""도면 창에서 발행 자료 확인과 재개본 대조."""
from pathlib import Path

import ezdxf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .road_check import changes, check, compare_pair, insert_factors, insertion_note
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
    table.horizontalHeader().setMinimumSectionSize(72)
    table.horizontalHeader().setStretchLastSection(True)
    table.setStyleSheet("QTableWidget {background:white;color:#102a42;font-size:15px;"
                        "selection-background-color:#145b91;selection-color:white;}"
                        "QTableWidget::item {padding:2px 7px;}"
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
        self.diff = action(row, "이전 발행판 대조", self.previous)
        self.diff.setEnabled(False)
        row.addStretch()
        self.combo = QComboBox()
        self.combo.setMinimumWidth(175)
        row.addWidget(self.combo)
        self.go = action(row, "선택 측점으로", self.accept)
        action(row, "닫기", self.reject)
        self.go.setEnabled(False)
        self.path.textChanged.connect(self.clear)
        self.path.returnPressed.connect(self.load)
        from .road_navigation import last_publication
        folder = view.folder or last_publication(view.source)
        if folder:
            self.path.setText(str(folder))
            self.load()
            if not view.folder and self.result:
                self.status.setText("직전 발행   /   " + self.status.text())

    def clear(self):
        self.result = None
        self.diff.setEnabled(False)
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
            status = ("같은 저장판 · 좌표와 표 대조" if result.rows else "같은 저장판 · 좌표 대조")
            if not result.same:
                status = "다른 판 또는 입력 · 파일 구성과 지문만 확인"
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
            self.diff.setEnabled(bool(result.same and result.rows))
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

    def previous(self):
        dialog = Difference(self)
        try:
            if dialog.exec():
                basis = self.result.report["table"]["basis"]
                self.files.selectRow([d[0] for d in self.result.details].index(basis))
                self.combo.setCurrentIndex(self.combo.findText(dialog.label))
                if self.combo.currentIndex() >= 0:
                    self.accept()
        finally:
            dialog.deleteLater()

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


class Difference(QDialog):
    def __init__(self, review):
        super().__init__(review)
        self.review = review
        self.setWindowTitle("이전 발행판 대조   |   측점표와 검토 내역")
        self.resize(960, 595)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.path = QLineEdit()
        self.path.setPlaceholderText("이전 발행 폴더")
        self.path.setStyleSheet("padding:6px;font-size:15px;background:white;color:#102a42;")
        row.addWidget(self.path)
        action(row, "폴더 선택", self.choose)
        action(row, "대조", self.load)
        self.status = line("같은 과업·노선의 다른 발행 폴더를 선택하세요.")
        layout.addWidget(self.status)
        self.filter = QComboBox()
        self.filter.addItems(["모든 차이", "도면 배치와 출력 범위", "측점·단면·구간", "검토 내역"])
        self.filter.currentIndexChanged.connect(self.filter_rows)
        layout.addWidget(self.filter)
        self.table = grid(("측점", "구분", "항목", "이전", "현재"))
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.table)
        layout.addWidget(line("앞 구간은 해당 측점에서 끝납니다. 검토 유지 항목은 두 판 모두에 남아 있습니다."))
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        bottom.addStretch()
        self.go = action(bottom, "현재 도면 측점으로", self.accept)
        self.go.setEnabled(False)
        action(bottom, "닫기", self.reject)
        self.included = {r["측점"] for r in review.result.rows if r["도면 포함"] == "포함"}
        self.path.textChanged.connect(self.clear)
        self.path.returnPressed.connect(self.load)
        self.table.itemSelectionChanged.connect(self.select)
        self.table.doubleClicked.connect(self.accept)

    def clear(self):
        self.go.setEnabled(False)
        self.status.clear()
        self.table.setRowCount(0)

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "이전 발행 폴더", str(self.review.result.folder.parent))
        if folder:
            self.path.setText(folder)
            self.load()

    def load(self):
        self.clear()
        if not self.path.text().strip():
            return
        try:
            source = self.review.view.source
            old = check(self.path.text().strip(), source)
            new = check(self.review.result.folder, source)
            if new.report != self.review.result.report:
                raise ValueError("현재 발행 폴더를 다시 확인하세요.")
            rows = changes(old, new)
            a, b = (p.report["table"]["totals"] for p in (old, new))
            count = sum(1 for r in rows if r[0] != "전 구간")
            placement = sum(r[1] in ("도면 배치", "출력 범위") for r in rows)
            self.status.setText(f'{old.report["revision"]}   →   {new.report["revision"]}\n'
                                f'절토 {a["cut_m3"]:,.3f} → {b["cut_m3"]:,.3f} ㎥   ·   '
                                f'성토 {a["fill_m3"]:,.3f} → {b["fill_m3"]:,.3f} ㎥   ·   측점표 변경 {count}칸'
                                f'   (배치·범위 {placement}칸)')
            fill(self.table, rows)
            self.filter_rows()
        except ERRORS as exc:
            self.status.setText("대조 보류    "+str(exc))

    def filter_rows(self):
        first = -1
        for i in range(self.table.rowCount()):
            kind = self.table.item(i,1).text()
            group = 1 if kind in ("도면 배치", "출력 범위") else 3 if kind.startswith("검토") else 2
            visible = self.filter.currentIndex() in (0,group)
            self.table.setRowHidden(i, not visible)
            if visible and first == -1:
                first = i
        self.table.setCurrentCell(first, 0)
        self.select()

    def select(self):
        item = self.table.item(self.table.currentRow(), 0)
        self.label = item.text() if item else ""
        self.go.setEnabled(self.label in self.included)

    def accept(self):
        if self.go.isEnabled():
            super().accept()


class LayoutReview(QDialog):
    def __init__(self, view, plot, printing=False):
        super().__init__(view)
        self.setWindowTitle("횡단면도 출력 전 점검")
        self.resize(810, 425)
        layout = QVBoxLayout(self)
        rows = plot.layout_checks
        count = sum(bool(r["notes"]) for r in rows)
        layout.addWidget(line(f'{rows[-1]["page"]}장   ·   {len(rows)}단면   ·   배치 확인 {count}단면'))
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.pages = QComboBox()
        self.pages.addItem("모든 장")
        for page in range(1,rows[-1]["page"]+1):
            code = f" · {plot.numbers[page-1]}번" if plot.numbers else ""
            self.pages.addItem(f"{page}쪽"+code)
        self.warnings = QCheckBox("경고만 보기")
        self.count = line("")
        controls.addWidget(self.pages)
        controls.addWidget(self.warnings)
        controls.addWidget(self.count, 1)
        self.table = grid(("쪽", "도면번호", "세로줄·단", "측점", "문자 · 표 배치"))
        fill(self.table, [(str(r["page"]), str(plot.numbers[r["page"]-1]) if plot.numbers else "—",
                           f'{p["column"]}줄 {p["level"]}단',
                           r["label"], " / ".join(r["notes"]) or "표시 경고 없음")
                          for r,p in zip(rows,plot.positions,strict=True)])
        self.table.setWordWrap(True)
        self.table.resizeRowsToContents()
        layout.addWidget(self.table)
        self.table.selectRow(next((i for i, r in enumerate(rows) if r["notes"]), 0))
        layout.addWidget(line("문자 폭은 추정치입니다. 외부 CAD의 실제 글꼴과 인쇄 배율을 확인하세요."))
        self.plot = plot
        insertion = QHBoxLayout()
        layout.addLayout(insertion)
        mm, m = insert_factors(plot.doc.units)
        insertion.addWidget(line(f"삽입 자동 배율  ·  KPG (mm)    mm 대상 {mm:g}배    m 대상 {m:g}배"), 1)
        action(insertion, "외부 DXF 삽입 배율 확인...", self.inspect_units)
        self.units_note = line("AutoCAD 사용자 배율 1 기준입니다. 원도와 발행 파일은 변경하지 않습니다.")
        self.units_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.units_note)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        if printing:
            action(bottom, "확인 후 출력", self.accept)
        bottom.addStretch()
        self.go = action(bottom, "측점으로 이동", lambda: self.done(2))
        action(bottom, "취소" if printing else "닫기", self.reject)
        self.table.doubleClicked.connect(self.go.click)
        self.pages.currentIndexChanged.connect(self.filter_rows)
        self.warnings.toggled.connect(self.filter_rows)
        self.filter_rows()

    def filter_rows(self):
        page = self.pages.currentIndex()
        visible = []
        for i, row in enumerate(self.plot.layout_checks):
            show = (not page or row["page"] == page) and (not self.warnings.isChecked() or row["notes"])
            self.table.setRowHidden(i, not show)
            if show:
                visible.append(i)
        self.count.setText(f"표시 {len(visible)}단면   ·   목록만 좁히며 출력 범위는 유지합니다.")
        self.go.setEnabled(bool(visible))
        if self.table.currentRow() not in visible:
            self.table.setCurrentCell(visible[0] if visible else -1,0)

    def inspect_units(self):
        path, _ = QFileDialog.getOpenFileName(self, "삽입 단위를 확인할 외부 DXF 사본", "", "도면 (*.dxf)")
        if not path:
            return
        try:
            self.units_note.setText(Path(path).name + "   ·   " + insertion_note(self.plot, path))
        except ERRORS as exc:
            self.units_note.setText("삽입 배율 확인 보류    " + str(exc))
