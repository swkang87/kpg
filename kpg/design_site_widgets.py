"""단지 설계용 편집 폼과 평면·횡단도. 계산, 파일 저장과 실행 취소는 상위 창이 맡는다."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from math import floor, hypot, isfinite, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
    QPushButton, QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .desktop_widgets import label


def _numeric(value, name):
    try:
        if isinstance(value, str) and ("_" in value or not value.isascii()):
            raise ValueError
        result = float(value)
        if result == 0 and Decimal(value):
            raise ValueError
    except (ValueError, TypeError, OverflowError, InvalidOperation):
        result = float("nan")
    if not isfinite(result) or isinstance(value, bool):
        raise ValueError(f"{name}에 유한한 숫자를 입력하세요.")
    return result if isinstance(value, str) else value


def _axes(axis):
    a, b = axis["start"], axis["end"]
    length = hypot(b[0]-a[0], b[1]-a[1])
    if not length:
        raise ValueError("기선 시점과 종점이 같습니다.")
    u, v = (b[0]-a[0])/length, (b[1]-a[1])/length

    def local(e, n):
        x, y = e-a[0], n-a[1]
        return x*u + y*v, x*v - y*u

    def world(s, offset):
        return [a[0]+s*u+offset*v, a[1]+s*v-offset*u]

    return length, local, world


def _bbox(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _place(data, source, duplicate):
    """기선 방향과 우측 방향의 빈 자리에 초기 경계를 놓는다. 실제 사면은 계산에서 확인한다."""
    axis = data["axis"]
    length, project, world = _axes(axis)
    low, high = -axis["left_m"], axis["right_m"]
    boxes = [_bbox([project(*p) for p in block["boundary"]]) for block in data["blocks"]]
    if duplicate:
        points = [project(*p) for p in source["boundary"]]
        l, t, r, b = _bbox(points)
        points = [(x-l, y-t) for x, y in points]
        width, height = r-l, b-t
    else:
        width, height = length / 6, (high-low) / 8
        points = [(0, 0), (width, 0), (width, height), (0, height)]
    pad = min(width, height) * .1
    xs = [pad, length-width-pad, *(r+pad for _, _, r, _ in boxes)]
    ys = [low+pad, high-height-pad, *(b+pad for _, _, _, b in boxes)]
    for x in xs:
        for y in ys:
            if (0 <= x < x+width <= length and low <= y < y+height <= high
                    and all(x > r or y > b or x+width < l or y+height < t for l, t, r, b in boxes)):
                return [world(x+dx, y+dy) for dx, dy in points]
    # 여유 폭이 없는 경우에도 탭에서 기선을 늘리거나 꼭짓점을 바꿀 수 있도록 초안을 남긴다.
    x = max(r for _, _, r, _ in boxes) + pad
    return [world(x+dx, low+pad+dy) for dx, dy in points]


def _button(title, action, tooltip=""):
    btn = QPushButton(title)
    btn.setAutoDefault(False)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setToolTip(tooltip)
    btn.clicked.connect(action)
    return btn


class SiteForms(QWidget):
    edited = Signal()
    blockSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._data = None
        self._loading = False
        self._current = 0
        self.fields = {}
        self.setStyleSheet("""
            QTabWidget::pane { border:0; }
            QTabBar::tab { background:#25323c; color:#a4b9c6; padding:7px 13px; }
            QTabBar::tab:selected { background:#214642; color:#74e6d4; }
            QPushButton, QComboBox { padding:4px 8px; }
            QLineEdit { color:#e3edf2; background:#16232d; padding:4px; border:1px solid #415261;
                        border-radius:3px; min-height:18px; }
            QLineEdit:focus { border-color:#59cbbb; }
            QScrollArea { border:none; }
            QTableWidget { color:#e3edf2; background:#16232d; gridline-color:#32414c;
                           border:1px solid #354853; selection-background-color:#20514f; }
            QHeaderView, QTableCornerButton::section { background:#293944; border:none; }
            QHeaderView::section { background:#293944; color:#bcd0dc; border:none; padding:4px; }
            QTableWidget QLineEdit { padding:0; min-height:0; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)

        block = self._page("블록과 경계")
        head = QHBoxLayout()
        self.blocks = QComboBox()
        self.blocks.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.blocks.setMinimumContentsLength(3)
        self.blocks.currentIndexChanged.connect(self._switch)
        head.addWidget(self.blocks, 1)
        head.addWidget(_button("추가", lambda: self._new(False), "기선 방향의 직사각형 초안 추가"))
        head.addWidget(_button("복제", lambda: self._new(True), "현재 블록의 형상과 계획 조건 복제"))
        self.remove = _button("삭제", self._remove)
        head.addWidget(self.remove)
        block.addLayout(head)
        self._fields(block, (("id", "블록 이름"), ("elevation_m", "첫 꼭짓점 계획고 (m)")),
                     (("grade_e_pct", "동쪽 경사 (%)"), ("grade_n_pct", "북쪽 경사 (%)")))
        tools = QHBoxLayout()
        tools.addWidget(label("볼록 경계", "value"))
        tools.addStretch()
        tools.addWidget(_button("점 삽입", self._insert_vertex, "선택한 점과 다음 점 사이에 삽입"))
        self.delete_point = _button("점 삭제", self._delete_vertex)
        tools.addWidget(self.delete_point)
        block.addLayout(tools)
        self.vertices = QTableWidget(0, 2)
        self.vertices.setHorizontalHeaderLabels(("동 E (m)", "북 N (m)"))
        self.vertices.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.vertices.verticalHeader().setDefaultSectionSize(27)
        self.vertices.setMinimumHeight(150)
        self.vertices.setMaximumHeight(230)
        self.vertices.cellChanged.connect(self._commit)
        block.addWidget(self.vertices, 1)
        block.addWidget(label("점은 경계 순서로 입력하며 첫 점을 반복하지 않습니다.", "muted"))
        self.slope = QCheckBox("사면 적용   ·   수평 거리 / 수직 높이")
        block.addWidget(self.slope)
        self.slope_panel = QWidget()
        slope = QVBoxLayout(self.slope_panel)
        slope.setContentsMargins(0, 0, 0, 0)
        self._fields(slope, (("cut_hv", "절토비"), ("fill_hv", "성토비"), ("max_width_m", "탐색 폭 (m)")))
        block.addWidget(self.slope_panel)
        self.slope.setToolTip("절토비 1, 성토비 1.5, 탐색 폭 5 m는 초기 예시입니다. 현장 조건을 확인하세요.")
        self.slope.toggled.connect(self.slope_panel.setVisible)
        self.slope.toggled.connect(self._commit)

        axis = self._page("기선과 측선")
        axis.addWidget(label("기선 좌표 (m)", "value"))
        self._fields(axis, (("start_e", "시점 동 E"), ("start_n", "시점 북 N")),
                     (("end_e", "종점 동 E"), ("end_n", "종점 북 N")))
        axis.addSpacing(10)
        axis.addWidget(label("측선 범위 (m)", "value"))
        self._fields(axis, (("interval_m", "측점 간격"), ("left_m", "좌측 폭"), ("right_m", "우측 폭")))
        hint = label("시점에서 종점을 바라볼 때 오른쪽이 양의 횡거리입니다. "
                     "좌우 폭은 모두 양수로 입력하세요. 기선을 변경해도 블록 좌표는 그대로 유지됩니다.", "muted")
        hint.setWordWrap(True)
        axis.addWidget(hint)
        axis.addStretch()
        self.setEnabled(False)

    def _page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("work")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4, 10, 6, 6)
        layout.setSpacing(7)
        scroll.setWidget(body)
        self.tabs.addTab(scroll, title)
        return layout

    def _fields(self, parent, *rows):
        grid = QGridLayout()
        grid.setVerticalSpacing(3)
        for i, row in enumerate(rows):
            for j, (key, title) in enumerate(row):
                field = QLineEdit()
                field.setAccessibleName(title)
                field.setMinimumWidth(40)
                field.editingFinished.connect(self._commit)
                self.fields[key] = field
                grid.addWidget(label(title, "muted"), 2*i, j)
                grid.addWidget(field, 2*i+1, j)
        parent.addLayout(grid)

    def set_data(self, project: dict):
        """입력 자료와 편집 중간값을 분리한다. 선택 이동으로는 edited를 보내지 않는다."""
        old = self.blocks.currentText()
        self._data = deepcopy(project)
        self._closed = []
        for block in self._data["blocks"]:
            points = block["boundary"]
            self._closed.append(len(points) > 3 and points[0] == points[-1])
            if self._closed[-1]:
                points.pop()
        ids = [block["id"] for block in project["blocks"]]
        self._current = ids.index(old) if old in ids else 0
        self._loading = True
        try:
            axis = project["axis"]
            for key in ("start", "end"):
                for part, value in zip(("e", "n"), axis[key]):
                    self.fields[key+"_"+part].setText(str(value))
            for key in ("interval_m", "left_m", "right_m"):
                self.fields[key].setText(str(axis[key]))
            self._show_block()
        finally:
            self._loading = False
        self.setEnabled(True)

    def _show_block(self):
        blocks = self._data["blocks"]
        block = blocks[self._current]
        self.blocks.blockSignals(True)
        self.blocks.clear()
        self.blocks.addItems([b["id"] for b in blocks])
        self.blocks.setCurrentIndex(self._current)
        self.blocks.blockSignals(False)
        self.remove.setEnabled(len(blocks) > 1)
        for key in ("id", "elevation_m", "grade_e_pct", "grade_n_pct"):
            self.fields[key].setText(str(block.get(key, 0)))
        slope = block.get("slope", {})
        for key, default in (("cut_hv", 1), ("fill_hv", 1.5), ("max_width_m", 5)):
            self.fields[key].setText(str(slope.get(key, default)))
        self.slope.blockSignals(True)
        self.slope.setChecked("slope" in block)
        self.slope.blockSignals(False)
        self.slope_panel.setVisible(self.slope.isChecked())
        self.vertices.blockSignals(True)
        self.vertices.setRowCount(len(block["boundary"]))
        for i, pair in enumerate(block["boundary"]):
            for j, value in enumerate(pair):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.vertices.setItem(i, j, item)
        self.vertices.blockSignals(False)
        self.delete_point.setEnabled(self.vertices.rowCount() > 3)

    def _store(self):
        def value(text, old):
            return old if text == str(old) else text

        fields = self.fields
        axis = self._data["axis"]
        for key in ("start", "end"):
            axis[key] = [value(fields[key+"_"+k].text(), axis[key][j]) for j, k in enumerate(("e", "n"))]
        for key in ("interval_m", "left_m", "right_m"):
            axis[key] = value(fields[key].text(), axis[key])
        block = self._data["blocks"][self._current]
        block["id"] = fields["id"].text()
        for key in ("elevation_m", "grade_e_pct", "grade_n_pct"):
            if key in block or fields[key].text() != "0":
                block[key] = value(fields[key].text(), block.get(key))
        if self.slope.isChecked():
            slope = block.setdefault("slope", {})
            for key in ("cut_hv", "fill_hv", "max_width_m"):
                slope[key] = value(fields[key].text(), slope.get(key))
        else:
            block.pop("slope", None)
        for i, pair in enumerate(block["boundary"]):
            for j in range(2):
                pair[j] = value(self.vertices.item(i, j).text(), pair[j])

    def values(self) -> dict:
        if self._data is None:
            raise ValueError("단지 설정을 먼저 여세요.")
        self._store()
        data = deepcopy(self._data)
        axis = data["axis"]
        for key in ("start", "end"):
            axis[key] = [_numeric(v, "기선 좌표") for v in axis[key]]
        for key in ("interval_m", "left_m", "right_m"):
            axis[key] = _numeric(axis[key], self.fields[key].accessibleName())
        for block, closed in zip(data["blocks"], self._closed):
            for key in ("elevation_m", "grade_e_pct", "grade_n_pct"):
                if key in block:
                    block[key] = _numeric(block[key], self.fields[key].accessibleName())
            for key, v in block.get("slope", {}).items():
                block["slope"][key] = _numeric(v, "사면 조건")
            for i, pt in enumerate(block["boundary"]):
                block["boundary"][i] = [_numeric(v, f"{block['id']} {i+1}번 꼭짓점") for v in pt]
            if closed:
                block["boundary"].append(block["boundary"][0].copy())
        return data

    def _commit(self, *_):
        if self._loading or self._data is None:
            return
        current = deepcopy(self._data)
        self._store()
        if current != self._data:
            self.blocks.setItemText(self._current, self._data["blocks"][self._current]["id"])
            self.edited.emit()

    def _switch(self, index):
        if self._loading or index < 0 or index == self._current:
            return
        self._store()
        self._current = index
        self._show_block()
        self.blockSelected.emit(self.blocks.currentText())

    def select(self, row: dict):
        index = self.blocks.findText(row.get("block_id", ""))
        if index >= 0 and index != self._current:
            self._store()
            self._current = index
            self._show_block()

    def _refresh(self, select=False):
        self._show_block()
        name = self.blocks.currentText()
        self.edited.emit()
        if select:
            self.blockSelected.emit(name)

    def _new(self, duplicate):
        try:
            data = self.values()
            source = data["blocks"][self._current]
            points = _place(data, source, duplicate)
        except ValueError:
            self.edited.emit()
            return
        blocks = self._data["blocks"]
        taken = {b["id"] for b in blocks}
        name = next(f"B{i}" for i in range(1, len(taken)+2) if f"B{i}" not in taken)
        block = deepcopy(source) if duplicate else {"elevation_m": source["elevation_m"]}
        if points[0] == points[-1]:
            points.pop()
        block.update(id=name, boundary=points)
        self._closed.append(False)
        self._current = len(blocks)
        blocks.append(block)
        self._refresh(True)

    def _remove(self):
        if len(self._data["blocks"]) > 1:
            self._closed.pop(self._current)
            self._data["blocks"].pop(self._current)
            self._current = min(self._current, len(self._data["blocks"])-1)
            self._refresh(True)

    def _insert_vertex(self):
        try:
            points = self.values()["blocks"][self._current]["boundary"]
        except ValueError:
            self.edited.emit()
            return
        if self._closed[self._current]:
            points.pop()
        i = self.vertices.currentRow()
        if i < 0:
            i = len(points)-1
        a, b = points[i], points[(i+1) % len(points)]
        new = [(x+y)/2 for x, y in zip(a, b)]
        self._data["blocks"][self._current]["boundary"].insert(i+1, new)
        self._refresh()
        self.vertices.setCurrentCell(i+1, 0)

    def _delete_vertex(self):
        i = self.vertices.currentRow()
        if i >= 0 and self.vertices.rowCount() > 3:
            self._store()
            self._data["blocks"][self._current]["boundary"].pop(i)
            self._refresh()


_COLORS = ("#5ee0c4", "#91b7ff", "#e9bc77", "#cc9eff", "#f38498")
_MUTED, _WHITE, _GRID = "#9db3c2", "#e6eff5", "#2b3e4c"
_CUT, _FILL = "#fda572", "#72b8ff"
_GROUND, _OLD_GROUND, _OLD_DESIGN = "#63dcc0", "#efb363", "#ed9deb"
_CENTER = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _text(p, rect, text, color=_MUTED, alignment=_LEFT, size=12, bold=False):
    font = p.font()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))
    text = p.fontMetrics().elidedText(str(text), Qt.TextElideMode.ElideRight, int(rect.width()))
    p.drawText(rect, alignment, text)


def _distance(pos, a, b):
    d = b-a
    ratio = QPointF.dotProduct(pos-a, d) / max(1.e-9, QPointF.dotProduct(d, d))
    v = a + min(1., max(0., ratio))*d - pos
    return hypot(v.x(), v.y())


class SiteViews(QWidget):
    """같은 측점 선택을 평면과 단면에 표시하고, 경계를 놓았을 때만 좌표를 보낸다."""
    stationSelected = Signal(int)
    vertexMoved = Signal(str, int, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(410, 360)
        self.setAccessibleName("단지 평면·횡단 연동 검토")
        self._comparison = None
        self.overlay_mode = QComboBox(self)
        self.overlay_mode.setAccessibleName("단지 횡단 중첩 기준")
        self.overlay_mode.setStyleSheet("padding: 3px 5px; font-size: 12px;")
        self.overlay_mode.addItem("중첩 끄기", "")
        self.overlay_mode.addItem("편집 전 비교", "before")
        self.overlay_mode.currentIndexChanged.connect(lambda: self.select(self._index))
        self.overlay_mode.hide()
        self.clear()

    def set_comparison(self, baseline: dict, project: dict):
        from .design_overlay import SiteComparison

        self._comparison = SiteComparison(baseline, project)
        self.overlay_mode.setCurrentIndex(1)
        self.overlay_mode.show()
        self.select(self._index)

    def clear(self):
        self._project = None
        self._rows = []
        self._index = -1
        self._drag = None
        self._vertices = []
        self._lines = []
        self._overlay, self._previous = {}, None
        self.overlay_mode.setEnabled(False)
        self.setToolTip("")
        self.unsetCursor()
        self.update()

    def set_data(self, record: dict, project: dict, index: int):
        self.clear()
        self._rows = record["rows"]
        self._project = project
        self.select(index)

    def select(self, index):
        self._index = index if 0 <= index < len(self._rows) else -1
        self.overlay_mode.setEnabled(self._index >= 0)
        self._overlay, self._previous = {}, None
        self.setToolTip("")
        if self._index >= 0 and self.overlay_mode.currentData() and self._comparison:
            row = self._rows[self._index]
            self._overlay, self._previous = self._comparison.at(row, self._project)
            self.setToolTip(self._details(row))
        self.update()

    def _details(self, row):
        from .design_overlay import comparison_summary, signed_value

        if not self._previous:
            return "중첩 보류 · "+self._overlay["status"]
        lines = list(comparison_summary(self._overlay, site=True))
        lines.append("위 면적은 네 선이 모두 겹치는 범위에서 비교합니다.")
        for key, label in (("cut_m2", "절토"), ("fill_m2", "성토")):
            delta = signed_value(self._overlay["full_delta_"+key], 3)
            lines.append(f"전폭 {label}  {self._previous[key]:.3f} → {row[key]:.3f} ({delta}) ㎡")
        for data, label in ((self._previous, "편집 전"), (row, "현재")):
            points = data["design"]
            lines.append(f"{label} 계획선  {points[0][0]:+.3f} ~ {points[-1][0]:+.3f} m")
        return "\n".join(lines)

    def _split(self):
        split = int(self.height()*.59)
        return min(split, self.height()-205) if self._overlay else split

    def resizeEvent(self, event):
        self.overlay_mode.setGeometry(self.width()-137, 3, 129, 28)
        super().resizeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillRect(self.rect(), QColor("#111b23"))
            if self._project is None:
                _text(p, QRectF(self.rect()), "단지 설정을 확인하면 평면과 횡단이 표시됩니다.", alignment=_CENTER)
                return
            split = self._split()
            row = self._rows[self._index] if self._index >= 0 else None
            self._plan(p, split, row)
            p.fillRect(0, split, self.width(), 5, QColor("#263640"))
            self._section(p, split+5, row)
        finally:
            p.end()

    def _plan(self, p, bottom, row):
        axis, blocks = self._project["axis"], self._project["blocks"]
        colors = {b["id"]: _COLORS[i % len(_COLORS)] for i, b in enumerate(blocks)}
        length, _, world = _axes(axis)
        bounds = [world(s, x) for s, x in ((0, -axis["left_m"]), (length, -axis["left_m"]),
                                          (length, axis["right_m"]), (0, axis["right_m"]))]
        coords = bounds + [v for b in blocks for v in b["boundary"]]
        l, t, r, b = _bbox(coords)
        rect = QRectF(28, 46, self.width()-56, bottom-83)
        self._scale = min(rect.width()/max(r-l, 1.e-9), rect.height()/max(b-t, 1.e-9))

        def pixel(e, n):
            return rect.center() + QPointF(e-(l+r)/2, (t+b)/2-n)*self._scale

        width = self.width()
        _text(p, QRectF(14, 5, 95, 24), "단지 평면", _WHITE, size=14, bold=True)
        space = width-124-(138 if self._comparison else 0)
        hint = "측선 선택   ·   꼭짓점 드래그" + ("   ·   Esc 취소" if space > 235 else "")
        _text(p, QRectF(110, 5, space, 24), hint, alignment=_RIGHT)
        p.setPen(QPen(QColor("#1b2c36"), 1))
        for x in range(20, width, 32):
            p.drawLine(x, 35, x, bottom-27)
        for y in range(35, bottom-27, 32):
            p.drawLine(8, y, width-8, y)
        p.setPen(QPen(QColor("#485d6a"), 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF([pixel(*point) for point in bounds]))

        self._vertices, self._lines = [], []
        current = row["block_id"] if row else None
        labels = []
        for block in blocks:
            name = block["id"]
            vertices = block["boundary"]
            if vertices[-1] == vertices[0]:
                vertices = vertices[:-1]
            points = []
            for i, (e, n) in enumerate(vertices):
                pos = pixel(e, n)
                self._vertices.append((name, i, pos, e, n))
                if self._drag and self._drag[:2] == (name, i):
                    pos = pos + self._drag[-1]
                points.append(pos)
            color = QColor(colors[name])
            p.setPen(QPen(color, 2 if name == current else 1.3))
            color.setAlpha(42 if name == current else 23)
            p.setBrush(color)
            p.drawPolygon(QPolygonF(points))
            center = QPolygonF(points).boundingRect().center()
            labels.append((name, center))

        a, end = pixel(*axis["start"]), pixel(*axis["end"])
        p.setPen(QPen(QColor("#bdcfdb"), 1.3, Qt.PenStyle.DashLine))
        p.drawLine(a, end)
        unit = (end-a)/(length*self._scale)
        normal = QPointF(-unit.y(), unit.x())
        p.setPen(QPen(QColor("#bdcfdb"), 1.5))
        for side in (-1, 1):
            p.drawLine(end, end-unit*9+side*normal*4)

        def endpoints(station):
            points = station["design"]
            start = points[0][0] if points else station["left_m"]
            stop = points[-1][0] if points else station["right_m"]
            return tuple(pixel(station["e_m"]+station["right_e"]*x,
                               station["n_m"]+station["right_n"]*x) for x in (start, stop))

        for i, station in enumerate(self._rows):
            a, end = endpoints(station)
            self._lines.append((a, end))
            if i != self._index:
                color = QColor("#ff8582" if station.get("issue") else colors[station["block_id"]])
                color.setAlpha(133)
                p.setPen(QPen(color, 1.2))
                p.drawLine(a, end)
        for name, center in labels:
            w = min(122, 24 + 9*len(name))
            badge = QRectF(center.x()-w/2, center.y()-10, w, 20)
            p.fillRect(badge, QColor("#12252f"))
            _text(p, badge, name, colors[name], _CENTER, bold=True)
        if row:
            a, end = self._lines[self._index]
            p.setPen(QPen(QColor("#ffdc85"), 2.4))
            p.drawLine(a, end)
            p.setBrush(QColor("#ffdc85"))
            from .site_profile import alignment
            block = next(b for b in blocks if b["id"] == current)
            _, lo, hi, e, n, u, v = alignment(axis, block)
            p.setPen(QPen(QColor("#55d8ca"), 1.8, Qt.PenStyle.DashLine))
            p.drawLine(pixel(e+lo*u, n+lo*v), pixel(e+hi*u, n+hi*v))
            s = row["station_m"]
            if lo-1e-9 <= s <= hi+1e-9:
                p.drawEllipse(pixel(e+s*u, n+s*v), 4., 4.)
        for name, i, pos, _, _ in self._vertices:
            if self._drag and self._drag[:2] == (name, i):
                pos = pos + self._drag[-1]
            p.setPen(QPen(QColor(colors[name]), 1.8))
            p.setBrush(QColor("#112639"))
            p.drawEllipse(pos, 4, 4)
            if name == current:
                _text(p, QRectF(pos.x()+4, pos.y()-18, 29, 15), str(i+1), _WHITE, size=11)
        _text(p, QRectF(width-33, 34, 20, 17), "N", _WHITE, _CENTER, bold=True)
        p.setPen(QPen(QColor(_MUTED), 1.5))
        p.drawLine(width-23, 53, width-23, 71)
        p.drawLine(width-23, 53, width-27, 61)
        p.drawLine(width-23, 53, width-19, 61)
        # 실제 기선에 맞춘 가로 축척. 배경 격자는 화면 보조선이다.
        span = 72 / self._scale
        step = 10. ** floor(log10(span))
        meters = step * (5 if span >= step*5 else 2 if span >= step*2 else 1)
        x, y = width-15, bottom-13
        edge = x - meters*self._scale
        p.drawLine(QPointF(edge, y), QPointF(x, y))
        for tick in (edge, x):
            p.drawLine(QPointF(tick, y-4), QPointF(tick, y+4))
        _text(p, QRectF(edge-76, y-10, 70, 20), f"{meters:g} m", alignment=_RIGHT, size=11)
        notice = f"블록 {len(blocks)}개    ·    기선 {length:,.2f} m    ·    측점 간격 {axis['interval_m']:g} m"
        if self._drag:
            name, i, _, _, _, _ = self._drag
            e, n = self._moved()
            notice = f"{name}   {i+1}번   E {e:.3f}    N {n:.3f} m    ·    이동 중"
        _text(p, QRectF(14, bottom-25, edge-94, 20), notice, "#ffdc85" if self._drag else _MUTED)

    def _section_header(self, p, top, row):
        short = self.width() < 535
        face = {"before": " 직전", "after": " 직후"}.get(row.get("face"), "")
        title = f"{row['block_id']}  /  {row['station_m']:,.2f} m{face}"
        if not short or not self._previous:
            title = "횡단   "+title
        legend = [(_GROUND, "지반", False), (_WHITE, "계획", False)]
        if self._previous:
            legend = [(_OLD_GROUND, "전 지반", True), (_GROUND, "현 지반", False),
                      (_OLD_DESIGN, "전 계획", True), (_WHITE, "현 계획", False)]
        step = 61 if short else 78
        x = self.width()-len(legend)*step-5
        _text(p, QRectF(14, top+5, x-20, 25), title, _WHITE, size=12 if short else 14, bold=True)
        for color, text, dashed in legend:
            pen = QPen(QColor(color), 2, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
            p.setPen(pen)
            p.drawLine(x, top+18, x+16, top+18)
            _text(p, QRectF(x+20, top+6, step-21, 24), text, color, size=11 if short else 12)
            x += step

    def _footer(self, p, row):
        width, bottom = self.width(), self.height()
        if self._previous:
            from .design_overlay import comparison_summary, signed_value

            info = self._overlay
            title, peaks, areas = comparison_summary(info, site=True, compact=width < 555)
            p.fillRect(0, bottom-68, width, 68, QColor("#1b2e3a"))
            _text(p, QRectF(12, bottom-68, width-24, 22), title, "#ffdc85", bold=True)
            _text(p, QRectF(12, bottom-46, width-24, 22), "공통폭   "+areas, _WHITE, bold=True)
            if width >= 550:
                _text(p, QRectF(width-310, bottom-68, 298, 22), peaks, _WHITE, _RIGHT)
            else:
                dz = signed_value(info["design_peak_dz_m"], 3)
                _text(p, QRectF(width-152, bottom-68, 140, 22), f"계획 최대차 {dz} m", _WHITE, _RIGHT, 11)
            changes = ("전폭 증감   절토 "+signed_value(info["full_delta_cut_m2"], 3)+" ㎡    성토 "
                       +signed_value(info["full_delta_fill_m2"], 3)+" ㎡")
            _text(p, QRectF(12, bottom-24, width-145, 22), changes, size=11)
            return 68
        if self._overlay:
            _text(p, QRectF(14, bottom-51, width-28, 22), "중첩 보류 · "+self._overlay["status"], "#ffb390")
        if row.get("issue") and not self._overlay:
            _text(p, QRectF(14, bottom-31, width-28, 24), row["issue"], "#ffb390")
        elif not row.get("issue") and row.get("cut_m2") is not None and row.get("fill_m2") is not None:
            for i, (key, color, title) in enumerate((("cut_m2", _CUT, "절토"), ("fill_m2", _FILL, "성토"))):
                _text(p, QRectF(14+i*133, bottom-31, 130, 24),
                      f"{title}  {row[key]:,.3f} ㎡", color, bold=True)
        return 51 if self._overlay else 31

    def _section(self, p, top, row):
        width = self.width()
        if row is None:
            _text(p, QRectF(0, top, width, self.height()-top), "검토할 측선을 선택하세요.", alignment=_CENTER)
            return
        self._section_header(p, top, row)
        footer = self._footer(p, row)
        ground = row["ground"] or []
        design = row["design"] or []
        if not (ground or design):
            return
        points = ground+design
        if self._previous:
            points = points+self._previous["ground"]+self._previous["design"]
        l, low, r, high = _bbox(points)
        if l >= r:
            _text(p, QRectF(0, top+32, width, self.height()-top-66),
                  f"경계 꼭짓점   ·   횡거리 {l:.3f} m   ·   폭 0 m", alignment=_CENTER)
            return
        rect = QRectF(74, top+41, width-108, self.height()-top-71-footer)
        if rect.height() < 20:
            return
        pad = max(.1, (high-low)*.15)
        low, high = low-pad, high+pad

        def pixel(x, z):
            return QPointF(rect.left()+(x-l)/(r-l)*rect.width(),
                           rect.bottom()-(z-low)/(high-low)*rect.height())

        if self._previous:
            left = pixel(self._overlay["area_left_m"], high)
            right = pixel(self._overlay["area_right_m"], low)
            p.fillRect(QRectF(left, right), QColor(63, 200, 174, 28))
        for i in range(5):
            x = l+(r-l)*i/4
            z = low+(high-low)*i/4
            pos = pixel(x, z)
            p.setPen(QPen(QColor(_GRID), 1))
            p.drawLine(QPointF(pos.x(), rect.top()), QPointF(pos.x(), rect.bottom()))
            p.drawLine(QPointF(rect.left(), pos.y()), QPointF(rect.right(), pos.y()))
            if rect.height() >= 76 or not i % 2:
                _text(p, QRectF(1, pos.y()-9, 65, 18), f"{z:.2f}", alignment=_RIGHT, size=11)
            _text(p, QRectF(pos.x()-31, rect.bottom()+4, 62, 18), f"{x:.2f}", alignment=_CENTER, size=11)
        if l < 0 < r:
            p.setPen(QPen(QColor("#728b9b"), 1, Qt.PenStyle.DashLine))
            p.drawLine(pixel(0, low), pixel(0, high))
        if not row.get("issue") and ground and design:
            def area(points):
                path = QPainterPath(pixel(points[0][0], low))
                for point in points:
                    path.lineTo(pixel(*point))
                path.lineTo(pixel(points[-1][0], low))
                path.closeSubpath()
                return path

            g, d = area(ground), area(design)
            p.fillPath(g.subtracted(d), QColor("#805544"))
            p.fillPath(d.subtracted(g), QColor("#31577c"))
        if self._previous:
            for key, color in (("ground", _OLD_GROUND), ("design", _OLD_DESIGN)):
                p.setPen(QPen(QColor(color), 4, Qt.PenStyle.DashLine))
                p.drawPolyline(QPolygonF([pixel(*v) for v in self._previous[key]]))
        for points, color in ((ground, _GROUND), (design, _WHITE)):
            if points:
                p.setPen(QPen(QColor(color), 2))
                p.drawPolyline(QPolygonF([pixel(*v) for v in points]))
        if self._previous:
            from .design_views import draw_peak_markers

            draw_peak_markers(p, pixel, self._overlay)
        if not row.get("issue"):
            ratio = rect.height()/(high-low)*(r-l)/rect.width()
            units = "횡거리·표고 (m)   " if width >= 500 else "m   "
            _text(p, QRectF(282, self.height()-(25 if self._previous else 31), width-294, 24),
                  f"{units}높이 {ratio:.2f}배", alignment=_RIGHT, size=11)

    def _hit(self, position):
        return min((v for v in self._vertices if (v[2]-position).manhattanLength() < 11),
                   key=lambda v: (v[2]-position).manhattanLength(), default=None)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        hit = self._hit(pos)
        if hit:
            block, i, _, e, n = hit
            self._drag = (block, i, e, n, pos, QPointF())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        self._pick(pos)

    def _pick(self, pos):
        if not self._lines:
            return
        distances = [_distance(pos, a, b) for a, b in self._lines]
        best = min(distances)
        if best <= 9:
            # 맞닿은 두 블록의 측선이 일치하면 클릭할 때마다 하나씩 선택한다.
            candidates = [i for i, d in enumerate(distances) if d <= best + .5]
            i = next((k for k in candidates if k > self._index), candidates[0])
            self.select(i)
            self.stationSelected.emit(i)

    def mouseMoveEvent(self, event):
        if self._drag:
            self._drag = (*self._drag[:-1], event.position()-self._drag[4])
            self.update()
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._hit(event.position()) else Qt.CursorShape.ArrowCursor)

    def _moved(self):
        _, _, e, n, _, delta = self._drag
        return e+delta.x()/self._scale, n-delta.y()/self._scale

    def mouseReleaseEvent(self, event):
        if self._drag and event.button() == Qt.MouseButton.LeftButton:
            self._drag = (*self._drag[:-1], event.position()-self._drag[4])
            name, i, _, _, _, delta = self._drag
            e, n = self._moved()
            self._cancel()
            if delta.manhattanLength() < 2:
                self._pick(event.position())
            elif self.rect().contains(event.position().toPoint()) and event.position().y() < self._split():
                self.vertexMoved.emit(name, i, e, n)

    def _cancel(self):
        self._drag = None
        self.unsetCursor()
        self.update()

    def keyPressEvent(self, event):
        if self._drag and event.key() == Qt.Key.Key_Escape:
            self._cancel()
        else:
            super().keyPressEvent(event)
