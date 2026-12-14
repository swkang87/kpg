"""저장한 설계의 횡단면도를 작성하고 DXF 사본을 원판에 대조한다."""
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QFileSystemWatcher, QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QProgressBar, QPushButton, QSizePolicy, QTabBar,
                               QVBoxLayout)

from .design_road_dialog import _example
from .design_tools_dialog import _Results
from .desktop_widgets import button, label, panel
from .report import sha256
from .road_link import outside
from .road_navigation import StationTable
from .sheet_compare import neighbours
from .sheet_review_tools import ReturnPoint, ReviewTools
from .sheet_compare_panel import ComparisonPanel

_SECTIONS = dict(sheet="장", label="측점", cut_m2="절토 (㎡)", fill_m2="성토 (㎡)")
_CHECKS = dict(_SECTIONS, delta_cut_m2="절토 차 (㎡)", delta_fill_m2="성토 차 (㎡)",
               delta_cut_m3="절토 차 (㎥)", delta_fill_m3="성토 차 (㎥)", state="단면", issue="검토 사유")
_STATES = {"same": "일치", "changed": "변경", "hold": "보류"}


def _volume_changed(row):
    # 검산 수치의 비교 한계만 사용하며, 원래 구간의 길이와 단면 판정은 유지한다.
    return any(row[k] is not None and abs(row[k]) > 1e-6 for k in ("delta_cut_m3", "delta_fill_m3"))


def _check_row(row, item):
    item["state"] = _STATES[row["status"]]
    for key in ("delta_cut_m2", "delta_fill_m2", "delta_cut_m3", "delta_fill_m3"):
        value = row[key]
        if value is None:
            value = "시점" if key.endswith("_m3") and row["length_m"] is None else "미산정"
        elif 0 < abs(value) < .00005:
            # 소수 넷째 자리 아래에도 검산 한계를 넘는 차이가 보이도록 한다.
            tolerance = 1e-6 if key.endswith("_m3") else 1e-7
            value = f"{value:+.7f}" if abs(value) > tolerance else 0.
        item[key] = value
    if not item["issue"] and row["length_m"] is not None:
        if row["delta_cut_m3"] is None or row["delta_fill_m3"] is None:
            item["issue"] = "구간 증감을 산정할 수 없습니다. 이전 단면을 확인하세요."
        elif _volume_changed(row):
            item["issue"] = "단면은 일치하지만 이전 단면의 영향으로 구간량이 달라졌습니다."


