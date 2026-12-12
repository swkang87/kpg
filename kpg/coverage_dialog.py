"""정밀 검수 결과의 관측 격자와 자세·진단 근거를 연결해 보여 주는 데스크톱 창."""
from concurrent.futures import CancelledError
import csv
from dataclasses import dataclass
from math import floor, isfinite, log10
from pathlib import Path

import numpy as np
import rasterio
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QHBoxLayout, QLineEdit, QListWidget, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from . import evidence, field_tasks
from .config import InputError
from .desktop_widgets import button, label, panel, rule


EMPTY = -9999
PAGE = 250
PALETTE = ("#e76a61", "#f4a556", "#e8d578", "#55c2a2", "#4485bf", "#766ac0")
RISKS = ("#397d78", "#edcd69", "#ec9351", "#de574e", "#9759b0", "#e972a6")
LEGENDS = (("0장", "1장", "2장", "3장", "4장", "5장 이상"),
           ("0", "0 초과", "10 이상", "20 이상", "100 이상", "300 이상"),
           ("신호 없음", "중복 부족", "저밀도", "둘 다 부족", "점 없음", "정사 공백"))
FLAGS = ("중복 부족", "저밀도", "점 없음", "정사 공백")


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def _raster(indices, missing, colors):
    indices[missing] = len(colors)
    h, w = indices.shape
    image = QImage(indices.data, w, h, w, QImage.Format.Format_Indexed8).copy()
    image.setColorTable([QColor(hex_code).rgba() for hex_code in colors] + [0])
    return image


def _maps(grid):
    views, density, flags, _ = grid
    first = _raster(np.clip(views, 0, 5).astype("uint8"), views == EMPTY, PALETTE)
    bins = np.digitize(density, [10, 20, 100, 300]).astype("uint8") + 1
    bins[density == 0] = 0
    second = _raster(bins, density == EMPTY, PALETTE)
    # 한 칸에 원인이 겹치면 정사 공백과 빈 점군을 우선하고, 수치 조회에는 모두 표시한다.
    bits = flags.astype("uint8")
    bins = bits & 3
    bins[bits & 4 != 0] = 4
    bins[bits & 8 != 0] = 5
    return first, second, _raster(bins, flags == EMPTY, RISKS)


def _number(row, key):
    value = float(row[key])
    if not isfinite(value):
        raise InputError("검수 결과의 위치와 각도에 유효하지 않은 값이 있습니다.")
    return value


def _pixel(t, row):
    return ((_number(row, "easting_m") - t.c) / t.a, (_number(row, "northing_m") - t.f) / t.e)


@dataclass
class Report:
    folder: Path
    summary: dict
    options: dict
    transform: object
    grid: np.ndarray
    maps: tuple
    photos: list
    areas: list
    messages: list
    cameras: dict

    def __post_init__(self):
        self.camera_ids = np.array(list(self.cameras), dtype=int)
        self.positions = np.array([v[0] for v in self.cameras.values()]).reshape(-1, 2)
        self.issues = [i for i, photo in enumerate(self.photos) if _issue(photo)]

    def sample(self, pixel):
        col, row = floor(pixel.x()), floor(pixel.y())
        _, h, w = self.grid.shape
        if not (0 <= row < h and 0 <= col < w):
            return ""
        views, density, flags, zone = self.grid[:, row, col]
        if flags == EMPTY:
            return "검수 범위 밖"
        t = self.transform
        east, north = t.c + (col + .5) * t.a, t.f + (row + .5) * t.e
        overlap = f"{views:.0f}장" if views != EMPTY else "미산정"
        reason = " · ".join(name for i, name in enumerate(FLAGS) if int(flags) & (1 << i))
        return (f"E {east:.2f}   N {north:.2f}    /    중복 {overlap}    ·    {density:,.1f}점/㎡"
                + (f"    /    {int(zone)}구역  {reason}" if reason else ""))


