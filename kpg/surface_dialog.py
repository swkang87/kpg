"""DTM·DSM의 원본을 보존하는 지형 편집과 단면 검토 창."""
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout,
                               QInputDialog, QListWidget, QMessageBox, QPushButton, QScrollArea,
                               QSizePolicy, QSplitter, QVBoxLayout)

from . import surface_model as model
from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .surface_view import SurfaceView, tint
from .surface_view_chart import ProfileChart, number


TOOLS = {
    "section": ("단면", "vector-line", "두 점을 찍거나 끌어서 지정하세요. 끝점은 개별 이동, 가운데 사각형은 단면 전체 이동입니다."),
    "polygon": ("구역 보정", "vector-polygon", "보정 방식을 고른 뒤 구역의 꼭짓점을 찍고 Enter로 적용하세요."),
    "breakline": ("브레이크라인", "vector-polyline", "각 점을 찍기 전에 표고를 지정하세요. 두 점 이상 찍고 Enter로 적용합니다."),
    "pan": ("이동 · 회전", "cursor-move", "평면에서 끌어 이동하고 3D에서 끌어 회전합니다. 오른쪽 끌기는 항상 이동입니다."),
}
KINDS = {"offset": "높이 증감", "flat": "평탄화", "mask": "결측 지정", "breakline": "브레이크라인"}
FILTER = "표고 GeoTIFF (*.tif *.tiff *.TIF *.TIFF)"


def _row(layout, *items):
    row = QHBoxLayout()
    for item in items:
        row.addWidget(item)
    layout.addLayout(row)


def _spin(low, high, value, suffix=" m", step=.1):
    spin = QDoubleSpinBox()
    spin.setDecimals(3)
    spin.setRange(low, high)
    spin.setValue(value)
    spin.setSingleStep(step)
    spin.setSuffix(suffix)
    spin.setKeyboardTracking(False)
    return spin


def _flex(text="", name="muted"):
    field = label(text, name)
    field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    field.setFixedHeight(field.fontMetrics().height()+8)
    return field


