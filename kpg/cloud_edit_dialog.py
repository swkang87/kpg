"""원본과 별도인 점군 편집 세션. 표시는 표본, 영역 선택과 내보내기는 원본 전체 기준이다."""
from concurrent.futures import CancelledError
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QHBoxLayout, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QVBoxLayout)

from .cloud_edit import CODES, Editor, Rules
from .cloud_view import CloudView, load_cloud
from .config import InputError
from .desktop_widgets import button, label, panel, rule


CLASSES = {
    0: ("미지정", "#b5c6d4"), 1: ("미분류", "#8ba8c0"), 2: ("지면", "#dbb180"),
    3: ("낮은 식생", "#bdd888"), 4: ("중간 식생", "#78cd87"), 5: ("높은 식생", "#28b67e"),
    6: ("건물", "#e0887b"), 7: ("낮은 노이즈", "#ed78c4"), 9: ("수면", "#4babe0"),
    10: ("철도", "#9994eb"), 11: ("도로", "#8a9098"), 17: ("교량 상판", "#ca8aef"),
    18: ("높은 노이즈", "#ee5d80"), 64: ("차량 (사용자 지정)", "#60e7f4"),
}
SELECTED = "#ffe474"
DELETED = "#fa6873"
TOOLS = {"rectangle": ("사각형", "vector-rectangle", "마우스 왼쪽 버튼으로 대각선을 그리세요."),
         "polygon": ("다각형", "vector-polygon", "꼭짓점을 찍고 더블클릭 또는 Enter로 마치세요."),
         "brush": ("브러시", "brush", "왼쪽 버튼으로 누르거나 끌어 칠하세요.")}
DETECT = {
    "noise": ("노이즈", ("noise_radius", "min_neighbors")),
    "ground": ("지면", ("cell", "terrain_radius", "ground_tol")),
    "building": ("건물", ("cell", "terrain_radius", "building_height", "building_area", "roughness")),
    "tree": ("수목", ("cell", "terrain_radius", "tree_height", "roughness")),
    "vehicle": ("차량", ("cell", "terrain_radius", "vehicle_low", "vehicle_high",
                       "vehicle_area_min", "vehicle_area_max", "roughness")),
}
FIELDS = {
    "noise_radius": "이웃 반경", "min_neighbors": "최소 이웃 수", "cell": "격자 간격",
    "terrain_radius": "지면 추정 반경",
    "ground_tol": "높이 허용차", "building_height": "최소 높이", "building_area": "최소 면적",
    "roughness": "거칠기 기준", "tree_height": "최소 높이", "vehicle_low": "최소 높이",
    "vehicle_high": "최대 높이", "vehicle_area_min": "최소 면적", "vehicle_area_max": "최대 면적",
}


def _class_info(code):
    if code in CLASSES:
        return CLASSES[code]
    name = "사용자 지정" if code >= 64 else "분류"
    return name, QColor.fromHsv(code * 137 % 360, 135, 207).name()


def _number(value, suffix=" m"):
    item = QDoubleSpinBox()
    item.setRange(0.01, 10000.)
    item.setSingleStep(0.1)
    item.setSuffix(suffix)
    item.setValue(value)
    return item


