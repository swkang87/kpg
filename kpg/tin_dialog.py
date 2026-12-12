"""검증된 TIN 결과의 평면 검토, 절점 높이 수정, 브레이크라인 추가와 사본 재계산."""
from concurrent.futures import CancelledError
import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLineEdit,
                               QListWidget, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget)
from scipy.spatial import cKDTree

from . import tin_session
from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .surface_view import LUT
from .tin import MAX_EDITS
from .tin_mesh import MAX_SEGMENTS, check


@dataclass
class Drawing:
    session: tin_session.Session
    labels: list[str]
    index: dict[str, int]
    xyz: np.ndarray
    triangles: np.ndarray
    used: np.ndarray
    tree: cKDTree


def read_drawing(folder, cancel=None):
    session = tin_session.open_result(folder, cancel)
    labels = list(session.nodes)
    index = {name: i for i, name in enumerate(labels)}
    xyz = np.asarray(list(session.nodes.values()), dtype=float)
    faces, used = [], []
    with (session.folder / "faces.csv").open(encoding="utf-8-sig", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream, strict=True)):
            if i % 1024 == 0:
                check(cancel)
            if i >= len(labels)*2 or row.get("status") not in ("used", "skip"):
                raise InputError("삼각형 목록의 개수와 사용 여부를 확인하세요")
            try:
                face = tuple(index[row[k]] for k in "abc")
            except KeyError as exc:
                raise InputError("삼각형의 절점명이 절점 목록과 일치하지 않습니다") from exc
            if len(set(face)) != 3:
                raise InputError("서로 다른 절점으로 이루어진 삼각형이 필요합니다")
            faces.append(face)
            used.append(row["status"] == "used")
    if not any(used):
        raise InputError("표시할 수 있는 유효한 삼각형이 없습니다")
    return Drawing(session, labels, index, xyz, np.array(faces, dtype=int), np.array(used), cKDTree(xyz[:, :2]))


