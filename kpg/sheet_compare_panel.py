"""횡단면 검산표 안에서 선택한 단면의 같은 위치를 비교한다."""
from bisect import bisect_left, bisect_right

from PySide6.QtCore import QRectF, Qt, Signal, QSignalBlocker
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout,
                               QLineEdit, QVBoxLayout, QWidget)

from .desktop_widgets import button, label
from .sheet_compare import (first_offset, interval_title, offsets, other_quantities,
                            primary_kind, quantity_rows, read_at)
from .sheet_plot import draw_plot


class Plot(QWidget):
    pick = Signal(float)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(352, 154)
        self.traces = ()
        self.trace = self.frame = self.reading = None
        self.detail = False
        self.original = self.edited = True
        self.message = ""
        self.setAccessibleName("단면 중첩도")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.frame and self.frame.box.contains(event.position()):
            self.pick.emit(self.frame.offset(event.position().x()))
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            if not self.trace:
                p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
                return
            self.frame = draw_plot(p, QRectF(self.rect()), self.traces, self.trace,
                                   self.detail, self.original, self.edited, reading=self.reading)


class Quantities(QWidget):
    """현재 단면의 앞 구간에 대한 양단면 값과 검산량을 구분한다."""
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(344)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 0)
        top = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.setAccessibleName("비교할 물량")
        self.kind.addItem("절토", "cut")
        self.kind.addItem("성토", "fill")
        self.kind.currentIndexChanged.connect(self._refresh)
        top.addWidget(self.kind)
        self.interval = label("", "title")
        self.interval.setWordWrap(True)
        top.addWidget(self.interval, 1)
        layout.addLayout(top)
        grid = QGridLayout()
        grid.setSpacing(4)
        layout.addLayout(grid, 1)
        for j, title in enumerate(("도형 적분", "원판", "수정 사본", "증감")):
            item = label(title, "muted")
            if j:
                item.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
            grid.addWidget(item, 0, j)
        self.cells = []
        for i in range(3):
            cells = []
            for j in range(4):
                cell = label()
                if j:
                    cell.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                cell.setStyleSheet("background:#21303c; padding:4px;" if j != 3 else
                                    "background:#183c3a; color:#8cf1d7; font-weight:bold; padding:4px;")
                cells.append(cell)
                grid.addWidget(cell, i+1, j)
            self.cells.append(cells)
        self.extra = label("", "muted")
        self.extra.setWordWrap(True)
        layout.addWidget(self.extra)

    def load(self, row, previous):
        self.row, self.previous = row, previous
        self.setVisible(bool(row))
        if row:
            self.interval.setText(interval_title(row, previous))
            with QSignalBlocker(self.kind):
                self.kind.setCurrentIndex(self.kind.findData(primary_kind(row)))
            self._refresh()

    def _refresh(self):
        if not self.row:
            return
        kind = self.kind.currentData()
        for cells, values in zip(self.cells, quantity_rows(self.row, self.previous, kind)):
            for cell, value in zip(cells, values):
                cell.setText(value)
        self.extra.setText(other_quantities(self.row, kind))


