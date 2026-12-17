"""사진측량과 독립적인 설계 과업의 시작과 저장판 선택."""
from pathlib import Path
import re
from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QMenuBar, QVBoxLayout, QWidget

from . import __version__
from .desktop_widgets import button, icon, label, panel, rule
from .project_widgets import LinkList


class DesignHome(QWidget):
    def __init__(self, window):
        super().__init__()
        self.owner = window
        self.settings = window.session.settings
        self.setObjectName("home")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        menu = QMenuBar(self)
        layout.addWidget(menu)
        from .road_workspace import MENU_STYLE
        menu.setStyleSheet(MENU_STYLE)
        project = menu.addMenu("프로젝트(&F)")
        project.addAction("새 프로젝트...", QKeySequence("Ctrl+N"), window._start_design)
        project.addAction("프로젝트 열기...", QKeySequence("Ctrl+O"), self.choose)
        self.recent_menu = project.addMenu("최근 설계 과업")
        project.addSeparator()
        project.addAction("드론측량", window.show_survey)
        project.addAction("종료", QKeySequence("Ctrl+Q"), window.close)
        from .cad_window import add_cad_menu
        new_cad = add_cad_menu(menu, window)
        plan = menu.addMenu("평면(&P)")
        plan.addAction("선형계획(&P)...", self.plan_road)
        plan.addAction("현황도 위 도로 계획...", window._plan)
        edit = menu.addMenu("설계")
        edit.addAction("자동 종횡단 입력...", window._start_design)
        edit.addAction("도로·단지 설계 편집...", window._design_editor)
        edit.addAction("도로 종횡단 및 토공량...", window._road)
        edit.addAction("도로 설계도서...", window._road_sheets)
        edit.addAction("횡단면도 작성...", window._sheets)
        area, body = panel("landing", margin=16, gap=14)
        area.setMinimumWidth(800)
        area.setMaximumWidth(950)
        tabs = QHBoxLayout()
        tabs.addWidget(label("KPG", "brand"))
        tabs.addSpacing(12)
        tabs.addWidget(label("도로·단지 설계", "reading"))
        from . import office_trial
        self.practice = {}
        if office_trial.root is not None:
            tabs.addWidget(label("연습판   ·   합성 과업 전용", "title"))
            self.practice = {office_trial.root / "연습과업" / name: title
                             for name, title, _ in office_trial.SAMPLES}
        tabs.addStretch()
        self.survey = button("드론측량", "", window.show_survey)
        tabs.addWidget(self.survey)
        body.addLayout(tabs)
        area.setStyleSheet("""
            #landing {background:#eef3f8;border:1px solid #8a9aad;}
            #landing QLabel {color:#132b40;font-size:15px;}
            #landing QLabel#brand {font-size:21px;}
            #landing QLabel#reading {font-weight:bold;color:#185588;}
            #landing QPushButton {background:#fff;border:1px solid #92a5b6;border-radius:3px;
                color:#112d44;font-size:15px;padding:7px 14px;}
            #landing QPushButton#primary {background:#075a9a;color:white;border:1px solid #075a9a;}
            #landing QPushButton:hover {background:#d6eaff;color:#052340;border-color:#11578c;}
            #landing QListWidget#recent {background:white;color:#102a43;border:1px solid #92a5b6;font-size:15px;}
            #landing QListWidget#recent::item {background:white;border-bottom:1px solid #d1dde6;border-radius:0px;}
            #landing QListWidget#recent::item:hover, #landing QListWidget#recent::item:selected {
                color:white;background:#155e99;}
        """)
        actions = QHBoxLayout()
        self.new = button("새 프로젝트 만들기(&N)", "", window._start_design, "primary")
        self.open = button("저장판 이어 열기(&O)...", "", self.choose)
        self.latest = button("마지막 판 열기(&U)", "", lambda: self.resume_at(0))
        self.sample = button("도로 예제", "", self.try_road)
        actions.addWidget(self.new)
        actions.addWidget(button("CAD 새 도면", "", new_cad.trigger))
        actions.addStretch()
        actions.addWidget(self.sample)
        body.addLayout(actions)
        body.addWidget(rule())
        body.addWidget(label("프로젝트 열기   /   최근 설계 과업", "title"))
        self.listing = LinkList("recent")
        self.listing.setMinimumHeight(232 if self.practice else 118)
        self.listing.setMaximumHeight(252 if self.practice else 218)
        self.listing.selected.connect(self.resume_at)
        body.addWidget(self.listing)
        self.empty = label("아직 저장한 설계판이 없습니다. 새 프로젝트에서 지형 자료와 중심선을 지정하세요.", "muted")
        self.empty.setMinimumHeight(70)
        body.addWidget(self.empty)
        bottom = QHBoxLayout()
        bottom.addWidget(self.latest)
        bottom.addStretch()
        bottom.addWidget(label(f"KPG {__version__}","muted"))
        bottom.addWidget(self.open)
        body.addLayout(bottom)
        layout.addStretch()
        layout.addWidget(area, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

    def try_road(self):
        from .design_start_dialog import launch
        launch(self.owner, road_sample=True)

    def plan_road(self):
        from .design_start_dialog import launch
        launch(self.owner, plan_first=True)

    def refresh(self):
        paths = self.settings.value("design/recent", [], type=list)
        self.paths = [Path(p) for p in paths if isinstance(p, str) and Path(p).is_absolute()][:8]
        titles = self.settings.value("design/titles", [], type=list)
        self.titles = dict(zip(self.paths, titles)) if len(titles) == len(self.paths) else {}
        self.latest.setVisible(bool(self.paths))
        self.recent_menu.clear()
        self.listing.clear()
        for folder in self.paths:
            name = self.practice.get(folder) or self.titles.get(folder) or folder.parent.name
            suffix = folder.name
            stamp = re.fullmatch(r"design-(?:edit|road|drawings)-(\d{8}-\d{6})-[0-9a-f]+", suffix)
            if stamp:
                try:
                    utc = datetime.strptime(stamp.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
                    suffix = utc.astimezone().strftime("%Y-%m-%d   %H:%M:%S")
                except (OverflowError, OSError, ValueError):
                    pass
            title = f"{name}      {suffix}"
            self.listing.add_link(icon("map-outline", "#216aa0"), title, folder)
            self.recent_menu.addAction(title.replace("&", "&&"), lambda checked=False, p=folder: self.resume(p))
        self.recent_menu.setEnabled(bool(self.paths))
        self.listing.setVisible(bool(self.paths))
        self.empty.setVisible(not self.paths)

    def remember(self, folder, title=""):
        folder = Path(folder).absolute()
        self.refresh()
        paths = ([folder] + [x for x in self.paths if x != folder])[:8]
        if title:
            self.titles[folder] = title
        self.settings.setValue("design/recent", [str(p) for p in paths])
        self.settings.setValue("design/titles", [self.titles.get(p, "") for p in paths])
        self.settings.sync()
        self.refresh()

    def resume_at(self, row):
        if 0 <= row < len(self.paths):
            self.resume(self.paths[row])

    def choose(self):
        name = QFileDialog.getExistingDirectory(self, "설계 저장판 또는 공종별 계산판 폴더 선택")
        if name:
            self.resume(Path(name))

    def resume(self, folder):
        if (folder/"road.json").is_file() or (folder/"road_sheets.json").is_file():
            from .design_road_dialog import launch
            launch(self.owner, folder)
            return
        from .design_start_dialog import launch
        launch(self.owner, folder=folder)