def _load(folder, cancel):
    from .coverage import AREA_FIELDS, PHOTO_FIELDS

    record = evidence.verify_result(folder, cancel=cancel)
    required = {"photos.csv", "areas.csv", "evidence.csv", "coverage.tif"}
    if record["command"] != "coverage" or not required.issubset(record.get("artifacts", {})):
        raise InputError("사진측량 정밀 검수를 실행해 만든 결과 폴더를 고르세요.")
    summary = record["summary"]
    counters = ("width", "height", "photos", "aligned", "missing", "empty_cells", "weak_cells",
                "areas", "projected", "unknown", "absent_files", "cells")
    if (any(type(summary.get(k)) is not int or summary[k] < 0 for k in counters)
            or not isinstance(summary.get("warnings"), list)
            or not all(isinstance(w, str) for w in summary["warnings"])
            or not isinstance(summary.get("assessment"), str)
            or any(spec.validate(record["options"].get(key)) != summary.get(key)
                   for key, spec in field_tasks.TASKS["coverage"].options.items())):
        raise InputError("검수 결과의 조건과 집계 항목을 확인하세요.")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED="NO"), \
            rasterio.open(folder / "coverage.tif", driver="GTiff") as ds:
        transform = ds.transform
        if (ds.count != 4 or ds.width * ds.height > 1_000_000 or ds.nodata != EMPTY
                or ds.width != summary["width"] or ds.height != summary["height"]
                or not ds.crs or ds.crs != rasterio.crs.CRS.from_user_input(summary["crs"])
                or not np.isfinite(transform).all() or transform.b or transform.d or not transform.a > 0
                or not np.isclose(transform.a, -transform.e) or not np.isclose(transform.a, summary["cell"])):
            raise InputError("검수 격자와 결과 기록의 크기, 방향 또는 저장 형식이 다릅니다.")
        grid = ds.read()
        if not np.isfinite(grid).all():
            raise InputError("검수 격자에 유효하지 않은 값이 있습니다.")

    def rows(name, fields):
        result = []
        with (folder / name).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not set(fields).issubset(reader.fieldnames or ()):
                raise InputError(f"필수 열이 없습니다. {name}")
            for row in reader:
                _check(cancel)
                if None in row or None in row.values() or len(result) >= 1_000_000:
                    raise InputError(f"검수 표의 열과 행 수를 확인하세요. {name}")
                result.append(row)
        return result

    photos, areas = rows("photos.csv", PHOTO_FIELDS), rows("areas.csv", AREA_FIELDS)
    messages = rows("evidence.csv", ("source", "image", "message"))
    if len(photos) != summary["photos"] or len(areas) != summary["areas"]:
        raise InputError("사진 또는 취약 구역 수가 결과 기록과 다릅니다.")
    for row in areas:
        for key in ("area_m2", "easting_m", "northing_m", "min_density"):
            _number(row, key)
    cameras = {}
    for i, photo in enumerate(photos):
        for key in ("height_m", "tilt_deg"):
            if photo[key]:
                _number(photo, key)
        if photo["easting_m"] and photo["northing_m"]:
            pixel = _pixel(transform, photo)
            angle = _number(photo, "heading_deg") if photo["heading_deg"] else None
            cameras[i] = (pixel, angle)
    _check(cancel)
    return Report(folder, summary, record["options"], transform, grid, _maps(grid),
                  photos, areas, messages, cameras)