class ComparisonPanel(QWidget):
    jump = Signal(str)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.title = label("", "title")
        bar.addWidget(self.title)
        self.role = QComboBox()
        self.role.setAccessibleName("비교할 선")
        self.role.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.role.setMinimumWidth(140)
        self.role.currentIndexChanged.connect(self._line)
        bar.addWidget(self.role)
        self.original = QCheckBox("원선 · 점선")
        self.edited = QCheckBox("수정선 · 실선")
        for item, color in ((self.original, "#6cbaff"), (self.edited, "#ff9659")):
            item.setChecked(True)
            item.setStyleSheet(f"color:{color}")
            item.toggled.connect(self._redraw)
            bar.addWidget(item)
        self.detail = button("변경부 확대", "magnify", self._redraw, "tab")
        self.detail.setCheckable(True)
        self.detail.setChecked(True)
        bar.addWidget(self.detail)
        bar.addStretch()
        self.before = button("앞 단면", "chevron-left", lambda: self.jump.emit(self.prev_id))
        self.after = button("뒤 단면", "chevron-right", lambda: self.jump.emit(self.next_id))
        bar.addWidget(self.before)
        bar.addWidget(self.after)
        middle = QHBoxLayout()
        self.plot = Plot()
        self.amounts = Quantities()
        middle.addWidget(self.plot, 1)
        middle.addWidget(self.amounts)
        layout.addLayout(middle, 1)
        self.plot.setCursor(Qt.CrossCursor)
        self.plot.setToolTip("그림에서 횡거리를 찍거나 아래에서 정점 횡거리를 선택하세요.")
        self.plot.pick.connect(self.inspect)
        self.probe = QWidget()
        readout = QHBoxLayout(self.probe)
        readout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.probe)
        readout.addWidget(label("횡거리 (m)", "muted"))
        self.left = button("", "chevron-left", lambda: self._step(-1), "tool", "왼쪽 정점 횡거리")
        self.right = button("", "chevron-right", lambda: self._step(1), "tool", "오른쪽 정점 횡거리")
        self.offset = QLineEdit()
        self.offset.setObjectName("fieldValue")
        self.offset.setFixedWidth(140)
        self.offset.setAccessibleName("표고 비교 횡거리(m)")
        self.offset.returnPressed.connect(self._entered)
        self.offset.textEdited.connect(self._editing)
        for item in (self.left, self.offset, self.right):
            readout.addWidget(item)
        self.old, self.new, self.diff = label(), label(), label()
        for item, color in ((self.old, "#6cbaff"), (self.new, "#ff9659"), (self.diff, "#65e1ce")):
            readout.addStretch()
            item.setStyleSheet("font-weight:bold; color:" + color)
            readout.addWidget(item)
        self.clear()

    def _step(self, sign):
        x = self.plot.reading.offset
        i = bisect_left(self.xs, x)-1 if sign < 0 else bisect_right(self.xs, x)
        if 0 <= i < len(self.xs):
            self.inspect(self.xs[i])

    def _editing(self):
        self.old.clear()
        self.new.clear()
        self.diff.setText("횡거리 입력 후 Enter")
        self.plot.reading = None
        self.left.setEnabled(False)
        self.right.setEnabled(False)
        self.plot.update()

    def _entered(self):
        try:
            self.inspect(float(self.offset.text()))
        except ValueError:
            self._editing()
            self.diff.setText("횡거리(m)를 숫자로 입력하세요.")

    def inspect(self, x):
        trace = self.plot.trace
        r = read_at(trace, x)
        self.plot.reading = r
        self.offset.setText(f"{x:.9f}".rstrip("0").rstrip("."))
        self.left.setEnabled(x > self.xs[0])
        self.right.setEnabled(x < self.xs[-1])
        self.old.setText("원선   " + r.level(r.original))
        self.new.setText("수정선   " + r.level(r.edited))
        self.diff.setText("표고차   " + r.difference())
        if self.plot.detail and not self._in_window(x):
            self.detail.setChecked(False)
            self._redraw()
        self.plot.update()

    def _in_window(self, x):
        xs = [u for u, _ in self.plot.trace.window()]
        return min(xs) <= x <= max(xs)

    def clear(self):
        self.load(None, (), None)

    def load(self, row, traces, previous, following=None):
        self.row = row
        self.amounts.load(row, previous)
        self.prev_id = previous["id"] if previous else None
        self.next_id = following
        self.before.setEnabled(bool(previous))
        self.after.setEnabled(bool(following))
        self.load_lines(row["label"] if row else "", traces,
                        "검산 보류    /    식별 정보와 원 도면을 확인하고 다시 검산하세요."
                        if row else "검산표에서 대조할 단면을 선택하세요.")

    def load_lines(self, title, traces, message):
        self.title.setText(title)
        self.plot.traces = traces
        self.plot.message = message
        with QSignalBlocker(self.role):
            self.role.clear()
            for t in traces:
                self.role.addItem(t.name + (" · 변경" if t.changed else ""))
        self.role.setEnabled(bool(traces))
        self._line()

    def restore_line(self, line, offset):
        if line is None:
            return
        i = next((n for n, t in enumerate(self.plot.traces) if (t.role, t.name) == line), -1)
        self.role.setCurrentIndex(i)
        if i < 0:
            self.plot.message = "이전에 선택한 선이 없습니다. 비교할 선을 다시 선택하세요."
            self.plot.update()
        elif offset is not None:
            self.inspect(offset)

    def _line(self):
        i = self.role.currentIndex()
        trace = self.plot.traces[i] if i >= 0 else None
        self.plot.trace = trace
        self.plot.frame = self.plot.reading = None
        self.plot.detail = False
        self.probe.setVisible(bool(trace))
        if trace:
            self.xs = offsets(trace)
            self.inspect(first_offset(trace))
        self.detail.setEnabled(bool(trace and trace.changed))
        self._redraw()

    def _redraw(self):
        self.original.setEnabled(self.edited.isChecked())
        self.edited.setEnabled(self.original.isChecked())
        self.plot.original = self.original.isChecked()
        self.plot.edited = self.edited.isChecked()
        self.plot.detail = self.detail.isEnabled() and self.detail.isChecked()
        r = self.plot.reading
        if self.plot.detail and r and not self._in_window(r.offset):
            self.inspect(first_offset(self.plot.trace))
        self.plot.update()
