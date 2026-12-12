"""선택한 원본 점을 ODX가 정렬한 사진들에 투영해 읽기 전용으로 확인한다."""
from concurrent.futures import CancelledError
from pathlib import Path

import laspy
import numpy as np
from pyproj import CRS
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout,
                               QHBoxLayout, QLineEdit, QListWidget, QPlainTextEdit, QProgressBar,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .camera_audit import CameraSet
from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .engine import CLOUD
from .imagery import photo_preview
from .measure_source import check_index
from .photo_link_view import PhotoTile


# 한 페이지에 동시에 올릴 원본 화소 수. 5280×3956 사진 네 장은 한 화면에서 비교 가능하다.
PAGE_PIXELS = 100_000_000


def _read_hit(index, hit, cancel):
    """표시용 표본이나 창에 반올림해 보인 숫자 대신 원본의 정확한 행을 대조한다."""
    check_index(index, cancel)
    if not 0 <= hit.id < index.count:
        raise InputError("선택한 원본 점 번호가 범위를 벗어났습니다.")
    with laspy.open(index.path) as file:
        crs = file.header.parse_crs()
        if not crs or not crs.is_projected:
            raise InputError("점군의 미터 단위 투영 좌표계를 확인하세요.")
        file.seek(hit.id)
        record = file.read_points(1)
        if len(record) != 1:
            raise InputError("선택한 원본 점을 읽을 수 없습니다.")
        xyz = tuple(float(axis[0]) for axis in (record.x, record.y, record.z))
    if xyz != tuple(hit.xyz) or int(record.classification[0]) != hit.classification:
        raise InputError("선택점과 원본의 좌표 또는 분류가 다릅니다. 점군을 다시 여세요.")
    check_index(index, cancel)
    return xyz, crs.to_2d()


def _in_project(path, xyz, cancel):
    """편집 사본에서 번호가 바뀌었어도 같은 XYZ가 남아 있는지 정수 좌표로 대조한다."""
    with laspy.open(path) as reader:
        header = reader.header
        integer = np.rint((np.array(xyz) - header.offsets) / header.scales)
        if not np.allclose(integer * header.scales + header.offsets, xyz, rtol=0, atol=1e-8):
            return False
        for rows in reader.chunk_iterator(200_000):
            if cancel.is_set():
                raise CancelledError
            if ((rows.X == integer[0]) & (rows.Y == integer[1]) & (rows.Z == integer[2])).any():
                return True
    return False


def _find(index, hit, source, photos, job):
    xyz, crs = _read_hit(index, hit, job.cancel)
    cameras = CameraSet(source, cancel=job.cancel, photos=photos)
    if not crs.equals(CRS.from_user_input(cameras.crs), ignore_axis_order=True):
        raise InputError(f"점군 좌표계 {index.crs}와 ODX 좌표계 {cameras.crs}가 다릅니다.")
    cloud = cameras.source / CLOUD
    if not index.path.samefile(cloud):
        job.line.emit("별도 점군의 선택 좌표를 ODX 원본 점군과 대조하고 있습니다.")
        if not _in_project(cloud, xyz, job.cancel):
            raise InputError("ODX 원본에 같은 동·북·높이 좌표가 없습니다. 해당 점군을 만든 처리 폴더를 선택하세요.")
    job.line.emit("카메라 자세와 원본 사진을 확인하고 있습니다.")
    candidates = cameras.candidates(xyz, cancel=job.cancel)
    check_index(index, job.cancel)
    return candidates, cameras.warnings


def _decode(index, candidates, job):
    check_index(index, job.cancel)
    images = []
    for i, item in enumerate(candidates):
        if job.cancel.is_set():
            raise CancelledError
        job.line.emit(f"사진 읽는 중  {i+1} / {len(candidates)}    {item.image}")
        item.check()
        try:
            # 첫 프레임의 원본 방향과 해상도를 유지한다. 표시를 위해 이미지를 저장하지 않는다.
            image = photo_preview(item.path, max(item.width, item.height))
            if image.width() != item.width or image.height() != item.height:
                raise InputError("정렬 기록과 실제 사진 크기가 다릅니다.")
        except (OSError, ValueError, SyntaxError) as exc:
            images.append((None, f"사진을 읽을 수 없습니다. {exc}"))
        else:
            images.append((image, ""))
    for item in candidates:
        item.check()
    check_index(index, job.cancel)
    return images


