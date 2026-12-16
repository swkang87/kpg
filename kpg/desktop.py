"""python -m kpg.desktop [사진 폴더, 프로젝트 또는 점군·정사사진 파일]"""
import argparse
from concurrent.futures import CancelledError
from dataclasses import asdict
from pathlib import Path
import sys
import time
from threading import Event

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QSize, QTimer
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QSpinBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QListView, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from . import __version__, engine
from .cloud_view import CloudView
from .config import InputError
from .desktop_style import ACCENT, apply_style
from .desktop_widgets import button, icon, label, panel, rule
from .field_dialog import run_dialog
from .field_tasks import TASKS
from .measure_panel import MeasurePanel
from .imagery import ImageView, PhotoList, photo_preview
from .prepare import prepare
from .project import Options
from .process_monitor import STAGES, STEPS, current_stage, diagnosis
from .project_session import Session
from .project_widgets import Banner, LinkList
from .workspace import export_file


MODES = {"raw": "사진 위치만 사용 · 예비 처리", "A": "A 시험 · 기준점",
         "B": "B 시험 · 기준점 + RTK", "external": "외부 파일"}
VIEWS = (("사진", "image-multiple-outline"), ("3D 점군", "cube-outline"), ("정사사진", "map-outline"))


class Job(QThread):
    line = Signal(str)
    milestone = Signal(object)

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
    def __init__(self, settings=None):
        super().__init__()
        self.session = Session(self, settings)
        self.data = None
        self.job = None
        self.processing = False
        self.retry_output = None
        self.current_update = None
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self._tick)
        self.preparing = False
        self.reading = False
        self.measuring = False
        self.field = False
        self.setAcceptDrops(True)
        self.setWindowTitle("KPG  |  관보 드론 사진측량")
        self.setWindowIcon(icon("layers-outline", ACCENT))
        self.resize(1440, 880)
        self.setMinimumSize(990, 660)
        root, layout = panel("main", margin=0, gap=0)
        self.setCentralWidget(root)
        self.photo_header = self._header()
        layout.addWidget(self.photo_header)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._home())
        work, body = panel("work", horizontal=True, margin=0, gap=0)
        body.addWidget(self._photo_panel())
        body.addWidget(self._view_panel(), 1)
        self.right = QStackedWidget()
        self.right.setFixedWidth(260)
        self.right.addWidget(self._process_panel())
        self.measure = MeasurePanel(self)
        self.right.addWidget(self.measure)
        body.addWidget(self.right)
        self.pages.addWidget(work)
        from .design_home import DesignHome
        self.design_home = DesignHome(self)
        self.home_design = self.design_home.new
        self.pages.addWidget(self.design_home)
        self.pages.currentChanged.connect(self._workspace_changed)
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
        self.status = label("프로젝트를 만들거나 사진 폴더와 결과 파일을 여세요", "muted")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.status, 1)
        self.stop_prepare = button("입력 준비 중단", "stop", self.stop_job, "stop")
        row.addWidget(self.stop_prepare)
        self.log_button = button("처리 로그", "console", lambda checked: self.console.setVisible(checked), "tool")
        self.log_button.setCheckable(True)
        row.addWidget(self.log_button)
        layout.addWidget(bottom)
        self._menus()
        self.refresh_recent()
        self.refresh_project()
        for signal in (self.quality.currentIndexChanged, self.resolution.valueChanged,
                       self.ground.currentIndexChanged, self.workers.valueChanged, self.marks.toggled,
                       self.elevation.toggled, self.photo.view_changed, self.cloud.view_changed,
                       self.ortho.view_changed):
            signal.connect(self.session.changed)
        self._enable_controls()
        self.show_design()

    def show_design(self):
        if not self.job:
            self.pages.setCurrentWidget(self.design_home)
            self.design_home.refresh()

    def show_survey(self):
        self.pages.setCurrentIndex(1 if self.data else 0)

    def _workspace_changed(self):
        design = self.pages.currentWidget() is self.design_home
        self.photo_header.setVisible(not design)
        self.menuBar().setEnabled(not design)
        self.menuBar().setVisible(not design)
        self.log_button.setVisible(not design)
        self.console.setVisible(not design and self.log_button.isChecked())
        if design:
            self.setWindowTitle(f"도로·단지 설계  |  KPG {__version__}")
            self.status.setText("설계 과업을 새로 만들거나 저장한 판을 이어 여세요.")
        else:
            self.refresh_project()
            if not self.data:
                self.status.setText("사진측량 프로젝트를 만들거나 저장한 현장을 여세요.")

    def read_options(self):
        return Options(self.quality.currentData(), self.ground.currentData(),
                       self.resolution.value(), self.workers.value())

    def set_options(self, options):
        self.quality.setCurrentIndex(self.quality.findData(options.quality))
        self.ground.setCurrentIndex(0 if options.ground else 1)
        self.workers.setValue(options.concurrency)
        self.resolution.setValue(options.resolution)
        if self.data and self.data.info:
            ground = "사용" if options.ground else "사용 안 함"
            self.run_settings.setText(
                f"지면 분류 {ground}  ·  동시 처리 {options.concurrency}개\n"
                f"요청 해상도 {options.resolution:g} cm/px")

    def blank(self):
        self.retry_output = None
        self.measure.exit_tool()
        self.data = None
        self.model.replace([])
        self.pick_button.setChecked(False)
        self.cloud.set_cloud(None)
        self.photo.display(None)
        self.ortho.display(None)
        self.console.clear()
        self.console.hide()
        self.log_button.setChecked(False)
        self.pages.setCurrentIndex(0)
        self.status.setText("사진 폴더 또는 결과 파일을 여세요")
        self._enable_controls()

    def refresh_recent(self):
        self.a_recent.clear()
        for path in self.session.recents:
            self.a_recent.addAction(str(path).replace("&", "&&"),
                                    lambda checked=False, p=path: self.session.open(p))
        if not self.data and not self.session.current:
            self.recent.clear()
            for path in self.session.recents:
                self.recent.add_link(icon("file-outline", ACCENT), f"{path.stem}      {path.parent}", path)
            self.clear_recent.setVisible(bool(self.recent.count()))
            self.home_empty.setVisible(not self.recent.count())
            self.recent.setVisible(bool(self.recent.count()))
        self.a_recent.setEnabled(self.job is None and bool(self.a_recent.actions()))

    def _home_link(self, row):
        if self.session.current:
            self.session.select(row)
        elif 0 <= row < len(self.session.recents):
            self.session.open(self.session.recents[row])

    def _selected_row(self):
        index = (self.history if self.data else self.recent).currentRow()
        return index if index >= 0 else self.session.project.index

    def _relink_selected(self):
        self.session.relink(self._selected_row())

    def refresh_project(self):
        current = self.session.current
        doc = self.session.file
        if doc:
            name = doc.path.stem
            self.title.setToolTip(str(doc.path))
            if not self.session.dirty:
                self.save_status.setText("저장됨")
        else:
            name = "임시 프로젝트" if current else "관보 드론 사진측량"
            self.save_status.setText("저장 전" if current else "")
            self.title.setToolTip("Ctrl+S로 프로젝트를 저장할 수 있습니다.")
        self.title.setText(name)
        self.setWindowTitle(f"{name}  |  KPG {__version__}")
        self.link_heading.setText("프로젝트 자료" if current else "최근 프로젝트")
        self.home_relink.setVisible(bool(current))
        self.welcome.setText(doc.path.stem if doc else "사진측량 프로젝트")
        self.hint.setText("저장된 자료를 선택하거나 이동한 폴더를 다시 연결하세요." if current else
                          "사진 폴더 또는 기존 처리 결과를 추가하세요." if doc else
                          "새 현장을 만들거나 저장한 작업을 이어서 진행하세요.")
        self.home_new.setVisible(not doc)
        self.home_import.setText("사진 폴더 추가" if doc else "사진 폴더 선택")
        self.history.clear()
        if not current:
            self.refresh_recent()
            return
        items = self.history if self.data else self.recent
        items.clear()
        if not self.data:
            self.clear_recent.hide()
            self.home_empty.hide()
            self.recent.show()
        for i, entry in enumerate(self.session.project.entries):
            glyph = {"photos": "folder-image", "verified": "crosshairs-gps", "external": "file-outline",
                     "result": "cube-outline"}[entry.role]
            items.add_link(icon(glyph, ACCENT if current is entry else "#a4b9c4"),
                           f"{i + 1:02d}    {entry.title}", entry.path, entry.stamp)
        items.setCurrentRow(self.session.project.index)
        height = min(178, 42 * len(self.session.project.entries) + 8) if self.data and self.data.photos else 225
        self.history.setFixedHeight(height)
        self._enable_controls()

    def _header(self):
        widget, row = panel("header", horizontal=True, gap=5)
        row.setContentsMargins(15, 9, 14, 9)
        logo = label()
        logo.setPixmap(icon("layers-outline", ACCENT).pixmap(31, 31))
        row.addWidget(logo)
        row.addWidget(label("KPG", "brand"))
        row.addSpacing(12)
        self.new_button = button("", "file-plus-outline", self.session.new, "tool", "새 프로젝트  Ctrl+N")
        self.project_button = button("", "folder-open-outline", self.session.choose, "tool", "프로젝트 열기  Ctrl+O")
        self.save_button = button("", "content-save-outline", self.session.save, "tool", "프로젝트 저장  Ctrl+S")
        for b in (self.new_button, self.project_button, self.save_button):
            b.setAccessibleName(b.toolTip())
            row.addWidget(b)
        row.addSpacing(12)
        self.title = label("", "projectName")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.save_status = label("", "accent")
        row.addWidget(self.title, 1)
        row.addWidget(self.save_status)
        row.addSpacing(8)
        self.import_button = button("사진 폴더", "folder-plus-outline", self.choose_photos)
        self.open_button = button("결과 열기", "file-image-outline", self.choose_result)
        row.addWidget(self.import_button)
        row.addWidget(self.open_button)
        self.to_design = button("도로·단지 설계", "map-outline", self.show_design)
        row.addWidget(self.to_design)
        return widget

    def _home(self):
        widget, layout = panel("home", gap=0)
        area, column = panel("landing", margin=14, gap=12)
        area.setMaximumWidth(900)
        area.setMinimumWidth(750)
        banner = Banner()
        banner.setFixedHeight(190)
        welcome = QVBoxLayout(banner)
        welcome.setContentsMargins(28, 21, 28, 21)
        welcome.addWidget(label(f"KPG {__version__}    /    관보 드론 사진측량", "accent"))
        self.welcome = label("사진측량 프로젝트", "hero")
        self.welcome.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        welcome.addWidget(self.welcome)
        self.hint = label("새 현장을 만들거나 저장한 작업을 이어서 진행하세요.")
        welcome.addWidget(self.hint)
        welcome.addSpacing(12)
        actions = QHBoxLayout()
        self.home_new = button("새 프로젝트", "plus", self.session.new, "primary")
        self.home_open = button("프로젝트 열기", "folder-open-outline", self.session.choose)
        self.home_import = button("사진 폴더 선택", "folder-plus-outline", self.choose_photos)
        for b in (self.home_new, self.home_open, self.home_import):
            b.setMinimumHeight(22)
            actions.addWidget(b)
        actions.addStretch()
        welcome.addLayout(actions)
        column.addWidget(banner)
        links = QHBoxLayout()
        self.home_ab = button("현장 설정으로 비교시험 준비", "file-document-outline", self.choose_site, "tool")
        self.home_result = button("기존 결과 열기", "cube-scan", self.choose_result, "tool")
        self.home_relink = button("선택한 자료 다시 연결", "link-variant", self._relink_selected, "tool")
        links.addWidget(self.home_ab)
        links.addWidget(self.home_result)
        links.addWidget(self.home_relink)
        links.addStretch()
        column.addLayout(links)
        column.addWidget(rule())
        row = QHBoxLayout()
        self.link_heading = label("최근 프로젝트", "title")
        row.addWidget(self.link_heading)
        row.addStretch()
        self.clear_recent = button("목록 지우기", "close", self.session.clear_recent, "tool")
        row.addWidget(self.clear_recent)
        column.addLayout(row)
        self.recent = LinkList("recent")
        self.recent.setMinimumHeight(116)
        self.recent.setMaximumHeight(218)
        self.recent.selected.connect(self._home_link)
        column.addWidget(self.recent)
        self.home_empty = label("최근 프로젝트가 없습니다. 사진 폴더를 창에 놓아 시작할 수도 있습니다.", "muted")
        self.home_empty.setMinimumHeight(58)
        column.addWidget(self.home_empty)
        column.addWidget(label("입력    JPG · JPEG      /      프로젝트    KPG      /      결과    LAS · LAZ · GeoTIFF · process.json", "muted"))
        layout.addStretch()
        layout.addWidget(area, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        return widget

    def _photo_panel(self):
        widget, layout = panel("left")
        widget.setFixedWidth(232)
        row = QHBoxLayout()
        row.addWidget(label("프로젝트 자료", "title"))
        row.addStretch()
        self.link_button = button("", "link-variant", self._relink_selected, "tool", "선택한 자료 다시 연결")
        row.addWidget(self.link_button)
        layout.addLayout(row)
        self.history = LinkList("history")
        self.history.selected.connect(self.session.select)
        layout.addWidget(self.history)
        layout.addWidget(rule())
        head = QHBoxLayout()
        self.photo_heading = label("입력 사진", "title")
        head.addWidget(self.photo_heading)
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
        self.elevation = button("높이", "layers-outline", None, "tool", "높이에 따라 색상 표시")
        self.elevation.setCheckable(True)
        self.elevation.toggled.connect(self._elevation)
        self.top = button("", "axis-arrow", lambda: self.cloud.top_view(), "tool", "위에서 보기")
        self.marks = button("마킹", "crosshairs-gps", None, "tool",
                            "기준점과 검사점 위치 표시")
        self.marks.setCheckable(True)
        row.addWidget(self.marks)
        self.pick_button = button("", "target", None, "tool", "원본 점 선택  S")
        self.pick_button.setCheckable(True)
        row.addWidget(self.pick_button)
        self.link_photo = button("", "image-search-outline", self._linked_photos, "tool", "선택점 사진 보기  Shift+I")
        row.addWidget(self.link_photo)
        self.measure_button = button("측량", "ruler", self._toggle_measure, "tool", "3D 측량  D · A · V · P")
        self.measure_button.setCheckable(True)
        row.addWidget(self.measure_button)
        row.addWidget(self.elevation)
        row.addWidget(self.top)
        row.addWidget(button("", "minus", lambda: self.view.currentWidget().zoom(0.8), "tool", "축소"))
        row.addWidget(button("", "plus", lambda: self.view.currentWidget().zoom(1.25), "tool", "확대"))
        row.addWidget(button("", "fit-to-screen-outline", self._fit, "tool", "전체 보기  F"))
        layout.addWidget(toolbar)
        self.view = QStackedWidget()
        self.photo = ImageView()
        self.marks.toggled.connect(self.photo.toggle_marks)
        self.cloud = CloudView()
        self.pick_button.toggled.connect(self._selecting)
        self.cloud.detail_changed.connect(self._cloud_info)
        self.cloud.message.connect(lambda message: self.status.setText(message) if not self.job else None)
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
        widget, layout = panel("right", margin=15, gap=10)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(260)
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
        self.options, fields = panel("options", margin=0, gap=7)
        self.resolution = QDoubleSpinBox()
        self.resolution.setRange(1, 50)
        self.resolution.setDecimals(1)
        self.resolution.setSuffix(" cm/px")
        self.resolution.setToolTip("요청 해상도입니다. 실제 해상도는 촬영 조건에 따라 달라집니다.")
        self.workers = QSpinBox()
        self.workers.setRange(1, 8)
        for editor in (self.resolution, self.workers):
            editor.setButtonSymbols(QSpinBox.ButtonSymbols.PlusMinus)
        self.workers.setToolTip("동시 처리 수가 많을수록 더 많은 메모리를 사용합니다.")
        self.ground = QComboBox()
        self.ground.addItem("사용", True)
        self.ground.addItem("사용 안 함", False)
        for title, editor in (("정사사진", self.resolution), ("지면 분류", self.ground), ("동시 처리 수", self.workers)):
            field = QHBoxLayout()
            field.addWidget(label(title, "muted"))
            editor.setAccessibleName(title)
            editor.setFixedWidth(120)
            field.addWidget(editor)
            fields.addLayout(field)
        self.set_options(Options())
        layout.addWidget(self.options)
        self.start = button("처리 시작", "play", self.select_output, "primary")
        self.start.setMinimumHeight(38)
        self.stop = button("처리 중단", "stop", self.stop_job, "stop")
        layout.addWidget(self.start)
        layout.addWidget(self.stop)
        self.retry_button = button("새 폴더로 재처리", "refresh", self._retry, "tool",
                                   "현재 조건으로 다시 검증하고 같은 상위 폴더에 새로 처리합니다.")
        layout.addWidget(self.retry_button)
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
        self.run_settings = label("", "muted")
        self.run_settings.setWordWrap(True)
        layout.addWidget(self.run_settings)
        self.selection = label("", "value")
        self.selection.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.selection.setWordWrap(True)
        layout.addWidget(self.selection)
        self.note = label("", "soon")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch()
        self.edit_cloud = button("점군 편집 및 분류", "selection-drag", self._edit_cloud)
        layout.addWidget(self.edit_cloud)
        self.terrain_button = button("지형 모델과 등고선", "terrain", lambda: run_dialog(self, "terrain"))
        layout.addWidget(self.terrain_button)
        self.edit_ortho = button("정사사진 편집과 벡터화", "vector-polyline", self._edit_ortho)
        layout.addWidget(self.edit_ortho)
        self.export_cloud = button("점군 내보내기", "file-export-outline", lambda: self.choose_export(self.data.cloud_file))
        self.export_ortho = button("정사사진 내보내기", "file-image-outline", lambda: self.choose_export(self.data.ortho_file))
        self.show_folder = button("결과 폴더 열기", "folder-open-outline", self._folder, "tool")
        for b in (self.export_cloud, self.export_ortho, self.show_folder):
            layout.addWidget(b)
        return scroll

    def _menus(self):
        files = self.menuBar().addMenu("파일(&F)")
        self.a_new = files.addAction("새 프로젝트...", QKeySequence("Ctrl+N"), self.session.new)
        self.a_open = files.addAction("프로젝트 열기...", QKeySequence("Ctrl+O"), self.session.choose)
        self.a_recent = files.addMenu("최근 프로젝트")
        self.a_save = files.addAction("프로젝트 저장", QKeySequence("Ctrl+S"), self.session.save)
        self.a_save_as = files.addAction("다른 이름으로 저장...", QKeySequence("Ctrl+Shift+S"),
                                         lambda: self.session.save(copy=True))
        self.a_close = files.addAction("프로젝트 닫기", QKeySequence("Ctrl+W"), self.session.close)
        files.addSeparator()
        self.a_photos = files.addAction("사진 폴더 열기...", QKeySequence("Ctrl+I"), self.choose_photos)
        self.a_relink = files.addAction("선택한 자료 다시 연결...", self._relink_selected)
        self.a_remove = files.addAction("선택한 자료를 프로젝트에서 제외...",
                                        lambda: self.session.remove(self._selected_row()))
        self.a_site = files.addAction("현장 설정으로 비교시험 준비...", self.choose_site)
        self.a_verified = files.addAction("검증된 비교시험 열기...", self.choose_verified)
        self.a_result = files.addAction("결과 열기...", QKeySequence("Ctrl+R"), self.choose_result)
        files.addSeparator()
        files.addAction("종료", QKeySequence("Ctrl+Q"), self.close)
        process = self.menuBar().addMenu("처리(&P)")
        self.a_start = process.addAction("처리 시작...", QKeySequence("Ctrl+Return"), self.select_output)
        self.a_stop = process.addAction("처리 중단", self.stop_job)
        self.a_retry = process.addAction("새 폴더로 재처리...", self._retry)
        process.addSeparator()
        self.a_pair = process.addAction("A/B 연속 처리 및 검수...", self._pair)
        self.a_coverage = process.addAction("사진측량 정밀 검수...", self._coverage)
        self.a_batch = process.addAction("일괄 작업...", self._batch)
        view = self.menuBar().addMenu("보기(&V)")
        self.views = [view.addAction(name, QKeySequence(str(i+1)), tab.click)
                      for i, ((name, _), tab) in enumerate(zip(VIEWS, self.tabs))]
        view.addSeparator()
        self.a_fit = view.addAction("전체 보기", QKeySequence("F"), self._fit)
        self.a_pick = view.addAction("원본 점 선택", QKeySequence("S"), self.pick_button.click)
        self.a_focus = view.addAction("선택점으로 확대", QKeySequence("Shift+F"), self.cloud.focus_hit)
        self.a_copy = view.addAction("선택 좌표 복사", QKeySequence("Ctrl+Shift+C"), self._copy_point)
        self.a_photo_link = view.addAction("선택점 사진 보기...", QKeySequence("Shift+I"), self._linked_photos)
        self.a_clear = view.addAction("선택 해제", QKeySequence("Esc"), lambda: self.pick_button.setChecked(False))
        self.sizes = view.addMenu("점 크기")
        for size in range(1, 6):
            self.sizes.addAction(f"{size} px", lambda checked=False, n=size: self.cloud.set_point_size(n))
        view.addAction("처리 로그", QKeySequence("Ctrl+L"), self.log_button.click)
        self.measure.add_menu(self.menuBar().addMenu("측량(&M)"))
        self.field_menu = self.menuBar().addMenu("현장 작업(&T)")
        self.a_start_design = self.field_menu.addAction("단지·도로 설계 시작 · 자동 종횡단 입력...", self._start_design)
        self.a_office = self.field_menu.addAction("Matic·RP 작업과 정밀도 비교...", self._office)
        self.field_menu.addSeparator()
        self.a_edit_cloud = self.field_menu.addAction("점군 편집 및 분류...", self._edit_cloud)
        self.field_actions = {}
        for command, task in TASKS.items():
            if command == "surface-edit":
                self.field_actions[command] = self.field_menu.addAction(task.title + "...", self._surface)
                continue
            if command == "coverage":
                self.field_actions[command] = self.a_coverage
                self.field_menu.addAction(self.a_coverage)
                continue
            self.field_actions[command] = self.field_menu.addAction(
                task.title + "...", lambda checked=False, key=command: run_dialog(self, key))
            if command in ("photo-quality", "camera-audit"):
                process.insertAction(self.a_pair if command == "photo-quality" else self.a_batch, self.field_actions[command])
        self.a_design = self.field_menu.addAction("도로·단지 설계 편집...", self._design_editor)
        self.a_ledger = self.field_menu.addAction("관보 표준 토적표...", self._ledger)
        self.a_plan = self.field_menu.addAction("현황도 위 도로 계획...", self._plan)
        self.a_road_sheets = self.field_menu.addAction("도로 설계도서 (평면·종단·횡단)...", self._road_sheets)
        self.a_sheets = self.field_menu.addAction("횡단면도 작성 및 DXF 검산...", self._sheets)
        self.a_site_intake = self.field_menu.addAction("단지 원표 재현...", self._site_intake)
        self.a_trial = self.field_menu.addAction("설계 독립 검산 (보관자)...", self._trial)
        self.a_receive = self.field_menu.addAction("현황 DXF 수신 확인 (입력자)...", self._receive)
        self.a_design_tools = self.field_menu.addAction("원표 비교 및 지형 검증...", self._design_tools)
        self.a_preflight = self.field_menu.addAction("납품 전 토적표·횡단 검수...", self._preflight)
        self.a_road = self.field_menu.addAction("도로 종횡단 및 토공량...", self._road)
        self.a_edit_ortho = self.field_menu.addAction("정사사진 편집과 벡터화...", self._edit_ortho)
        self.field_menu.addSeparator()
        self.field_menu.addAction(self.a_batch)
        self.field_menu.addAction(self.a_pair)
        self.field_menu.addAction("저장한 결과 다시 보기...", self._open_field)
        self.a_delivery = self.field_menu.addAction("납품 ZIP 만들기 및 검증...", self._delivery)
        help_menu = self.menuBar().addMenu("도움말(&H)")
        help_menu.addAction("사용 방법", QKeySequence("F1"), self.help)

    def _linked_photos(self):
        if self.job or self.cloud.hit is None:
            return
        from .photo_link import launch
        launch(self)

    def _surface(self):
        if self.job:
            return
        from .surface_dialog import launch
        from .field_dialog import Results
        folder = launch(self)
        if folder:
            self.status.setText(f"편집 지형과 단면 내보내기 완료   {folder}")
            Results(self, TASKS["surface-edit"].title, folder).open()

    def _coverage(self):
        if self.job:
            return
        from .coverage_dialog import launch
        launch(self, self.data.path if self.data and self.data.info else None)

    def _batch(self):
        from .batch_dialog import launch
        launch(self)

    def _start_design(self):
        if not self.job:
            self.show_design()
            from .design_start_dialog import launch
            folder = launch(self)
            if folder:
                self.status.setText(f"설계 저장 완료   {folder}")

    def _design_editor(self):
        self.show_design()
        from .design_editor import launch
        folder = launch(self)
        if folder:
            self.status.setText(f"편집한 설계 및 계산 결과   {folder}")

    def _ledger(self):
        if not self.job:
            from .ledger_dialog import launch
            launch(self)

    def _plan(self):
        if not self.job:
            from .plan_dialog import launch
            launch(self)

    def _road_sheets(self):
        if not self.job:
            from .road_sheets_dialog import launch
            launch(self)

    def _sheets(self):
        if not self.job:
            from .sheet_dialog import launch
            launch(self)

    def _site_intake(self):
        if not self.job:
            from .site_intake_dialog import SiteIntakeDialog
            dialog = SiteIntakeDialog(self)
            try:
                dialog.exec()
            finally:
                if dialog.job:
                    dialog.job.wait()
                dialog.deleteLater()

    def _office(self):
        if not self.job:
            from .office_dialog import OfficeDialog
            dialog = OfficeDialog(self)
            try:
                dialog.exec()
            finally:
                if dialog.job:
                    dialog.job.wait()
                dialog.deleteLater()

    def _trial(self):
        if not self.job:
            from .trial_dialog import TrialDialog
            dialog = TrialDialog(self)
            try:
                dialog.exec()
            finally:
                if dialog.job:
                    dialog.job.wait()
                dialog.deleteLater()

    def _receive(self):
        if not self.job:
            from .trial_dialog import receive
            receive(self)

    def _design_tools(self):
        if not self.job:
            from .design_tools_dialog import DesignTools
            dialog = DesignTools(self)
            try:
                dialog.exec()
            finally:
                if dialog.job:
                    dialog.job.wait()
                dialog.deleteLater()

    def _preflight(self):
        if not self.job:
            from .preflight_dialog import launch
            launch(self)

    def _road(self):
        from .design_road_dialog import launch
        folder = launch(self)
        if folder:
            self.status.setText(f"도로 종횡단 검토 결과   {folder}")

    def _delivery(self):
        from .delivery_dialog import launch
        result = launch(self)
        if result:
            self.status.setText(f"납품 ZIP 생성 및 검증 완료   {result}")

    def _pair(self):
        from .field_dialog import run_pair_dialog
        run_pair_dialog(self)

    def _open_field(self):
        from .field_dialog import open_result
        name = QFileDialog.getExistingDirectory(self, "task.json이 있는 결과 폴더")
        if name:
            open_result(self, Path(name))

    def _edit_cloud(self):
        if self.job:
            return
        source = self.data.cloud_file if self.data else None
        if not source:
            name, _ = QFileDialog.getOpenFileName(self, "편집할 점군", "", "점군 (*.las *.laz)")
            if not name:
                return
            source = Path(name)
        try:
            from .cloud_edit_dialog import launch

            if self.data and self.data.cloud and self.data.cloud.index:
                self.data.cloud.index.check_source()
            edited = launch(self, source)
            if edited:
                self.console.appendPlainText(f"편집한 점군   {edited}")
                self.open_path(edited)
        except Exception as exc:
            self._error(str(exc))

    def _edit_ortho(self):
        if self.job:
            return
        source = self.data.ortho_file if self.data else None
        if not source:
            name, _ = QFileDialog.getOpenFileName(self, "편집할 정사사진", "", "RGB GeoTIFF (*.tif *.tiff)")
            if not name:
                return
            source = Path(name)
        try:
            from .ortho_edit import launch

            folder = launch(self, source)
            if folder:
                self.console.appendPlainText(f"정사사진 사본과 벡터 결과   {folder}")
                self.open_path(folder / "edited.tif")
        except Exception as exc:
            self._error(str(exc))

    def help(self):
        QMessageBox.information(self, "KPG 사용 방법",
            "Ctrl+N으로 새 프로젝트를 만들면 사진과 처리 결과가 왼쪽에 쌓입니다. "
            "Ctrl+S로 저장하고 Ctrl+O로 다시 열 수 있습니다. 이동한 자료는 연결 아이콘으로 지정하세요.\n\n"
            "위치 정보가 있는 JPG 사진을 같은 폴더에 3장 이상 준비하세요. 겹쳐 찍은 사진이어야 합니다.\n\n"
            "사진 폴더를 열고 처리 시작을 누른 뒤 별도 결과 폴더를 선택하세요. 처리에는 Docker Desktop의 "
            "Linux 컨테이너가 필요합니다. 첫 실행 시 ODX 3.8.7 이미지를 내려받습니다.\n\n"
            "현장 비교는 파일 메뉴에서 측량표와 내보낸 마킹을 지정한 YAML을 열어 입력을 준비하거나 "
            "이미 검증한 ab_manifest.json을 선택하세요. "
            "A는 기준점만, B는 기준점과 사진 RTK 위치를 함께 사용합니다.\n\n"
            "완료된 프로젝트는 process.json으로 다시 엽니다. 점군은 왼쪽 끌기로 회전, 오른쪽 끌기로 이동합니다. "
            "휠로 확대하고 두 번 클릭하면 전체가 보입니다.\n\n"
            "3D 점군에서 S를 누르고 한 점을 클릭하면 원본 좌표를 확인할 수 있습니다. "
            "Shift+F로 선택점을 확대하고 Ctrl+Shift+C로 좌표를 복사합니다. Esc로 선택을 해제합니다.\n\n"
            "3D 점군에서 D 거리, A 면적, V 체적, P 종횡단을 선택하세요. 점을 차례로 찍습니다. "
            "다각형은 Enter로 완성합니다. Backspace로 마지막 점을 취소하고 Esc로 측량을 종료합니다. "
            "측정 기록은 프로젝트에 저장됩니다.\n\n"
            "현장 작업에서 점군 편집, 지형 모델, 품질보고서, 지형 간 토공량, 종횡단 도면과 "
            "정사사진 벡터화를 선택하세요. 편집 사본은 프로젝트에 새 자료로 추가됩니다. "
            "계산 조건은 각 결과 폴더의 settings.json으로 다시 불러올 수 있습니다.\n\n"
            "처리 메뉴의 사진측량 정밀 검수에서 중복도와 빈 곳을 확인하세요. 현장 작업에서 점군을 타일로 나누고 "
            "자동 분류 후보를 검토하거나 3D 지형 편집과 단면에서 DTM을 열 수 있습니다.\n\n"
            "처리 메뉴에서 A/B 연속 처리 또는 작업 대기열을 엽니다. 현장 작업의 두 실행 결과 비교에서 "
            "같은 종류의 결과 폴더를 비교하고 저장한 결과 다시 보기에서 성과품을 확인하세요. "
            "납품 ZIP에서 검토한 결과를 선택해 묶거나 전달받은 ZIP을 검사할 수 있습니다.")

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
        self.show_survey()
        if path.suffix.lower() == ".kpg" and not path.is_dir():
            self.session.open(path)
            return
        side = None
        if path.name == "ab_manifest.json":
            selected, ok = QInputDialog.getItem(self, "검증된 입력 열기", "비교 조건", [MODES["A"], MODES["B"]], 0, False)
            if not ok:
                return
            side = selected[0]
        self.session.add(path, side)

    def select_output(self):
        folder = QFileDialog.getExistingDirectory(self, "사진과 분리된 결과 폴더 선택")
        if folder:
            self.process_into(Path(folder))

    def process_into(self, output):
        data = self.data
        if self.job or not data or not data.is_input:
            return
        self.session.snapshot()
        self.session.autosave()
        options = self.read_options()
        identity = self.session.current.identity
        self.console.clear()
        self.retry_output = output
        self._stage(0)

        def process(job):
            return engine.process(data.path, output, verified=data.verified, side=data.mode if data.verified else None,
                                  **asdict(options), log=job.line.emit, cancel=job.cancel, expected_identity=identity,
                                  expected_photos=[photo.path for photo in data.photos], progress=job.milestone.emit)
        self._run("사진을 복사하고 입력을 점검합니다", process, self.open_path, processing=True)

    def _retry(self):
        if not self.job and self.retry_output and self.data and self.data.is_input:
            prompt = ("원본과 현재 설정을 다시 확인한 뒤 처음부터 계산합니다.\n"
                      "기존 결과는 보존합니다. 이 위치에 새 실행 폴더를 만들까요?\n\n" + str(self.retry_output))
            if QMessageBox.question(self, "사진측량 재처리", prompt) == QMessageBox.StandardButton.Yes:
                self.process_into(self.retry_output)

    def _milestone(self, update):
        if not self.processing or self.sender() is not self.job or self.job.cancel.is_set():
            return
        self.current_update = update
        self.progress.setRange(0, len(STEPS))
        self.progress.setValue(update.step)
        self._stage(STEPS[update.step][1])
        self.timer.start()
        self._tick()

    def _tick(self):
        if self.current_update and self.job and not self.job.cancel.is_set():
            self.status.setText(self.current_update.display(time.monotonic()))

    def stop_job(self):
        if self.job and (self.processing or self.preparing or self.reading or self.measuring or self.field):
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

    def _run(self, message, task, done, processing=False, reading=False, measuring=False, field=False):
        if self.job:
            return
        self.status.setText(message)
        self.processing = processing
        self.reading = reading
        self.measuring = measuring
        self.field = field
        self.job = Job(task, self)
        self.job.line.connect(self._log)
        if processing:
            self.job.milestone.connect(self._milestone)
        self.job.finished.connect(self._finished)
        self.done = done
        self._enable_controls()
        self.job.start()

    def _finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        if self.processing:
            self.timer.stop()
            self.current_update = None
            self.progress.setRange(0, 0)
            if not job.error:
                self.retry_output = None
            elif not isinstance(job.error, engine.Cancelled):
                log = self.console.toPlainText().splitlines()
                hint = next((s for s in reversed(log) if s.startswith("우선 점검")), None)
                job.error = InputError(f"{job.error}\n\n{hint or diagnosis(job.error, log[-40:])}")
            self._stage(None)
        measuring, field = self.measuring, self.field
        self.field = False
        aborted = (self.reading or measuring) and job.cancel.is_set()
        self.measuring = False
        self.reading = False
        self.processing = False
        self.preparing = False
        self._enable_controls()
        if field and isinstance(job.error, CancelledError):
            self.status.setText("현장 작업을 중단했습니다")
        elif aborted or isinstance(job.error, CancelledError):
            self.status.setText("측량을 중단했습니다" if measuring else "자료 읽기를 중단했습니다")
            if measuring:
                self.measure.reset_history()
        elif measuring and job.error:
            self.measure.reset_history()
            self.measure.warn(str(job.error))
        elif isinstance(job.error, engine.Cancelled):
            self.status.setText("처리를 중단했습니다. 처리 로그를 확인하세요.")
        elif job.error:
            self._error(str(job.error))
        else:
            self.done(job.result)

    def _log(self, message):
        self.console.appendPlainText(message)
        if self.processing and (self.current_update or self.job.cancel.is_set()):
            return
        if self.field:
            if self.job and message.startswith("비교시험 ") and not self.job.cancel.is_set():
                self.status.setText(message)
            return
        if self.reading:
            if not self.job.cancel.is_set():
                self.status.setText(message)
            return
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
                     self.home_import, self.to_design, self.design_home, self.home_ab, self.home_new, self.home_open, self.home_result,
                     self.new_button, self.project_button, self.a_new, self.a_open, self.history,
                     self.recent, self.clear_recent):
            item.setEnabled(idle)
        self.a_recent.setEnabled(idle and bool(self.a_recent.actions()))
        has_project = bool(self.session.file or self.session.current)
        for item in (self.a_save, self.a_save_as, self.save_button, self.a_close):
            item.setEnabled(idle and has_project)
        for item in (self.link_button, self.a_relink, self.home_relink, self.a_remove):
            item.setEnabled(idle and bool(self.session.current))
        self.progress.setVisible(not idle)
        ready = bool(data and data.is_input)
        self.start.setVisible(ready and not self.processing)
        self.quality_label.setVisible(ready)
        self.quality.setVisible(ready)
        self.quality.setEnabled(idle and ready and not data.verified)
        self.options.setVisible(ready)
        self.options.setEnabled(self.quality.isEnabled())
        can_start = idle and ready and len(data.photos) >= 3
        self.start.setEnabled(can_start)
        self.a_start.setEnabled(can_start)
        self.retry_button.setVisible(bool(can_start and self.retry_output))
        self.a_retry.setEnabled(bool(can_start and self.retry_output))
        self.stop.setVisible(self.processing)
        self.stop_prepare.setText("현장 작업 중단" if self.field else "측량 중단" if self.measuring
                                  else "읽기 중단" if self.reading else "입력 준비 중단")
        cancellable = self.preparing or self.reading or self.measuring or self.field
        self.stop_prepare.setVisible(cancellable)
        self.stop_prepare.setEnabled(cancellable)
        self.stop.setEnabled(self.processing)
        self.a_stop.setEnabled(self.processing or cancellable)
        self.a_fit.setEnabled(bool(data))
        self._cloud_info()
        for i, (tab, action) in enumerate(zip(self.tabs, self.views)):
            active = bool(not self.measuring and data and (data.photos, data.cloud, data.ortho)[i])
            tab.setEnabled(active)
            action.setEnabled(active)
        self.export_cloud.setVisible(bool(data and data.cloud))
        self.field_menu.setEnabled(idle)
        for key in ("photo-quality", "camera-audit"):
            self.field_actions[key].setEnabled(idle)
        self.a_pair.setEnabled(idle)
        self.a_coverage.setEnabled(idle)
        self.a_batch.setEnabled(idle)
        self.edit_cloud.setVisible(bool(data and data.cloud))
        self.edit_cloud.setEnabled(idle)
        self.terrain_button.setVisible(bool(data and data.cloud))
        self.terrain_button.setEnabled(idle)
        self.edit_ortho.setVisible(bool(data and data.ortho_file))
        self.edit_ortho.setEnabled(idle)
        self.export_ortho.setVisible(bool(data and data.ortho))
        self.export_cloud.setEnabled(idle)
        self.export_ortho.setEnabled(idle)
        self.show_folder.setVisible(bool(data and not ready))

    def _loaded(self, data):
        self.retry_output = None
        self.measure.exit_tool()
        self.pick_button.setChecked(False)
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
        for item in (self.camera, self.photo_size, self.rtk, self.count, self.photo_heading, self.photos):
            item.setVisible(bool(data.photos))
        self.photo.display(None)
        self.ortho.display(None)
        self.title.setText(data.title)
        self.title.setToolTip(str(data.path))
        self.count.setText(f"{len(data.photos):,}장")
        self.panel_title.setText("사진측량 처리" if data.is_input else "결과 정보")
        self.mode.setText(MODES[data.mode])
        self.marks.setChecked(True)
        self.run_settings.setVisible(bool(data.info))
        self.run_settings.clear()
        notes = []
        if data.verified:
            notes.append("동일 조건 비교를 위해 처리 설정이 고정됩니다.")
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
        self.session.changed()

    def _view(self, index):
        data = self.data
        if not data or not self.tabs[index].isEnabled():
            return
        for i, tab in enumerate(self.tabs):
            tab.setChecked(i == index)
        if self.view.currentIndex() != index:
            self.view.setCurrentIndex(index)
            self.session.changed()
        self.elevation.setVisible(index == 1)
        self.pick_button.setVisible(index == 1)
        self._cloud_info()
        self.top.setVisible(index == 1)
        self.marks.setVisible(index == 0 and bool(data.marks))
        if index == 0:
            selected = self.photos.currentIndex().row()
            caption = f"{data.photos[selected].path.name}      {selected + 1} / {len(data.photos)}"
            if data.marks:
                caption += f"      마킹 {len(self.photo.marks)}개 · 민트색 기준점 · 주황색 검사점"
            self.caption.setText(caption)
        elif index == 2:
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
            details = [("RTK 고정해", f"{fixed:,} / {len(data.photos):,}장"), ("엔진", "ODX 3.8.7")]
        for i, (key, value) in enumerate(self.details):
            key.setVisible(i < len(details))
            value.setVisible(i < len(details))
            if i < len(details):
                key.setText(details[i][0])
                value.setText(details[i][1])

    def _cloud_info(self):
        active = bool(self.data and self.data.cloud and self.view.currentWidget() is self.cloud)
        self.measure.sync(active, self.job is None)
        enabled = active and not self.job
        hit = self.cloud.hit
        self.a_pick.setEnabled(enabled)
        self.pick_button.setEnabled(enabled)
        self.a_clear.setEnabled(enabled and self.pick_button.isChecked())
        self.a_copy.setEnabled(enabled and hit is not None)
        self.link_photo.setVisible(active)
        self.link_photo.setEnabled(self.a_copy.isEnabled())
        self.a_photo_link.setEnabled(self.a_copy.isEnabled())
        self.a_focus.setEnabled(self.a_copy.isEnabled())
        self.sizes.setEnabled(enabled)
        self.selection.setVisible(active and hit is not None)
        if not active:
            return
        if hit is not None:
            self.selection.setText(self.cloud.hit_text(multiline=True)
                                   + "\n\nShift+I  사진 보기\nShift+F  확대    Ctrl+Shift+C  복사")
        hint = "클릭으로 원본 선택   ·   Esc 해제" if self.cloud.selecting else "S 원본 선택   ·   F 전체 보기"
        if self.measure.mode:
            hint = "클릭 측정   ·   Backspace 한 점 취소   ·   Esc 종료"
        self.caption.setText(f"{self.cloud.display_mode} {self.cloud.rendered_count:,}점   ·   "
                             f"{self.cloud.point_size} px   ·   {self.cloud.backend}   ·   {hint}")
        self.caption.setToolTip("왼쪽 회전   ·   오른쪽 이동   ·   휠 확대   ·   두 번 클릭 전체 보기\n"
                                f"{self.cloud.backend_info}")

    def _toggle_measure(self, checked):
        if checked:
            self.measure.start("distance")
        else:
            self.measure.exit_tool()

    def _selecting(self, enabled):
        if enabled and self.measure.mode:
            self.measure.exit_tool()
        self.cloud.set_selecting(enabled)

    def _copy_point(self):
        if self.cloud.hit is not None:
            try:
                self.data.cloud.index.check_source()
            except InputError as exc:
                self.cloud.clear_hit()
                self.status.setText(str(exc))
                return
            QApplication.clipboard().setText("\t".join(str(float(x)) for x in self.cloud.hit.xyz))
            self.status.setText("선택한 점의 X, Y, Z 좌표를 탭으로 구분해 복사했습니다")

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
            if self.reading or self.measuring or self.field:
                self.stop_job()
            elif self.processing or self.preparing:
                result = QMessageBox.question(self, "처리 중", "진행 중인 사진측량을 중단할까요?")
                if result == QMessageBox.StandardButton.Yes:
                    self.stop_job()
            else:
                self.status.setText("작업이 끝난 뒤 창을 닫으세요")
        elif self.session.finish():
            self.cloud.release()
            super().closeEvent(event)
        else:
            event.ignore()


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
