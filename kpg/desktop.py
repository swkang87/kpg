"""python -m kpg.desktop [사진 폴더, 프로젝트 또는 점군·정사사진 파일]"""
import argparse
from pathlib import Path
import re
import sys
from threading import Event

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QSize, QTimer
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QListView, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)
import qtawesome as qta

from . import engine
from .cloud_view import CloudView
from .desktop_style import ACCENT, apply_style
from .imagery import ImageView, PhotoList, photo_preview
from .prepare import prepare
from .workspace import Workspace, export_file


MODES = {"raw": "사진 위치만 사용 · 예비 처리", "A": "A 시험 · 기준점",
         "B": "B 시험 · 기준점 + RTK", "external": "외부 파일"}
VIEWS = (("사진", "image-multiple-outline"), ("3D 점군", "cube-outline"), ("정사사진", "map-outline"))
STAGES = ("사진 준비", "사진 정렬 · 보정", "점군 생성", "정사사진 생성", "결과 검증")


def current_stage(message):
    """ODX가 시작했다고 기록한 단계만 표시한다."""
    if message.startswith("점군 및 정사사진 확인"):
        return 4
    match = re.search(r"\bRunning (\w+) stage\b", message)
    if match:
        return {"opensfm": 1, "openmvs": 2, "odm_orthophoto": 3}.get(match[1])


def icon(name, color="#b7c9d3"):
    return qta.icon("mdi6." + name, color=color, color_active=color,
                    color_disabled="#687984", color_on=ACCENT)


def label(text="", name=""):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    return item


def button(text, glyph, fn, name="", tooltip=""):
    item = QPushButton(text)
    if glyph:
        item.setIcon(icon(glyph, "#103934" if name == "primary" else "#b7c9d3"))
        item.setIconSize(QSize(18, 18))
    item.setObjectName(name)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        item.setToolTip(tooltip)
    item.clicked.connect(fn)
    return item


def panel(name, horizontal=False, margin=12, gap=8):
    item = QWidget()
    item.setObjectName(name)
    layout = QHBoxLayout(item) if horizontal else QVBoxLayout(item)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return item, layout


def rule():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