class SurfaceDialog(QDialog):
    def __init__(self, parent, path: Path):
        super().__init__(parent)
        self.path = Path(path)
        self.setWindowTitle("지형 편집과 단면  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1280, 832)
        self.job = self.output = self.source = self.reference = self.profile = None
        self.past, self.future = [], []
        self.state = model.State()
        self.saved = (self.state, None)
        self.view = SurfaceView()
        self.view.added.connect(self._add)
        self.view.dragging.connect(self._preview)
        self.view.finished.connect(self._finish_section)
        self.view.failed.connect(self._note)
        self.chart = ProfileChart()
        self.chart.location.connect(self._cursor)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        self.header, head = panel("header", horizontal=True)
        head.addWidget(label("지형 편집과 단면", "title"))
        self.title = _flex(self.path.name)
        self.title.setToolTip(str(self.path))
        head.addWidget(self.title, 1)
        self.undo = button("", "undo", self._undo, "tool", "실행 취소  Ctrl+Z")
        self.redo = button("", "redo", self._redo, "tool", "다시 실행  Ctrl+Y")
        self.load = button("기록 열기", "folder-open-outline", self._load)
        self.save = button("사본 내보내기", "export-variant", self._export, "primary")
        for item in (self.undo, self.redo, self.load, self.save):
            head.addWidget(item)
        layout.addWidget(self.header)
        self.body, body = panel("body", horizontal=True, margin=0, gap=0)
        center, main = panel("main", margin=0, gap=0)
        bar, tools = panel("bar", horizontal=True, margin=6, gap=4)
        self.tools = {}
        for name, (title, glyph, tip) in TOOLS.items():
            b = button(title, glyph, lambda _, key=name: self._tool(key), "tool", tip)
            b.setCheckable(True)
            self.tools[name] = b
            tools.addWidget(b)
        tools.addStretch()
        self.flat = button("평면", "", lambda: self._mode(False), "tab")
        self.iso = button("3D", "", lambda: self._mode(True), "tab")
        for b in (self.flat, self.iso):
            b.setCheckable(True)
            tools.addWidget(b)
        self.flat.setChecked(True)
        tools.addWidget(button("", "minus", lambda: self.view.magnify(1/1.4), "tool", "축소"))
        tools.addWidget(button("", "plus", lambda: self.view.magnify(1.4), "tool", "확대"))
        tools.addWidget(button("", "fit-to-screen-outline", self.view.fit, "tool", "전체 보기"))
        main.addWidget(bar)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.view)
        split.addWidget(self.chart)
        split.setChildrenCollapsible(False)
        split.setSizes([500, 235])
        split.setHandleWidth(4)
        main.addWidget(split)
        body.addWidget(center, 1)
        body.addWidget(self._side())
        layout.addWidget(self.body, 1)
        footer, bottom = panel("bottom", horizontal=True, margin=8)
        self.note, self.pointer = _flex(), label("", "accent")
        self.view.pointer.connect(self.pointer.setText)
        self.stop = button("중단", "close", self._cancel, "stop")
        bottom.addWidget(self.note, 1)
        bottom.addWidget(self.pointer)
        bottom.addWidget(self.stop)
        layout.addWidget(footer)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self._run("표고 격자와 좌표계를 확인하고 있습니다.", self._open, self._ready)

    def _side(self):
        item, side = panel("right", margin=14, gap=8)
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        side.addWidget(self.info)
        self.exaggeration = _spin(.1, 50, 2, " 배", .5)
        self.exaggeration.setDecimals(1)
        self.exaggeration.setEnabled(False)
        self.exaggeration.valueChanged.connect(self._vertical)
        _row(side, label("3D 높이 배율", "muted"), self.exaggeration)
        side.addWidget(rule())
        side.addWidget(label("A - B  단면", "title"))
        self.distance = label("단면 미지정", "reading")
        self.endpoints = label("", "muted")
        self.endpoints.setFixedHeight(44)
        side.addWidget(self.distance)
        side.addWidget(self.endpoints)
        self.step = _spin(.001, 10000, .5)
        self.step.valueChanged.connect(self._step)
        _row(side, label("표본 간격", "muted"), self.step)
        self.center_line = button("중앙 단면", "", self._center)
        self.clear = button("단면 지우기", "", lambda: self._finish_section(None, clear=True))
        _row(side, self.center_line, self.clear)
        self.plan = button("계획고 추가", "layers-outline", self._choose_reference)
        self.drop_plan = button("해제", "", self._drop_reference)
        _row(side, self.plan, self.drop_plan)
        self.design = _flex("계획고 없음")
        side.addWidget(self.design)
        side.addWidget(rule())

        self.action_title = label("지형 보정", "title")
        side.addWidget(self.action_title)
        self.kind = QComboBox()
        for code in ("offset", "flat", "mask"):
            self.kind.addItem(KINDS[code], code)
        self.kind.currentIndexChanged.connect(self._kind)
        side.addWidget(self.kind)
        self.value_label = label("높이 증감", "muted")
        self.value = _spin(-1e6, 1e6, 0.)
        _row(side, self.value_label, self.value)
        self.band = _spin(.001, 10000, 1.)
        self.band_label = label("선의 한쪽 폭", "muted")
        _row(side, self.band_label, self.band)
        self.last = _flex()
        side.addWidget(self.last)
        self.apply = button("적용", "check", self._apply)
        self.cancel = button("작성 취소", "", self._discard)
        _row(side, self.apply, self.cancel)
        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.setMinimumHeight(62)
        self.history.setMaximumHeight(140)
        self.history.setSelectionMode(QListWidget.NoSelection)
        side.addWidget(self.history, 1)
        help_text = label("휠로 확대 · 오른쪽 끌기로 이동\n3D에서 Shift를 누른 채 끌면 회전합니다.", "muted")
        side.addWidget(help_text)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(298)
        scroll.setWidget(item)
        return scroll

    def _note(self, text):
        self.note.setText(text)
        self.note.setToolTip(text)

    def _run(self, text, task, callback):
        from .desktop import Job
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self._note(text)
        self.job = Job(task, self)
        self.job.finished.connect(self._done)
        self._callback = callback
        self.job.start()

    def _cancel(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self._note("중단하고 있습니다.")

    def _done(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.stop.hide()
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        if job.error is None and (not job.cancel.is_set() or isinstance(job.result, Path)):
            self._callback(job.result)
        elif job.cancel.is_set() or isinstance(job.error, CancelledError):
            self._note("작업을 중단했습니다.")
        else:
            self._note(str(job.error))
            QMessageBox.warning(self, "지형 편집", str(job.error))
        if self.source is None:
            self.reject()

    def _open(self, job):
        source = model.Source.open(self.path, job.cancel)
        return source, tint(source.z), model.State(datum=source.datum)

    def _ready(self, result):
        self.source, colors, self.state = result
        src = self.source
        self.view.set_grid(src, src.z, colors)
        self.info.setText(f"{src.crs}   ·   {src.width:,} × {src.height:,}칸\n셀 크기   {src.dx:g} × {src.dy:g} m")
        self.saved = (self.state, None)
        self._kind()
        self._tool("section")
        self._display(self.state, None)

    def _mode(self, active):
        self.iso.setChecked(active)
        self.flat.setChecked(not active)
        self.exaggeration.setEnabled(active)
        self.view.set_3d(active)

    def _vertical(self, value):
        self.view.exaggeration = value
        self.view._invalidate()

    def _kind(self):
        line = self.view.tool == "breakline"
        kind = self.kind.currentData()
        absolute = line or kind == "flat"
        self.value_label.setText("꼭짓점 표고" if line else "목표 표고" if absolute else "높이 증감")
        self.value.setEnabled(line or kind != "mask")
        if self.source:
            self.value.setValue((self.view.low+self.view.high)*.5 if absolute else 0.)

    def _tool(self, key):
        if self.view.tool != key:
            self.view.tool = key
            self._kind()
        self.view.setCursor(Qt.OpenHandCursor if key == "pan" else Qt.CrossCursor)
        self.view.setFocus()
        for name, b in self.tools.items():
            b.setChecked(name == key)
        self._note(TOOLS[key][2])
        self._controls()

    def _controls(self):
        draft = self.view.draft
        line = self.view.tool == "breakline"
        editing = line or self.view.tool == "polygon"
        self.undo.setEnabled(bool(draft or self.past))
        self.redo.setEnabled(bool(self.future) and not draft)
        self.clear.setEnabled(bool(self.state.section) and not draft)
        self.save.setEnabled(bool(self.state.edits or self.state.section) and not draft)
        for item in (self.load, self.center_line, self.step, self.plan):
            item.setEnabled(not draft)
        self.drop_plan.setEnabled(self.reference is not None and not draft)
        for name, b in self.tools.items():
            b.setEnabled(not draft or name == self.view.tool)
        self.action_title.setText(f"지형 보정   ·   {len(self.state.edits)}건")
        self.kind.setVisible(editing and not line)
        for item in (self.value, self.value_label, self.apply):
            item.setVisible(editing)
        for item in (self.band, self.band_label):
            item.setVisible(line)
        self.cancel.setVisible(editing or bool(draft))
        self.cancel.setEnabled(bool(draft))
        self.apply.setEnabled(len(draft) >= (2 if line else 3))
        self.last.setVisible(editing or bool(draft))
        text = f"꼭짓점 {len(draft)}개"
        if line and draft:
            text += f"   ·   마지막 Z {draft[-1][2]:.3f} m"
        self.last.setText(text)
        self.view.update()

    def _display(self, state, profile):
        self.view.section = state.section
        self.view.profile = profile
        self.profile = profile
        self.view.cursor_point = None
        self.chart.display(profile, self.reference is not None)
        if profile is None:
            self.distance.setText("단면 미지정")
            self.endpoints.setText("두 점을 찍거나 중앙 단면을 선택하세요.")
        else:
            length = profile.distance[-1]
            a, b = profile.after[0], profile.after[-1]
            height = b-a
            self.distance.setText(f"폭  {length:.3f} m")
            self.endpoints.setText(f"A {number(a)}    B {number(b)} m\n"
                                   f"고저차 {number(height)} m    A-B 경사 {number(100*height/length)} %")
        self.view.update()

    def _profile(self, state):
        return model.profile(self.source, state, self.view.z, self.reference) if state.section else None

    def _cursor(self, t):
        section = self.view.section
        self.view.cursor_point = None if t is None or not section else tuple(
            a+(b-a)*t for a, b in zip(*section))
        self.view.update()

    def _preview(self, points):
        try:
            state = replace(self.state, section=points) if points else self.state
            self._display(state, self._profile(state))
        except InputError as exc:
            self._note(str(exc))

    def _finish_section(self, points, clear=False):
        if points is None and not clear:
            self._display(self.state, self._profile(self.state))
            return
        try:
            self._change(replace(self.state, section=points))
        except InputError as exc:
            self._note(str(exc))
            self._display(self.state, self._profile(self.state))

    def _center(self):
        src = self.source
        points = tuple(src.xy((x, src.height/2)) for x in (0, src.width))
        self._finish_section(points)

    def _step(self, value):
        try:
            self._change(replace(self.state, step=value))
        except InputError as exc:
            with QSignalBlocker(self.step):
                self.step.setValue(self.state.step)
            self._note(str(exc))

    def _add(self, xy):
        draft = self.view.draft
        if self.view.tool == "section" and draft:
            self._finish_section((draft[0], xy))
            return
        if len(draft) >= model.MAX_VERTICES:
            self._note("도형의 꼭짓점 수 한도에 도달했습니다.")
            return
        draft.append((*xy, self.value.value()) if self.view.tool == "breakline" else xy)
        self._controls()

    def _apply(self):
        points = tuple(self.view.draft)
        try:
            if self.view.tool == "breakline":
                edit = model.Edit("breakline", points, width=self.band.value())
            else:
                kind = self.kind.currentData()
                edit = model.Edit(kind, points, value=self.value.value() if kind != "mask" else 0.)
            self._change(replace(self.state, edits=(*self.state.edits, edit)))
        except InputError as exc:
            self._note(str(exc))

    def _discard(self):
        self.view.draft.clear()
        self._tool(self.view.tool)

    def _undo(self):
        if self.view.draft:
            self.view.draft.pop()
            self._controls()
        elif self.past:
            self._restore(self.past[-1], "undo")

    def _redo(self):
        if self.future:
            self._restore(self.future[-1], "redo")

    def _restore(self, state, action):
        try:
            self._change(state, action)
        except InputError as exc:
            self._note(str(exc))

    def _change(self, state, action="edit"):
        if state.edits == self.state.edits:
            self._commit((state, None, None, self._profile(state)), action)
        else:
            self._run("지형 보정을 계산하고 있습니다.", lambda job: self._calculate(state, job),
                      lambda data: self._commit(data, action))

    def _calculate(self, state, job):
        z = model.apply(self.source, state, job.cancel)
        profile = model.profile(self.source, state, z, self.reference, job.cancel) if state.section else None
        return state, z, tint(z), profile

    def _commit(self, result, action):
        state, z, colors, profile = result
        if action == "load":
            self.past.clear()
            self.future.clear()
            self.saved = (state, self.reference)
        elif action == "undo":
            self.future.append(self.state)
            self.past.pop()
        elif action == "redo":
            self.past.append(self.state)
            self.future.pop()
        elif self.state != state:
            self.past.append(self.state)
            self.future.clear()
        self.state = state
        if z is not None:
            self.view.set_grid(self.source, z, colors)
            self.view.edits = state.edits
            self.history.clear()
            for i, edit in enumerate(state.edits, 1):
                detail = f"{edit.value:g} m"
                if edit.kind == "breakline":
                    detail = f"폭 {edit.width*2:g} m"
                elif edit.kind == "mask":
                    detail = f"{len(edit.vertices)}점"
                self.history.addItem(f"{i:02}   {KINDS[edit.kind]}    {detail}")
            self.history.scrollToBottom()
        with QSignalBlocker(self.step):
            self.step.setValue(state.step)
        self.view.draft.clear()
        self._display(state, profile)
        self._controls()
        self._note("기록을 확인해 복원했습니다." if action == "load" else TOOLS[self.view.tool][2])

    def _choose_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, "같은 격자의 계획고 열기", str(self.path.parent), FILTER)
        if not path:
            return
        datum, ok = QInputDialog.getText(self, "공통 표고 기준 확인", "두 격자에 공통인 표고 기준명 (단위 m)",
                                         text=self.state.datum)
        if not ok:
            return

        def read(job):
            ref = model.Source.open(Path(path), job.cancel)
            model.validate_reference(self.source, ref, datum)
            state = replace(self.state, datum=datum)
            profile = model.profile(self.source, state, self.view.z, ref, job.cancel) if state.section else None
            return ref, state, profile

        self._run("계획고의 좌표계와 격자를 대조하고 있습니다.", read, self._reference)

    def _drop_reference(self):
        state = replace(self.state, datum=self.source.datum)
        profile = model.profile(self.source, state, self.view.z) if state.section else None
        self._reference((None, state, profile))

    def _reference(self, result):
        self.reference, self.state, profile = result
        # 실행 취소 시에도 현재 연결한 계획고의 표고 기준을 유지한다.
        for stack in (self.past, self.future):
            stack[:] = [replace(s, datum=self.state.datum) for s in stack]
        text = f"{self.reference.path.name}   ·   {self.state.datum}" if self.reference else "계획고 없음"
        self.design.setText(text)
        self.design.setToolTip(text)
        self._display(self.state, profile)
        self._controls()
        self._note("계획고를 연결했습니다." if self.reference else "계획고를 해제했습니다.")

    def _discard_ok(self):
        if not self.view.draft and ((self.state, self.reference) == self.saved
                                    or not (self.state.edits or self.state.section)):
            return True
        return QMessageBox.question(self, "저장하지 않은 변경사항", "편집과 단면을 저장하지 않고 버리시겠습니까?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _load(self):
        name, _ = QFileDialog.getOpenFileName(self, "같은 원본의 기록 열기", str(self.path.parent),
                                               "지형 편집 기록 (surface.json)")
        if not name or not self._discard_ok():
            return

        def read(job):
            state = model.load(self.source, Path(name), self.reference)
            if self.reference and state.datum.casefold() != self.state.datum.casefold():
                raise InputError("기록의 표고 기준이 현재 확인한 기준과 다릅니다")
            return self._calculate(state, job)

        self._run("원본과 기록을 확인하고 있습니다.", read, lambda data: self._commit(data, "load"))

    def _export(self):
        name = QFileDialog.getExistingDirectory(self, "새 격자와 편집 기록을 저장할 상위 폴더", str(self.path.parent))
        if name:
            self._run("격자와 단면, 편집 기록을 저장하고 있습니다.",
                      lambda job: model.export(self.source, self.state, Path(name),
                                               reference=self.reference, cancel=job.cancel), self._saved)

    def _saved(self, path):
        self.output = path
        self.saved = (self.state, self.reference)
        self._note(f"저장 완료   {path}")

    def keyPressEvent(self, event):
        if not self.job and self.source:
            if self.view._drag:
                return
            if event.matches(QKeySequence.Undo):
                self.undo.click()
                return
            if event.matches(QKeySequence.Redo) or event.keyCombination() == QKeySequence("Ctrl+Y")[0]:
                self.redo.click()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.apply.click()
                return
            if self.view.draft:
                if event.key() == Qt.Key_Backspace:
                    self._undo()
                    return
                if event.key() == Qt.Key_Escape:
                    self._discard()
                    return
        super().keyPressEvent(event)

    def reject(self):
        if self.job:
            self._cancel()
        elif self._discard_ok():
            super().reject()


def launch(window, initial=None):
    path = initial
    if not path:
        path, _ = QFileDialog.getOpenFileName(window, "지형 편집용 DTM 또는 DSM 열기", "", FILTER)
    if not path:
        return None
    dialog = SurfaceDialog(window, Path(path))
    dialog.exec()
    dialog.deleteLater()
    return dialog.output