class PlanView(CloudView):
    """기존 영역 조회와 렌더러를 사용하되 선택면은 항상 위에서 본 동·북 평면이다."""

    region = Signal(str, object, float)
    drawing = Signal(bool)

    def __init__(self):
        self.paused = False
        super().__init__()
        self.tool = "rectangle"
        self.radius = 0.5
        self.vertices = []
        self.pointer = None
        self.rgb = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def display(self, cloud, editor):
        self.editor = editor
        self.palette32 = np.array([QColor(_class_info(i)[1]).rgba() for i in range(256)], np.uint32)
        self.set_cloud(cloud)
        self.top_view()

    def _moved(self):
        if not self.paused:
            super()._moved()

    def set_elevation(self, enabled):
        # CloudView가 전역 표본과 확대 영역을 교체할 때마다 원본 번호로 상태를 입힌다.
        self._height = False
        self._legend = None
        batch = self._detail.points if self._detail is not None else self._cloud.index.overview
        classes, deleted, selected, visible = self.editor.view(batch)
        colors = self.palette32[classes]
        if self.rgb and batch.rgb is not None:
            r, g, b = batch.rgb.T.astype(np.uint32)
            colors = 0xff000000 | (r << 16) | (g << 8) | b
        colors[deleted] = QColor(DELETED).rgba()
        colors[selected] = QColor(SELECTED).rgba()
        self._colors = colors[visible]
        self._points = (batch.xyz[visible] - self._origin).astype(np.float32)
        self.update()

    def world(self, position):
        camera = self.camera()
        return (camera.origin[0] + (position.x() - camera.center[0]) / camera.scale,
                camera.origin[1] - (position.y() - camera.center[1]) / camera.scale)

    def reset_path(self):
        self.vertices.clear()
        self.pointer = self._drag = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.drawing.emit(False)
        self.update()

    def finish(self):
        if self.tool == "polygon" and len(self.vertices) < 3:
            self.message.emit("다각형의 꼭짓점을 세 곳 이상 지정하세요")
            return
        points = self.vertices.copy()
        self.reset_path()
        self.region.emit(self.tool, points, self.radius)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus()
        self.pointer = event.position()
        xy = self.world(self.pointer)
        if self.tool != "polygon":
            self.vertices = [xy]
        elif not self.vertices or self.vertices[-1] != xy:
            self.vertices.append(xy)
        self.drawing.emit(True)
        self.update()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            super().mouseMoveEvent(event)
            return
        if not self.vertices and self.tool != "brush":
            return
        self.pointer = event.position()
        if self.tool == "brush" and self.vertices:
            xy = self.world(self.pointer)
            if np.hypot(xy[0] - self.vertices[-1][0], xy[1] - self.vertices[-1][1]) * self._scale >= 3:
                self.vertices.append(xy)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self.tool != "polygon" and self.vertices:
            xy = self.world(event.position())
            if xy != self.vertices[-1]:
                self.vertices.append(xy)
            if self.tool == "rectangle" and len(self.vertices) < 2:
                self.reset_path()
            else:
                self.finish()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.tool == "polygon":
            self.mousePressEvent(event)
            self.finish()

    def leaveEvent(self, event):
        self.pointer = None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._cloud is None or not (self.vertices or self.pointer):
            return
        path = QPolygonF()
        if self.vertices:
            xy = self.camera().project([(x, y, self._origin[2]) for x, y in self.vertices])
            path = QPolygonF([QPointF(x, y) for x, y, _ in xy])
        with QPainter(self) as paint:
            paint.setRenderHint(QPainter.RenderHint.Antialiasing)
            fill = QColor(SELECTED)
            fill.setAlpha(60)
            paint.setBrush(fill)
            paint.setPen(QPen(QColor(SELECTED), 1.5))
            if self.tool == "brush":
                radius = self.radius * self._scale
                if self.pointer is not None:
                    paint.drawEllipse(self.pointer, radius, radius)
                if len(path) > 1:
                    paint.setPen(QPen(fill, max(1, 2 * radius), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    paint.drawPolyline(path)
            elif self.tool == "rectangle" and self.pointer is not None and len(path):
                paint.drawRect(QRectF(path[0], self.pointer).normalized())
            elif self.tool == "polygon" and len(path):
                for point in path:
                    paint.drawEllipse(point, 3, 3)
                if self.pointer is not None:
                    path.append(self.pointer)
                paint.drawPolygon(path)


def _note(text, name="muted"):
    item = label(text, name)
    item.setWordWrap(True)
    return item


def _scroll(content, width):
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setFixedWidth(width)
    scroll.setWidget(content)
    return scroll


class EditDialog(QDialog):
    def __init__(self, parent, path):
        super().__init__(parent)
        self.path = Path(path)
        self.output = self.editor = self.job = None
        self.setWindowTitle("점군 편집  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1240, 800)
        self.view = PlanView()
        self.view.message.connect(self.status)
        self.view.region.connect(self.select)
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        self.header, head = panel("header", horizontal=True)
        head.addWidget(label("점군 편집", "title"))
        self.source = label(self.path.name, "muted")
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.source.setToolTip(str(self.path))
        head.addWidget(self.source, 1)
        self.undo = button("", "undo", lambda: self.change("undo"), "tool", "실행 취소  Ctrl+Z")
        self.redo = button("", "redo", lambda: self.change("redo"), "tool", "다시 실행  Ctrl+Y")
        head.addWidget(self.undo)
        head.addWidget(self.redo)
        self.extension = QComboBox()
        self.extension.addItems(["LAZ", "LAS"])
        self.export_button = button("사본 내보내기", "export-variant", self.export, "primary")
        head.addWidget(self.extension)
        head.addWidget(self.export_button)
        frame.addWidget(self.header)
        self.body, row = panel("body", horizontal=True, margin=0, gap=0)
        row.addWidget(self._layers())
        row.addWidget(self._canvas(), 1)
        row.addWidget(self._operations())
        frame.addWidget(self.body, 1)
        footer, bottom = panel("bottom", horizontal=True, margin=9)
        self.info = label("", "muted")
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bottom.addWidget(self.info, 1)
        self.stop = button("중단", "close", self.interrupt, "stop")
        bottom.addWidget(self.stop)
        self.tally = label("", "accent")
        bottom.addWidget(self.tally)
        frame.addWidget(footer)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self._run("점군을 여는 중", self._load, self._opened)

    def _layers(self):
        pane, side = panel("left")
        side.addWidget(label("표시", "title"))
        self.color = QComboBox()
        self.color.addItem("분류 색상")
        self.color.currentIndexChanged.connect(self.recolor)
        side.addWidget(self.color)
        side.addWidget(rule())
        side.addWidget(label("분류 필터", "value"))
        options = QHBoxLayout()
        options.addWidget(button("전체", "eye-outline", lambda: self.show_all(True), "tool"))
        options.addWidget(button("숨김", "eye-off-outline", lambda: self.show_all(False), "tool"))
        side.addLayout(options)
        self.layers = QListWidget()
        self.layers.setObjectName("history")
        self.layers.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.layers.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.layers.itemChanged.connect(self.filter)
        side.addWidget(self.layers, 1)
        side.addWidget(rule())
        self.deleted = QCheckBox("삭제점 표시")
        self.deleted.setStyleSheet(f"color: {DELETED}")
        self.deleted.toggled.connect(self.filter)
        side.addWidget(self.deleted)
        legend = label("선택한 점")
        legend.setStyleSheet(f"color: {SELECTED}")
        side.addWidget(legend)
        side.addWidget(_note("숨긴 분류는 선택에서 제외됩니다. 표시 범위를 바꾸면 선택이 해제됩니다."))
        pane.setFixedWidth(196)
        return pane

    def _canvas(self):
        pane, column = panel("home", margin=0, gap=0)
        tools, bar = panel("bar", horizontal=True, margin=7, gap=3)
        self.tools = {}
        for name, (title, glyph, help_text) in TOOLS.items():
            item = button(title, glyph, lambda checked, n=name: self.set_tool(n), "tool", help_text)
            item.setCheckable(True)
            self.tools[name] = item
            bar.addWidget(item)
        self.radius = _number(self.view.radius)
        self.radius.setToolTip("브러시 반경")
        self.radius.valueChanged.connect(lambda value: setattr(self.view, "radius", value))
        bar.addWidget(self.radius)
        self.finish = button("완료", "check", self.view.finish, "tool", "다각형 선택 완료  Enter")
        bar.addWidget(self.finish)
        bar.addStretch()
        bar.addWidget(button("", "minus", lambda: self.view.zoom(1 / 1.3), "tool", "축소"))
        bar.addWidget(button("", "plus", lambda: self.view.zoom(1.3), "tool", "확대"))
        bar.addWidget(button("", "fit-to-screen-outline", self.view.fit, "tool", "전체 보기"))
        column.addWidget(tools)
        column.addWidget(self.view, 1)
        guide, hints = panel("bottom", margin=10, gap=3)
        self.hint = _note("")
        hints.addWidget(self.hint)
        hints.addWidget(_note("평면 보기   ·   휠 확대   ·   오른쪽 끌기 이동   ·   Esc 그리기 취소"))
        column.addWidget(guide)
        self.set_tool("rectangle")
        self.view.drawing.connect(self._buttons)
        return pane

    def _operations(self):
        pane, side = panel("right", margin=14, gap=9)
        top = QHBoxLayout()
        top.addWidget(label("선택한 점", "title"))
        top.addStretch()
        self.clear = button("선택 해제", "close", self.deselect, "tool")
        top.addWidget(self.clear)
        side.addLayout(top)
        self.code = QComboBox()
        self.code.setPlaceholderText("분류 번호 선택")
        self.code.currentIndexChanged.connect(self._buttons)
        side.addWidget(self.code)
        self.classify = button("분류 적용", "tag-outline", lambda: self.change("reclassify"))
        side.addWidget(self.classify)
        actions = QHBoxLayout()
        self.remove = button("삭제", "delete-outline", lambda: self.change("delete"), tooltip="선택점 삭제  Del")
        self.restore = button("복구", "delete-restore", lambda: self.change("restore"),
                              tooltip="삭제점 표시를 켜고 복구할 점을 선택하세요")
        actions.addWidget(self.remove)
        actions.addWidget(self.restore)
        side.addLayout(actions)
        side.addWidget(rule())
        side.addWidget(label("형상 후보 찾기", "title"))
        self.scope = _note("", "accent")
        side.addWidget(self.scope)
        self.kind = QComboBox()
        for key, (title, _) in DETECT.items():
            self.kind.addItem(title, key)
        side.addWidget(self.kind)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.fields = {}
        defaults = Rules()
        for key, title in FIELDS.items():
            if key == "min_neighbors":
                control = QSpinBox()
                control.setRange(1, 64)
                control.setValue(defaults.min_neighbors)
            else:
                control = _number(getattr(defaults, key), " ㎡" if "area" in key else " m")
            form.addRow(label(title, "muted"), control)
            self.fields[key] = control
        side.addLayout(form)
        self.kind.currentIndexChanged.connect(self._criteria)
        self.form = form
        self.criterion = _note("")
        self._criteria()
        side.addWidget(self.criterion)
        self.search = button("후보 선택", "magnify", self.detect)
        side.addWidget(self.search)
        side.addWidget(_note("추정 결과입니다. 노란 점을 확인하고 위에서 분류 적용 또는 삭제를 누르세요.", "soon"))
        side.addStretch()
        side.addWidget(rule())
        side.addWidget(_note("원본은 유지됩니다. 내보낸 사본에는 숨긴 분류도 포함되며 삭제점은 제외됩니다."))
        return _scroll(pane, 264)

    def _criteria(self):
        kind = self.kind.currentData()
        for key, control in self.fields.items():
            self.form.setRowVisible(control, key in DETECT[kind][1])
        text = {"noise": "3차원 반경 안에 이웃이 적은 고립점을 찾습니다.",
                "ground": "주변의 낮은 점과 높이가 가까운 점을 찾습니다.",
                "tree": "주변 지면보다 높고 표면이 거친 부분을 찾습니다."}
        self.criterion.setText(text.get(kind, "주변 지면과의 높이 차, 면적과 표면 거칠기로 추정합니다."))

    def status(self, text):
        self.info.setText(text)
        self.info.setToolTip(text)

    def _run(self, text, task, done):
        # 데스크톱과 동일한 작업 스레드. 편집 중에는 영역 재조회도 멈춰 상태를 동시에 읽지 않는다.
        from .desktop import Job
        if self.job is not None:
            return
        self.view.paused = True
        self.view._cancel()
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self.status(text)
        self.job = Job(task, self)
        self.job.line.connect(self.status)
        self.job.finished.connect(self._finished)
        self._done = done
        self.job.start()

    def interrupt(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self.status("작업 중단 중")

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.view.paused = False
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        self.stop.hide()
        if job.error:
            if isinstance(job.error, CancelledError):
                self.status("작업을 중단했습니다")
            else:
                self.status(str(job.error))
                QMessageBox.warning(self, "점군 편집", str(job.error))
            if self.editor is None:
                self.reject()
                return
        else:
            self._done(job.result)
        if self.output is None and self.editor:
            self.refresh()
            if self.view._detail is None:
                self.view._moved()

    def _load(self, job):
        cloud = load_cloud(self.path, cancel=job.cancel, log=job.line.emit)
        return cloud, Editor(cloud.index)

    def _opened(self, result):
        cloud, self.editor = result
        self.source.setText(f"{self.path.name}   ·   {cloud.count:,}점   ·   {cloud.crs}")
        if cloud.rgb is not None:
            self.color.addItem("원본 RGB")
        self.items = {}
        self.layers.blockSignals(True)
        codes = range(self.editor.max_class + 1)
        seen = set(np.unique(cloud.index.overview.classification))
        for code in sorted(codes, key=lambda i: (i not in seen, i not in CLASSES, i)):
            name, color = _class_info(code)
            swatch = QPixmap(12, 12)
            swatch.fill(QColor(color))
            title = f"{code}   {name}"
            item = QListWidgetItem(QIcon(swatch), title, self.layers)
            item.setCheckState(Qt.CheckState.Checked)
            self.items[code] = item
            self.code.addItem(item.icon(), title, code)
        self.layers.blockSignals(False)
        self.code.setCurrentIndex(self.code.findData(2))
        self.view.display(cloud, self.editor)
        self.status("화면은 최대 45만 점 표본입니다. 선택은 표시한 분류의 모든 높이에서 원본을 조회합니다.")

    def _buttons(self):
        if not self.editor or self.job:
            return
        drawing = bool(self.view.vertices)
        n = len(self.editor.selected)
        self.undo.setEnabled(self.editor.can_undo and not drawing)
        self.redo.setEnabled(self.editor.can_redo and not drawing)
        self.clear.setEnabled(bool(n) or drawing)
        self.classify.setEnabled(bool(n) and not drawing and self.code.currentIndex() >= 0)
        self.restore.setEnabled(bool(n) and not drawing and self.editor.show_deleted)
        self.remove.setEnabled(bool(n) and not drawing)
        self.finish.setEnabled(drawing)
        self.search.setEnabled(not drawing)
        self.export_button.setEnabled(not drawing)
        self.scope.setText(f"선택한 {n:,}점에서 찾기" if n else "표시한 분류 전체에서 찾기")
        self.tally.setText(f"선택 {n:,}점    ·    삭제 {self.editor.deleted_count:,}점")

    def refresh(self):
        self._buttons()
        self.view.set_elevation(False)

    def recolor(self):
        self.view.rgb = self.color.currentIndex() == 1
        self.refresh()

    def set_tool(self, name):
        self.view.tool = name
        self.view.reset_path()
        for key, item in self.tools.items():
            item.setChecked(key == name)
        self.radius.setVisible(name == "brush")
        self.finish.setVisible(name == "polygon")
        self.hint.setText(TOOLS[name][2])

    def show_all(self, checked):
        self.layers.blockSignals(True)
        for item in self.items.values():
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.layers.blockSignals(False)
        self.filter()

    def filter(self):
        self.editor.hidden = {k for k, v in self.items.items() if v.checkState() == Qt.CheckState.Unchecked}
        self.editor.show_deleted = self.deleted.isChecked()
        self.deselect()

    def deselect(self):
        self.view.reset_path()
        self.editor.clear()
        self.refresh()
        self.status("삭제점을 복구하려면 영역을 선택한 뒤 복구를 누르세요." if self.editor.show_deleted
                    else "보이는 분류에서 새 영역을 선택하세요.")

    def select(self, kind, vertices, radius):
        self._run("원본 점 검색 중",
                  lambda job: self.editor.select(kind, vertices, radius=radius, cancel=job.cancel),
                  lambda n: self.status(f"원본 {n:,}점을 선택했습니다."))

    def detect(self):
        kind = self.kind.currentData()
        try:
            settings = Rules(**{key: self.fields[key].value() for key in DETECT[kind][1]})
        except InputError as exc:
            QMessageBox.warning(self, "후보 조건", str(exc))
            return

        def detected(count):
            message = f"{DETECT[kind][0]} 후보 {count:,}점"
            if count:
                index = self.code.findData(CODES[kind])
                self.code.setCurrentIndex(index)
                message += ("   ·   노란 점을 확인하고 분류 적용 또는 삭제를 누르세요." if index >= 0
                            else "   ·   이 점군에는 차량 코드 64를 쓸 수 없습니다. 분류 번호를 직접 선택하세요.")
            self.status(message)

        self._run("원본에서 후보 검색 중", lambda job: self.editor.detect(kind, settings, cancel=job.cancel), detected)

    def change(self, action):
        functions = {"delete": self.editor.delete, "restore": self.editor.restore,
                     "undo": self.editor.undo, "redo": self.editor.redo,
                     "reclassify": lambda: self.editor.reclassify(self.code.currentData())}
        try:
            n = functions[action]()
        except InputError as exc:
            QMessageBox.warning(self, "점군 편집", str(exc))
            return
        if n:
            self.editor.clear()
        self.refresh()
        name = {"delete": "삭제", "restore": "복구", "reclassify": "분류 변경", "undo": "실행 취소", "redo": "다시 실행"}
        self.status(f"{name[action]}   ·   {n:,}점   ·   원본은 유지됩니다.")

    def export(self):
        folder = QFileDialog.getExistingDirectory(self, "새 점군과 편집 기록을 저장할 폴더", str(self.path.parent))
        if not folder:
            return
        extension = self.extension.currentText().lower()

        def saved(path):
            self.output = path
            self.accept()

        self._run("편집 사본 내보내는 중",
                  lambda job: self.editor.export(Path(folder), extension=extension, cancel=job.cancel), saved)

    def keyPressEvent(self, event):
        if not self.job and self.editor:
            if event.matches(QKeySequence.StandardKey.Undo):
                self.undo.click()
                return
            if event.matches(QKeySequence.StandardKey.Redo):
                self.redo.click()
                return
            if event.key() == Qt.Key.Key_Delete:
                self.remove.click()
                return
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.view.tool == "polygon":
                self.finish.click()
                return
            if event.key() == Qt.Key.Key_Escape and self.view.vertices:
                self.view.reset_path()
                return
        super().keyPressEvent(event)

    def reject(self):
        if self.job:
            self.interrupt()
            return
        if self.editor and self.editor.can_undo:
            answer = QMessageBox.question(self, "내보내지 않은 편집 내용",
                                          "편집 사본을 내보내지 않고 변경사항을 버리시겠습니까?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def done(self, result):
        self.view.release()
        super().done(result)


def launch(parent, path: Path) -> Path | None:
    dialog = EditDialog(parent, path)
    dialog.exec()
    result = dialog.output
    dialog.deleteLater()
    return result