class _Preview(QLabel):
    def __init__(self):
        super().__init__()
        self.path = self.page = None
        self.image = QPixmap()
        self.setObjectName("muted")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(245, 160)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background:#141c23;")

    def load(self, path, crop=None):
        if path != self.path or path is None:
            self.path = path
            self.page = QPixmap(str(path)) if path and not path.is_symlink() else QPixmap()
        self.image = self.page
        if crop and not self.page.isNull():
            x, y, w, h = crop
            width, height = self.page.width(), self.page.height()
            self.image = self.page.copy(round(width*x), round(height*y), round(width*w), round(height*h))
        if self.image.isNull():
            self.setText("미리보기 파일을 확인하세요." if path else "작성한 도면이 여기에 표시됩니다.")
        else:
            self._fit()

    def _fit(self):
        if not self.image.isNull():
            self.setPixmap(self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


def _run(checking, first, second, output):
    from . import design_sheets
    if checking:
        profiles = {}
        folder, report = design_sheets.check(first, second, output, profiles=profiles)
        return folder, report, profiles
    return design_sheets.run(first, output, second)


class SheetDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = self.report = self.published = None
        self.results = [None, None]
        self.resume = None
        self.book = self.selection = self.return_station = None
        self.watch = QFileSystemWatcher(self)
        self.watch.fileChanged.connect(self._validate_files)
        self.setWindowTitle("KPG   |   횡단면도 작성 및 DXF 검산")
        self.resize(1100, 735)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(8)
        self.inputs, body = panel("work", margin=0)
        box.addWidget(self.inputs)
        top = QHBoxLayout()
        top.addWidget(label("횡단면도", "hero"))
        top.addSpacing(8)
        self.tabs = QTabBar()
        self.tabs.addTab("도면 작성")
        self.tabs.addTab("DXF 검산")
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setMinimumWidth(202)
        self.tabs.setStyleSheet("QTabBar::tab {padding:8px 16px; background:#192229; color:#afc1cd;}"
                                "QTabBar::tab:selected {background:#234640; color:#77edda;"
                                "border-bottom:2px solid #58dfc8; font-weight:bold;}")
        top.addWidget(self.tabs)
        top.addStretch()
        self.tools = ReviewTools()
        top.addWidget(self.tools)
        self.tools.jump.connect(self._recall)
        self.tools.notice.connect(lambda text: self._message(text, True))
        self.tools.mark.connect(self._toggle_pick)
        for key in ("F5", "Ctrl+F", "F3", "Shift+F3"):
            QShortcut(QKeySequence(key), self, activated=partial(self._shortcut, key))
        self.road = button("도로 예제", "file-document-outline", lambda: self._example("road"))
        self.site = button("단지 예제", "file-document-outline", lambda: self._example("site"))
        top.addWidget(self.road)
        top.addWidget(self.site)
        body.addLayout(top)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        body.addWidget(self.hint)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        body.addLayout(self.form)
        self.source = self._field("설계 입력", "도로·단지 입력 JSON 또는 저장한 판의 history.json")
        self.template = self._field("도면 서식", "선택 사항 · 비우면 기본 서식을 사용합니다.")
        self.manifest = self._field("작도 기록", "원본 결과 폴더의 sheets.json")
        self.drawing = self._field("검산할 DXF", "KPG에서 작성한 도면 또는 수정한 사본", "DXF (*.dxf)")
        self.output = self._field("결과 상위 폴더", "실행마다 새 폴더를 만듭니다.", None)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        box.addWidget(self.progress)

        bar = QHBoxLayout()
        self.status = label("", "value")
        self.status.setWordWrap(True)
        bar.addWidget(self.status, 1)
        self.filter = QComboBox()
        self.filter.setMinimumWidth(190)
        self.filter.addItems(["전체 단면", "변경·보류 단면", "검토 사항"])
        self.filter.currentIndexChanged.connect(self._refresh)
        bar.addWidget(self.filter)
        self.overlay = button("도형 비교", "compare", None, "tab")
        self.overlay.setCheckable(True)
        self.overlay.toggled.connect(self._toggle_overlay)
        bar.addWidget(self.overlay)
        self.zoom = button("단면 확대", "magnify", self._preview, "measure")
        self.zoom.setCheckable(True)
        bar.addWidget(self.zoom)
        self.page = QComboBox()
        self.page.setAccessibleName("미리보기 도면 번호")
        self.page.currentIndexChanged.connect(self._choose_page)
        bar.addWidget(self.page)
        box.addLayout(bar)
        area = QHBoxLayout()
        self.table = StationTable()
        self.model = _Results(self.table)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setStyleSheet("QTableView {background:#172128; alternate-background-color:#1d2932;"
                                 "gridline-color:#31424e; selection-background-color:#196359;"
                                 "selection-color:white;} QHeaderView::section {background:#2a3944; padding:5px;}")
        self.table.selectionModel().currentRowChanged.connect(self._select)
        area.addWidget(self.table, 4)
        self.preview = _Preview()
        area.addWidget(self.preview, 6)
        box.addLayout(area, 1)
        self.origin = label("", "reading")
        self.origin.setWordWrap(True)
        self.origin.hide()
        box.addWidget(self.origin)
        self.panel = ComparisonPanel()
        self.panel.jump.connect(self._jump)
        box.addWidget(self.panel, 3)
        self.reason = QPlainTextEdit()
        self.reason.setReadOnly(True)
        self.reason.setAccessibleName("선택한 단면의 검토 사유")
        self.reason.setFixedHeight(52)
        box.addWidget(self.reason)
        self.location = label("", "muted")
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.location.setWordWrap(True)
        box.addWidget(self.location)

        actions = QHBoxLayout()
        self.files = {}
        for key, title, glyph in (("sheets.pdf", "PDF 열기", "file-document-outline"),
                                  ("sheets.dxf", "DXF 열기", "vector-polyline"),
                                  ("comparison.csv", "비교표 열기", "table-large"),
                                  ("", "저장 폴더", "folder-open-outline")):
            item = button(title, glyph, lambda checked=False, name=key: self._open(name))
            self.files[key] = item
            actions.addWidget(item)
        self.compare = button("이 도면 검산", "compare", self._compare)
        actions.addWidget(self.compare)
        self.back = button("이 단면 편집", "pencil-outline", self.edit_selected)
        self.back.hide()
        actions.addWidget(self.back)
        actions.addStretch()
        self.scope = QComboBox()
        self.scope.addItems(["현재 단면", "변경·보류 및 영향 구간", "담은 단면"])
        self.scope.setAccessibleName("검토서 범위")
        self.save_review = button("검토서 저장", "content-save-outline", self._save_review,
                                  tooltip="검산 폴더 아래에 PDF와 단면별 PNG를 새로 만듭니다.")
        self.open_review = button("최근 검토서 열기", "file-document-outline", self._open_review)
        for item in (self.scope, self.save_review, self.open_review):
            actions.addWidget(item)
        self.open_review.hide()
        self.close_button = button("닫기", "", self.reject)
        self.generate = button("", "play", self.start, "primary")
        actions.addWidget(self.close_button)
        actions.addWidget(self.generate)
        box.addLayout(actions)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.tabs.currentChanged.connect(self._display)
        self._display()

    def connect_book(self, book, station, *, selection=None):
        self.book, self.selection = book, selection
        self.table.enter.connect(self.edit_selected)
        if selection:
            self.setWindowTitle("KPG   |   선택 횡단면도 수정 사본 검산")
            self.target_id = None
            self.original = selection.path
            self.original_digest = selection.digest
        else:
            self.target_id = station["sheet_id"]
            self.original = book.folder/"sections"/"sheets.json"
            self.original_digest = sha256(self.original)
            self.drawing.setText(str(self.original.with_suffix(".dxf")))
        self.manifest.setText(str(self.original))
        self.output.setText(str(book.folder.parent))
        self.tabs.setCurrentIndex(1)
        self.tabs.setTabEnabled(0, False)
        self.back.show()
        self._display()
        if not selection:
            self._message(f'{station["sheet_label"]}   ·   검산할 DXF만 편집한 사본으로 바꾸세요.')

    def edit_selected(self):
        if self.job:
            return
        index = self.table.currentIndex()
        try:
            self.book._active()
            if not index.isValid() or not self.report or self.report["manifest_sha256"] != self.original_digest:
                raise ValueError("같은 도서의 검산 결과에서 단면을 선택하세요.")
            row = self.model.rows[index.row()]
            if row.get("held"):
                raise ValueError("식별 또는 검산을 보류한 단면입니다. 원래 도면의 사본을 확인하세요.")
            if not self._validate_files():
                return
            if self.selection:
                self.selection.verify(self.book.edition)
                if self.report["manifest_id"] != self.selection.drawing_id:
                    raise ValueError("발췌 기록이 바뀌었습니다. 다시 검산하세요.")
                station = self.selection.stations.get(row.get("id"))
            else:
                station = self.book.by_id.get(row.get("id"))
            if not station or (row.get("station_m"), row.get("face")) != (station["station_m"], station["face"]):
                raise ValueError("설계판의 측점·전후 구분을 확인할 수 없습니다.")
            self.return_station = station
            self.accept()
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def _field(self, title, hint, pattern="JSON (*.json)"):
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setClearButtonEnabled(True)
        field.setAccessibleName(title)
        field.setPlaceholderText(hint)
        field.textChanged.connect(lambda: self._clear(field))

        def choose():
            selected = (QFileDialog.getOpenFileName(self, title, field.text(), pattern)[0] if pattern else
                        QFileDialog.getExistingDirectory(self, title, field.text()))
            if selected:
                field.setText(selected)

        line = QHBoxLayout()
        line.addWidget(field, 1)
        line.addWidget(button("", "folder-open-outline", choose, "tool", title + " 선택"))
        self.form.addRow(label(title), line)
        return field

    def _example(self, kind):
        self.source.setText(str(_example().with_name(f"trial_{kind}.json")))
        self.template.clear()

    def _compare(self):
        folder = self.folder
        self.manifest.setText(str(folder / "sheets.json"))
        self.drawing.setText(str(folder / "sheets.dxf"))
        self.results[1] = None
        self.tabs.setCurrentIndex(1)

    def _clear(self, field):
        if field in (self.manifest, self.drawing):
            self.resume = None
        if field == self.output:
            self.results = [None, None]
        else:
            mode = int(field in (self.manifest, self.drawing))
            self.results[mode] = None
            if mode != self.tabs.currentIndex():
                return
        self._display()

    def _message(self, text, alert=False):
        self.status.setText(text)
        self.status.setStyleSheet("color:#ffc58a" if alert else "color:#65e1ce")

    def _display(self):
        mode = self.tabs.currentIndex()
        result = self.results[mode] or (None, None)
        self.folder, self.report = result[:2]
        self.profiles = result[2] if mode and len(result) == 3 else None
        self.by_id = {row["id"]: row for row in self.report["rows"]} if self.profiles is not None else {}
        self.tools.reset(self.by_id, self.selection.stations if self.selection else {})
        if self.scope.currentIndex() == 2:
            self.scope.setCurrentIndex(0)
        self.previous = neighbours(self.by_id.values())
        self.following = {v: k for k, v in self.previous.items()}
        if paths := self.watch.files():
            self.watch.removePaths(paths)
        self.published = None
        self.overlay.setVisible(self.profiles is not None)
        with QSignalBlocker(self.overlay):
            self.overlay.setChecked(False)
        self._toggle_overlay(False)
        self.road.setVisible(not mode)
        self.site.setVisible(not mode)
        for row in range(4):
            self.form.setRowVisible(row, row // 2 == mode)
        if self.book:
            self.form.setRowVisible(2, False)
            self.back.setEnabled(bool(mode and self.report))
        self.hint.setText("차이는 검산 도면에서 원판 수량을 뺀 값입니다. ㎥는 이전 단면부터의 구간 차이입니다. 설계 원본은 유지합니다."
                          if mode else "설계 입력이나 저장한 판을 선택하세요. CAD 편집은 DXF 사본에서 진행하세요.")
        if self.selection:
            self.hint.setText(f"선택 횡단   /   {self.original.parent.name}    ·    행을 선택하고 Enter를 누르면 원 단면을 엽니다. 도형 차이는 자동 반영하지 않습니다.")
        again = self.resume or self.profiles is not None
        self.generate.setText(("다시 검산" if again else "검산 실행") if mode else "도면 작성")
        self.generate.setToolTip("현재 사본을 검산합니다 (F5)" if mode else "")
        self.location.setText(str(self.folder) if self.folder else "")
        self.preview.setVisible(not mode)
        self.preview.load(None)
        self.page.setVisible(not mode and bool(self.report))
        self.zoom.setVisible(not mode and bool(self.report))
        self.zoom.setChecked(False)
        if not mode and self.report:
            count = self.report["pages"]
            with QSignalBlocker(self.page):
                self.page.clear()
                self.page.addItems([f"{i} / {count}장" for i in range(1, count+1)])

        self.compare.setVisible(not mode)
        self.compare.setEnabled(bool(self.report))
        for name, item in self.files.items():
            item.setVisible(not name or name.endswith(".csv") == bool(mode))
            item.setEnabled(bool(self.folder))
        self.filter.setEnabled(bool(self.report))
        self.filter.setItemText(1, "변경·보류 및 영향 구간" if mode else "확인할 단면")
        with QSignalBlocker(self.filter):
            self.filter.setCurrentIndex(0)
        self._refresh()
        if not self.report:
            self._message("검산할 파일을 지정하세요." if mode else "도면 작성 후 측점을 선택하면 해당 장을 볼 수 있습니다.")
            return

        if self.profiles is not None:
            self.watch.addPaths([str(p) for p in self._input_files()])
            if not self._validate_files():
                return
        total = len(self.report["issues"])
        if mode:
            rows = self.report["rows"]
            changed = sum(row["status"] == "changed" for row in rows)
            held = sum(row["status"] == "hold" for row in rows)
            intervals = sum(_volume_changed(row) for row in rows)
            summary = f"전체 {len(rows)}단면   ·   변경 {changed}   ·   보류 {held}   ·   구간량 변동 {intervals}곳"
        else:
            cfg, count = self.report["template"], self.report["pages"]
            summary = (f'{cfg["paper"]}    가로 1:{cfg["scale_x"]:g}   세로 1:{cfg["scale_y"]:g}'
                       f'   ·   {len(self.report["sections"])}단면   ·   {count}장')
        if mode and "basis" in self.report:
            summary += "\n도형 적분 기준 · 공종별 채택량은 유지합니다."
        self.summary = f"{summary}   ·   검토 사항 {total}건"
        self._message(self.summary, self.report["status"] == "review")

    def _input_files(self):
        manifest = Path(self.manifest.text().strip())
        files = {manifest: self.report["manifest_sha256"],
                 Path(self.drawing.text().strip()): self.report["drawing_sha256"],
                 manifest.with_name("sheets.sha256"): None}
        if self.book:
            files[self.book.edition.path] = self.book.edition.digest
        return files

    def _validate_files(self):
        if not self.report or "manifest_sha256" not in self.report:
            return False
        try:
            for path, digest in self._input_files().items():
                if path.is_symlink() or not path.is_file():
                    raise ValueError
                if digest is None:
                    if path.stat().st_size > 80 or path.read_text("ascii").strip() != self.report["manifest_sha256"]:
                        raise ValueError
                elif sha256(path) != digest:
                    raise ValueError
                if str(path) not in self.watch.files():
                    self.watch.addPath(str(path))
        except (ValueError, OSError):
            if not self.resume:
                self._remember()
            self.results[1] = None
            self._display()
            self._message(f"{path.name} 파일이 바뀌었습니다. 저장이 끝나면 다시 검산(F5)하세요.", True)
            return False
        return True

    def changeEvent(self, event):
        super().changeEvent(event)
        # CAD에서 임시 파일을 바꿔치기하면 일부 파일 시스템의 감시가 끊어진다.
        if (event.type() == QEvent.ActivationChange and self.isActiveWindow()
                and getattr(self, "profiles", None) is not None):
            self._validate_files()

    def _shortcut(self, key):
        if self.job or not self.tabs.currentIndex():
            return
        if key == "F5":
            self.start()
        elif self.profiles is not None:
            self.overlay.setChecked(True)
            if not self._validate_files():
                return
            if key == "Ctrl+F":
                self.tools.find.setFocus()
                self.tools.find.selectAll()
            else:
                self.tools.move(1 if key == "F3" else -1)

    def _section_key(self, sid):
        row = self.by_id.get(sid)
        if not row:
            return None
        source = self.selection.stations.get(sid) if self.selection else None
        return (sid, row["block_id"], row["station_m"], row["face"],
                source["sheet_id"] if source else None)

    def _remember(self):
        if self.profiles is None:
            return
        index = self.table.currentIndex()
        sid = self.model.rows[index.row()].get("id") if index.isValid() else None
        p = self.panel
        t, r = p.plot.trace, p.plot.reading
        self.resume = ReturnPoint(
            self.report["manifest_sha256"], self.report["manifest_id"], self._section_key(sid),
            self.filter.currentIndex(), self.overlay.isChecked(), (t.role, t.name) if t else None,
            r.offset if r else None, p.detail.isChecked(), p.amounts.kind.currentData())

    def _restore(self):
        saved, self.resume = self.resume, None
        self.filter.setCurrentIndex(saved.filter_index)
        if not saved.section:
            self.table.setCurrentIndex(self.model.index(-1, -1))
            self.overlay.setChecked(saved.overlay)
            return
        sid = saved.section[0]
        if self._section_key(sid) != saved.section:
            self.table.setCurrentIndex(self.model.index(-1, -1))
            self._message("이전 단면과 일치하지 않습니다. 원 도서를 다시 확인하세요.", True)
            return
        self._jump(sid)
        if not self.report:
            return
        row = self.by_id[sid]
        p = self.panel
        p.detail.setChecked(saved.detail)
        self.overlay.setChecked(saved.overlay)
        if not self.report:
            return
        if saved.overlay:
            p.amounts.kind.setCurrentIndex(p.amounts.kind.findData(saved.kind))
            if row["status"] != "hold":
                p.restore_line(saved.line, saved.offset)
        state = "단면 원판과 일치" if row["status"] == "same" else _STATES[row["status"]]
        flag = {"changed": " · 앞 구간 영향", "hold": " · 앞 구간 보류"}.get(row["interval_status"], "")
        full = " · 전체 목록으로 이동" if self.filter.currentIndex() != saved.filter_index else ""
        self._message(f'{row["label"]}   /   다시 검산   ·   {state}{flag}{full}\n{self.summary}',
                      self.report["status"] == "review")

    def _toggle_pick(self):
        p = self.panel
        self.tools.select(p.row)
        if self.job or not p.row or not self._validate_files():
            return
        sid = p.row["id"]
        picked = None
        if sid not in self.tools.picks and p.row["status"] != "hold":
            if not p.plot.trace or not p.plot.reading:
                self._message("비교할 선을 선택하고 횡거리 입력 후 Enter를 누르세요.", True)
                return
            picked = (p.plot.trace, p.plot.reading)
        self.tools.toggle(sid, picked)
        n = len(self.tools.picks)
        self.scope.setCurrentIndex(2 if n else 0)
        self._message(f"검토서에 담은 단면 {n}개   ·   다시 검산하면 담은 목록을 비웁니다.")

    def _recall(self, sid):
        self._jump(sid)
        picked = self.tools.picks.get(sid)
        if picked and self.panel.row and self.panel.row["id"] == sid:
            t, r = picked
            self.panel.restore_line((t.role, t.name), r.offset)
        if self.report:
            self._message(self.summary, self.report["status"] == "review")

    def _toggle_overlay(self, enabled):
        if enabled and not self._validate_files():
            return
        self.hint.setVisible(not enabled)
        self.location.setVisible(not enabled)
        mode = self.tabs.currentIndex()
        self.form.setRowVisible(2, bool(mode and not self.book and not enabled))
        self.form.setRowVisible(3, bool(mode and not enabled))
        self.form.setRowVisible(4, not enabled)
        self.tools.setVisible(enabled)
        self.panel.setVisible(enabled)
        self.save_review.setVisible(enabled)
        self.scope.setVisible(enabled)
        self.open_review.setVisible(enabled and bool(self.published))
        self.panel.title.setVisible(not self.selection)
        self.table.setMaximumHeight(132 if enabled else 16777215)
        if enabled:
            self._select(self.table.currentIndex())
            self.table.setFocus()
        else:
            self.panel.clear()

    def _jump(self, sid):
        if sid not in self.by_id or not self._validate_files():
            return
        if not any(r.get("id") == sid for r in self.model.rows):
            self.filter.setCurrentIndex(0)
        for index, row in enumerate(self.model.rows):
            if row.get("id") == sid:
                self.table.selectRow(index)
                self.table.setFocus()
                return

    def _refresh(self):
        self.tools.select(None)
        self.panel.clear()
        self.origin.hide()
        self.origin.clear()
        if self.book:
            self.back.setEnabled(False)
        self.reason.hide()
        self.reason.clear()
        mode = self.tabs.currentIndex()
        columns = _CHECKS if mode else _SECTIONS
        rows = []
        if self.report and self.filter.currentIndex() == 2:
            columns = {"issue": "검토 사항"}
            rows = [dict(issue=note) for note in self.report["issues"]]
        elif self.report:
            for row in self.report["rows" if mode else "sections"]:
                item = {key: row[key] if row[key] is not None else "미산정" for key in _SECTIONS}
                item["issue"] = row["issue"]
                if mode:
                    _check_row(row, item)
                    if "id" in row:
                        item.update(id=row["id"], station_m=row["station_m"], face=row["face"],
                                    held=row["status"] == "hold")
                    if row["status"] == "same" and row.get("interval_status") == "changed":
                        item["state"] = "구간 영향"
                else:
                    item["bbox"] = row["bbox"]
                if not self.filter.currentIndex() or item["issue"] or row.get("status", "same") != "same":
                    rows.append(item)
        self.model.reset(columns, rows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        if len(columns) > 1:
            header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            if mode:
                header.setSectionResizeMode(self.model.keys.index("state"), QHeaderView.ResizeToContents)
        self.zoom.setEnabled(not mode and bool(rows) and "bbox" in rows[0])
        if rows:
            first = next((i for i, row in enumerate(rows) if row["issue"]), 0) if mode else 0
            if self.book and self.target_id:
                first = next((i for i, r in enumerate(rows) if r.get("id") == self.target_id), None)
            if first is not None:
                self.table.selectRow(first)
            elif self.filter.currentIndex() == 1:
                self.reason.setPlainText("선택 단면이 목록에 없습니다. 편집할 측점을 선택하세요.")
                self.reason.show()
        if not self.zoom.isEnabled():
            self._preview()

    def _select(self, index):
        if not index.isValid():
            self.tools.select(None)
            self.panel.clear()
            if self.book:
                self.origin.hide()
                self.back.setEnabled(False)
            return
        row = self.model.rows[index.row()]
        if self.overlay.isChecked():
            sid = row.get("id")
            self.tools.select(self.by_id.get(sid))
            self.panel.load(self.by_id.get(sid), self.profiles.get(sid, ()),
                            self.by_id.get(self.previous.get(sid)), self.following.get(sid))
        if self.book and "id" in row:
            self.target_id = row["id"]
            self.back.setEnabled(not row["held"])
        if self.selection and "id" in row:
            source = self.selection.stations.get(row["id"])
            self.back.setEnabled(bool(source) and not row["held"])
            if source:
                page = Path(source["section_page"]).stem.removeprefix("sheet-")
                self.origin.setText(f'{source["sheet_label"]}    /    발췌 {row["id"]} · 횡단 {row["sheet"]:03d}'
                                    f'    →    원 단면 {source["sheet_id"]} · 횡단 {page}'
                                    + ("    /    편집 복귀 보류" if row["held"] else ""))
                self.origin.show()
        self.reason.setPlainText(row["issue"])
        self.reason.setVisible(bool(row["issue"]))
        if "sheet" in row and not self.tabs.currentIndex():
            with QSignalBlocker(self.page):
                self.page.setCurrentIndex(row["sheet"]-1)
        self._preview()

    def _choose_page(self, number):
        for index, row in enumerate(self.model.rows):
            if row.get("sheet") == number+1:
                self.table.selectRow(index)
                return
        self.table.setCurrentIndex(self.model.index(-1, -1))
        self.reason.hide()
        self.zoom.setChecked(False)
        self._preview()

    def _preview(self):
        if not self.folder or self.tabs.currentIndex():
            return
        page = self.page.currentIndex()+1
        crop = None
        index = self.table.currentIndex()
        if self.zoom.isEnabled() and self.zoom.isChecked() and index.isValid():
            from .sheet_drawing import PAGE_GAP
            from .sheet_template import dimensions
            width, height = dimensions(self.report["template"])
            left, bottom, right, top = self.model.rows[index.row()]["bbox"]
            # DXF는 장별 절대 mm, 그림은 장별 왼쪽 위가 원점이다.
            crop = ((left - (page-1)*(width+PAGE_GAP))/width, 1-top/height,
                    (right-left)/width, (top-bottom)/height)
        self.preview.load(self.folder / f"sheet-{page:03d}.png", crop)

    def _save_review(self):
        from .desktop import Job
        from .sheet_review_page import publish
        if self.job or self.profiles is None or not self._validate_files():
            return
        try:
            if self.book:
                self.book._active()
                if self.selection:
                    self.selection.verify(self.book.edition)
            files = {p: value or sha256(p) for p, value in self._input_files().items()}
        except (OSError, ValueError) as exc:
            self._message(str(exc), True)
            return
        sid = picked = None
        if self.scope.currentIndex() == 0:
            if not self.panel.row:
                self._message("검산표에서 출력할 단면을 선택하세요.", True)
                return
            sid = self.panel.row["id"]
            plot = self.panel.plot
            if not plot.trace and self.panel.row["status"] != "hold":
                self._message("비교할 선을 선택하세요.", True)
                return
            if plot.trace:
                if not plot.reading:
                    self._message("횡거리(m)를 입력하고 Enter를 누르세요.", True)
                    return
                picked = (plot.trace, plot.reading)
        sources = self.selection.stations if self.selection else {}
        picks = self.tools.picks.copy() if self.scope.currentIndex() == 2 else None
        if picks == {}:
            self._message("담기로 검토할 단면을 먼저 선택하세요.", True)
            return
        task = partial(publish, self.folder, self.report, self.profiles, sources, files,
                       sid=sid, picked=picked, picks=picks)
        self._busy(True)
        self.published = None
        self.open_review.hide()
        self._message("검토용 PDF와 단면별 PNG를 저장하고 있습니다.")
        self.job = Job(lambda _: task(), self)
        self.job.finished.connect(self._review_finished)
        self.job.start()

    def _review_finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if not self._validate_files():
            return
        if job.error:
            self._message(str(job.error), True)
            return
        self.published, count = job.result
        self.open_review.show()
        self.open_review.setToolTip(str(self.published))
        self._message(f"검토서 {count}장   ·   저장 폴더 안의 {self.published.name}   /   PDF 및 PNG")

    def _open_review(self):
        if self.published and self._validate_files():
            self._open("review.pdf", self.published)

    def _open(self, name, folder=None):
        if self.profiles is not None and not self._validate_files():
            return
        folder = folder or self.folder
        if not folder:
            return
        path = folder / name
        if (folder.is_symlink() or path.is_symlink() or not (path.is_file() if name else path.is_dir())
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute())))):
            self._message("결과 파일과 연결 프로그램을 확인하세요.", True)

    def _busy(self, busy):
        self.inputs.setEnabled(not busy)
        for control in (self.overlay, self.panel, self.scope, self.save_review, self.table):
            control.setEnabled(not busy)
        self.filter.setEnabled(not busy and bool(self.report))
        self.close_button.setEnabled(not busy)
        self.generate.setEnabled(not busy)
        self.progress.setVisible(busy)

    def start(self):
        from .desktop import Job
        if self.job:
            return
        mode = self.tabs.currentIndex()
        if mode:
            self._remember()
        self.results[mode] = None
        self._display()
        a, b = (self.manifest, self.drawing) if mode else (self.source, self.template)
        first = Path(a.text().strip())
        second = Path(b.text().strip()) if b.text().strip() else None
        output = Path(self.output.text().strip())
        if not first.is_file() or first.suffix.lower() != ".json":
            self._message(f"{a.accessibleName()} JSON 파일을 지정하세요.", True)
            return
        if (mode and not second) or (second and (not second.is_file() or
                                                  second.suffix.lower() != (".dxf" if mode else ".json"))):
            self._message(f"{b.accessibleName()} 파일을 확인하세요.", True)
            return
        if not self.output.text().strip() or (output.exists() and not output.is_dir()):
            self._message("결과 상위 폴더를 지정하세요.", True)
            return
        if mode and self.resume:
            try:
                if sha256(first) != self.resume.manifest:
                    self._message("발행 기록이 변경되었습니다. 원 도서와 발췌 폴더를 다시 여세요.", True)
                    return
            except OSError:
                self._message("작도 기록을 열 수 없습니다. 저장 후 다시 검산하세요.", True)
                return
        if self.book:
            try:
                self.book._active()
                if self.selection:
                    self.selection.verify(self.book.edition)
                    outside(output, self.original.parent)
                if not mode or first != self.original or sha256(first) != self.original_digest:
                    raise ValueError("현재 도서의 원본 검산 기록을 확인하세요.")
                outside(output, self.book.editor.saved_folder, self.book.folder)
            except (OSError, ValueError) as exc:
                self._message(str(exc), True)
                return
        self._busy(True)
        self._message("도면을 검산하고 있습니다." if mode else "도면과 미리보기를 만들고 있습니다.")
        self.job = Job(lambda _: _run(mode, first, second, output), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if job.error:
            hint = "    발췌 폴더와 그 안의 sheets.dxf에서 만든 사본을 확인하세요." if self.selection else ""
            self._message(str(job.error)+hint, True)
            return
        if self.selection and job.result[1]["manifest_sha256"] != self.original_digest:
            self._message("발췌 기록이 변경되었습니다. 원래 발췌 폴더를 다시 여세요.", True)
            return
        mode = self.tabs.currentIndex()
        if mode and self.resume:
            r = job.result[1]
            if (r["manifest_sha256"], r["manifest_id"]) != (self.resume.manifest, self.resume.drawing_id):
                self._message("발행 기록이 변경되었습니다. 원 도서를 다시 여세요.", True)
                return
        self.results[mode] = job.result
        self._display()
        if mode and self.resume and self.profiles is not None:
            self._restore()

    def done(self, result):
        if self.job:
            self._message("계산이 끝난 뒤 창을 닫을 수 있습니다.", True)
        else:
            super().done(result)


def launch(window):
    if getattr(window, "job", None):
        return
    dialog = SheetDialog(window)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