class SurveyMap(QWidget):
    pointer = Signal(str)
    picked = Signal(int)
    changed = Signal(float)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 245)
        self.setMouseTracking(True)
        self.report = self.active = self._drag = None
        self.layer = 0
        self.photos = True
        self.zoom = 1.
        self.center = QPointF()
        self.zone = None

    @property
    def scale(self):
        _, h, w = self.report.grid.shape
        return self.zoom * min((self.width() - 52) / w, (self.height() - 52) / h)

    def screen(self, point):
        return (QPointF(*point) - self.center) * self.scale + QPointF(self.width()/2, self.height()/2)

    def pixel(self, point):
        return (point - QPointF(self.width()/2, self.height()/2)) / self.scale + self.center

    def fit(self):
        if self.report:
            _, h, w = self.report.grid.shape
            self.center = QPointF(w/2, h/2)
            self.zoom = 1.
            self.changed.emit(self.zoom)
            self.update()

    def magnify(self, factor, anchor=None):
        if self.report:
            old_scale = self.scale
            self.zoom = min(64., max(1., factor * self.zoom))
            if anchor is not None:
                offset = anchor - QPointF(self.width()/2, self.height()/2)
                self.center += offset * (1/old_scale - 1/self.scale)
            self.changed.emit(self.zoom)
            self.update()

    def wheelEvent(self, event):
        self.magnify(1.2 ** (event.angleDelta().y() / 120), event.position())
        event.accept()

    def mousePressEvent(self, event):
        if self.report:
            self._drag = self._start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if not self.report:
            return
        pos = event.position()
        if self._drag is not None:
            self.center -= (pos - self._drag) / self.scale
            self._drag = pos
            self.update()
        self.pointer.emit(self.report.sample(self.pixel(pos)))

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            return
        self._drag = None
        self.unsetCursor()
        if self.photos and self.report.cameras and (event.position() - self._start).manhattanLength() < 4:
            pixel = self.pixel(event.position())
            offsets = self.report.positions - (pixel.x(), pixel.y())
            distances = np.hypot(*offsets.T)
            i = distances.argmin()
            if distances[i] * self.scale <= 13:
                self.picked.emit(int(self.report.camera_ids[i]))

    def _camera(self, p, i, pixel, angle):
        point = self.screen(pixel)
        if not QRectF(self.rect()).adjusted(-20, -20, 20, 20).contains(point):
            return
        selected = i == self.active
        p.save()
        p.translate(point)
        if selected:
            p.setPen(QPen(QColor("#fffbd5"), 2))
            p.drawEllipse(QPointF(), 15., 15.)
        p.setPen(QPen(QColor("#142132"), 2))
        p.setBrush(QColor("#fff164" if selected else "#ffffff"))
        if angle is not None:
            p.rotate(angle)
            p.drawPolygon(QPolygonF([QPointF(0, -12), QPointF(8, 9), QPointF(0, 5), QPointF(-8, 9)]))
        else:
            p.drawEllipse(QPointF(), 6., 6.)
        p.restore()

    def _scale_bar(self, p):
        per_meter = self.scale / self.report.transform.a
        unit = 10 ** floor(log10(110/per_meter))
        distance = max(n*unit for n in (1, 2, 5) if n*unit <= 110/per_meter)
        width = distance * per_meter
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 23, 33, 210))
        p.drawRoundedRect(QRectF(10, self.height()-41, width+92, 31), 4., 4.)
        p.setPen(QPen(QColor("#f0f5fa"), 2))
        p.drawLine(QPointF(22, self.height()-25), QPointF(22+width, self.height()-25))
        p.drawText(QPointF(32+width, self.height()-20), f"{distance:g} m")
        p.drawText(QPointF(self.width()-34, 22), "N")
        p.setBrush(QColor("#f0f5fa"))
        x = self.width()-29
        p.drawPolygon(QPolygonF([QPointF(x, 30), QPointF(x+6, 46), QPointF(x, 42), QPointF(x-6, 46)]))

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor("#121b22"))
            if not self.report:
                p.setPen(QColor("#9bb3c3"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                           "처리 폴더를 지정해 검수를 실행하거나\n이전 결과를 열어 지도를 확인하세요.")
                return
            image = self.report.maps[self.layer]
            p.drawImage(QRectF(self.screen((0, 0)), self.screen((image.width(), image.height()))), image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.photos:
                dx = (self.width()/2+20) / self.scale
                dy = (self.height()/2+20) / self.scale
                x, y = self.report.positions.T
                ids = self.report.camera_ids[(np.abs(x-self.center.x()) <= dx) & (np.abs(y-self.center.y()) <= dy)]
                for i in ids[::max(1, (len(ids)+1499)//1500)]:
                    if i != self.active:
                        self._camera(p, i, *self.report.cameras[i])
                if self.active in self.report.cameras:
                    self._camera(p, self.active, *self.report.cameras[self.active])
            if self.zone is not None:
                p.setPen(QPen(QColor("#fff6a8"), 3))
                p.drawEllipse(self.screen(self.zone), 13., 13.)
            self._scale_bar(p)


def _note(text, name="muted"):
    item = label(text, name)
    item.setWordWrap(True)
    return item


def _legend(layer):
    colors = RISKS if layer == 2 else PALETTE
    return " &nbsp; ".join(f'<span style="color:{c}">■</span> {v}'
                           for c, v in zip(colors, LEGENDS[layer]))


def _issue(photo):
    return photo["status"] != "정렬" or photo["file_status"] != "있음" or photo["projection"] != "추정"


def _photo_detail(row):
    text = [row["image"], f"{row['status']}   ·   원본 {row['file_status']}   ·   투영 {row['projection']}"]
    if row["easting_m"] and row["northing_m"]:
        text.append(f"E {float(row['easting_m']):.3f}    N {float(row['northing_m']):.3f}")
    for key, name, unit in (("height_m", "높이", "m"), ("heading_deg", "사진 위쪽", "도"),
                            ("tilt_deg", "연직 이탈", "도")):
        if row[key]:
            text.append(f"{name}   {float(row[key]):.2f} {unit}")
    if row["evidence"]:
        text.append(row["evidence"])
    return "\n".join(text)


class CoverageDialog(QDialog):
    def __init__(self, window=None, initial=None):
        super().__init__(window)
        self.report = self.job = None
        self.setWindowTitle("사진측량 정밀 검수  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1310, 778)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.header, head = panel("header", horizontal=True, margin=12, gap=14)
        head.addWidget(label("사진측량 정밀 검수", "title"))
        self.location = label("ODX 처리 결과", "muted")
        self.location.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        head.addWidget(self.location, 1)
        self.previous = button("이전 결과 열기", "history", self.choose_result)
        head.addWidget(self.previous)
        self.folder_button = button("결과 폴더", "folder-open-outline", self.open_folder)
        self.folder_button.setEnabled(False)
        head.addWidget(self.folder_button)
        root.addWidget(self.header)
        self.body, body = panel("body", horizontal=True, margin=0, gap=0)
        body.addWidget(self._inputs(initial))
        body.addWidget(self._map(), 1)
        body.addWidget(self._inspect())
        root.addWidget(self.body, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.hide()
        root.addWidget(self.progress)
        footer, bottom = panel("bottom", horizontal=True, margin=9)
        self.status = _note("원본 처리 폴더는 그대로 두고 실행할 때마다 새 결과 폴더를 만듭니다.")
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bottom.addWidget(self.status, 1)
        self.stop = button("중단", "close", self.interrupt, "stop")
        self.stop.hide()
        self.close_button = button("닫기", "", self.reject)
        bottom.addWidget(self.stop)
        bottom.addWidget(self.close_button)
        root.addWidget(footer)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)

    def _inputs(self, initial):
        pane, side = panel("left", margin=14, gap=9)
        side.addWidget(label("새 검수", "title"))
        self.source = self._path(side, "ODX 처리 폴더")
        if initial is not None:
            self.source.setText(str(initial))
        self.output = self._path(side, "결과 상위 폴더")
        side.addWidget(rule())
        side.addWidget(label("검토 조건", "value"))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.fields = {}
        for key, title in (("cell", "격자 (m)"), ("min_views", "중복 (장)"), ("min_density", "밀도 (점/㎡)")):
            option = field_tasks.TASKS["coverage"].options[key]
            field = QSpinBox() if option.kind is int else QDoubleSpinBox()
            field.setRange(option.minimum, option.maximum)
            field.setSingleStep(.5 if key == "cell" else 1)
            field.setValue(option.default)
            form.addRow(label(title, "muted"), field)
            self.fields[key] = field
        side.addLayout(form)
        side.addWidget(_note("지정한 중복 장수 또는 점군 밀도에 못 미치는 격자를 표시합니다."))
        self.run_button = button("검수 실행", "play", self.run, "primary")
        side.addWidget(self.run_button)
        side.addWidget(rule())
        side.addWidget(label("표시 중인 결과", "value"))
        self.conditions = _note("아직 결과가 없습니다.")
        side.addWidget(self.conditions)
        self.warnings = _note("", "soon")
        side.addWidget(self.warnings)
        side.addStretch()
        side.addWidget(_note("중복 장수는 격자 중심의 추정값입니다. 종·횡 중복률이나 실측 정확도와 구분해 확인하세요."))
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(254)
        scroll.setWidget(pane)
        return scroll

    def _path(self, side, title):
        side.addWidget(label(title, "muted"))
        row = QHBoxLayout()
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setPlaceholderText("폴더 선택")
        field.textChanged.connect(field.setToolTip)

        def browse():
            path = QFileDialog.getExistingDirectory(self, title, field.text())
            if path:
                field.setText(path)

        row.addWidget(field, 1)
        row.addWidget(button("", "folder-outline", browse, "tool", title))
        side.addLayout(row)
        return field

    def _map(self):
        container, center = panel("main", margin=0, gap=0)
        metrics, row = panel("bar", horizontal=True, margin=14, gap=14)
        self.metrics = []
        for name in ("사진 정렬", "미정렬", "점 없는 격자", "취약 격자", "검토 구역"):
            col = QVBoxLayout()
            col.addWidget(label(name, "muted"))
            field = label("-", "reading")
            self.metrics.append(field)
            col.addWidget(field)
            row.addLayout(col, 1)
        center.addWidget(metrics)
        self.toolbar, row = panel("bar", horizontal=True, margin=8, gap=8)
        self.view = SurveyMap()
        self.view.picked.connect(self._pick_photo)
        self.mode = QComboBox()
        self.mode.addItems(["사진 중복도", "점군 밀도  (점/㎡)", "취약 구간"])
        self.mode.currentIndexChanged.connect(self._layer)
        row.addWidget(self.mode)
        self.cameras = QCheckBox("사진 위치와 방향")
        self.cameras.setChecked(True)
        self.cameras.toggled.connect(self._layer)
        row.addWidget(self.cameras)
        row.addStretch()
        self.level = label("1.0배", "muted")
        self.view.changed.connect(lambda z: self.level.setText(f"{z:.1f}배"))
        row.addWidget(self.level)
        row.addWidget(button("", "minus", lambda: self.view.magnify(1/1.5), "tool", "축소"))
        row.addWidget(button("", "plus", lambda: self.view.magnify(1.5), "tool", "확대"))
        row.addWidget(button("", "fit-to-screen-outline", self.view.fit, "tool", "전체 보기"))
        self.toolbar.setEnabled(False)
        center.addWidget(self.toolbar)
        center.addWidget(self.view, 1)
        box, lower = panel("bottom", margin=10, gap=6)
        self.legend = label("", "muted")
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.legend.setWordWrap(True)
        lower.addWidget(self.legend)
        self.pointer = label("", "accent")
        self.pointer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pointer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pointer.setMinimumHeight(self.pointer.fontMetrics().height() + 2)
        self.view.pointer.connect(self._readout)
        lower.addWidget(self.pointer)
        center.addWidget(box)
        self._readout("")
        return container

    def _inspect(self):
        self.inspector, side = panel("right", margin=13, gap=9)
        self.inspector.setFixedWidth(293)
        side.addWidget(label("검토 항목", "title"))
        self.group = QComboBox()
        self.group.addItems(["사진별 정렬", "누락 및 확인 필요", "취약 구역", "진단 근거"])
        self.group.currentIndexChanged.connect(lambda: self._list())
        side.addWidget(self.group)
        self.items = QListWidget()
        self.items.setObjectName("results")
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.items.setUniformItemSizes(True)
        self.items.currentRowChanged.connect(self._select)
        self.items.itemDoubleClicked.connect(self._focus)
        side.addWidget(self.items, 1)
        self.pages, row = panel("work", horizontal=True, margin=0)
        self.prev = button("", "chevron-left", lambda: self._list(self.page-1), "tool", "이전 목록")
        self.page_count = label("", "muted")
        self.next = button("", "chevron-right", lambda: self._list(self.page+1), "tool", "다음 목록")
        row.addWidget(self.prev)
        row.addStretch()
        row.addWidget(self.page_count)
        row.addStretch()
        row.addWidget(self.next)
        self.pages.hide()
        side.addWidget(self.pages)
        self.focus_button = button("지도에서 확대", "magnify-plus-outline", self._focus)
        self.focus_button.setEnabled(False)
        side.addWidget(self.focus_button)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("항목을 선택하면 세부 값과 근거가 표시됩니다.")
        self.details.setFixedHeight(192)
        side.addWidget(self.details)
        side.addWidget(_note("화살표는 사진 위쪽이 향한 방향입니다. 방향이 없으면 원, 위치가 없으면 목록에만 표시합니다."))
        self.inspector.setEnabled(False)
        return self.inspector

    def _layer(self):
        i = self.mode.currentIndex()
        self.view.layer, self.view.photos = i, self.cameras.isChecked()
        self.legend.setText(_legend(i))
        self.view.update()

    def _readout(self, text):
        self.pointer.setText(text or "휠 확대   ·   끌어서 이동   ·   사진 선택   ·   포인터로 격자 값 확인")
        self.pointer.setToolTip(text)

    def _list(self, page=0):
        group = self.group.currentIndex()
        report = self.report
        all_rows = (range(len(report.photos)), report.issues, range(len(report.areas)), range(len(report.messages)))[group]
        self.page = page
        offset = page*PAGE
        self.refs = all_rows[offset:offset+PAGE]
        self.pages.setVisible(len(all_rows) > PAGE)
        self.prev.setEnabled(page > 0)
        self.next.setEnabled(offset + PAGE < len(all_rows))
        self.page_count.setText(f"{offset+1:,}~{offset+len(self.refs):,} / {len(all_rows):,}")
        with QSignalBlocker(self.items):
            self.items.clear()
            if group < 2:
                photos = report.photos
                titles = [f"{photos[i]['status']}   ·   {photos[i]['image']}" for i in self.refs]
            elif group == 2:
                titles = [f"{row['area_id']}구역   ·   {float(row['area_m2']):,.2f} ㎡   ·   {row['reason']}"
                          for row in report.areas[offset:offset+PAGE]]
            else:
                titles = [f"{row['source']}   ·   {row['image'] or row['message']}"
                          for row in report.messages[offset:offset+PAGE]]
            self.items.addItems(titles)
        if titles:
            self.items.setCurrentRow(0)
        else:
            self._select(-1)

    def _select(self, index):
        self.view.zone = self.view.active = self.target = None
        group = self.group.currentIndex()
        if index < 0:
            text = "이 목록에 해당하는 항목이 없습니다."
        elif group < 2:
            i = self.refs[index]
            self.view.active = i
            if i in self.report.cameras:
                self.target = self.report.cameras[i][0]
            text = _photo_detail(self.report.photos[i])
        elif group == 2:
            row = self.report.areas[self.refs[index]]
            self.target = _pixel(self.report.transform, row)
            self.view.zone = self.target
            self.mode.setCurrentIndex(2)
            text = (f"{row['area_id']}구역    ·    {row['reason']}\n"
                    f"{row['cells']}칸    ·    {float(row['area_m2']):,.2f} ㎡\n"
                    f"최소 중복   {row['min_views'] or '미산정'}\n최소 밀도   {float(row['min_density']):,.2f} 점/㎡\n"
                    f"점 없는 칸   {row['empty_cells']}\n정사 공백   {row['ortho_holes']}\n"
                    f"대표점 E {float(row['easting_m']):.3f}\n            N {float(row['northing_m']):.3f}")
        else:
            row = self.report.messages[self.refs[index]]
            text = f"{row['source']}\n{row['image']}\n{row['message']}"
        self.details.setPlainText(text)
        self.focus_button.setEnabled(self.target is not None)
        self.view.update()

    def _pick_photo(self, i):
        self.group.setCurrentIndex(0)
        if self.page != i // PAGE:
            self._list(i // PAGE)
        self.items.setCurrentRow(i % PAGE)

    def _focus(self):
        if self.target is not None:
            if self.view.active is not None:
                self.cameras.setChecked(True)
            self.view.center = QPointF(*self.target)
            self.view.magnify(max(1., 3 / self.view.zoom))

    def run(self):
        source, output = self.source.text().strip(), self.output.text().strip()
        if not source or not output:
            self._message("ODX 처리 폴더와 결과 상위 폴더를 모두 지정하세요.", error=True)
            return
        options = {name: field.value() for name, field in self.fields.items()}

        def task(job):
            folder = field_tasks.execute("coverage", Path(output), inputs={"source": Path(source)},
                                         options=options, cancel=job.cancel)
            job.line.emit("결과 기록과 격자 확인 중")
            return _load(folder, job.cancel)

        self._start("사진 정렬, 중복도와 점군 밀도를 확인하고 있습니다.", task)

    def choose_result(self):
        name = QFileDialog.getExistingDirectory(self, "정밀 검수 결과 폴더", self.output.text())
        if name:
            self.load_result(Path(name))

    def load_result(self, folder):
        self._start("이전 결과 파일을 대조하고 있습니다.", lambda job: _load(Path(folder), job.cancel))

    def open_folder(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report.folder))):
            self._message(f"결과 폴더를 확인하세요. {self.report.folder}", error=True)

    def _message(self, text, error=False):
        self.status.setStyleSheet("color: #f5c17f" if error else "")
        self.status.setText(text)
        self.status.setToolTip(text)

    def _start(self, title, task):
        from .desktop import Job
        if self.job is not None:
            return
        self._message(title)
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.progress.show()
        self.stop.setEnabled(True)
        self.stop.show()
        self.close_button.hide()
        self.job = Job(task, self)
        self.job.line.connect(self._message)
        self.job.finished.connect(self._done)
        self.job.start()

    def _done(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        self.progress.hide()
        self.stop.hide()
        self.close_button.show()
        suffix = " 이전 지도를 유지합니다." if self.report else ""
        if isinstance(job.error, CancelledError) or job.cancel.is_set():
            self._message("검수 작업을 중단했습니다." + suffix)
        elif job.error is not None or job.result is None:
            self._message(f"검수 실패   {job.error or '결과를 읽을 수 없습니다.'}" + suffix, error=True)
        else:
            self._display(job.result)

    def _display(self, report):
        self.report = self.view.report = report
        self._readout("")
        stats, settings = report.summary, report.options
        self.location.setText(str(report.folder))
        self.location.setToolTip(str(report.folder))
        self.folder_button.setEnabled(True)
        self.inspector.setEnabled(True)
        self.toolbar.setEnabled(True)
        values = (f"{stats['aligned']:,} / {stats['photos']:,}", f"{stats['missing']:,}장",
                  f"{stats['empty_cells']:,}칸", f"{stats['weak_cells']:,}칸", f"{stats['areas']:,}개")
        for field, text in zip(self.metrics, values):
            field.setText(text)
        self.conditions.setText(
            f"{stats['crs']}    ·    격자 {settings['cell']:g} m\n"
            f"최소 {settings['min_views']}장    ·    {settings['min_density']:g}점/㎡\n"
            f"투영 {stats['projected']:,}장    ·    정렬 미확인 {stats['unknown']:,}장\n"
            f"원본 부재 {stats['absent_files']:,}장    ·    검수 {stats['cells']:,}칸")
        warnings = "\n".join(stats["warnings"])
        self.warnings.setText(warnings if len(warnings) < 130 else warnings[:125] + "...")
        self.warnings.setToolTip(warnings)
        with QSignalBlocker(self.group):
            self.group.setCurrentIndex(0)
        overlap = (report.grid[0] != EMPTY).any()
        self.mode.model().item(0).setEnabled(bool(overlap))
        self.mode.setCurrentIndex(0 if overlap else 1)
        self._layer()
        self.view.fit()
        self._list()
        self._message(f"{stats['assessment']}   ·   결과 폴더에서 표와 지도를 확인할 수 있습니다.")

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


def launch(window, initial=None):
    if getattr(window, "job", None):
        return None
    dialog = CoverageDialog(window, initial)
    try:
        dialog.exec()
        return dialog.report.folder if dialog.report else None
    finally:
        if dialog.job:
            dialog.interrupt()
            dialog.job.wait()
        dialog.deleteLater()
