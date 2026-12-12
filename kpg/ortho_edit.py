"""정사사진 편집과 평면 벡터 작성. 원본을 교체하지 않고 실행별 사본을 만든다."""
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QListWidget, QMessageBox, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QVBoxLayout)

from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .ortho_canvas import Canvas
from .ortho_model import KINDS, MAX_VERTICES, Feature, Source, State, export, load


TOOLS = {
    "pan": ("이동 · 수정", "cursor-move", "화면을 끌어 이동합니다. 목록에서 도형을 선택하고 꼭짓점을 끌어 수정하세요."),
    "crop": ("자르기", "crop", "남길 범위를 대각선으로 끌어 지정하세요. 도형이 전부 포함되어야 합니다."),
    "point": ("점", "map-marker-outline", "레이어를 고르고 지점을 클릭하세요."),
    "line": ("선", "vector-polyline", "두 곳 이상 찍고 Enter로 완성하세요. Backspace로 마지막 점을 지웁니다."),
    "polygon": ("면", "vector-polygon", "세 곳 이상 찍고 Enter로 닫으세요. 첫 점은 다시 찍지 않습니다."),
}


def _row(layout, *items):
    row = QHBoxLayout()
    for item in items:
        row.addWidget(item)
    layout.addLayout(row)


class OrthoDialog(QDialog):
    def __init__(self, parent, path: Path):
        super().__init__(parent)
        self.setWindowTitle("정사사진 편집  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1240, 790)
        self.path = path
        self.view = self.job = self.output = None
        self.saved = self.state = State()
        self.past, self.future = [], []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.header, head = panel("header", horizontal=True)
        head.addWidget(label("정사사진 편집", "title"))
        self.title = label(path.name, "muted")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setToolTip(str(path))
        head.addWidget(self.title, 1)
        self.undo = button("", "undo", self._undo, "tool", "실행 취소  Ctrl+Z")
        self.redo = button("", "redo", self._redo, "tool", "다시 실행  Ctrl+Y")
        head.addWidget(self.undo)
        head.addWidget(self.redo)
        self.reopen = button("기록 열기", "folder-open-outline", self._load)
        self.save = button("사본 내보내기", "export-variant", self._save, "primary")
        head.addWidget(self.reopen)
        head.addWidget(self.save)
        root.addWidget(self.header)
        self.body, body = panel("body", horizontal=True, margin=0, gap=0)
        center, self.main = panel("main", margin=0, gap=0)
        bar, tools = panel("bar", horizontal=True, margin=7, gap=5)
        self.tools = {}
        for name, (title, glyph, _) in TOOLS.items():
            btn = button(title, glyph, lambda checked, key=name: self._tool(key), "tool")
            btn.setCheckable(True)
            self.tools[name] = btn
            tools.addWidget(btn)
        self.finish = button("완성", "check", self._finish, tooltip="선 또는 면 완성  Enter")
        tools.addWidget(self.finish)
        tools.addStretch()
        tools.addWidget(button("", "minus", lambda: self.view.magnify(1/1.5), "tool", "축소"))
        tools.addWidget(button("", "plus", lambda: self.view.magnify(1.5), "tool", "확대"))
        tools.addWidget(button("", "fit-to-screen-outline", lambda: self.view.fit(), "tool", "전체 보기"))
        self.main.addWidget(bar)
        self.main.addStretch()
        body.addWidget(center, 1)
        body.addWidget(self._panel())
        root.addWidget(self.body, 1)
        footer, bottom = panel("bottom", horizontal=True, margin=10)
        self.note = label("", "muted")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pointer = label("", "accent")
        self.stop = button("중단", "close", self._cancel, "stop")
        bottom.addWidget(self.note, 1)
        bottom.addWidget(self.pointer)
        # 좌표 표시로 상태 줄이 커지면 드래그 중 영상 배율과 원점도 달라진다.
        for field in (self.note, self.pointer):
            field.setFixedHeight(field.fontMetrics().height() + 6)
        bottom.addWidget(self.stop)
        root.addWidget(footer)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
        self._run("원본 좌표계와 파일을 확인하고 있습니다.", lambda job: Source.open(path, job.cancel), self._open)

    def _panel(self):
        item, side = panel("right", margin=13, gap=8)
        side.addWidget(label("도형 레이어", "title"))
        self.layer = QComboBox()
        self.layer.setEditable(True)
        self.layer.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.layer.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.layer.lineEdit().setPlaceholderText("새 레이어 이름 입력")
        self.layer.setStyleSheet("QComboBox:editable { selection-background-color:#26665c; }")
        self.layer.addItems(["현황", "경계", "도로", "건물"])
        side.addWidget(self.layer)
        self.visible = QCheckBox("레이어 표시")
        self.visible.setChecked(True)
        self.visible.toggled.connect(self._visibility)
        self.layer.currentTextChanged.connect(self._sync_visible)
        self.assign = button("선택 도형에 적용", "", self._assign)
        _row(side, self.visible, self.assign)
        self.objects = QListWidget()
        self.objects.setObjectName("history")
        self.objects.setMinimumHeight(116)
        self.objects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.objects.currentRowChanged.connect(self._select)
        side.addWidget(self.objects, 1)
        self.remove = button("", "delete-outline", self._delete, "tool", "선택 도형 삭제  Delete")
        self.count = label("", "muted")
        _row(side, self.count, self.remove)
        self.detail = label("", "accent")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.detail)
        side.addWidget(rule())
        self.dimensions = label("", "value")
        self.reset_crop = button("전체 범위", "", lambda: self._change(replace(self.state, crop=None)))
        _row(side, self.dimensions, self.reset_crop)
        self.brightness, self.contrast = QSpinBox(), QSpinBox()
        form = QFormLayout()
        for field, title, low, high, value in ((self.brightness, "밝기", -100, 100, 0),
                                               (self.contrast, "대비", 1, 300, 100)):
            field.setRange(low, high)
            field.setValue(value)
            field.setSuffix(" %")
            field.setKeyboardTracking(False)
            field.valueChanged.connect(self._tone)
            form.addRow(label(title, "muted"), field)
        side.addLayout(form)
        side.addWidget(button("색상 초기화", "refresh", lambda:
                              self._change(replace(self.state, brightness=0, contrast=100))))
        side.addWidget(rule())
        help_text = label("휠로 확대하고 오른쪽 끌기로 이동합니다. 숨긴 레이어까지 모두 저장합니다.", "muted")
        help_text.setWordWrap(True)
        side.addWidget(help_text)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(300)
        scroll.setWidget(item)
        return scroll

    def _run(self, message, task, callback):
        from .desktop import Job
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self._status(message)
        self.job = Job(task, self)
        self.job.finished.connect(self._done)
        self._callback = callback
        self.job.start()

    def _cancel(self):
        self.job.cancel.set()
        self.stop.setEnabled(False)
        self._status("작업을 중단하고 있습니다.")

    def _done(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.stop.hide()
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        if job.error is None:
            self._callback(job.result)
        else:
            if isinstance(job.error, CancelledError):
                self._status("정사사진 작업을 중단했습니다.")
            else:
                self._status(str(job.error))
                QMessageBox.warning(self, "정사사진 편집", str(job.error))
            if self.view is None:
                self.reject()

    def _status(self, text):
        self.note.setText(text)
        self.note.setToolTip(text)

    def _open(self, source):
        self.source = source
        self.view = Canvas(source)
        self.view.add_pixel.connect(self._add)
        self.view.crop_set.connect(lambda bounds: self._change(replace(self.state, crop=bounds)))
        self.view.move_pixel.connect(self._move)
        self.view.finished.connect(self._finish)
        self.view.pointer.connect(self.pointer.setText)
        self.view.failed.connect(self._status)
        self.main.takeAt(1)
        self.main.addWidget(self.view, 1)
        self._tool("pan")
        self._update(self.saved, -1)

    def _tool(self, key):
        self.view.tool = key
        self.view.setFocus()
        self.view.setCursor(Qt.CursorShape.OpenHandCursor if key == "pan" else Qt.CursorShape.CrossCursor)
        for name, btn in self.tools.items():
            btn.setChecked(name == key)
        self._status(TOOLS[key][2])
        self._controls()

    def _controls(self):
        drawing = bool(self.view.draft)
        self.finish.setVisible(self.view.tool in ("line", "polygon"))
        self.finish.setEnabled(drawing)
        self.undo.setEnabled(bool(self.past) or drawing)
        self.redo.setEnabled(bool(self.future) and not drawing)
        self.save.setEnabled(not drawing)
        self.reopen.setEnabled(not drawing)
        self.assign.setEnabled(self.view.active >= 0 and not drawing)
        self.remove.setEnabled(self.view.active >= 0 and not drawing)
        self.objects.setEnabled(not drawing)
        for name, btn in self.tools.items():
            btn.setEnabled(not drawing or name == self.view.tool)
        self.view.update()

    def _update(self, state, active):
        self.state = state
        self.view.set_state(state)
        mark = " *" if self.state != self.saved else ""
        self.title.setText(f"{self.path.name}{mark}   ·   {self.source.crs}   ·   "
                           f"{self.source.width:,} × {self.source.height:,} px")
        with QSignalBlocker(self.objects), QSignalBlocker(self.layer):
            self.objects.clear()
            for k, feature in enumerate(state.features, 1):
                if self.layer.findText(feature.layer) < 0:
                    self.layer.addItem(feature.layer)
                prefix = "숨김   " if feature.layer in self.view.hidden else ""
                self.objects.addItem(f"{k:02d}   {KINDS[feature.kind]}    ·    {prefix}{feature.layer}")
            self.objects.setCurrentRow(active)
        self.count.setText(f"도형 {len(state.features):,}개")
        l, t, r, b = state.crop or self.source.bounds
        self.dimensions.setText(f"{r-l:,} × {b-t:,} px")
        self.reset_crop.setEnabled(state.crop is not None)
        with QSignalBlocker(self.brightness), QSignalBlocker(self.contrast):
            self.brightness.setValue(state.brightness)
            self.contrast.setValue(state.contrast)
        self._select(active)

    def _select(self, index):
        self.view.active = index
        if index < 0:
            self.detail.setText("선택한 도형이 없습니다.")
        else:
            feature = self.state.features[index]
            self.layer.setCurrentText(feature.layer)
            geom = feature.geometry(self.source)
            if feature.kind == "point":
                self.detail.setText(f"E  {geom.x:.3f}    N  {geom.y:.3f}")
            elif feature.kind == "line":
                self.detail.setText(f"길이  {geom.length:,.3f} m")
            else:
                self.detail.setText(f"면적  {geom.area:,.3f} ㎡\n둘레  {geom.length:,.3f} m")
        self._sync_visible()
        self._controls()

    def _sync_visible(self):
        with QSignalBlocker(self.visible):
            self.visible.setChecked(self.layer.currentText() not in self.view.hidden)

    def _visibility(self, checked):
        name = self.layer.currentText()
        if checked:
            self.view.hidden.discard(name)
        else:
            self.view.hidden.add(name)
        self._update(self.state, self.view.active)
        self.layer.setCurrentText(name)

    def _change(self, state, select=None):
        try:
            state.validate(self.source)
        except InputError as exc:
            self._status(str(exc))
            return False
        if state != self.state:
            current = self.layer.currentText()
            keep_layer = self.state.features is state.features
            self.past.append((self.state, self.view.active))
            del self.past[:-100]
            self.future.clear()
            self._update(state, self.view.active if select is None else select)
            if keep_layer:
                self.layer.setCurrentText(current)
        self._status(TOOLS[self.view.tool][2])
        return True

    def _undo(self):
        if self.view.draft:
            self.view.draft.pop()
            self._controls()
        elif self.past:
            self.future.append((self.state, self.view.active))
            self._update(*self.past.pop())
        self._status(TOOLS[self.view.tool][2])

    def _redo(self):
        if self.future and not self.view.draft:
            self.past.append((self.state, self.view.active))
            self._update(*self.future.pop())
            self._status(TOOLS[self.view.tool][2])

    def _tone(self):
        self._change(replace(self.state, brightness=self.brightness.value(), contrast=self.contrast.value()))

    def _add(self, pixel):
        if self.view.tool == "point":
            self._new((pixel,))
        elif len(self.view.draft) < MAX_VERTICES:
            self.view.draft.append(pixel)
            self._status(f"꼭짓점 {len(self.view.draft)}개   ·   Enter 완성   ·   Backspace 한 점 취소   ·   Esc 취소")
            self._controls()

    def _finish(self):
        if self.view.draft and self._new(tuple(self.view.draft)):
            self.view.draft.clear()
            self._controls()

    def _new(self, vertices):
        try:
            feature = Feature(self.view.tool, self.layer.currentText(), vertices)
            state = replace(self.state, features=self.state.features + (feature,)).validate(self.source)
        except InputError as exc:
            self._status(str(exc))
            return False
        self.view.hidden.discard(feature.layer)
        return self._change(state, len(self.state.features))

    def _replace_active(self, **options):
        index = self.view.active
        features = list(self.state.features)
        try:
            features[index] = replace(features[index], **options)
        except InputError as exc:
            self._status(str(exc))
            return
        self._change(replace(self.state, features=tuple(features)))

    def _move(self, vertex, pixel):
        vertices = list(self.state.features[self.view.active].vertices)
        vertices[vertex] = pixel
        self._replace_active(vertices=tuple(vertices))

    def _assign(self):
        self._replace_active(layer=self.layer.currentText())

    def _delete(self):
        index = self.view.active
        features = self.state.features[:index] + self.state.features[index+1:]
        self._change(replace(self.state, features=features), min(index, len(features)-1))

    def _save(self):
        folder = QFileDialog.getExistingDirectory(self, "새 정사사진과 도형을 저장할 상위 폴더", str(self.path.parent))
        if folder:
            self._run("편집본과 DXF, GeoJSON, CSV를 내보내고 있습니다.",
                      lambda job: export(self.source, self.state, Path(folder), cancel=job.cancel), self._saved)

    def _saved(self, folder):
        self.output = folder
        self.accept()

    def _load(self):
        name, _ = QFileDialog.getOpenFileName(self, "같은 원본의 편집 기록을 선택하세요",
                                               str(self.path.parent), "편집 기록 (edits.json)")
        if not name or not self._can_discard():
            return
        try:
            self.saved = load(self.source, Path(name))
        except Exception as exc:
            QMessageBox.warning(self, "편집 기록", str(exc))
            return
        self.past.clear()
        self.future.clear()
        self.view.hidden.clear()
        self._tool("pan")
        self._update(self.saved, len(self.saved.features)-1)
        self._status("원본 정사사진과 편집 기록을 대조했습니다.")

    def _can_discard(self):
        if self.state == self.saved and not (self.view and self.view.draft):
            return True
        answer = QMessageBox.question(self, "저장하지 않은 변경사항", "편집 내용을 저장하지 않고 버리시겠습니까?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def keyPressEvent(self, event):
        if self.view and not self.job:
            if self.view.dragging:
                return
            if event.matches(QKeySequence.StandardKey.Undo):
                self.undo.click()
                return
            if event.matches(QKeySequence.StandardKey.Redo) or event.keyCombination() == QKeySequence("Ctrl+Y")[0]:
                self.redo.click()
                return
            if event.key() == Qt.Key.Key_Delete:
                self.remove.click()
                return
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish.click()
                return
            if self.view.draft:
                if event.key() == Qt.Key.Key_Backspace:
                    self._undo()
                    return
                if event.key() == Qt.Key.Key_Escape:
                    self.view.draft.clear()
                    self._controls()
                    self._status(TOOLS[self.view.tool][2])
                    return
        super().keyPressEvent(event)

    def reject(self):
        if self.job:
            self._cancel()
        elif self._can_discard():
            super().reject()


def launch(parent, path: Path) -> Path | None:
    dialog = OrthoDialog(parent, path)
    dialog.exec()
    dialog.deleteLater()
    return dialog.output