class MeshView(QWidget):
    picked = Signal(str)
    note = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 400)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        self.data = self.selected = self.drag = self.image = None
        self.heights = {}
        self.lines = []
        self.draft = []
        self.fit()

    def fit(self):
        self.pan, self.zoom = QPointF(), 1.
        self.invalidate()

    def invalidate(self):
        self.image = None
        self.update()

    def resizeEvent(self, event):
        self.invalidate()

    def set_drawing(self, data):
        self.data = data
        lo, hi = data.xyz[:, :2].min(axis=0), data.xyz[:, :2].max(axis=0)
        self.center = (lo+hi)/2
        self.span = hi-lo
        self.fit()

    @property
    def scale(self):
        return self.zoom*min((self.width()-92)/self.span[0], (self.height()-118)/self.span[1])

    def _origin(self):
        return QPointF(self.width()/2, self.height()/2) + self.pan

    def screen(self, name):
        a, b = (self.data.xyz[self.data.index[name], :2]-self.center)*self.scale
        return self._origin() + QPointF(a, -b)

    def _render(self):
        data = self.data
        origin = self._origin()
        xy = (data.xyz[:, :2]-self.center)*[self.scale, -self.scale] + [origin.x(), origin.y()]
        z = data.xyz[:, 2].copy()
        for name, height in self.heights.items():
            z[data.index[name]] = height
        self.low, self.high = z.min(), z.max()
        heights = z[data.triangles].mean(axis=1)
        colors = LUT[np.clip((heights-self.low)*255/(np.ptp(z) or 1.), 0, 255).astype(int)]
        colors[~data.used] = [100, 67, 72]
        img = Image.new("RGB", (self.width(), self.height()), "#101a21")
        draw = ImageDraw.Draw(img)
        triangles = xy[data.triangles]
        visible = ((triangles.max(axis=1) >= 0) & (triangles.min(axis=1) < img.size)).all(axis=1)
        for pts, color in zip(triangles[visible].tolist(), colors[visible].tolist()):
            draw.polygon([tuple(p) for p in pts], fill=tuple(color), outline="#1a3841")
        inside = np.flatnonzero(((xy >= 0) & (xy < img.size)).all(axis=1))
        if len(inside) < 8000:
            radius = 4 if len(inside) < 300 else 2
            for x, y in xy[inside]:
                draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill="white", outline="#203e48")
        self.image = QImage(img.tobytes(), *img.size, self.width()*3, QImage.Format_RGB888).copy()
        self.labels = [data.labels[i] for i in inside] if len(inside) <= 55 else []

    def _line(self, p, names, color):
        poly = QPolygonF([self.screen(n) for n in names])
        for ink, width in (("#11222d", 5), (color, 2.5)):
            p.setPen(QPen(QColor(ink), width))
            p.drawPolyline(poly)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            if self.data is None:
                p.fillRect(self.rect(), QColor("#101a21"))
                return
            if self.image is None:
                self._render()
            p.drawImage(0, 0, self.image)
            p.setRenderHint(QPainter.Antialiasing)
            for line in self.data.session.lines:
                self._line(p, line, "#ffac67")
            for line in self.lines:
                self._line(p, line, "#61edd0")
            if self.draft:
                self._line(p, self.draft, "#ffe56d")
            p.setPen(QPen(QColor("#16222d"), 2))
            for names, color in ((self.heights, "#ed90ff"), (self.draft, "#ffe56d")):
                p.setBrush(QColor(color))
                for name in names:
                    p.drawEllipse(self.screen(name), 5, 5)
            if self.selected:
                p.setPen(QPen(QColor("#fff59f"), 3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(self.screen(self.selected), 10, 10)
            for name in self.labels:
                pos = self.screen(name) + QPointF(9, -9)
                line = p.fontMetrics().elidedText(name, Qt.ElideRight, 120)
                p.fillRect(QRectF(pos.x()-3, pos.y()-16, p.fontMetrics().horizontalAdvance(line)+7, 20),
                           QColor(13, 31, 42, 184))
                p.setPen(QColor("#f3f7f9"))
                p.drawText(pos, line)
            p.fillRect(0, 0, self.width(), 32, QColor(18, 36, 45, 226))
            p.setPen(QColor("#dfedf0"))
            p.drawText(14, 21, f"표고 {self.low:.3f} ~ {self.high:.3f} m    ·    북쪽 위    ·    {self.zoom:.1f}배")
            p.fillRect(0, self.height()-34, self.width(), 34, QColor(18, 36, 45, 226))
            for i, (color, item) in enumerate((("#ffac67", "기존 제약"), ("#61edd0", "추가 제약"),
                                                ("#ed90ff", "수정 절점"), ("#bb8188", "기존 제외 면"))):
                p.setPen(QColor(color))
                p.drawText(16+i*113, self.height()-12, "● " + item)
        finally:
            p.end()

    def wheelEvent(self, event):
        if self.data:
            ratio = np.clip(self.zoom * 1.25**(event.angleDelta().y()/120), .25, 512) / self.zoom
            self.pan += (event.position()-self._origin())*(1-ratio)
            self.zoom *= ratio
            self.invalidate()
            event.accept()

    def mousePressEvent(self, event):
        if not self.data:
            return
        self.setFocus()
        pos = event.position()
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            self.drag = pos, self.pan
        elif event.button() == Qt.LeftButton and 32 <= pos.y() < self.height()-34:
            delta = (pos-self._origin())/self.scale
            dist, i = self.data.tree.query(self.center + [delta.x(), -delta.y()])
            if dist * self.scale <= 13:
                self.picked.emit(self.data.labels[i])
            else:
                self.note.emit("가까운 절점이 없습니다. 확대 후 점을 클릭하세요.")

    def mouseMoveEvent(self, event):
        if self.drag:
            self.pan = self.drag[1]+event.position()-self.drag[0]
            self.invalidate()

    def mouseReleaseEvent(self, event):
        self.drag = None


class TinDialog(QDialog):
    def __init__(self, parent, folder):
        super().__init__(parent)
        self.folder = Path(folder)
        self.setWindowTitle("삼각망 편집  |  KPG")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.resize(1170, 780)
        self.past, self.future = [], []
        self.data = self.output = self.job = None
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        self.header, head = panel("header", horizontal=True)
        head.addWidget(label("삼각망 편집", "title"))
        self.description = label("", "muted")
        self.description.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.description, 1)
        self.undo = button("", "undo", self._undo, "tool", "실행 취소  Ctrl+Z")
        self.redo = button("", "redo", self._redo, "tool", "다시 실행  Ctrl+Y")
        self.save = button("새 삼각망 계산", "export-variant", self._save, "primary")
        for item in (self.undo, self.redo, self.save):
            head.addWidget(item)
        layout.addWidget(self.header)
        self.body, body = panel("body", horizontal=True, margin=0, gap=0)
        self.view = MeshView()
        self.view.picked.connect(self._pick)
        body.addWidget(self.view, 1)
        right, side = panel("right", margin=14)
        right.setFixedWidth(305)
        body.addWidget(right)
        side.addWidget(label("절점 선택", "title"))
        self.search = QLineEdit()
        self.search.setObjectName("fieldValue")
        self.search.setPlaceholderText("점명 입력")
        self.search.installEventFilter(self)
        row = QHBoxLayout()
        row.addWidget(self.search, 1)
        row.addWidget(button("찾기", "", self._find))
        side.addLayout(row)
        self.selected = label("점 선택 대기", "reading")
        self.selected.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        side.addWidget(self.selected)
        self.coords = label("", "muted")
        self.coords.setFixedHeight(65)
        side.addWidget(self.coords)
        self.height_box = QDoubleSpinBox()
        self.height_box.setDecimals(6)
        self.height_box.setRange(-1e6, 1e6)
        self.height_box.setSingleStep(.01)
        self.height_box.setSuffix(" m")
        self.change = button("표고 적용", "check", self._change)
        row = QHBoxLayout()
        row.addWidget(self.height_box, 1)
        row.addWidget(self.change)
        side.addLayout(row)
        side.addWidget(rule())
        self.line = button("브레이크라인 지정", "vector-polyline", self._line_mode)
        self.line.setCheckable(True)
        side.addWidget(self.line)
        self.sequence = label("선 모드에서 점을 차례로 선택하세요.", "muted")
        self.sequence.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        side.addWidget(self.sequence)
        row = QHBoxLayout()
        self.finish = button("선 추가", "check", self._finish)
        self.discard = button("작성 취소", "close", self._discard)
        row.addWidget(self.finish)
        row.addWidget(self.discard)
        side.addLayout(row)
        side.addWidget(rule())
        self.summary = label("", "value")
        side.addWidget(self.summary)
        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.setSelectionMode(QListWidget.NoSelection)
        side.addWidget(self.history, 1)
        info = label("기존 삼각형 위에 변경분을 표시합니다. 새 면과 제외 여부는 재계산 후 확인하세요.", "muted")
        info.setWordWrap(True)
        side.addWidget(info)
        side.addWidget(button("전체 보기", "fit-to-screen-outline", self.view.fit))
        layout.addWidget(self.body, 1)
        footer, bottom = panel("bottom", horizontal=True, margin=9)
        self.note = label("", "muted")
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.view.note.connect(self._status)
        bottom.addWidget(self.note, 1)
        self.stop = button("중단", "close", self._cancel, "stop")
        bottom.addWidget(self.stop)
        layout.addWidget(footer)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
        self._run("삼각망 파일과 기존 제약을 대조합니다.", lambda job: read_drawing(self.folder, job.cancel))

    def _status(self, message):
        self.note.setText(message)
        self.note.setToolTip(message)

    def _run(self, text, fn):
        from .desktop import Job
        self._status(text)
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.stop.show()
        self.stop.setEnabled(True)
        self.job = Job(fn, self)
        self.job.finished.connect(self._done)
        self.job.start()

    def _cancel(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self._status("작업을 중단합니다.")

    def _done(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.stop.hide()
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        if job.error or job.cancel.is_set() and self.data is None:
            if isinstance(job.error, CancelledError) or job.cancel.is_set():
                self._status("작업을 중단했습니다.")
            else:
                self._status(str(job.error))
                QMessageBox.warning(self, "삼각망 편집", str(job.error))
            if self.data is None:
                super().reject()
        elif self.data is None:
            self.data = job.result
            self.view.set_drawing(self.data)
            self.description.setText(f"절점 {len(self.data.labels):,}개   ·   기존 유효 면 {self.data.used.sum():,}개"
                                     f"   ·   기존 제약선 {len(self.data.session.lines):,}개")
            self._line_mode(False)
        else:
            self.output = Path(job.result)
            self.accept()

    def _line_mode(self, enabled):
        if not enabled:
            self.view.draft.clear()
        self._status("기존 절점을 순서대로 선택하고 Enter로 선을 추가하세요. Backspace는 마지막 점 취소입니다."
                     if enabled else "절점을 클릭해 표고를 변경하세요. 휠로 확대하고 오른쪽 끌기로 이동합니다.")
        self.view.setFocus()
        self._sync()

    def eventFilter(self, target, event):
        # 점명 검색용 Enter가 대화상자에 전달돼 브레이크라인까지 확정되지 않도록 한다.
        if (target is self.search and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Enter, Qt.Key_Return)):
            self._find()
            return True
        return super().eventFilter(target, event)

    def _find(self):
        name = self.search.text().strip()
        if name not in self.data.index:
            self._status("일치하는 절점이 없습니다.")
            return
        self.view.pan += QPointF(self.view.width()/2, self.view.height()/2)-self.view.screen(name)
        self.view.invalidate()
        self._pick(name)
        self.view.setFocus()

    def _pick(self, name):
        v = self.view
        if self.line.isChecked():
            if name in v.draft:
                self._status("이미 지정한 절점입니다. 다른 점을 선택하세요.")
                return
            v.draft.append(name)
        v.selected = name
        self._sync()

    def _sync(self):
        v, name = self.view, self.view.selected
        drawing = self.line.isChecked()
        if name:
            x, y, z = self.data.session.nodes[name]
            self.selected.setText(name)
            self.selected.setToolTip(name)
            self.coords.setText(f"E  {x:.4f} m\nN  {y:.4f} m\n기존 표고  {z:.6f} m")
            self.height_box.setValue(v.heights.get(name, z))
        self.height_box.setEnabled(bool(name) and not drawing)
        self.change.setEnabled(self.height_box.isEnabled())
        self.finish.setEnabled(len(v.draft) >= 2)
        self.discard.setEnabled(drawing)
        self.line.setEnabled(not v.draft)
        text = "  →  ".join(v.draft) if v.draft else "선 모드에서 점을 차례로 선택하세요."
        self.sequence.setText(self.sequence.fontMetrics().elidedText(text, Qt.ElideMiddle, 270))
        self.sequence.setToolTip(text)
        self.undo.setEnabled(bool(self.past or v.draft))
        self.redo.setEnabled(bool(self.future) and not v.draft)
        self.summary.setText(f"표고 변경 {len(v.heights)}점   ·   추가 제약선 {len(v.lines)}개")
        self.save.setEnabled(bool(v.heights or v.lines) and not v.draft)
        v.update()

    def _change(self):
        v = self.view
        name = v.selected
        old = v.heights.get(name)
        value = self.height_box.value()
        if value == round(self.data.session.nodes[name][2], 6):
            value = None
        if value == old:
            return
        if old is None and len(self.data.session._prior) + len(v.heights) >= MAX_EDITS:
            self._status("변경할 수 있는 절점 수 한도를 넘습니다.")
            return
        self._record(("height", name, old, value))

    def _discard(self):
        self.line.setChecked(False)
        self._line_mode(False)

    def _finish(self):
        v = self.view
        total = sum(len(line)-1 for line in [*self.data.session.lines, *v.lines, v.draft])
        if total > MAX_SEGMENTS:
            self._status("제약 변은 최대 1만 개까지 지정하세요.")
            return
        edges = {frozenset(edge) for line in [*self.data.session.lines, *v.lines] for edge in zip(line, line[1:])}
        if any(frozenset(edge) in edges for edge in zip(v.draft, v.draft[1:])):
            self._status("기존 제약선과 겹치는 변이 있습니다.")
            return
        line = v.draft.copy()
        self._discard()
        self._record(("line", line, None, None))

    def _record(self, edit):
        self.future.clear()
        self.past.append(edit)
        self._apply(edit, True)

    def _apply(self, edit, forward):
        kind, key, old, new = edit
        if kind == "height":
            value = new if forward else old
            if value is None:
                self.view.heights.pop(key, None)
            else:
                self.view.heights[key] = value
            self.view.selected = key
            self.view.invalidate()
        elif forward:
            self.view.lines.append(key)
        else:
            self.view.lines.pop()
        self.history.clear()
        for name, z in self.view.heights.items():
            self.history.addItem(f"{name}   {z:.6f} m")
        for i, line in enumerate(self.view.lines, 1):
            self.history.addItem(f"브레이크라인 {i}   ·   {len(line)}점")
        self.history.scrollToBottom()
        self._sync()

    def _undo(self):
        if self.view.draft:
            self.view.draft.pop()
            self._sync()
        elif self.past:
            self.future.append(self.past.pop())
            self._apply(self.future[-1], False)

    def _redo(self):
        if self.future:
            self.past.append(self.future.pop())
            self._apply(self.past[-1], True)

    def _save(self):
        name = QFileDialog.getExistingDirectory(self, "새 삼각망 결과를 저장할 상위 폴더", str(self.folder.parent))
        if not name:
            return
        folder = Path(name).resolve()
        if folder.is_relative_to(self.folder.resolve()):
            self._status("원본 결과 폴더 바깥에 저장하세요.")
            return
        session = self.data.session
        edits = [dict(kind="move", id=k, xyz=[*session.nodes[k][:2], z]) for k, z in self.view.heights.items()]
        lines = [list(line) for line in [*session.lines, *self.view.lines]]
        self._run("제약과 표고를 적용해 새 삼각망을 계산하고 있습니다.",
                  lambda job: tin_session.rebuild(session, folder, edits, lines, cancel=job.cancel))

    def keyPressEvent(self, event):
        if self.data and not self.job:
            if event.matches(QKeySequence.Undo):
                self.undo.click()
                return
            if event.matches(QKeySequence.Redo) or event.keyCombination() == QKeySequence("Ctrl+Y")[0]:
                self.redo.click()
                return
            if event.key() == Qt.Key_Escape and self.line.isChecked():
                self._discard()
                return
            if event.key() == Qt.Key_Backspace and self.view.draft:
                self._undo()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.finish.click()
                return
        super().keyPressEvent(event)

    def reject(self):
        if self.job:
            self._cancel()
            return
        if self.view.heights or self.view.lines or self.view.draft:
            if QMessageBox.question(self, "삼각망 편집", "계산하지 않은 변경 내용을 버리시겠습니까?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        super().reject()


def launch(parent, folder):
    dialog = TinDialog(parent, Path(folder))
    dialog.exec()
    dialog.deleteLater()
    return dialog.output
