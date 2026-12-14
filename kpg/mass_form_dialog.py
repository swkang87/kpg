"""출력 항목과 계산값을 함께 보며 계산서 서식을 저장한다."""
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
                               QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)
from designcore.road_materials import ITEMS
from . import mass_forms
from .desktop_widgets import button, label


class FormDialog(QDialog):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.folder = None
        self.setWindowTitle("토공량 계산서   |   출력 선택과 양식")
        self.resize(960, 560)
        box = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(label("토공량 계산서", "hero"))
        head.addStretch()
        head.addWidget(button("기본 양식", "", lambda: self.display(mass_forms.standard())))
        head.addWidget(button("양식 불러오기", "folder-open-outline", self.pick))
        head.addWidget(button("양식만 저장", "", lambda: self.write(True)))
        box.addLayout(head)
        line = QHBoxLayout()
        box.addLayout(line)
        line.addWidget(label("계산서 제목"))
        self.title = QLineEdit()
        self.title.setObjectName("fieldValue")
        line.addWidget(self.title, 1)
        self.digits = QSpinBox()
        self.digits.setRange(0, 6)
        line.addWidget(label("소수 자릿수"))
        line.addWidget(self.digits)
        box.addWidget(label("항목명은 두 번 눌러 수정합니다. 합산할 공종은 같은 줄에 체크하고, 뺄 항목은 체크를 모두 풉니다.", "muted"))
        grid = self.grid = QTableWidget(len(ITEMS), len(ITEMS)+2)
        grid.setHorizontalHeaderLabels(["출력 항목명", *ITEMS.values(), "미리보기 ㎥"])
        grid.verticalHeader().setDefaultSectionSize(43)
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for j in (0, len(ITEMS)+1):
            grid.horizontalHeader().setSectionResizeMode(j,QHeaderView.Fixed)
            grid.setColumnWidth(j,184)
        grid.setSelectionBehavior(QAbstractItemView.SelectRows)
        grid.setStyleSheet("QTableWidget {background:#17232d; color:white; gridline-color:#39515c;}"
                            "QHeaderView::section {background:#294453; color:white; padding:6px; border:0;}"
                            "QLineEdit {background:#273b46; color:white;}")
        box.addWidget(grid, 1)
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        box.addWidget(label("원 계산값과 발행 도서는 유지합니다. 엑셀 집계표와 측점별 계산서를 별도 폴더에 만듭니다.", "muted"))
        foot = QHBoxLayout()
        foot.addStretch()
        self.open = button("저장 폴더", "", self.open_folder)
        self.open.setEnabled(False)
        foot.addWidget(self.open)
        self.print = button("엑셀 계산서 출력", "file-excel-outline", lambda: self.write(False), "primary")
        foot.addWidget(self.print)
        foot.addWidget(button("닫기", "", self.reject))
        box.addLayout(foot)
        self.display(mass_forms.standard())
        grid.itemChanged.connect(self.update_preview)
        self.digits.valueChanged.connect(self.update_preview)
        self.title.textChanged.connect(self.update_preview)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

    def display(self, form):
        mass_forms.validate(form)
        with QSignalBlocker(self.grid), QSignalBlocker(self.digits), QSignalBlocker(self.title):
            self.title.setText(form["title"])
            self.digits.setValue(form["digits"])
            for n in range(len(ITEMS)):
                g = form["groups"][n] if n < len(form["groups"]) else {"label":"", "items":[]}
                self.grid.setItem(n, 0, QTableWidgetItem(g["label"]))
                for col, key in enumerate(ITEMS, 1):
                    item = QTableWidgetItem()
                    item.setFlags(Qt.ItemIsUserCheckable|Qt.ItemIsEnabled|Qt.ItemIsSelectable)
                    item.setCheckState(Qt.Checked if key in g["items"] else Qt.Unchecked)
                    self.grid.setItem(n,col,item)
        self.update_preview()

    def collect(self):
        groups, active = [], []
        for n in range(len(ITEMS)):
            keys = [k for j,k in enumerate(ITEMS,1) if self.grid.item(n,j).checkState() == Qt.Checked]
            if keys:
                groups.append(dict(label=self.grid.item(n,0).text().strip(), items=keys))
                active.append(n)
        return mass_forms.validate(dict(format=mass_forms.FORM, title=self.title.text().strip(),
                                        digits=self.digits.value(), groups=groups)), active

    def update_preview(self):
        self.print.setEnabled(False)
        with QSignalBlocker(self.grid):
            for n in range(len(ITEMS)):
                self.grid.takeItem(n, len(ITEMS)+1)
            try:
                form, active = self.collect()
                totals = mass_forms.summary(self.view.record["sections"], form)
                for n, (_, _, amount) in zip(active, totals):
                    cell = QTableWidgetItem(f"{amount:,.{self.digits.value()}f}")
                    cell.setFlags(Qt.ItemIsEnabled)
                    cell.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                    self.grid.setItem(n,len(ITEMS)+1,cell)
                self.print.setEnabled(True)
                self.status.setText(f"출력 {len(active)}항목   ·   계수 적용 전 구간량   ·   표시 자릿수만 변경")
            except ValueError as exc:
                self.status.setText(str(exc))

    def pick(self):
        file, _ = QFileDialog.getOpenFileName(self, "저장한 계산서 양식", str(self.view.saved_folder.parent), "서식 (*.json)")
        if file:
            try:
                self.display(mass_forms.load_form(Path(file)))
            except (ValueError, OSError) as exc:
                self.status.setText(str(exc))

    def write(self, template_only):
        try:
            form, _ = self.collect()
            self.folder = mass_forms.publish(self.view, form, template_only=template_only)
            self.open.setEnabled(True)
            self.status.setText(("양식 저장    " if template_only else "계산서와 양식 저장    ")+str(self.folder))
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))
