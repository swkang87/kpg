"""단지 편집기의 선택을 그대로 받아 단면과 블록의 수량을 대조한다."""
from PySide6.QtCore import Qt, QSettings, QSignalBlocker, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLineEdit, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from designcore.revisions import fingerprint
from designcore.site_parts import compare, delta, identity

from .desktop_widgets import button, label
from .sheet_compare import Trace
from .sheet_compare_panel import ComparisonPanel
from .site_review_book import section
from .site_review_page import COLUMNS, fmt, geometry, location, publish, table


def _selection(row):
    if "block_id" in row:
        return identity(row)
    return (None, row["station_m"], row["face"], row["e_m"], row["n_m"], row["right_e"], row["right_n"])


def remember(digest, row):
    if digest:
        QSettings("KPG", "site").setValue("selection/"+digest, fingerprint(list(_selection(row))))


def recalled(digest, rows):
    value = QSettings("KPG", "site").value("selection/"+digest) if digest else None
    if value:
        return next((_selection(r)[:3] for r in rows if fingerprint(list(_selection(r))) == value), None)


def _traces(item, neighbours):
    row = item["row"]
    old = item["old"] and item["old"]["row"]
    if row["issue"] or len(row["design"]) < 2:
        return []

    def line(role, name, a, b):
        return Trace(role, name, tuple(map(tuple, a)), tuple(map(tuple, b)), a != b)

    traces = []
    if old and not old["issue"] and len(old["design"]) > 1:
        traces.append(line("design", "계획 전 → 후", old["design"], row["design"]))
        if old["ground"] != row["ground"]:
            traces.append(line("old", "지반 전 → 후", old["ground"], row["ground"]))
    traces.append(line("ground", "지반 → 계획", row["ground"], row["design"]))
    # 경계의 양면은 토적표 비교와 구분한다. 공통 본체 폭 안의 계획고만 대조한다.
    for other in neighbours:
        left = max(row["left_m"], other["left_m"])
        right = min(row["right_m"], other["right_m"])
        if left >= right or other["issue"] or {other["face"], row["face"]} != {"before", "after"}:
            continue
        def edge(r):
            levels = dict(r["design"])
            a, b = r["left_m"], r["right_m"]
            return [(x, levels[a]+(levels[b]-levels[a])*(x-a)/(b-a)) for x in (left, right)]
        before, after = (row, other) if row["face"] == "before" else (other, row)
        traces.append(line("boundary", f'단차 {before["block_id"]} → {after["block_id"]}',
                           edge(before), edge(after)))
    return traces


class SiteReviewDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("KPG   |   단지 수량 대조")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        size = self.screen().availableGeometry()
        self.resize(min(1300, size.width()-20), min(855, size.height()-60))
        self.review = compare(editor.doc.baseline, editor.record)
        self.rows = self.review["rows"]
        self.slopes = {b["id"]: b.get("slope") for b in editor.state.project["blocks"]}
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(label("단지 수량 대조", "title"))
        bar.addStretch()
        self.total = label()
        bar.addWidget(self.total)
        split = QSplitter()
        layout.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([320, 940])
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        side, main = QVBoxLayout(left), QVBoxLayout(right)
        for box in side, main:
            box.setContentsMargins(0, 0, 0, 0)
        find = QLineEdit()
        find.setPlaceholderText("블록 · 측점 · 변경 상태 찾기")
        side.addWidget(find)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["횡단 선택", "변경 내역"])
        self.list.setRootIsDecorated(False)
        self.list.setAlternatingRowColors(True)
        self.list.setUniformRowHeights(True)
        self.list.setColumnWidth(0, 172)
        self.list.setStyleSheet("""
            QTreeView {background:#172128; alternate-background-color:#1d2932;
                       color:#e6eef1; border:1px solid #374854;}
            QTreeView::item {height:28px}
            QTreeView::item:selected {background:#17665f; color:#ffffff}
            QTreeView::indicator:checked {background:#57dbc7; border:3px solid #205c56}
            QTreeView::indicator:unchecked {background:#172128; border:1px solid #678697}
        """)
        side.addWidget(self.list, 1)
        self.entries = []
        self.by_station = {}
        for i, item in enumerate(self.rows):
            row = item["row"]
            if row["face"] != "single":
                key = row["station_m"], *identity(row)[3:]
                self.by_station.setdefault(key, []).append(row)
            node = QTreeWidgetItem([section(row), "미산정" if item["reason"] else item["status"]])
            node.setData(0, Qt.UserRole, i)
            node.setCheckState(0, Qt.Checked if i == editor.index else Qt.Unchecked)
            node.setToolTip(0, f"S{i+1:04}   "+location(row))
            node.setToolTip(1, item["status"]+"  "+item["reason"])
            self.list.addTopLevelItem(node)
            self.entries.append(node)
        find.textChanged.connect(self._filter)
        removed = self.review["removed"]
        if removed:
            gone = button(f"원판에만 있는 측선 {len(removed)}개 보기", "", self._removed)
            side.addWidget(gone)
        picks = QHBoxLayout()
        side.addLayout(picks)
        for name in ("이 블록", "변경분", "해제"):
            picks.addWidget(button(name, "", lambda _, n=name: self.pick(n)))
        self.position = label("", "muted")
        main.addWidget(self.position)
        self.chart = ComparisonPanel()
        self.chart.role.setMaximumWidth(235)
        self.chart.title.setMaximumWidth(200)
        self.chart.amounts.hide()
        self.chart.before.hide()
        self.chart.after.hide()
        self.chart.detail.setChecked(False)
        self.chart.role.currentIndexChanged.connect(self._legend)
        self.chart.original.setText("점선")
        self.chart.edited.setText("실선")
        from .site_locator import Locator
        from .site_profile import Profiles
        from PySide6.QtWidgets import QTabWidget
        self.profiles = Profiles(editor.doc, editor.state.project)
        self.tabs = QTabWidget()
        self.locator = Locator()
        self.tabs.addTab(self.chart, "횡단")
        self.tabs.addTab(self.locator, "위치도 · 종단")
        main.addWidget(self.tabs, 1)
        edges = QHBoxLayout()
        main.addLayout(edges)
        edges.addWidget(label("횡거리 / 표고  (m)", "muted"))
        edges.addStretch()
        self.junction = button("종단 교점", "", lambda: self._inspect())
        edges.addWidget(self.junction)
        self.probes = []
        for i, text in enumerate(("좌 교점", "좌 본체", "중앙", "우 본체", "우 교점")):
            key = button(text, "", lambda _, n=i: self._inspect(n))
            self.probes.append(key)
            edges.addWidget(key)
        self.geometry, self.status = label(), label("", "muted")
        main.addWidget(self.geometry)
        main.addWidget(self.status)
        self.grid = QTableWidget(6, len(COLUMNS))
        self.grid.verticalHeader().hide()
        self.grid.setHorizontalHeaderLabels(COLUMNS)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.setAlternatingRowColors(True)
        self.grid.setSelectionMode(QAbstractItemView.NoSelection)
        self.grid.setFixedHeight(self.grid.horizontalHeader().sizeHint().height()+6*30+16)
        self.grid.verticalHeader().setDefaultSectionSize(30)
        main.addWidget(self.grid)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.count = label("", "muted")
        footer.addWidget(self.count)
        footer.addStretch()
        self.ready = bool(editor.saved_report and editor.saved_report["ledger"]["path"]
                          and not editor._unsaved())
        self.output = button("검토서 묶기", "file-pdf-box", self._export, "primary")
        footer.addWidget(self.output)
        footer.addWidget(button("토적표로 돌아가기", "arrow-left", self.accept))
        self.list.currentItemChanged.connect(self._select)
        self.list.itemChanged.connect(self._count)
        self.list.setCurrentItem(self.entries[max(editor.index, 0)])
        self._count()
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)

    def _filter(self, text):
        for node in self.entries:
            node.setHidden(text.strip().casefold() not in (node.text(0)+" "+node.text(1)).casefold())

    def _removed(self):
        box = QMessageBox(self)
        box.setText("삭제 또는 측선 변경으로 비교에서 제외한 원판 단면입니다.")
        box.setDetailedText("\n".join(section(item["row"])+"   "+location(item["row"])
                                        for item in self.review["removed"]))
        box.exec()

    def selected(self):
        return [i for i, node in enumerate(self.entries) if node.checkState(0) == Qt.Checked]

    def _count(self):
        n = len(self.selected())
        self.count.setText(f"선택 {n} / {len(self.rows)}   ·   "+
                           ("선택 횡단 PDF·PNG와 전체 토적표·DXF" if self.ready else "새 판 저장 후 검토서를 묶을 수 있습니다."))
        self.output.setEnabled(self.ready and n > 0)

    def pick(self, action):
        block = self.rows[self.index]["row"]["block_id"]
        with QSignalBlocker(self.list):
            for node, item in zip(self.entries, self.rows):
                include = ((action == "이 블록" and item["row"]["block_id"] == block)
                           or (action == "변경분" and item["status"] != "동일"))
                node.setCheckState(0, Qt.Checked if include else Qt.Unchecked)
        self._count()

    def _legend(self):
        pair = self.chart.role.currentText().split(" ·")[0]
        names = {"계획 전 → 후": ("전 계획", "후 계획"), "지반 전 → 후": ("전 지반", "후 지반"),
                 "지반 → 계획": ("지반", "계획")}
        a, b = names.get(pair, ("원선", "수정선"))
        if pair.startswith("단차 "):
            a, b = "직전", "직후"
        self.chart.original.setText(a+" · 점선")
        self.chart.edited.setText(b+" · 실선")

    def _inspect(self, index=None):
        self.tabs.setCurrentIndex(0)
        self.chart.inspect(self.hit["offset_m"] if index is None else self.offsets[index])

    def _select(self, node):
        if not node:
            return
        self.index = node.data(0, Qt.UserRole)
        item = self.rows[self.index]
        row = item["row"]
        name = row["block_id"]
        block = self.review["blocks"][name]
        self.total.setText(f'{name}    본체 {block["summary"]["area_m2"]:,.2f} ㎡    /    블록 증감    '
                           f'절토 {fmt(delta(block, "cut_m3"), True)} ㎥     성토 {fmt(delta(block, "fill_m3"), True)} ㎥')
        self.position.setText(f"S{self.index+1:04}    {location(row)}    ·    "+item["status"])
        self.position.setToolTip(self.position.text())
        traces = _traces(item, self.by_station.get((row["station_m"], *identity(row)[3:]), []))
        self.chart.load_lines(section(row), traces, row["issue"] or "경계 꼭짓점 · 본체 폭 0 m")
        from .site_locator import caption
        self.locator.row = row
        self.locator.data = self.profiles.at(row)
        self.locator.update()
        self.hit = self.locator.data[-1]
        self.junction.setEnabled(bool(traces and self.hit))
        self.junction.setToolTip(caption(self.hit))
        self._legend()
        lft, rgt = row["left_m"], row["right_m"]
        self.offsets = row["design"][0][0], lft, (lft+rgt)/2, rgt, row["design"][-1][0]
        if traces:
            self.chart.inspect(self.hit["offset_m"] if self.hit else self.offsets[2])
        for i, probe in enumerate(self.probes):
            probe.setEnabled(bool(traces and (i in (1, 2, 3) or self.slopes[name])))
        edge, finish = geometry(row, self.slopes[name])
        self.geometry.setText(edge)
        self.status.setText(caption(self.hit)+"   ·   "+finish+("   ·   "+item["reason"] if item["reason"] and not row["issue"] else ""))
        for i, values in enumerate(table(item, block)):
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if j:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                cell.setToolTip(value+"    /    — 해당 없음·미산정·비교 범위 다름")
                self.grid.setItem(i, j, cell)

    def _export(self):
        path = QFileDialog.getExistingDirectory(self, "검토서를 저장할 상위 폴더")
        if not path:
            return
        try:
            result = publish(path, self.editor, self.review, self.selected())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "검토서 저장 보류", str(exc))
            return
        self.count.setText("저장 완료   "+result.name)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(result)))

    def done(self, result):
        self.editor.select(self.index)
        super().done(result)
