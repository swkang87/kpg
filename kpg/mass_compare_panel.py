"""도로 도서의 측점 목록을 유지한 채 판별 토공선과 채택 수량을 나란히 확인한다."""
from copy import deepcopy

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from . import mass_comparison as compare
from . import sheet_template
from .design_task import _publish, _save
from .desktop_widgets import button, label
from .mass_range_dialog import _fill, _table
from .road_link import outside
from .sheet_compare_panel import ComparisonPanel


class SectionStyle(QDialog):
    """현재 도서의 횡단 서식에서 필요한 값만 바꿔 새 파일로 보관한다."""
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.book = parent
        self.settings = settings
        self.setWindowTitle("횡단면도 서식 사본")
        box = QVBoxLayout(self)
        box.addWidget(label("횡단면도 서식    /    "+settings["paper"], "hero"))
        grid = QGridLayout()
        box.addLayout(grid)
        self.fields = {}
        for n, (key, title) in enumerate((("scale_x","가로 축척 분모"), ("scale_y","세로 축척 분모"),
                                         ("text_mm","글자 높이 mm"), ("decimals","소수 자릿수"),
                                         ("margin_mm","여백 mm"), ("gap_mm","단면 간격 mm"))):
            row, col = divmod(n, 2)
            field = QLineEdit(str(settings[key]))
            field.setObjectName("fieldValue")
            field.setAccessibleName(title)
            grid.addWidget(label(title), row, col*2)
            grid.addWidget(field, row, col*2+1)
            self.fields[key] = field
        for j, text in enumerate(("구분", "레이어", "색상 ACI", "선두께 0.01 mm")):
            grid.addWidget(label(text, "reading"), 3, j)
        self.layers = {}
        for i, (key, title) in enumerate((("design","토공선"), ("ground","원지반"), ("stripped","철거 후"),
                                         ("surface","포장"), ("axis","중심선"), ("text","문자")), 4):
            grid.addWidget(label(title), i, 0)
            for j, k in enumerate(("name", "color", "lineweight"), 1):
                field = QLineEdit(str(settings["layers"][key][k]))
                field.setObjectName("fieldValue")
                field.setAccessibleName(title+" "+k)
                grid.addWidget(field, i, j)
                self.layers[key,k] = field
        self.notice = label("원본은 유지됩니다. 새 서식을 연결하면 대조 화면과 담은 목록이 닫힙니다.", "reading")
        self.notice.setWordWrap(True)
        box.addWidget(self.notice)
        bar = QHBoxLayout()
        bar.addStretch()
        bar.addWidget(button("취소", "", self.reject))
        bar.addWidget(button("서식 사본 연결", "", self.save, "primary"))
        box.addLayout(bar)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)

    def values(self):
        data = deepcopy(self.settings)
        for key, field in self.fields.items():
            data[key] = float(field.text()) if key.endswith("_mm") else int(field.text())
        for (key,k), field in self.layers.items():
            data["layers"][key][k] = field.text() if k == "name" else int(field.text())
        return sheet_template.validate(data)

    def save(self):
        try:
            data = self.values()
            self.book._active()
            parent = self.book.folder.parent
            outside(parent, self.book.folder, self.book.editor.saved_folder)
            folder, _ = _publish(parent, "section-style", lambda f: _save(f/"template.json", data))
            self.path = folder/"template.json"
            self.accept()
        except (ValueError, OSError, OverflowError) as exc:
            self.notice.setText(f"서식 확인    {exc}")


