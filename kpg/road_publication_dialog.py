"""도면 파일명, 출력 양식, 판별 토적표 대조."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox,
                               QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .road_plot import FORMS
from .road_publication import CELL_FIELDS, FIELDS, SHEET_FIELDS, inspect_plot, stem, totals


def line(text):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


def buttons(dialog, layout, ok="확인"):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok)
    box.button(QDialogButtonBox.Cancel).setText("취소")
    box.button(QDialogButtonBox.Ok).setDefault(True)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)


def summary(view):
    src = view.source
    q = totals(src.rows)
    rows = inspect_plot(src, view.plot, view.cfg)
    included = sum(r["도면 포함"] == "포함" for r in rows)
    review = f"토적표 검토 {len(src.review)}건" if src.ledger else "별도 엑셀 없음"
    if src.detail_table:
        review += "   ·   공종별 CSV 별도"
    return (f"{src.project['name']}   /   {src.revision}\n"
            f"도면 {included} / {len(rows)}단면    ·    전 구간 절토 {q['cut_m3']:,.3f} ㎥    "
            f"성토 {q['fill_m3']:,.3f} ㎥    ·    {review}")


class OutputName(QDialog):
    def __init__(self, view, batch):
        super().__init__(view)
        self.setWindowTitle("도면 일괄 출력" if batch else "DXF 출력 파일 선택")
        self.setMinimumWidth(635)
        self.batch = batch
        self.folder = view.output
        self.only = QCheckBox()
        layout = QVBoxLayout(self)
        layout.addWidget(line(summary(view)))
        if not batch and view.kind == "횡단면도" and view.pages.count() > 1:
            self.only.setText(f"현재 장만 DXF 출력   ·   {view.pages.currentText()}   ·   현재 양식과 전 구간 수량 유지")
            layout.addWidget(self.only)
            page = view.pages.currentIndex()+1
            labels = [p["label"] for p in view.plot.positions if p["page"] == page]
            self.scope = line("")
            layout.addWidget(self.scope)
            def describe(single):
                self.scope.setText("현재 장   ·   "+" / ".join(labels) if single
                                   else f"배치 전체   ·   {view.pages.count()}장 {len(view.plot.positions)}단면")
            self.only.toggled.connect(describe)
            describe(False)
        if "cross_detail" in view.source.project and (batch or view.kind == "횡단면도"):
            layout.addWidget(line("상세 횡단은 도면 mm 좌표를 유지하며 삽입 단위는 m입니다. 1/100에서 실거리 1 m는 10칸입니다."))
        else:
            layout.addWidget(line("종횡단은 도면 mm, 평면은 동·북 실좌표 m입니다." if batch else
                                  ("도면 mm   ·   유효범위 800 × 560 mm" if view.plot.doc.units == 4
                                   else "동·북 실좌표 m")))
        if batch:
            layout.addWidget(line("횡단면도 · 종단면도 · 선형도 · 계획평면도\n현재 도면 외에는 전 구간 기본 설정을 사용합니다."))
        else:
            form = QFormLayout()
            self.name = QLineEdit(view.kind+".dxf")
            self.name.setStyleSheet("background:white;color:#102a42;font-size:16px;padding:6px;")
            self.name.setSelection(0, len(view.kind))
            form.addRow("파일 이름(&N)", self.name)
            layout.addLayout(form)
        row = QHBoxLayout()
        self.location = line(str(self.folder))
        row.addWidget(self.location, 1)
        folder = QPushButton("폴더 선택...")
        folder.setAutoDefault(False)
        folder.clicked.connect(self.choose)
        row.addWidget(folder)
        layout.addLayout(row)
        layout.addWidget(line("선택한 폴더 아래 새 발행 폴더를 만듭니다. 기존 파일을 유지합니다."))
        self.table = QCheckBox("전 구간 토적표와 도면 측점표 함께 저장" if view.source.ledger else
                               "전 구간 도면 측점표 함께 저장   ·   원본 엑셀 없음")
        if view.source.detail_table:
            self.table.setText("전 구간 공종별 토적표 CSV와 도면 측점표 함께 저장"
                               + ("   ·   원본 엑셀 포함" if view.source.ledger else ""))
        self.table.setChecked(batch or view.kind == "횡단면도")
        layout.addWidget(self.table)
        self.error = line("")
        self.error.setObjectName("alert")
        layout.addWidget(self.error)
        buttons(self, layout, "저장")
        if not batch:
            self.name.setFocus()

    def choose(self):
        from pathlib import Path
        folder = QFileDialog.getExistingDirectory(self, "발행 상위 폴더", str(self.folder))
        if folder:
            self.folder = Path(folder)
            self.location.setText(folder)

    def accept(self):
        try:
            self.filename = None if self.batch else stem(self.name.text())+".dxf"
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        super().accept()


class OutputForm(QDialog):
    def __init__(self, parent, form):
        super().__init__(parent)
        self.setWindowTitle("횡단면도")
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("출력 양식 선택"))
        self.group = QButtonGroup(self)
        for i, (title, key) in enumerate(zip(FORMS, "ABC")):
            radio = QRadioButton(f"{title}(&{key})")
            self.group.addButton(radio, i)
            layout.addWidget(radio)
            radio.setChecked(title == form)
        layout.addWidget(line("도면 안의 토적표 표시를 선택합니다. 별도 파일은 앞 단계에서 지정합니다."))
        buttons(self, layout)


class CheckTable(QDialog):
    def __init__(self, view):
        super().__init__(view)
        self.setWindowTitle("토적표 확인   /   도면 측점 대조")
        self.resize(1330, 555)
        self.setStyleSheet("""
            QTableWidget {background:white; alternate-background-color:#edf5ff; color:#102a42;
                          gridline-color:#c4d1df; font-size:15px;selection-background-color:#116599;
                          selection-color:white;}
            QHeaderView::section {background:#dae7f2;color:#102a42;font-size:14px;padding:6px;}
        """)
        layout = QVBoxLayout(self)
        layout.addWidget(line(summary(view)))
        layout.addWidget(line("앞 구간은 저장판의 바로 앞 측점부터입니다. 도면에서 제외한 측점도 전 구간 수량에 포함합니다."))
        rows = inspect_plot(view.source, view.plot, view.cfg)
        self.rows = rows
        if view.source.detail_table:
            from .road_detail_items import FIELDS as items
            sums = view.source.detail_table[-1]
            layout.addWidget(line("공종별 토적표   ·   "+"     ".join(f"{k}  {sums[k]}" for k in items[-3:])))
        if view.kind == "횡단면도":
            bar = QHBoxLayout()
            self.key = QComboBox()
            self.key.addItems(["도면번호", "쪽", "측점"])
            if not view.plot.numbers:
                self.key.setCurrentIndex(1)
            self.query = QLineEdit()
            self.query.setAccessibleName("도면번호별 측점 찾기")
            self.query.setPlaceholderText("번호 또는 쪽 입력 · 측점은 일부 입력 가능")
            self.query.setClearButtonEnabled(True)
            self.query.setStyleSheet("background:white;color:#102a42;font-size:16px;padding:5px")
            self.count = QLabel()
            bar.addWidget(self.key)
            bar.addWidget(self.query, 1)
            bar.addWidget(self.count)
            layout.addLayout(bar)
            self.query.textChanged.connect(self.filter_rows)
            self.key.currentIndexChanged.connect(self.filter_rows)
        self.grid = grid = QTableWidget(len(rows), len(FIELDS), self)
        grid.setHorizontalHeaderLabels([s.replace("(", "\n(") for s in FIELDS])
        grid.setAlternatingRowColors(True)
        grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        grid.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, row in enumerate(rows):
            for j, key in enumerate(FIELDS):
                value = row[key]
                text = "-" if value is None else f"{value:,.4f}" if isinstance(value, float) else str(value)
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                grid.setItem(i, j, item)
        grid.ensurePolished()
        grid.resizeColumnsToContents()
        labels = [row[FIELDS[0]] for row in rows]
        labels.append("000+000.0000 직후")
        station_width = max(grid.fontMetrics().horizontalAdvance(s) for s in labels) + 30
        for i in range(len(FIELDS)):
            grid.setColumnWidth(i, max(grid.columnWidth(i)+14, max(164, station_width) if i == 0 else 91))
        grid.horizontalHeader().setMinimumHeight(54)
        if view.kind == "횡단면도":
            for dest, key in enumerate(("쪽", "도면번호", *CELL_FIELDS), 1):
                grid.horizontalHeader().moveSection(grid.horizontalHeader().visualIndex(FIELDS.index(key)), dest)
            for key in CELL_FIELDS:
                grid.setColumnWidth(FIELDS.index(key), 70)
            grid.horizontalHeaderItem(FIELDS.index("단")).setToolTip("같은 세로줄 맨 아래부터 1단입니다.")
        else:
            for key in SHEET_FIELDS + CELL_FIELDS:
                grid.hideColumn(FIELDS.index(key))
        grid.selectRow(view.stations.currentData())
        layout.addWidget(grid, 1)
        notices = list(dict.fromkeys(filter(None, [view.source.warning, ("" if view.source.detail_table else view.source.item_issue),
                                                  *view.source.review, *view.plot.issues])))
        self.notice = line("   ·   ".join(notices))
        self.notice.setObjectName("alert")
        layout.addWidget(self.notice)
        self.stations = view.stations
        grid.cellDoubleClicked.connect(lambda *_: self.accept())
        buttons(self, layout, "선택 측점 확대")

    def filter_rows(self):
        query = self.query.text().strip()
        field = self.key.currentText()
        hits = []
        for i, row in enumerate(self.rows):
            value = row[field]
            match = not query or (query in value if field == "측점" else str(value) == query and value is not None)
            self.grid.setRowHidden(i, not match)
            if match:
                hits.append(i)
        self.count.setText(f"{len(hits)}측점" if hits else "일치하는 측점 없음")
        self.grid.setCurrentCell(hits[0] if hits else -1, 0)

    def accept(self):
        if self.grid.currentRow() < 0 or self.grid.isRowHidden(self.grid.currentRow()):
            self.notice.setText("이동할 측점을 먼저 선택하세요.")
            return
        index = self.stations.findData(self.grid.currentRow())
        if index < 0:
            self.notice.setText("도면에서 제외된 측점입니다. 기본자료에서 범위를 확인하세요.")
            return
        self.stations.setCurrentIndex(index)
        super().accept()
