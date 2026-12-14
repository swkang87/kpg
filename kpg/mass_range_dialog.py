"""현재 단면에서 구간을 지정하고, 전체 재계산을 확인한 사본만 저장한다."""
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QGridLayout,
                               QHBoxLayout, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from designcore.road_materials import ITEMS
from . import mass_range
from .desktop_widgets import button, label
from .mass_adjust import caption
from .road_mass_dialog import _field, _panel


def _num(value):
    if value is None:
        return "미검토"
    return f"{value:,.8f}".rstrip("0").rstrip(".") if value == 0 or abs(value) >= 1e-8 else f"{value:g}"


def _table(headings):
    table = QTableWidget(0, len(headings))
    table.setHorizontalHeaderLabels(headings)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    table.horizontalHeader().setStretchLastSection(True)
    table.setStyleSheet("QTableWidget {background:#17232d;alternate-background-color:#21333f;"
                        "color:white;gridline-color:#39515c;} QHeaderView::section {background:#294453;"
                        "color:white;padding:7px;border:0;}")
    return table


def _fill(table, rows):
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            cell = QTableWidgetItem(value)
            if "→" in value or value == "치수 변경":
                cell.setForeground(QColor("#7df1d9"))
            if "보류" in value or value in ("밖 연결", "누계만"):
                cell.setForeground(QColor("#ffcf80"))
            cell.setToolTip(value)
            table.setItem(i, j, cell)
    table.resizeColumnsToContents()
    for i in range(table.columnCount()-1):
        table.setColumnWidth(i, table.columnWidth(i)+14)
    table.resizeRowsToContents()


class RangeDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.job = self.candidate = None
        self.setWindowTitle("공종별 도로  |  표준횡단 구간 적용")
        self.resize(1160, 690)
        box = QVBoxLayout(self)
        head = QHBoxLayout()
        box.addLayout(head)
        head.addWidget(label("표준횡단 구간 적용", "hero"))
        head.addStretch()
        self.start, self.end = QComboBox(), QComboBox()
        for name, combo in (("시작", self.start), ("끝", self.end)):
            head.addWidget(label(name, "muted"))
            combo.setAccessibleName(name+" 단면")
            combo.addItems([caption(r)+"  /  "+r["template"] for r in editor.rows])
            combo.setCurrentIndex(editor.index)
            combo.currentIndexChanged.connect(self.refresh)
            head.addWidget(combo)
        body = QHBoxLayout()
        box.addLayout(body, 1)
        panel = _panel()
        grid = QGridLayout(panel)
        grid.setVerticalSpacing(7)
        grid.addWidget(label(caption(editor.rows[editor.index])+" 기준 · 선택 항목만 변경", "reading"), 0, 0, 1, 2)
        self.fields = {}
        template = editor.data["templates"][editor.rows[editor.index]["template"]]
        for n, (key, title) in enumerate(mass_range.fields(template).items(), 1):
            check = QCheckBox(title)
            check.setStyleSheet("QCheckBox:checked {color:#7df1d9;font-weight:bold;}"
                               "QCheckBox::indicator:checked {background:#58dfc8;border:3px solid #285655;}"
                               "QCheckBox::indicator:unchecked {background:#19232b;border:1px solid #688492;}")
            field = _field(editor.fields[key].text())
            field.setAccessibleName(title)
            field.setFixedWidth(91)
            field.setStyleSheet("QLineEdit:disabled {color:#839aaa;} QLineEdit:enabled {border:1px solid #58dfc8;}")
            check.setChecked(field.text() != editor.initial[2][key])
            field.setEnabled(check.isChecked())
            check.toggled.connect(field.setEnabled)
            check.toggled.connect(self.refresh)
            field.textChanged.connect(self.refresh)
            self.fields[key] = check, field
            grid.addWidget(check, n, 0)
            grid.addWidget(field, n, 1)
        grid.setRowStretch(grid.rowCount(), 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(panel)
        self.scroll.setMinimumWidth(max(312, panel.minimumSizeHint().width()+25))
        body.addWidget(self.scroll)
        right = QVBoxLayout()
        body.addLayout(right, 1)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(editor.tabs.styleSheet())
        right.addWidget(self.tabs, 1)
        self.targets = _table(["대상", "표준횡단", "치수 변경", "수동 ㎡", "공제", "구조물", "기존 사유"])
        self.areas = _table(["측점", "구분", "절토 ㎡", "성토 ㎡", "경고"])
        self.volumes = _table(["끝 측점", "구분", "거리 m", "앞 구간 절토 ㎥", "앞 구간 성토 ㎥", "환산 누계 ㎥"])
        self.totals = _table(["노선 전체", "변경 전 ㎥", "변경 후 ㎥", "증감 ㎥"])
        for tab, text in ((self.targets, "적용 대상"), (self.areas, "단면적"), (self.volumes, "구간량과 누계"),
                          (self.totals, "공종별 합계")):
            self.tabs.addTab(tab, text)
        self.summary = label("", "reading")
        self.summary.setWordWrap(True)
        right.addWidget(self.summary)
        note = QHBoxLayout()
        box.addLayout(note)
        note.addWidget(label("구간 변경 사유", "muted"))
        self.reason = _field(editor.note.text() if editor.note.text() != editor.initial[1] else "")
        self.reason.setPlaceholderText("기존 수동 면적과 사유를 유지합니다. 이번 치수 변경 사유를 적으세요.")
        self.reason.textChanged.connect(self._ready)
        note.addWidget(self.reason, 1)
        actions = QHBoxLayout()
        box.addLayout(actions)
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        actions.addWidget(self.status, 1)
        self.cancel = button("취소", "", self.reject)
        self.calculate = button("수량 미리보기", "play", self.preview)
        self.apply = button("사본 저장 후 계산", "", self.save, "primary")
        for action in (self.cancel, self.calculate, self.apply):
            action.setAutoDefault(False)
            actions.addWidget(action)
        self.refresh()

    def _selection(self):
        values = {}
        for key, (check, field) in self.fields.items():
            if check.isChecked():
                try:
                    values[key] = float(field.text())
                except ValueError:
                    raise ValueError(check.text()+" 값을 입력하세요.") from None
        return dict(reference=self.editor.index, start=self.start.currentIndex(), end=self.end.currentIndex(),
                    values=values, reason=self.reason.text())

    def _reset(self):
        self.candidate = None
        self.apply.setEnabled(False)
        self.calculate.setEnabled(False)
        self.tabs.setCurrentIndex(0)
        for n in range(1, 4):
            self.tabs.setTabEnabled(n, False)

    def refresh(self):
        self._reset()
        self.counts = None
        self.targets.setRowCount(0)
        self.summary.setText("")
        try:
            selection = self._selection()
            rows = mass_range.targets(self.editor.data, self.editor.rows, **{
                k:v for k,v in selection.items() if k != "reason"})
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        lines = []
        blocked = changed = 0
        for r in rows:
            change = [f"{c['field']}   {_num(c['before'])} → {_num(c['after'])}" for c in r["changes"]]
            if r["blocked"]:
                blocked += 1
                change.extend("보류 · "+msg for msg in r["blocked"])
            elif change:
                changed += 1
            manual = [ITEMS[k]+" "+_num(v) for k,v in r["manual_m2"].items() if v is not None]
            lines.append([r["caption"], r["template"], "\n".join(change) or "유지", "\n".join(manual) or "자동",
                          "있음" if r["deduction"] else "—", str(r["structures"]), r["previous_note"] or "—"])
        _fill(self.targets, lines)
        self.summary.setText(f"선택 {len(rows)}개    ·    변경 {changed}개    ·    보류 {blocked}개")
        self.counts = changed, blocked
        self._ready()

    def _ready(self):
        if self.counts is None:
            return
        self._reset()
        changed, blocked = self.counts
        if blocked:
            self.status.setText("보류 단면이 있습니다. 범위를 나누거나 선택 항목을 조정하세요.")
        elif not changed:
            self.status.setText("왼쪽에서 바꿀 항목을 체크하고 새 값을 입력하세요.")
        elif not self.reason.text().strip():
            self.status.setText("구간 변경 사유를 입력하세요.")
        else:
            self.calculate.setEnabled(True)
            self.status.setText("수량 미리보기에서 앞뒤 연결 구간까지 확인하세요.")

    def _busy(self, busy):
        for widget in (self.start, self.end, self.scroll, self.reason, self.cancel, self.calculate):
            widget.setEnabled(not busy)

    def preview(self):
        from .desktop import Job
        if self.job or not self.calculate.isEnabled():
            return
        selection = self._selection()
        e = self.editor
        args = e.data, e.rows, e.totals, e.path.parent, e.tracked
        self.candidate = None
        self.apply.setEnabled(False)
        self._busy(True)
        self.status.setText("전 단면과 구간량을 다시 계산하고 있습니다.")
        self.request = selection
        self.job = Job(lambda _: mass_range.preview(*args, **selection), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        try:
            current = self._selection()
        except ValueError:
            current = None
        if self.request != current:
            self.refresh()
            return
        if job.error:
            self.status.setText(str(job.error))
            return
        self.candidate = job.result
        _, report = self.candidate
        areas, volumes, totals = [], [], []
        for r in report["impacts"]:
            def pair(key):
                a, b = r["before"][key], r["after"][key]
                return _num(a) if a == b else _num(a)+" → "+_num(b)
            if r["kind"] != "누계만":
                areas.append([r["caption"], r["kind"], pair("cut_m2"), pair("fill_m2"),
                              "\n".join(r["warnings"]) or "—"])
            volumes.append([r["caption"], r["kind"], _num(r["length_m"]), pair("cut_m3"),
                            pair("fill_m3"), pair("cumulative_m3")])
        for key, name in mass_range.QUANTITIES.items():
            a, b = report["before"][key], report["after"][key]
            totals.append([name, _num(a), _num(b), _num(b-a if a is not None and b is not None else None)])
        for table, lines in ((self.areas, areas), (self.volumes, volumes), (self.totals, totals)):
            _fill(table, lines)
        for n in range(1, 4):
            self.tabs.setTabEnabled(n, True)
        self.tabs.setCurrentWidget(self.volumes)
        self.summary.setText("     ·     ".join(
            f"{name}  {report['before'][key]:,.3f} → {report['after'][key]:,.3f} ㎥"
            for key, name in (("cut_m3", "노선 절토"), ("fill_m3", "성토"))))
        self.status.setText(("검토 필요 · "+report["issues"][0]) if report["issues"] else
                            "앞 구간은 해당 측점에서 끝납니다. 원판은 유지됩니다.")
        self.apply.setEnabled(True)

    def save(self):
        if self.candidate is None or self.job:
            return
        try:
            project, report = self.candidate
            self.editor.store(project, {}, report)
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()

    def reject(self):
        if not self.job:
            super().reject()