class MassComparison(QWidget):
    def __init__(self, book):
        super().__init__()
        self.book = book
        self.marked = {}
        self.current = None
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.chart = chart = ComparisonPanel()
        chart.before.hide()
        chart.after.hide()
        chart.original.setText("당초 · 점선")
        chart.edited.setText("변경 · 실선")
        box.addWidget(chart, 5)
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QTabBar::tab {background:#263843;color:#c4d7e1;padding:8px 16px;}"
                                "QTabBar::tab:selected {background:#174944;color:#8bfce5;}"
                                "QTabWidget::pane {border:0;}")
        self.materials = _table(("공종", "산출 ㎡", "자동 ㎡", "수동 ㎡", "채택 ㎡", "구간 ㎥"))
        self.quantities = _table(("대상", "당초", "변경", "증감"))
        self.settings = _table(("작도 항목", "당초", "변경"))
        for table, title in ((self.materials,"당초 → 변경"), (self.quantities,"구간·공제·누계"),
                             (self.settings,"구조물·서식")):
            self.tabs.addTab(table, title)
        self.style_button = button("횡단 서식 사본", "", self.edit_style)
        self.tabs.setCornerWidget(self.style_button)
        box.addWidget(self.tabs, 5)
        self.notes = label("", "muted")
        self.notes.setWordWrap(True)
        box.addWidget(self.notes)
        bar = QHBoxLayout()
        self.pick = button("담기", "", self.keep)
        self.all_changes = button("변경·영향 모두 담기", "", self.collect)
        self.clear_button = button("비우기", "", self.clear)
        self.export = button("대조 PDF 저장", "", self.save, "primary")
        self.count = label("", "reading")
        for w in (self.pick, self.all_changes, self.clear_button, self.count, self.export):
            bar.addWidget(w, 1 if w is self.count else 0)
        box.addLayout(bar)
        self.clear()

    def clear(self):
        self.marked.clear()
        self._update()

    def _update(self):
        self.pick.setEnabled(bool(self.current))
        self.pick.setText("담기 해제" if self.current in self.marked else "담기")
        self.count.setText(f"담은 단면  {len(self.marked)}개")
        self.count.setToolTip("\n".join(self.book.by_id[k]["sheet_label"] for k in self.marked))
        self.clear_button.setEnabled(bool(self.marked))
        self.export.setEnabled(bool(self.marked))

    def load(self, item):
        self.current = item["sheet_id"] if item else None
        self._update()
        self.style_button.setEnabled(bool(item))
        self.chart.load_lines(item["sheet_label"] if item else "", compare.traces(item) if item else (),
                              "같은 측선의 당초 도형이 없습니다." if item else "현재 판에 있는 측점을 선택하세요.")
        if not item:
            for table in (self.materials, self.quantities, self.settings):
                table.setRowCount(0)
            self.status.clear()
            self.notes.clear()
            return
        if self.current in self.marked and self.chart.plot.trace:
            role, x = self.marked[self.current]
            line = next(t for t in self.chart.plot.traces if t.role == role)
            self.chart.restore_line((role, line.name), x)
        elif self.chart.plot.trace:
            self.chart.inspect(0.)
        report = self.book.report
        i = self.book.positions[self.current]
        prev = report["stations"][i-1] if i else None
        messages = compare.findings(item, prev)
        self.status.setText("   /   ".join(messages[:3]) + (f"   외 {len(messages)-3}건" if len(messages)>3 else ""))
        self.status.setToolTip("\n".join(messages))
        _fill(self.materials, list(compare.materials(item)))
        _fill(self.quantities, [[title, compare.number(a), compare.number(b), compare.delta(a,b)]
                                for title,a,b in compare.quantities(item, prev)])
        _fill(self.settings, list(compare.style_rows(report, item)))
        for table in (self.quantities, self.settings):
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        old = item.get("previous", {}).get("ledger", {}).get("note","미확인")
        new = item["ledger"]["note"]
        detail = f"당초 사유   {old or '없음'}     /     변경 사유   {new or '없음'}"
        self.notes.setText(detail if len(detail) <= 88 else detail[:85]+"…")
        self.notes.setToolTip(detail)

    def keep(self):
        if self.current in self.marked:
            del self.marked[self.current]
        elif self.current:
            plot = self.chart.plot
            if plot.trace and not plot.reading:
                self.status.setText("횡거리를 입력하고 Enter를 누르세요.")
                return
            self.marked[self.current] = (plot.trace.role, plot.reading.offset) if plot.trace else (None, None)
        self._update()

    def collect(self):
        for row in self.book.report["changes"]:
            station = self.book.by_id.get(row["sheet_id"])
            if station and row["status"] in ("변경", "구간 영향", "추가"):
                self.marked.setdefault(row["sheet_id"], ("design", 0.) if station.get("previous") else (None, None))
        self._update()
        if not self.marked:
            self.status.setText("현재 판에 변경·추가·구간 영향 단면이 없습니다.")

    def save(self):
        from .mass_compare_page import publish
        try:
            book = self.book
            book._active()
            folder, count = publish(book.folder.parent, book.editor, book.edition, self.marked)
            self.status.setText(f"{count}장 저장   {folder.name}")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.status.setText(f"출력 보류    {exc}")

    def edit_style(self):
        try:
            book = self.book
            book._active()
            settings = sheet_template.load(book.folder/"sections/template.json")
            dialog = SectionStyle(book, settings)
            if dialog.exec():
                if not book.previous.text():
                    book.previous.setText(str(book.edition.path))
                book.advanced.setChecked(True)
                book.section_template.setText(str(dialog.path))
                book._message("횡단 서식 사본을 연결했습니다. 도면 일괄 작성을 누르세요.")
            dialog.deleteLater()
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