class Job(QThread):
    line = Signal(str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.cancel = Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.task(self)
        except Exception as exc:
            self.error = exc


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.data = None
        self.job = None
        self.processing = False
        self.preparing = False
        self.setAcceptDrops(True)
        self.setWindowTitle("KPG  |  관보 드론 사진측량")
        self.setWindowIcon(icon("layers-outline", ACCENT))
        self.resize(1360, 840)
        self.setMinimumSize(960, 660)
        root, layout = panel("main", margin=0, gap=0)
        self.setCentralWidget(root)
        layout.addWidget(self._header())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._home())
        work, body = panel("work", horizontal=True, margin=0, gap=0)
        body.addWidget(self._photo_panel())
        body.addWidget(self._view_panel(), 1)
        body.addWidget(self._process_panel())
        self.pages.addWidget(work)
        layout.addWidget(self.pages, 1)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(1200)
        self.console.setFixedHeight(138)
        self.console.hide()
        layout.addWidget(self.console)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(3)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        bottom, row = panel("bottom", horizontal=True, margin=4)
        row.setContentsMargins(14, 2, 10, 2)
        self.status = label("사진 폴더 또는 결과 파일을 여세요", "muted")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.status, 1)
        self.stop_prepare = button("입력 준비 중단", "stop", self.stop_job, "stop")
        row.addWidget(self.stop_prepare)
        self.log_button = button("처리 로그", "console", lambda checked: self.console.setVisible(checked), "tool")
        self.log_button.setCheckable(True)
        row.addWidget(self.log_button)
        layout.addWidget(bottom)
        self._menus()
        self._enable_controls()

    def _header(self):
        widget, row = panel("header", horizontal=True)
        row.setContentsMargins(16, 10, 14, 10)
        logo = label()
        logo.setPixmap(icon("layers-outline", ACCENT).pixmap(32, 32))
        row.addWidget(logo)
        row.addWidget(label("KPG", "brand"))
        row.addSpacing(10)
        self.title = label("관보 드론 사진측량", "muted")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.title, 1)
        self.import_button = button("사진 폴더", "folder-plus-outline", self.choose_photos)
        self.open_button = button("결과 열기", "folder-open-outline", self.choose_result)
        row.addWidget(self.import_button)
        row.addWidget(self.open_button)
        return widget

    def _home(self):
        widget, layout = panel("home", gap=14)
        layout.addStretch()
        symbol = label()
        symbol.setPixmap(icon("cube-scan", ACCENT).pixmap(72, 72))
        center = Qt.AlignmentFlag.AlignHCenter
        layout.addWidget(symbol, 0, center)
        layout.addWidget(label("사진 폴더를 여기에 놓으세요", "hero"), 0, center)
        layout.addWidget(label("위치 정보가 있는 드론 사진으로 3D 점군과 정사사진을 생성합니다."), 0, center)
        layout.addSpacing(8)
        self.home_import = button("사진 폴더 선택", "folder-open-outline", self.choose_photos, "primary")
        self.home_import.setMinimumSize(180, 40)
        layout.addWidget(self.home_import, 0, center)
        self.home_ab = button("현장 설정으로 비교시험 준비", "file-document-outline", self.choose_site, "tool")
        layout.addWidget(self.home_ab, 0, center)
        layout.addSpacing(16)
        layout.addWidget(label("불러오기   JPG · JPEG     /     결과 열기   LAS · LAZ · GeoTIFF · process.json", "muted"), 0, center)
        layout.addStretch()
        return widget

    def _photo_panel(self):
        widget, layout = panel("left")
        widget.setFixedWidth(228)
        head = QHBoxLayout()
        head.addWidget(label("입력 사진", "title"))
        head.addStretch()
        self.count = label("", "accent")
        head.addWidget(self.count)
        layout.addLayout(head)
        self.model = PhotoList(self)
        self.photos = QListView()
        self.photos.setObjectName("photos")
        self.photos.setModel(self.model)
        self.photos.setIconSize(QSize(64, 48))
        self.photos.setUniformItemSizes(True)
        self.photos.setTextElideMode(Qt.TextElideMode.ElideLeft)
        self.photos.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.photos.selectionModel().currentChanged.connect(self._show_photo)
        self.photos.clicked.connect(lambda: self._view(0))
        layout.addWidget(self.photos, 1)
        layout.addWidget(rule())
        self.camera = label("", "value")
        self.photo_size = label("", "muted")
        self.rtk = label("", "muted")
        for item in (self.camera, self.photo_size, self.rtk):
            layout.addWidget(item)
        self.left = widget
        return widget

    def _view_panel(self):
        widget, layout = panel("center", margin=0, gap=0)
        toolbar, row = panel("bar", horizontal=True, margin=7, gap=3)
        self.tabs = []
        for index, (name, glyph) in enumerate(VIEWS):
            tab = button(name, glyph, lambda checked, i=index: self._view(i), "tab")
            tab.setCheckable(True)
            self.tabs.append(tab)
            row.addWidget(tab)
        row.addStretch()
        self.elevation = button("높이", "layers-outline", self._elevation, "tool", "높이에 따라 색상 표시")
        self.elevation.setCheckable(True)
        self.top = button("", "axis-arrow", lambda: self.cloud.top_view(), "tool", "위에서 보기")
        self.marks = button("마킹", "crosshairs-gps", lambda checked: self.photo.toggle_marks(checked), "tool",
                            "기준점과 검사점 위치 표시")
        self.marks.setCheckable(True)
        row.addWidget(self.marks)
        row.addWidget(self.elevation)
        row.addWidget(self.top)
        row.addWidget(button("", "minus", lambda: self.view.currentWidget().zoom(0.8), "tool", "축소"))
        row.addWidget(button("", "plus", lambda: self.view.currentWidget().zoom(1.25), "tool", "확대"))
        row.addWidget(button("", "fit-to-screen-outline", self._fit, "tool", "전체 보기  F"))
        layout.addWidget(toolbar)
        self.view = QStackedWidget()
        self.photo = ImageView()
        self.cloud = CloudView()
        self.ortho = ImageView()
        for view in (self.photo, self.cloud, self.ortho):
            self.view.addWidget(view)
        layout.addWidget(self.view, 1)
        self.caption = label("", "muted")
        self.caption.setContentsMargins(14, 8, 12, 8)
        self.caption.setMinimumWidth(20)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.caption)
        return widget

    def _process_panel(self):
        widget, layout = panel("right", margin=16, gap=12)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(250)
        scroll.setWidget(widget)
        self.panel_title = label("", "title")
        self.mode = label("", "value")
        self.mode.setWordWrap(True)
        layout.addWidget(self.panel_title)
        layout.addWidget(self.mode)
        self.quality_label = label("점군 품질", "muted")
        self.quality = QComboBox()
        self.quality.addItem("높음   (high)", "high")
        self.quality.addItem("보통   (medium)", "medium")
        layout.addWidget(self.quality_label)
        layout.addWidget(self.quality)
        self.start = button("처리 시작", "play", self.select_output, "primary")
        self.start.setMinimumHeight(38)
        self.stop = button("처리 중단", "stop", self.stop_job, "stop")
        layout.addWidget(self.start)
        layout.addWidget(self.stop)
        layout.addWidget(rule())
        self.steps = []
        for name in STAGES:
            row = QHBoxLayout()
            mark, title = label(), label(name)
            mark.setFixedWidth(22)
            row.addWidget(mark)
            row.addWidget(title, 1)
            layout.addLayout(row)
            self.steps.append((mark, title))
        self.step_rule = rule()
        layout.addWidget(self.step_rule)
        self.details = []
        for _ in range(4):
            row = QHBoxLayout()
            key, value = label("", "muted"), label("", "value")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
            row.addWidget(key)
            row.addWidget(value, 1)
            layout.addLayout(row)
            self.details.append((key, value))
        self.note = label("", "soon")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch()
        self.export_cloud = button("점군 내보내기", "file-export-outline", lambda: self.choose_export(self.data.cloud_file))
        self.export_ortho = button("정사사진 내보내기", "file-image-outline", lambda: self.choose_export(self.data.ortho_file))
        self.show_folder = button("결과 폴더 열기", "folder-open-outline", self._folder, "tool")
        for b in (self.export_cloud, self.export_ortho, self.show_folder):
            layout.addWidget(b)
        return scroll

    def _menus(self):
        files = self.menuBar().addMenu("파일(&F)")
        self.a_photos = files.addAction("사진 폴더 열기...", QKeySequence("Ctrl+O"), self.choose_photos)
        self.a_site = files.addAction("현장 설정으로 비교시험 준비...", self.choose_site)
        self.a_verified = files.addAction("검증된 비교시험 열기...", self.choose_verified)
        self.a_result = files.addAction("결과 열기...", QKeySequence("Ctrl+R"), self.choose_result)
        files.addSeparator()
        files.addAction("종료", QKeySequence("Ctrl+Q"), self.close)
        process = self.menuBar().addMenu("프로세스(&P)")
        self.a_start = process.addAction("처리 시작...", QKeySequence("Ctrl+Return"), self.select_output)
        self.a_stop = process.addAction("처리 중단", self.stop_job)
        view = self.menuBar().addMenu("보기(&V)")
        self.views = [view.addAction(name, QKeySequence(str(i+1)), tab.click)
                      for i, ((name, _), tab) in enumerate(zip(VIEWS, self.tabs))]
        view.addSeparator()
        self.a_fit = view.addAction("전체 보기", QKeySequence("F"), self._fit)
        view.addAction("처리 로그", QKeySequence("Ctrl+L"), self.log_button.click)
        help_menu = self.menuBar().addMenu("도움말(&H)")
        help_menu.addAction("사용 방법", QKeySequence("F1"), self.help)

    def help(self):
        QMessageBox.information(self, "KPG 사용 방법",
            "위치 정보가 있는 JPG 사진을 같은 폴더에 3장 이상 준비하세요. 겹쳐 찍은 사진이어야 합니다.\n\n"
            "사진 폴더를 열고 처리 시작을 누른 뒤 별도 결과 폴더를 선택하세요. 처리에는 Docker Desktop의 "
            "Linux 컨테이너가 필요합니다. 첫 실행 시 ODX 3.8.7 이미지를 내려받습니다.\n\n"
            "현장 비교는 파일 메뉴에서 측량표와 내보낸 마킹을 지정한 YAML을 열어 입력을 준비하거나 "
            "이미 검증한 ab_manifest.json을 선택하세요. "
            "A는 기준점만, B는 기준점과 사진 RTK 위치를 함께 사용합니다.\n\n"
            "완료된 프로젝트는 process.json으로 다시 엽니다. 점군은 왼쪽 끌기로 회전, 오른쪽 끌기로 이동합니다. "
            "휠로 확대하고 두 번 클릭하면 전체가 보입니다.")

    def choose_photos(self):
        name = QFileDialog.getExistingDirectory(self, "원본 JPG 사진 폴더 선택")
        if name:
            self.open_path(Path(name))

    def choose_result(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "완료된 실행 기록 또는 결과 파일", "",
            "사진측량 결과 (process.json *.las *.laz *.tif *.tiff *.LAS *.LAZ *.TIF *.TIFF)")
        if name:
            self.open_path(Path(name))

    def choose_verified(self):
        name, _ = QFileDialog.getOpenFileName(self, "verify-ab 실행 기록", "", "비교시험 (ab_manifest.json)")
        if name:
            self.open_path(Path(name))

    def choose_site(self):
        config, _ = QFileDialog.getOpenFileName(self, "사진·측량표·마킹이 지정된 현장 설정", "", "YAML (*.yaml *.yml)")
        if not config:
            return
        output = QFileDialog.getExistingDirectory(self, "A/B 사본 폴더 선택 (원본·설정·검증 결과와 분리)")
        if not output:
            return
        self.console.clear()
        self.log_button.setChecked(True)
        self.console.show()
        self.preparing = True
        self._run("사진과 측량표, 마킹을 확인하고 있습니다",
                  lambda job: prepare(Path(config), Path(output), log=job.line.emit, cancel=job.cancel),
                  self._prepared)

    def _prepared(self, verified):
        record = verified / "ab_manifest.json"
        self.status.setText(f"입력 검증 완료   /   {record}")
        self.open_path(record)

    def open_path(self, path):
        if self.job:
            return
        side = None
        if path.name == "ab_manifest.json":
            selected, ok = QInputDialog.getItem(self, "검증된 입력 열기", "비교 조건", [MODES["A"], MODES["B"]], 0, False)
            if not ok:
                return
            side = selected[0]
        self._run("자료를 읽고 있습니다", lambda job: Workspace.open(path, side), self._loaded)

    def select_output(self):
        folder = QFileDialog.getExistingDirectory(self, "사진과 분리된 결과 폴더 선택")
        if folder:
            self.process_into(Path(folder))

    def process_into(self, output):
        data = self.data
        if self.job or not data or not data.is_input:
            return
        quality = self.quality.currentData()
        self.console.clear()
        self._stage(0)

        def process(job):
            return engine.process(data.path, output, verified=data.verified, side=data.mode if data.verified else None,
                                  quality=quality, log=job.line.emit, cancel=job.cancel,
                                  expected_photos=[photo.path for photo in data.photos])
        self._run("사진을 복사하고 입력을 점검합니다", process, self.open_path, processing=True)

    def stop_job(self):
        if self.job and (self.processing or self.preparing):
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self.stop_prepare.setEnabled(False)
            self.a_stop.setEnabled(False)
            self.status.setText("처리 중단을 기다리고 있습니다")

    def choose_export(self, source):
        if not source or self.job:
            return
        path, _ = QFileDialog.getSaveFileName(self, "새 파일로 내보내기", source.name,
                                              f"원본 형식 (*{source.suffix})",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            destination = Path(path)
            if not destination.suffix:
                destination = destination.with_suffix(source.suffix)
            self._run("원본 해상도로 복사하고 있습니다", lambda job: export_file(source, destination),
                      lambda exported: self.status.setText(f"내보내기 완료   {exported}"))

    def _folder(self):
        path = self.data.path
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.is_dir() else path.parent))):
            self._error(f"폴더를 열 수 없습니다. {path}")

    def _run(self, message, task, done, processing=False):
        if self.job:
            return
        self.status.setText(message)
        self.processing = processing
        self.job = Job(task, self)
        self.job.line.connect(self._log)
        self.job.finished.connect(self._finished)
        self.done = done
        self._enable_controls()
        self.job.start()

    def _finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        if self.processing:
            self._stage(None)
        self.processing = False
        self.preparing = False
        self._enable_controls()
        if isinstance(job.error, engine.Cancelled):
            self.status.setText("처리를 중단했습니다. 처리 로그를 확인하세요.")
        elif job.error:
            self._error(str(job.error))
        else:
            self.done(job.result)

    def _log(self, message):
        self.console.appendPlainText(message)
        stage = current_stage(message)
        if stage is not None:
            self.status.setText(f"ODX   /   {STAGES[stage]} 중")
            self._stage(stage)
        elif message.startswith("ODX 실행"):
            self.status.setText("ODX 시작 중 · 첫 실행 시 Docker 이미지를 내려받습니다")

    def _stage(self, current):
        for i, (mark, title) in enumerate(self.steps):
            if current is not None and i < current:
                symbol = icon("check-circle-outline", ACCENT)
            elif current == i:
                symbol = icon("progress-clock", ACCENT)
            else:
                symbol = icon("circle-outline", "#60717d")
            mark.setPixmap(symbol.pixmap(18, 18))
            title.setStyleSheet("color: #6be7cd;" if current == i else "")

    def _error(self, message):
        self.status.setText("작업을 완료할 수 없습니다. 처리 로그를 확인하세요.")
        self.console.appendPlainText(message)
        msg = QMessageBox(QMessageBox.Icon.Warning, "KPG", "", QMessageBox.StandardButton.Ok, self)
        msg.setTextFormat(Qt.TextFormat.PlainText)
        msg.setText(message)
        msg.exec()

    def _enable_controls(self):
        data = self.data
        idle = self.job is None
        for item in (self.a_photos, self.a_result, self.a_verified, self.a_site, self.import_button, self.open_button,
                     self.home_import, self.home_ab):
            item.setEnabled(idle)
        self.progress.setVisible(not idle)
        ready = bool(data and data.is_input)
        self.start.setVisible(ready and not self.processing)
        self.quality_label.setVisible(ready)
        self.quality.setVisible(ready)
        self.quality.setEnabled(idle and ready and not data.verified)
        can_start = idle and ready and len(data.photos) >= 3
        self.start.setEnabled(can_start)
        self.a_start.setEnabled(can_start)
        self.stop.setVisible(self.processing)
        self.stop_prepare.setVisible(self.preparing)
        self.stop_prepare.setEnabled(self.preparing)
        self.stop.setEnabled(self.processing)
        self.a_stop.setEnabled(self.processing or self.preparing)
        self.a_fit.setEnabled(bool(data))
        for i, (tab, action) in enumerate(zip(self.tabs, self.views)):
            active = bool(data and (data.photos, data.cloud, data.ortho)[i])
            tab.setEnabled(active)
            action.setEnabled(active)
        self.export_cloud.setVisible(bool(data and data.cloud))
        self.export_ortho.setVisible(bool(data and data.ortho))
        self.export_cloud.setEnabled(idle)
        self.export_ortho.setEnabled(idle)
        self.show_folder.setVisible(bool(data and not ready))

    def _loaded(self, data):
        self.data = data
        if data.verified:
            self.console.appendPlainText(f"비교시험 입력   {data.verified / 'ab_manifest.json'}")
        else:
            self.console.clear()
        if data.info:
            log_file = data.path / "process.log"
            try:
                with log_file.open("rb") as stream:
                    stream.seek(max(0, log_file.stat().st_size - 100_000))
                    self.console.setPlainText(stream.read().decode("utf-8", errors="replace"))
            except OSError as exc:
                self.console.setPlainText(str(exc))
        self.pages.setCurrentIndex(1)
        self.model.replace(data.photos)
        self.left.setVisible(bool(data.photos))
        self.photo.display(None)
        self.ortho.display(None)
        self.title.setText(data.title)
        self.title.setToolTip(str(data.path))
        self.count.setText(f"{len(data.photos):,}장")
        self.panel_title.setText("사진측량 처리" if data.is_input else "결과 정보")
        self.mode.setText(MODES[data.mode])
        self.marks.setChecked(True)
        self.quality.setCurrentIndex(0)
        notes = []
        if data.mode == "raw":
            notes.append("예비 처리 결과는 측량 성과 비교에 사용할 수 없습니다.")
        if data.info and "Cannot classify using OpenPointClass" in self.console.toPlainText():
            notes.append("건물·식생·차량 추가 분류 실패")
        self.note.setText("\n".join(notes))
        if data.is_input and len(data.photos) < 3:
            self.note.setText("겹쳐 찍은 사진을 3장 이상 준비하세요.")
        self._enable_controls()
        self._stage(len(STAGES) if data.info else None)
        for mark, title in self.steps:
            mark.setVisible(data.mode != "external")
            title.setVisible(data.mode != "external")
        self.step_rule.setVisible(data.mode != "external")
        if data.photos:
            self.photos.setCurrentIndex(self.model.index(0))
        self.cloud.set_cloud(data.cloud)
        self.elevation.setChecked(bool(data.cloud and data.cloud.rgb is None))
        self.elevation.setEnabled(bool(data.cloud and data.cloud.rgb is not None))
        if data.ortho:
            self.ortho.display(data.ortho.image)
        self._view(1 if data.cloud else 2 if data.ortho else 0)
        if data.info:
            self.status.setText(f"처리 완료   /   {data.path}")
        elif data.is_input:
            self.status.setText(f"사진 {len(data.photos):,}장   /   {data.path}")
        else:
            self.status.setText(str(data.path))

    def _show_photo(self, current):
        if not current.isValid():
            return
        photo = self.data.photos[current.row()]
        self.camera.setText(photo.model)
        self.photo_size.setText(photo.size + " px")
        self.rtk.setText("RTK 고정해" if photo.rtk == "50" else f"RTK 상태   {photo.rtk or '미확인'}")
        try:
            self.photo.display(photo_preview(photo.path))
            self.photo.show_marks(photo, self.data.marks.get(photo.path.name, []))
            self.photo.toggle_marks(self.marks.isChecked())
        except Exception as exc:
            self.photo.display(None)
            self._error(str(exc))
        self._view(0)

    def _view(self, index):
        data = self.data
        if not data or not self.tabs[index].isEnabled():
            return
        for i, tab in enumerate(self.tabs):
            tab.setChecked(i == index)
        self.view.setCurrentIndex(index)
        self.elevation.setVisible(index == 1)
        self.top.setVisible(index == 1)
        self.marks.setVisible(index == 0 and bool(data.marks))
        if index == 0:
            selected = self.photos.currentIndex().row()
            caption = f"{data.photos[selected].path.name}      {selected + 1} / {len(data.photos)}"
            if data.marks:
                caption += f"      마킹 {len(self.photo.marks)}개 · 민트색 기준점 · 주황색 검사점"
            self.caption.setText(caption)
        elif index == 1:
            self.caption.setText(f"표시 {len(data.cloud.xyz):,}점     ·     왼쪽 회전     오른쪽 이동     휠 확대     두 번 클릭 전체 보기")
        else:
            self.caption.setText(f"정사사진 미리보기     ·     {data.ortho.resolution}     ·     끌어서 이동     휠 확대")
        details = []
        if data.cloud:
            details.extend([("전체 점 수", f"{data.cloud.count:,}"), ("좌표계", data.cloud.crs)])
        if data.ortho:
            if not data.cloud:
                details.append(("좌표계", data.ortho.crs))
            details.append(("정사사진", f"{data.ortho.width:,} × {data.ortho.height:,} px"))
        if data.info:
            details.append(("점군 품질", str(data.info.get("quality", ""))))
        elif data.is_input:
            fixed = sum(p.rtk == "50" for p in data.photos)
            details = [("RTK 고정해", f"{fixed:,} / {len(data.photos):,}장"), ("지면 분류", "사용"), ("엔진", "ODX 3.8.7")]
        for i, (key, value) in enumerate(self.details):
            key.setVisible(i < len(details))
            value.setVisible(i < len(details))
            if i < len(details):
                key.setText(details[i][0])
                value.setText(details[i][1])

    def _elevation(self, checked):
        self.cloud.set_elevation(checked)

    def _fit(self):
        self.view.currentWidget().fit()

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.job and len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not self.job and len(urls) == 1 and urls[0].isLocalFile():
            self.open_path(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def closeEvent(self, event):
        if self.job:
            event.ignore()
            if self.processing or self.preparing:
                result = QMessageBox.question(self, "처리 중", "진행 중인 사진측량을 중단할까요?")
                if result == QMessageBox.StandardButton.Yes:
                    self.stop_job()
            else:
                self.status.setText("작업이 끝난 뒤 창을 닫으세요")
        else:
            super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="KPG 사진측량 데스크톱")
    parser.add_argument("path", nargs="?", type=Path, help="사진 폴더, 실행 기록 또는 결과 파일")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    apply_style(app)
    window = Window()
    window.show()
    if args.path:
        QTimer.singleShot(0, lambda: window.open_path(args.path))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