def _note(text, style="muted"):
    message = label(text, style)
    message.setWordWrap(True)
    return message


class PhotoLinkDialog(QDialog):
    def __init__(self, window, index, hit, source=None, photos=None):
        super().__init__(window)
        self.index, self.hit = index, hit
        self.job = None
        self.candidates, self.tiles = [], []
        self.setWindowTitle("선택점 사진 보기  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1310, 780)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        head, row = panel("header", horizontal=True, margin=14, gap=18)
        row.addWidget(label("선택점 사진 보기", "title"))
        row.addWidget(label(f"원본 #{hit.id+1:,}", "reading"))
        e, n, z = hit.xyz
        point = label(f"E  {e:.3f}      N  {n:.3f}      Z  {z:.3f} m      ·      {index.crs}", "value")
        point.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(point, 1)
        row.addWidget(label("읽기 전용", "accent"))
        root.addWidget(head)
        self.body, main = panel("body", horizontal=True, margin=0, gap=0)
        main.addWidget(self._sidebar())
        main.addWidget(self._gallery(), 1)
        root.addWidget(self.body, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(3)
        self.progress.setTextVisible(False)
        self.progress.hide()
        root.addWidget(self.progress)
        footer, row = panel("bottom", horizontal=True, margin=10)
        self.status = _note("")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.status, 1)
        self.stop = button("중단", "close", self.interrupt, "stop")
        self.stop.hide()
        self.close_button = button("닫기", "", self.reject)
        row.addWidget(self.stop)
        row.addWidget(self.close_button)
        root.addWidget(footer)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.source.setText(str(source) if source else "")
        self.photos.setText(str(photos) if photos else "")
        for field in (self.source, self.photos):
            field.textChanged.connect(self._invalidate)
            field.returnPressed.connect(self.search)
        self._invalidate()
        if source:
            self.search()

    def _sidebar(self):
        strip, side = panel("left", margin=14, gap=9)
        strip.setFixedWidth(308)
        self.source = self._path(side, "ODX 처리 폴더", "선택점을 만든 프로젝트")
        self.photos = self._path(side, "원본 사진 폴더 (선택)", "비우면 처리 폴더의 images 사용")
        self.find_button = button("사진 후보 찾기", "image-search-outline", self.search, "primary")
        side.addWidget(self.find_button)
        side.addWidget(rule())
        self.count = label("", "title")
        side.addWidget(self.count)
        self.items = QListWidget()
        self.items.setObjectName("results")
        self.items.setUniformItemSizes(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.items.currentRowChanged.connect(self._select)
        side.addWidget(self.items, 1)
        self.detail = _note("", "accent")
        self.detail.setMinimumHeight(45)
        side.addWidget(self.detail)
        self.warnings = QPlainTextEdit()
        self.warnings.setReadOnly(True)
        self.warnings.setMaximumHeight(94)
        self.warnings.hide()
        side.addWidget(self.warnings)
        side.addWidget(rule())
        side.addWidget(_note("십자선은 카메라 자세로 계산한 추정 위치입니다. 가림과 실제 매칭 여부를 판별하지 않습니다.", "soon"))
        return strip

    def _path(self, side, title, prompt):
        side.addWidget(label(title, "muted"))
        row = QHBoxLayout()
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setPlaceholderText(prompt)
        field.setClearButtonEnabled(True)

        def browse():
            folder = QFileDialog.getExistingDirectory(self, title, field.text())
            if folder:
                field.setText(folder)

        row.addWidget(field, 1)
        row.addWidget(button("", "folder-open-outline", browse, "tool", title))
        side.addLayout(row)
        return field

    def _gallery(self):
        pane, content = panel("home", margin=0, gap=0)
        self.tools, bar = panel("bar", horizontal=True, margin=8, gap=8)
        self.layout_count = QComboBox()
        for size in (1, 2, 4):
            self.layout_count.addItem(f"{size}장 보기", size)
        self.layout_count.currentIndexChanged.connect(self._reload)
        bar.addWidget(self.layout_count)
        self.prev = button("", "chevron-left", lambda: self._page(-1), "tool", "이전 묶음")
        self.next = button("", "chevron-right", lambda: self._page(1), "tool", "다음 묶음")
        self.counter = label("", "muted")
        for item in (self.prev, self.counter, self.next):
            bar.addWidget(item)
        bar.addStretch()
        self.cross = QCheckBox("십자선")
        self.cross.setChecked(True)
        self.cross.toggled.connect(self._cross)
        bar.addWidget(self.cross)
        bar.addWidget(button("", "minus", lambda: self._zoom(.8), "tool", "모두 축소"))
        bar.addWidget(button("", "plus", lambda: self._zoom(1.25), "tool", "모두 확대"))
        self.reset = button("투영점 1:1", "target", self._reset)
        self.fit = button("전체 사진", "fit-to-screen-outline", self._fit)
        bar.addWidget(self.reset)
        bar.addWidget(self.fit)
        content.addWidget(self.tools)
        self.blank = _note("점군을 만든 ODX 처리 폴더를 지정하고 사진 후보를 찾으세요.")
        self.blank.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(self.blank, 1)
        self.board = QWidget()
        self.grid = QGridLayout(self.board)
        self.grid.setContentsMargins(6, 6, 6, 6)
        self.grid.setSpacing(5)
        content.addWidget(self.board, 1)
        bar, hints = panel("bar", horizontal=True, margin=9)
        hints.addWidget(label("타일별 휠 확대   ·   끌어서 이동   ·   더블클릭 확대", "muted"))
        hints.addStretch()
        hints.addWidget(label("원본 좌상단 화소 중심 (0, 0)   ·   오른쪽 x, 아래 y", "muted"))
        content.addWidget(bar)
        return pane

    def _message(self, text, error=False):
        self.status.setStyleSheet("color: #f5c17f" if error else "")
        self.status.setText(text)
        self.status.setToolTip(text)

    def _clear_page(self):
        for tile in self.tiles:
            self.grid.removeWidget(tile)
            tile.hide()
            tile.deleteLater()
        self.tiles.clear()
        self.board.hide()
        self.blank.show()
        self.counter.clear()
        self.detail.clear()

    def _invalidate(self):
        self._clear_page()
        self.candidates.clear()
        self.items.clear()
        self.count.setText("사진 후보")
        self.tools.setEnabled(False)
        self.warnings.clear()
        self.warnings.hide()
        self.source.setToolTip(self.source.text())
        self.photos.setToolTip(self.photos.text())
        self._message("같은 현장과 표고 기준의 처리 폴더를 선택하세요.")

    def search(self):
        if self.job:
            return
        self._invalidate()
        source, photos = self.source.text().strip(), self.photos.text().strip()
        if not source:
            self._message("ODX 처리 폴더를 지정하세요.", True)
            return
        self._run("선택점과 좌표계를 확인하고 있습니다.",
                  lambda job: _find(self.index, self.hit, Path(source), Path(photos) if photos else None, job),
                  self._results)

    def _results(self, result):
        candidates, warnings = result
        self.candidates = candidates
        self.count.setText(f"사진 후보 {len(candidates):,}장")
        self.warnings.setPlainText("\n".join(warnings))
        self.warnings.setVisible(bool(warnings))
        if not candidates:
            self._message("표시할 사진이 없습니다. 촬영 범위와 원본 사진 폴더를 확인하세요.", True)
            return
        largest = max(c.width*c.height for c in candidates)
        if largest > PAGE_PIXELS:
            self._message("원본 사진 한 장이 1억 화소를 넘습니다. 사진 크기를 확인하세요.", True)
            return
        with QSignalBlocker(self.layout_count):
            choice = 0
            for i, size in enumerate((1, 2, 4)):
                enabled = largest*size <= PAGE_PIXELS and (size == 1 or len(candidates) > size//2)
                self.layout_count.model().item(i).setEnabled(enabled)
                if enabled:
                    choice = i
            self.layout_count.setCurrentIndex(choice)
        self.tools.setEnabled(True)
        for i, c in enumerate(candidates, 1):
            self.items.addItem(f"{i}    {c.image}")
            self.items.item(i-1).setToolTip(c.image)
        self.items.setCurrentRow(0)

    def _reload(self):
        self._clear_page()
        self._select(self.items.currentRow())

    def _page(self, direction):
        size = self.layout_count.currentData()
        self.items.setCurrentRow((self.items.currentRow()//size + direction) * size)

    def _select(self, row):
        if row < 0 or self.job:
            return
        size = self.layout_count.currentData()
        first = (row//size) * size
        if not self.tiles or self.tiles[0].row != first:
            self._clear_page()
            batch = self.candidates[first:first+size]
            self._run("원본 사진을 읽고 있습니다.", lambda job: _decode(self.index, batch, job),
                      lambda loaded: self._show(first, batch, loaded))
            return
        self._activate(row)

    def _show(self, first, batch, loaded):
        self.blank.hide()
        self.board.show()
        for i, (c, (image, error)) in enumerate(zip(batch, loaded)):
            tile = PhotoTile(first+i, c, image, error)
            tile.activated.connect(self.items.setCurrentRow)
            if len(batch) == 3:
                self.grid.addWidget(tile, max(0, i-1), min(i, 1), 2 if i == 0 else 1, 1)
            else:
                self.grid.addWidget(tile, i//2, i%2)
            self.tiles.append(tile)
        self._cross()
        last = first + len(batch)
        self.prev.setEnabled(first > 0)
        self.next.setEnabled(last < len(self.candidates))
        self.counter.setText(f"{first+1}~{last} / {len(self.candidates)}")
        self._activate(self.items.currentRow())
        if any(error for _, error in loaded):
            self._message("읽지 못한 사진이 있습니다. 원본 파일을 확인하세요.", True)
        elif any(not c.verified for c in batch):
            self._message("처리 사본이 없는 사진은 이름과 크기만 확인했습니다. 촬영 원본인지 직접 확인하세요.", True)
        else:
            self._message("영상 경계까지의 상대 여유가 큰 순서입니다. 목록에서 사진을 골라 비교하세요.")

    def _activate(self, row):
        c = self.candidates[row]
        for tile in self.tiles:
            tile.selected = tile.row == row
            tile.update()
        verification = "사본 일치" if self.photos.text().strip() else "처리 사진"
        if not c.verified:
            verification = "이름·크기 대조"
        self.detail.setText(f"{c.width:,} × {c.height:,} px    ·    경계 여유 {c.margin:,.1f} px\n"
                            f"카메라 거리 {c.distance:,.2f} m    ·    {verification}")

    def _cross(self):
        for tile in self.tiles:
            tile.crosshair = self.cross.isChecked()
            tile.update()

    def _zoom(self, factor):
        for tile in self.tiles:
            tile.magnify(factor)

    def _fit(self):
        for tile in self.tiles:
            tile.fit()

    def _reset(self):
        for tile in self.tiles:
            tile.focus_point()

    def _run(self, text, task, done):
        from .desktop import Job
        self.body.setEnabled(False)
        self.progress.show()
        self.stop.setEnabled(True)
        self.stop.show()
        self.close_button.hide()
        self._message(text)
        self.job = Job(task, self)
        self.job.line.connect(self._message)
        self.job.finished.connect(self._finished)
        self._done = done
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.body.setEnabled(True)
        self.progress.hide()
        self.stop.hide()
        self.close_button.show()
        if job.cancel.is_set() or isinstance(job.error, CancelledError):
            self._invalidate()
            self._message("사진 조회를 중단했습니다.")
        elif job.error or job.result is None:
            self._invalidate()
            self._message(f"사진 조회 실패   {job.error or '결과가 없습니다.'}", True)
        else:
            self._done(job.result)

    def interrupt(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self._message("작업 중단 중")

    def done(self, result):
        if self.job:
            self.interrupt()
        else:
            super().done(result)


def launch(window):
    if window.job:
        return
    hit = window.cloud.hit
    index = window.data.cloud.index if window.data and window.data.cloud else None
    if hit is None or index is None:
        window.status.setText("3D 점군에서 S를 누르고 원본 점을 먼저 선택하세요.")
        return
    try:
        check_index(index)
    except InputError as exc:
        window.cloud.clear_hit()
        window.status.setText(str(exc))
        return
    source = window.data.path if window.data.info else None
    if source is None and index.path.parts[-2:] == CLOUD.parts:
        source = index.path.parent.parent
    dialog = PhotoLinkDialog(window, index, hit, source)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.interrupt()
            dialog.job.wait()
        dialog.deleteLater()
