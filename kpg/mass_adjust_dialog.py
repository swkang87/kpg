"""편집용 엑셀과 구간 도구에서 넘어온 후보를 같은 표에서 선택한다."""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QTabWidget, QWidget,
                               QHeaderView, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout)

from designcore.road_materials import ITEMS
from . import design_road, mass_adjust, mass_exchange
from .design_task import _verify_inputs
from .desktop_widgets import button, label
from .mass_review_page import legend
from .road_mass_review import _Chart
from .road_navigation import StationField


def _number(v):
    return "미검토" if v is None else f"{v:,.6f}".rstrip("0").rstrip(".")


def _area(row, key, value):
    return "자동 "+_number(row["auto_m2"][key]) if value is None else "수동 "+_number(value)


class Adjustment(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.rows = editor.rows
        self.data = editor.calculated
        self.extra = {}
        self.changes = {}
        self.chosen = {}
        self.after = None
        self.setWindowTitle("토공량조정   |   변경할 단면 선택")
        self.resize(1120, 670)
        box = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.tabs.setStyleSheet("""
            QTabWidget::pane { background:#21303a; border:1px solid #39515c; }
            QTabBar::tab { background:#293944; color:#c4d7e1; padding:9px 16px; margin-right:2px; }
            QTabBar::tab:selected { background:#164947; color:#7df1d9; border-bottom:2px solid #58dfc8; }
            QWidget#tools { background:#21303a; }
        """)
        box.addWidget(self.tabs)
        excel = QWidget()
        excel.setObjectName("tools")
        self.tabs.addTab(excel, "엑셀 입출력")
        files = QVBoxLayout(excel)
        top = QHBoxLayout()
        files.addLayout(top)
        top.addWidget(label("한 공종씩 편집", "reading"))
        self.item = QComboBox()
        for key, name in ITEMS.items():
            self.item.addItem(name, key)
        self.item.setCurrentIndex(editor.item.currentIndex())
        top.addStretch()
        top.addWidget(label("출력 공종", "muted"))
        top.addWidget(self.item)
        top.addWidget(button("편집용 엑셀 저장", "file-excel-outline", self.export))
        self.open = button("폴더 열기", "folder-open-outline", self.show_folder)
        self.open.setEnabled(False)
        top.addWidget(self.open)
        top.addWidget(button("엑셀파일 입력", "file-import-outline", self.pick, "primary"))
        files.addWidget(label(mass_exchange.HELP, "muted"))
        self._tools()
        self.source = label("먼저 한 공종을 내보내고 엑셀에서 수정한 사본을 여세요.", "reading")
        self.source.setWordWrap(True)
        box.addWidget(self.source)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("적용", "측점", "공종", "현재 채택 ㎡", "변경 후보 ㎡"))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 56)
        self.table.setMinimumWidth(524)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet("QTableWidget {background:#17232d;alternate-background-color:#21333f;"
                                "color:white;gridline-color:#39515c;} QHeaderView::section {background:#294453;"
                                "color:white;padding:6px;border:0;}")
        body = QHBoxLayout()
        box.addLayout(body, 1)
        left, right = QVBoxLayout(), QVBoxLayout()
        body.addLayout(left, 53)
        body.addLayout(right, 47)
        left.addWidget(self.table)
        sel = QHBoxLayout()
        left.addLayout(sel)
        self.count = label("변경 0건", "reading")
        sel.addWidget(self.count, 1)
        sel.addWidget(button("전체 선택", "", lambda: self.check_all(True)))
        sel.addWidget(button("해제", "", lambda: self.check_all(False)))
        self.focus = label("선택한 단면", "reading")
        right.addWidget(self.focus)
        self.chart = _Chart()
        self.chart.setMinimumSize(420, 165)
        self.chart.setMaximumHeight(205)
        right.addWidget(self.chart, 1)
        self.areas = label("", "muted")
        self.areas.setWordWrap(True)
        right.addWidget(self.areas)
        self.detail = label("", "reading")
        self.detail.setWordWrap(True)
        right.addWidget(self.detail)
        self.status = label("선택한 단면만 사본에 반영합니다.", "reading")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        foot = QHBoxLayout()
        box.addLayout(foot)
        self.note = StationField()
        self.note.setObjectName("fieldValue")
        self.note.setPlaceholderText("선택한 단면에 기록할 공통 변경 사유")
        foot.addWidget(label("사유", "muted"))
        foot.addWidget(self.note, 1)
        foot.addWidget(button("취소", "", self.reject))
        self.apply = button("사본 저장 후 계산", "play", self.save, "primary")
        self.apply.setEnabled(False)
        foot.addWidget(self.apply)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
        self.table.itemChanged.connect(self.calculate)
        self.table.currentCellChanged.connect(self.inspect)
        self.tabs.currentChanged.connect(self._reset)
        self._reset()

    def _tools(self):
        panel = QWidget()
        panel.setObjectName("tools")
        self.tabs.addTab(panel, "보조기능 · 구간 조정")
        layout = QVBoxLayout(panel)
        limits, items = QHBoxLayout(), QHBoxLayout()
        layout.addLayout(limits)
        layout.addLayout(items)
        self.start, self.end = QComboBox(), QComboBox()
        for name, box in (("시작", self.start), ("끝", self.end)):
            limits.addWidget(label(name, "muted"))
            box.setAccessibleName(name+" 단면")
            box.addItems([mass_adjust.caption(r) for r in self.rows])
            box.setCurrentIndex(self.editor.index)
            limits.addWidget(box, 1)
        self.method = QComboBox()
        for key, title in (("zero","0 설정"), ("clear","자동값 복원"), ("swap","항목간 교환"),
                           ("add","항목간 덧셈"), ("subtract","항목간 뺄셈")):
            self.method.addItem(title, key)
        items.addWidget(self.method)
        self.first, self.second, self.target = QComboBox(), QComboBox(), QComboBox()
        self.operator, self.arrow = label(""), label("→")
        for n, box in enumerate((self.first, self.second, self.target)):
            box.setAccessibleName(("첫 공종", "둘째 공종", "결과 공종")[n])
            for key, name in ITEMS.items():
                box.addItem(name, key)
            box.setCurrentIndex(n)
            if n:
                items.addWidget(self.operator if n == 1 else self.arrow)
            items.addWidget(box)
        items.addStretch()
        items.addWidget(button("변경 후보 보기", "calculator", self.propose, "primary"))
        for box in (self.start, self.end, self.method, self.first, self.second, self.target):
            box.currentIndexChanged.connect(self._reset)

    def _reset(self):
        method = self.method.currentData()
        self.operator.setText({"swap":"↔", "add":"+", "subtract":"−"}.get(method, ""))
        for w in (self.operator, self.second):
            w.setVisible(method in ("swap", "add", "subtract"))
        for w in (self.arrow, self.target):
            w.setVisible(method in ("add", "subtract"))
        self.populate({}, ("시작과 끝 단면을 모두 포함합니다. 직전과 직후를 따로 선택할 수 있습니다."
                           if self.tabs.currentIndex() else "공종을 골라 저장한 뒤 수정한 엑셀 사본을 여세요."))

    def propose(self):
        method = self.method.currentData()
        self._reset()
        try:
            _verify_inputs(self.editor.tracked)
            changes = mass_adjust.range_changes(self.rows, self.start.currentIndex(), self.end.currentIndex(),
                                                method, self.first.currentData(), self.second.currentData(),
                                                self.target.currentData())
            title = self.method.currentText()+"    ·    "+self.start.currentText()+" ~ "+self.end.currentText()
            if method in ("add", "subtract"):
                title += "    ·    원래 두 항목도 합계에 남습니다. 결과 공종과 중복 계상을 확인하세요."
            elif method == "swap":
                title += "    ·    두 채택 면적을 맞바꿔 수동값으로 기록합니다."
            self.populate(changes, title)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def export(self):
        try:
            _verify_inputs(self.editor.tracked)
            self.output = mass_exchange.export(self.editor.output, self.data, self.rows, self.item.currentData())
            self.open.setEnabled(True)
            self.status.setText("편집용 사본 저장 완료    "+str(self.output))
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def show_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output.parent)))

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "수정한 토공량조정 엑셀", str(
            self.output.parent if self.open.isEnabled() else self.editor.output), "Excel (*.xlsx)")
        if path:
            self.load(Path(path))

    def load(self, path):
        self.populate({}, "입력 대조 중")
        try:
            _verify_inputs(self.editor.tracked)
            key, changes, extra = mass_exchange.read(path, self.data, self.rows)
            self.item.setCurrentIndex(self.item.findData(key))
            self.populate(changes, f"{path.name}   /   {ITEMS[key]}   ·   {len(changes)}단면 변경", extra)
        except (OSError, ValueError) as exc:
            self.source.setText("엑셀 입력 보류")
            self.status.setText(str(exc))

    def populate(self, changes, title, extra=None):
        self.source.setText(title)
        self.changes, self.extra = changes, extra or {}
        self.keys = sorted(changes)
        self.note.clear()
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self.keys))
            for n, i in enumerate(self.keys):
                patch, row = changes[i], self.rows[i]
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
                check.setCheckState(Qt.Unchecked)
                self.table.setItem(n, 0, check)
                self.table.setRowHeight(n, 30+22*(len(patch)-1))
                for j, text in enumerate((mass_adjust.caption(row), "\n".join(ITEMS[k] for k in patch),
                        "\n".join(_area(row, k, row["manual_m2"].get(k)) for k in patch),
                        "\n".join(_area(row, k, v) for k, v in patch.items())), 1):
                    cell = QTableWidgetItem(text)
                    cell.setToolTip(text)
                    self.table.setItem(n, j, cell)
            if self.keys:
                self.table.selectRow(0)
        self.calculate()

    def check_all(self, checked):
        with QSignalBlocker(self.table):
            for n in range(len(self.keys)):
                self.table.item(n, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.calculate()

    def calculate(self):
        self.chosen = {i: self.changes[i] for n, i in enumerate(self.keys)
                       if self.table.item(n, 0).checkState() == Qt.Checked}
        self.count.setText(f"적용 {len(self.chosen):,} / 후보 {len(self.keys):,}단면")
        self.apply.setEnabled(False)
        self.after = None
        if not self.chosen:
            self.status.setText("적용할 단면에 체크하세요." if self.keys else "적용할 변경이 없습니다.")
        else:
            try:
                self.after, totals = mass_adjust.preview(self.data, self.rows, self.chosen)
                self.status.setText("선택 반영 후 노선 전체    절토 "+_number(totals["cut_m3"])+
                                    " ㎥    성토 "+_number(totals["fill_m3"])+" ㎥    환산 누계 "+
                                    _number(totals["cumulative_m3"])+" ㎥")
                self.apply.setEnabled(True)
            except ValueError as exc:
                self.status.setText("계산 보류    "+str(exc))
        self.inspect()

    def inspect(self):
        n = self.table.currentRow()
        self.chart.lines = ()
        self.detail.clear()
        self.areas.clear()
        self.focus.setText("선택한 단면")
        if 0 <= n < len(self.keys):
            i = self.keys[n]
            row = self.rows[i]
            self.focus.setText(mass_adjust.caption(row) + ("   ·   선택" if i in self.chosen else "   ·   미선택"))
            self.chart.lines = legend(row)
            self.areas.setText("  ·  ".join(f"{ITEMS[k]}  {_area(row, k, row['manual_m2'].get(k))}  →  "
                                          f"{_area(row, k, value)} ㎡" for k, value in self.changes[i].items()))
            self._impact(i)
        self.chart.update()

    def _impact(self, i):
        if self.chosen and i not in self.chosen:
            self.detail.setText("이 단면의 후보값은 선택 합계에서 제외됩니다.")
            return
        if self.chosen and self.after is None:
            return
        try:
            # 체크 전에는 보고 있는 한 행의 효과를 보여 준다.
            after = self.after or mass_adjust.preview(self.data, self.rows, {i:self.changes[i]})[0]
        except ValueError as exc:
            self.detail.setText(str(exc))
            return
        lines = ["선택 전체 증감  (㎥)" if self.chosen else "이 행만 적용할 때의 증감  (㎥)"]
        for n, name in ((i, "앞"), (i+1, "뒤")):
            if not 0 < n < len(after):
                lines.append(name+" 구간 없음")
                continue
            old, new = self.rows[n], after[n]
            def diff(k):
                return "미검토" if old[k] is None else f"{new[k]-old[k]:+,.3f}"
            lines.append(f"{name} {old['length_m']:g}m    절토 {diff('cut_m3')}    성토 {diff('fill_m3')}    누계 {diff('cumulative_m3')}")
        self.detail.setText("\n".join(lines))

    def save(self):
        if not self.chosen or not self.apply.isEnabled():
            return
        try:
            text = design_road._label(self.note.text().strip(), "변경 사유")
            _verify_inputs(self.extra)
            data = mass_adjust.apply_edits(deepcopy(self.editor.data), self.rows, self.chosen, text)
            self.editor.store(data, self.extra)
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            self.status.setText("저장 보류    "+str(exc))
            return
        self.accept()
