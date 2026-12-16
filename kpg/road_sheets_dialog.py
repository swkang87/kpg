"""같은 도로 설계판에서 작성한 평면·종단·횡단을 측점별로 찾아본다."""
from pathlib import Path

from PySide6.QtCore import QRectF, QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLineEdit, QPlainTextEdit, QProgressBar,
                               QPushButton, QStackedWidget, QTabBar, QVBoxLayout)

from .design_road_dialog import _example
from .design_tools_dialog import _Results
from .desktop_widgets import button, label, panel, rule
from .imagery import ImageView
from .report import sha256
from .road_link import Edition, check_edition, match_index, outside
from .road_navigation import StationTable

_FILTERS = ("측점 대조", "이전 판과의 차이", "검토 사항")
_FOLDERS = ("plan", "profile", "sections")
_COLUMNS = (dict(sheet_label="측점", ground_z_m="지반고 (m)", design_z_m="계획고 (m)"),
            dict(sheet_label="측점", status="구분", reason="변경 사유"), dict(issue="검토 사항"))


def _run(*paths):
    from .road_sheets import run
    return run(*paths)


class _Drawing(ImageView):
    """원본 그림을 보존하고 화면에만 선택 표시를 겹친다."""

    def __init__(self):
        super().__init__()
        self.target = self.source = None
        self.highlights = True
        self.view_changed.connect(self._smooth)

    def display(self, image):
        self.source = self.target = None
        super().display(image)
        if image is not None and not image.isNull():
            self.source = image
            self._smooth()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._smooth()

    def _smooth(self):
        # 가는 선이 축소할 때 끊기지 않도록 한 화면의 화소 수에 맞춰 원본에서 다시 축소한다.
        if self.source is None:
            return
        width = self.source.width()
        desired = max(1, min(width, round(width*self.transform().m11()*self.devicePixelRatioF())))
        paper = self.scene().items()[0]
        if paper.pixmap().width() != desired:
            paper.setPixmap(QPixmap.fromImage(self.source.scaledToWidth(desired, Qt.SmoothTransformation)))
            paper.setScale(width/desired)

    def locate(self):
        if self.target:
            x, y, w, h = self.target
            zoom = max(1., .93/max(w, h)) if w and h else 3.5
            self.restore_view(dict(zoom=min(zoom, 100.), x=x+w/2, y=y+h/2))
            self._smooth()

    def drawForeground(self, painter, rect):
        if not self.highlights or not self.target:
            return
        x, y, w, h = self.target
        page = self.sceneRect()
        box = QRectF(x*page.width(), y*page.height(), w*page.width(), h*page.height())
        box = self.viewportTransform().mapRect(box)
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.Antialiasing)
        for color, size in (("#ffffff", 4.5), ("#e75a12", 2.5)):
            painter.setPen(QPen(QColor(color), size))
            if w and h:
                painter.drawRoundedRect(box, 3., 3.)
            else:
                painter.drawEllipse(box.center(), 10., 10.)
        painter.restore()


class RoadSheetsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.report = self.folder = None
        self.editor = self.return_index = self.target_station = self.edition = None
        self.setWindowTitle("KPG   |   도로 설계도서")
        self.resize(1190, 780)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        left, side = panel("left", margin=16)
        left.setMinimumWidth(335)
        self.inputs, body = panel("left", margin=0)
        side.addWidget(self.inputs)
        title = QHBoxLayout()
        title.addWidget(label("도로 설계도서", "hero"))
        title.addStretch()
        self.example = button("도로 예제", "file-document-outline", self._example)
        title.addWidget(self.example)
        self.resume = button("도서 열기", "", self.pick_book)
        self.resume.hide()
        title.addWidget(self.resume)
        self.change_book = button("당초·변경", "", self.open_changes, tooltip="공종별 설계변경 토공량 계산서 열기")
        title.addWidget(self.change_book)
        body.addLayout(title)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        body.addLayout(self.form)
        self.source = self._field("도로 설계", "설계 JSON 또는 history.json")
        self.output = self._field("저장 위치", "결과 상위 폴더", True)
        self.previous = self._field("이전 판", "선택 · road_sheets.json")
        self.template = self._field("평면·종단", "선택 · 도면 서식 JSON")
        self.section_template = self._field("횡단", "선택 · 횡단 서식 JSON")
        row = QHBoxLayout()
        self.advanced = button("서식 지정", "tune-variant", self._templates, "tab")
        self.advanced.setCheckable(True)
        self._templates()
        row.addWidget(self.advanced)
        self.generate = button("도면 일괄 작성", "play", self.start, "primary")
        row.addWidget(self.generate, 1)
        body.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        side.addWidget(self.progress)
        side.addWidget(rule())
        self.status = label("", "value")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        side.addWidget(self.status)
        self.filter = QComboBox()
        self.filter.setAccessibleName("표 종류")
        self.filter.addItems(_FILTERS)
        self.filter.currentIndexChanged.connect(self._refresh)
        scope = QHBoxLayout()
        scope.addWidget(self.filter, 1)
        self.compare = button("수량 대조", "", None, "tab")
        self.compare.toggled.connect(self.compare_mode)
        self.compare.setCheckable(True)
        scope.addWidget(self.compare)
        side.addLayout(scope)
        self.comparison = self.ledger_index = None
        self.table = StationTable()
        self.table.enter.connect(self._enter_row)
        self.model = _Results(self.table)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        from .road_workspace import PAPER
        self.table.setStyleSheet(PAPER)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.prefer_section = False
        self.table.selectionModel().currentRowChanged.connect(self._select)
        side.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(74)
        self.detail.setAccessibleName("선택한 행의 상세 정보")
        side.addWidget(self.detail)
        actions = QHBoxLayout()
        self.audit = button("횡단 검산", "", self.verify_copy)
        self.summary = button("비교표 저장", "", self.export_review)
        self.back = button("편집 복귀", "", self.return_to_editor)
        for action in (self.audit, self.summary, self.back):
            actions.addWidget(action)
            action.hide()
        side.addLayout(actions)
        box.addWidget(left, 1)

        right, main = panel("work", margin=16, gap=10)
        box.addWidget(right, 2)
        bar = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setDrawBase(False)
        self.tabs.setStyleSheet("QTabBar::tab {padding:9px 14px; background:#192229; color:#afc1cd;}"
                                "QTabBar::tab:selected {background:#234640; color:#77edda;"
                                "border-bottom:2px solid #58dfc8; font-weight:bold;}")
        for text in ("계획평면도", "종단면도", "횡단면도"):
            self.tabs.addTab(text)
        self.tabs.currentChanged.connect(self._pages)
        bar.addWidget(self.tabs)
        bar.addStretch()
        self.page = QComboBox()
        self.page.setAccessibleName("미리보기 도면 번호")
        self.page.setMinimumWidth(98)
        self.page.currentIndexChanged.connect(self._choose)
        bar.addWidget(self.page)
        self.extract = button("선택 출력", "", self.choose_sections, tooltip="원 도서에서 횡단면도를 골라 다시 배치합니다.")
        bar.addWidget(self.extract)
        self.preview = _Drawing()
        self.highlight = button("측점 표시", "", self._toggle, "tab", "선택 표시를 화면에만 겹쳐 봅니다.")
        self.highlight.setCheckable(True)
        self.highlight.setChecked(True)
        bar.addWidget(self.highlight)
        self.locate = button("", "crosshairs-gps", self.preview.locate, "tool", "선택한 측점 확대")
        bar.addWidget(self.locate)
        self.table.selectionModel().selectionChanged.connect(self._mark)
        self.preview.setToolTip("휠로 확대·축소하고 끌어서 이동합니다. 두 번 클릭하면 전체가 보입니다.")
        self.drawing_tools = [self.highlight, self.locate]
        for name, caption, action in (("magnify-minus-outline", "축소", lambda: self.preview.zoom(.8)),
                                      ("magnify-plus-outline", "확대", lambda: self.preview.zoom(1.25)),
                                      ("fit-to-screen-outline", "전체 보기", self.preview.fit)):
            tool = button("", name, action, "tool", caption)
            self.drawing_tools.append(tool)
            bar.addWidget(tool)
        main.addLayout(bar)
        self.viewer = QStackedWidget()
        welcome, info = panel("home", margin=34, gap=14)
        info.addStretch()
        info.addWidget(label("평면·종단·횡단을 한 번에 작성합니다.", "hero"))
        info.addWidget(label("1    도로 설계 파일이나 편집기에서 저장한 판을 선택하세요."))
        info.addWidget(label("2    저장 위치를 선택하고 도면 일괄 작성을 누르세요."))
        info.addWidget(label("3    측점을 고른 뒤 도면 종류를 바꿔 해당 장을 대조하세요."))
        info.addWidget(label("이전 판의 road_sheets.json을 함께 지정하면 변경 내역도 표시됩니다.", "muted"))
        info.addStretch()
        self.viewer.addWidget(welcome)
        self.viewer.addWidget(self.preview)
        main.addWidget(self.viewer, 1)
        self.location = label("", "muted")
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.location.setWordWrap(True)
        main.addWidget(self.location)
        footer = QHBoxLayout()
        self.files = {}
        for name, caption, icon in (("pdf", "PDF", "file-document-outline"), ("dxf", "DXF", "vector-polyline"),
                                    ("plan_world.dxf", "실좌표 평면 DXF", "map-outline"),
                                    ("stations.csv", "측점표", "table-large"),
                                    ("", "저장 폴더", "folder-open-outline")):
            self.files[name] = button(caption, icon, lambda checked=False, key=name: self._open(key))
            footer.addWidget(self.files[name])
        footer.addStretch()
        self.ledger = button("토적표 복귀", "", self.to_ledger)
        footer.addWidget(self.ledger)
        self.close_button = button("닫기", "", self.reject)
        footer.addWidget(self.close_button)
        main.addLayout(footer)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self._clear()

    def connect_editor(self, editor, *, sections=False):
        self.prefer_section = sections
        self.editor = editor
        self.target_station = editor.model.rows[editor.index]
        self.example.hide()
        self.resume.show()
        self.input_path = getattr(editor, "source_file", editor.saved_folder/"history.json")
        self.source.setText(str(self.input_path))
        self.form.setRowVisible(0, False)
        self.output.setText(str(editor.saved_folder.parent))
        self._check_history()
        self._message(f'{editor.saved_report["revision"]}   ·   {editor.station.text()}\n도면 일괄 작성을 누르세요.')
        last = editor.edition
        if last:
            try:
                data = last.read()
                if editor.saved_digest in (last.source, data.get("snapshot_sha256")):
                    self.display(last.path.parent, data)
                else:
                    self.previous.setText(str(last.path))
                    if "basis" in data:
                        self.template.setText(str(last.path.parent/"template.json"))
                        self.section_template.setText(str(last.path.parent/"sections/template.json"))
                    self._message(f'이전 도서 {data["revision"]}   /   현재 {editor.saved_report["revision"]}')
            except (OSError, ValueError) as exc:
                self._message(f"최근 도서 연결 보류. {exc} 새 도서를 작성할 수 있습니다.", True)

    def pick_book(self):
        folder = QFileDialog.getExistingDirectory(self, "발행 도서 폴더 선택", self.output.text())
        if folder:
            try:
                self.reopen(Path(folder))
            except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
                self._message(f"도서 연결 보류. {exc}", True)

    def reopen(self, folder):
        from .road_drawing_changes import _read, _index
        self._check_history()
        data = _read(folder/"road_sheets.json", reopen=True)
        _index(data)
        self._check_book(data)
        self.display(folder, data)

    def _check_book(self, data):
        check_edition(data, self.editor.saved_digest, self.editor.saved_report["revision"],
                      self.editor.state.project)
        if hasattr(self.editor, "verify_book"):
            self.editor.verify_book(data)

    def _check_history(self):
        source = self.input_path
        if hasattr(self.editor, "verify_source"):
            self.editor.verify_source()
        if Path(self.source.text()) != source or sha256(source) != self.editor.saved_digest:
            raise ValueError("편집기에서 저장한 이력이 달라졌습니다. 해당 설계를 다시 여세요.")

    def _active(self):
        self._check_history()
        if not self.report or not self.edition:
            raise ValueError("저장한 설계판으로 도서를 먼저 작성하세요.")
        data = self.edition.read()
        self._check_book(data)
        return data

    def _station(self):
        index = self.table.currentIndex()
        if index.isValid():
            row = self.model.rows[index.row()]
            station = self.by_id.get(row.get("sheet_id"))
            if station:
                return station
        raise ValueError("현재 판에 있는 측점 행을 선택하세요.")

    def to_ledger(self):
        try:
            self._active()
            self.ledger_index = match_index(self.editor.model.rows, self._station())
            self.accept()
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def compare_mode(self, checked):
        for widget in (*self.drawing_tools, self.summary):
            widget.setVisible(not checked)
        if not checked:
            self.viewer.setCurrentWidget(self.preview)
            self.compare.setText("수량 대조")
            self._mark()
            return
        try:
            self._active()
        except (ValueError, OSError) as exc:
            self.compare.setChecked(False)
            self._message(str(exc), True)
            return
        if not self.comparison:
            from .mass_compare_panel import MassComparison
            self.comparison = MassComparison(self)
            self.viewer.addWidget(self.comparison)
        self.tabs.setCurrentIndex(2)
        self.compare.setText("횡단도 보기")
        self.viewer.setCurrentWidget(self.comparison)
        self._load_comparison()

    def _load_comparison(self):
        if self.compare.isChecked() and self.comparison:
            idx = self.table.currentIndex()
            row = self.model.rows[idx.row()] if idx.isValid() else {}
            self.comparison.load(self.by_id.get(row.get("sheet_id")))

    def _enter_row(self):
        if self.editor and self.report and self.filter.currentIndex() != 2:
            self.return_to_editor()

    def return_to_editor(self):
        try:
            self._return_station(self._station())
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def _return_station(self, station):
        self._active()
        self.return_index = match_index(self.editor.model.rows, station)
        self.accept()

    def verify_copy(self):
        from .sheet_dialog import SheetDialog
        dialog = SheetDialog(self)
        try:
            self._active()
            dialog.connect_book(self, self._station())
            dialog.exec()
            if dialog.return_station:
                self._return_station(dialog.return_station)
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)
        finally:
            dialog.deleteLater()

    def choose_sections(self):
        from .mass_selection_dialog import SelectionDialog
        try:
            data = self._active()
            current = self._station()["sheet_id"]
            dialog = SelectionDialog(self, self.edition, data, current)
            try:
                dialog.exec()
                if dialog.return_station:
                    self._return_station(dialog.return_station)
            finally:
                dialog.deleteLater()
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def open_changes(self):
        from .mass_forms import CHANGE_FILE
        from .road_drawing_changes import _read
        try:
            data = self._active() if self.editor else _read(self.folder/"road_sheets.json", reopen=True)
            if data.get("comparison_file") != CHANGE_FILE:
                raise ValueError("이전 판을 지정해 공종별 도서를 작성하세요.")
            self._open(CHANGE_FILE)
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def export_review(self):
        from .road_review_page import publish
        try:
            data = self._active()
            index = match_index(self.editor.model.rows, self._station())
            if "basis" in data:
                from .mass_review_page import publish
            folder = publish(self.folder.parent, self.editor, index, data)
            self._message(f"한 장 비교표 PDF와 PNG 저장   {folder.name}")
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                self._message(str(folder))
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)

    def _templates(self):
        for n in (3, 4):
            self.form.setRowVisible(n, self.advanced.isChecked())

    def _field(self, title, hint, directory=False):
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setAccessibleName(title)
        field.setClearButtonEnabled(True)
        field.setPlaceholderText(hint)
        field.textChanged.connect(field.setToolTip)
        field.textChanged.connect(self._clear)

        def choose():
            path = (QFileDialog.getExistingDirectory(self, title, field.text()) if directory else
                    QFileDialog.getOpenFileName(self, title, field.text(), "JSON (*.json)")[0])
            if path:
                field.setText(path)

        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(button("", "folder-open-outline", choose, "tool", title + " 선택"))
        self.form.addRow(label(title), row)
        return field

    def _example(self):
        self.source.setText(str(_example().with_name("trial_road.json")))
        for field in (self.previous, self.template, self.section_template):
            field.clear()

    def _message(self, text, warning=False):
        self.status.setStyleSheet("color:#ffc58a" if warning else "color:#65e1ce")
        self.status.setText(text)

    def _clear(self):
        self.advanced.setText("서식 지정됨" if self.template.text() or self.section_template.text() else "서식 지정")
        self.display(None, None)
        self._message("도면은 실행마다 새 폴더에 저장됩니다.")

    def display(self, folder, report):
        self.compare.setChecked(False)
        if self.comparison:
            self.comparison.clear()
        mass = bool(self.editor and report and "basis" in report)
        self.compare.setVisible(mass and bool(report.get("previous_revision")))
        self.ledger.setVisible(mass)
        for action in (self.back, self.audit, self.summary):
            action.setVisible(bool(self.editor and report))
        self.extract.setVisible(bool(self.editor and report and "basis" in report))
        self.change_book.setVisible(bool(report and report.get("comparison_file")))
        self.folder, self.report = folder, report
        self.selected_sheet = None
        self.by_id = {row["sheet_id"]: row for row in report["stations"]} if report else {}
        self.positions = {key:i for i,key in enumerate(self.by_id)}
        if report and len(self.positions) != len(report["stations"]):
            raise ValueError("도서에 중복된 단면 번호가 있습니다.")
        self.viewer.setCurrentIndex(int(bool(report)))
        self.location.setText(str(folder) if report else "")
        self.preview.display(None)
        self.page.setEnabled(bool(report))
        self.filter.setEnabled(bool(report))
        for item in self.files.values():
            item.setEnabled(bool(report))
        with QSignalBlocker(self.filter):
            self.filter.setCurrentIndex(0)
        counts = [len(report[name]) for name in ("stations", "changes", "issues")] if report else []
        for n, name in enumerate(_FILTERS):
            self.filter.setItemText(n, f"{name}   ·   {counts[n]}건" if report else name)
        if report:
            from .terrain_link import notice
            warning = notice(report.get("terrain_review"))
            self._message(f'평면 {len(report["plan_pages"])}장   ·   종단 {len(report["profile_pages"])}장'
                          f'   ·   횡단 {len(report["section_pages"])}장\n검토 사항 {counts[2]}건   {warning}',
                          bool(counts[2] or warning))
        self._pages()
        self._refresh()
        if self.editor and report:
            try:
                self._check_history()
                self._check_book(report)
                index = match_index(report["stations"], self.target_station)
                self.edition = self.editor.edition = Edition.capture(folder, report)
                if "basis" in report or self.prefer_section:
                    self.tabs.setCurrentIndex(2)
                if "basis" in report:
                    with QSignalBlocker(self.template), QSignalBlocker(self.section_template):
                        self.template.setText(str(folder/"template.json"))
                        self.section_template.setText(str(folder/"sections/template.json"))
                self.table.selectRow(index)
                if "basis" in report or self.prefer_section:
                    self.preview.locate()
            except (OSError, ValueError) as exc:
                self._clear()
                self._message(str(exc), True)

    def _toggle(self, checked):
        self.preview.highlights = checked
        self.preview.viewport().update()

    def _mark(self):
        target = None
        rows = self.table.selectionModel().selectedRows()
        if rows and self.preview.source is not None:
            row = self.model.rows[rows[0].row()]
            if self.page.currentData() in self._matches(row):
                station = self.by_id[row["sheet_id"]]
                group = self.tabs.currentIndex()
                if group == 2:
                    if box := station.get("section_box"):
                        x, y, right, bottom = box
                        target = x, y, right-x, bottom-y
                else:
                    page = self.report[_FOLDERS[group]+"_pages"][self.page.currentIndex()]
                    for anchor in page.get("anchors", []):
                        if anchor["station"] == station["sheet_id"]:
                            target = (anchor["paper_x_mm"]/page["width_mm"],
                                      1-anchor["paper_y_mm"]/page["height_mm"], 0., 0.)
                            break
        self.preview.target = target
        self.preview.viewport().update()
        self.locate.setEnabled(bool(target))
        self.highlight.setEnabled(bool(target))

    def _refresh(self):
        n = self.filter.currentIndex()
        rows = []
        if self.report:
            if n == 0:
                rows = [dict(row, ground_z_m="미산정") if row["ground_z_m"] is None else row
                        for row in self.report["stations"]]
            elif n == 1:
                rows = self.report["changes"]
            else:
                rows = [dict(issue=text) for text in self.report["issues"]]
        self.files["stations.csv"].setText("변경표" if self._show_changes() else "측점표")
        self.model.reset(_COLUMNS[n], rows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        if n != 2:
            header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        if n == 1:
            header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.detail.hide()
        if rows:
            if self.editor and self.selected_sheet and n != 2:
                match = next((i for i, row in enumerate(rows) if row.get("sheet_id") == self.selected_sheet), None)
                if match is not None:
                    self.table.selectRow(match)
                else:
                    self.detail.setPlainText("선택 단면은 이 목록에 없습니다. 확인할 행을 선택하세요.")
                    self.detail.show()
            else:
                self.table.selectRow(0)
        elif n:
            message = ("이전 판을 지정하지 않았습니다." if n == 1 and not self.previous.text().strip()
                       else "표시할 항목이 없습니다.")
            self.detail.setPlainText(message)
            self.detail.show()
        self._mark()
        self._load_comparison()

    def _matches(self, row):
        station = self.by_id.get(row.get("sheet_id"))
        if not station:
            return []
        pages = (station["plan_pages"], station["profile_pages"], [station["section_page"]])
        return [Path(p).stem for p in pages[self.tabs.currentIndex()]]

    def _select(self, index):
        if not index.isValid():
            return
        row = self.model.rows[index.row()]
        if row.get("sheet_id") in self.by_id:
            self.selected_sheet = row["sheet_id"]
        text = row.get("issue") or ""
        if "reason" in row:
            changes = []
            for field, label in (("cut_m2", "절토"), ("fill_m2", "성토"),
                                 ("cut_m3", "구간 절토"), ("fill_m3", "구간 성토")):
                delta = row.get("delta_"+field)
                if delta is not None and abs(delta) >= 1e-6:
                    unit = "㎡" if field.endswith("m2") else "㎥"
                    changes.append(f"{label} {delta:+.3f} {unit}" if abs(delta) >= .001
                                   else f"{label} {delta:+.6f} {unit}")
            text = "\n".join(filter(None, (row["reason"], "    ".join(changes), row["pages"])))
        station = self.by_id.get(row.get("sheet_id"))
        if station and "ledger" in station:
            d = station["ledger"]
            parts = [text or f'{d["template"]}    채택 절토 {station["cut_m2"]:.3f} · 성토 {station["fill_m2"]:.3f} ㎡']
            if d["warnings"]:
                parts.append(" / ".join(d["warnings"]))
            delta = station.get("delta_cumulative_m3")
            if delta is not None:
                parts.append(f"환산 누계 증감 {delta:+.3f} ㎥")
            text = "\n".join(parts)
        self._load_comparison()
        self.detail.setPlainText(text)
        self.detail.setVisible(bool(text))
        matches = self._matches(row)
        if matches and self.page.currentData() not in matches:
            with QSignalBlocker(self.page):
                self.page.setCurrentIndex(self.page.findData(matches[0]))
            self._preview()

    def _pages(self):
        if self.tabs.currentIndex() != 2:
            self.compare.setChecked(False)
        with QSignalBlocker(self.page):
            self.page.clear()
            if not self.report:
                return
            group = self.tabs.currentIndex()
            pages = self.report[("plan_pages", "profile_pages", "section_pages")[group]]
            for i, page in enumerate(pages, 1):
                path = page if group == 2 else page["preview"]
                self.page.addItem(f"{i} / {len(pages)}장", Path(path).stem)
            index = self.table.currentIndex()
            if index.isValid() and (match := self._matches(self.model.rows[index.row()])):
                self.page.setCurrentIndex(self.page.findData(match[0]))
        self._preview()

    def _choose(self):
        for i, row in enumerate(self.model.rows):
            if self.page.currentData() in self._matches(row):
                self.table.selectRow(i)
                break
        else:
            self.table.setCurrentIndex(self.model.index(-1, -1))
            self.detail.hide()
        self._preview()

    def _preview(self):
        group = _FOLDERS[self.tabs.currentIndex()]
        path = self.folder / group / f"{self.page.currentData()}.png"
        image = None if path.is_symlink() or path.parent.is_symlink() else QImage(str(path))
        self.preview.display(image)
        self._mark()
        if not image or image.isNull():
            self._message("미리보기 파일을 확인하세요.", True)

    def _show_changes(self):
        return self.report and self.filter.currentIndex() == 1 and self.report.get("previous_sha256")

    def _open(self, key):
        if not self.folder:
            return
        if key == "stations.csv" and self._show_changes():
            key = "changes.csv"
        if key in ("pdf", "dxf"):
            group = _FOLDERS[self.tabs.currentIndex()]
            key = f"{group}/{'sheets' if group == 'sections' else group}.{key}"
        path = self.folder / key
        if (self.folder.is_symlink() or path.parent.is_symlink() or path.is_symlink()
                or not (path.is_file() if key else path.is_dir())
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute())))):
            self._message("결과 파일과 연결 프로그램을 확인하세요.", True)

    def _busy(self, busy):
        self.inputs.setEnabled(not busy)
        self.close_button.setEnabled(not busy)
        self.progress.setVisible(busy)

    def start(self):
        from .desktop import Job
        if self.job:
            return
        self._clear()
        fields = (self.source, self.output, self.template, self.previous, self.section_template)
        paths = [Path(f.text().strip()) if f.text().strip() else None for f in fields]
        for field, path in zip(fields, paths):
            if field is self.output:
                if not path or path.exists() and not path.is_dir():
                    self._message("저장 위치를 지정하세요.", True)
                    return
            elif (field is self.source or path) and (not path or path.suffix.lower() != ".json" or not path.is_file()):
                self._message(f"{field.accessibleName()} JSON 파일을 확인하세요.", True)
                return
        if self.editor:
            try:
                self._check_history()
                last = self.editor.edition
                outside(paths[1], self.editor.saved_folder, last.path.parent if last else None)
                if last and paths[3] == last.path:
                    last.read()
            except (OSError, ValueError) as exc:
                self._message(str(exc), True)
                return
        self._busy(True)
        self._message("세 종류의 도면을 작성하고 있습니다.")
        self.job = Job(lambda _: _run(*paths), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if job.error:
            self._message(str(job.error), True)
        else:
            self.display(*job.result)

    def done(self, result):
        if self.job:
            self._message("작업이 끝난 뒤 창을 닫을 수 있습니다.", True)
        else:
            super().done(result)


def launch(window):
    dialog = RoadSheetsDialog(window)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
