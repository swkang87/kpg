"""설계 입력, 그래프 선택과 토적표를 같은 계산판에 연결한다."""
from copy import deepcopy
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QHeaderView, QHBoxLayout,
                               QInputDialog, QLineEdit, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .design_backup import Backups
from .design_document import Document, State, rows_of
from .design_section import boundary_controls_width, with_edit
from .report import sha256
from .road_review import Review, read_fieldbook
from .design_road_dialog import _example
from .desktop_widgets import button, label, panel


class Quantities(QAbstractTableModel):
    """대량 측점에서도 보이는 행만 표시한다."""
    columns = ("절토 단면적\n(㎡)", "성토 단면적\n(㎡)", "구간 절토량\n(㎥)", "구간 성토량\n(㎥)")
    fields = ("cut_m2", "fill_m2", "cut_m3", "fill_m3")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.alerts = {}

    def update_rows(self, rows, warnings=()):
        self.alerts = {}
        for entry in warnings:
            self.alerts.setdefault(entry["index"], []).append(entry["message"])
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 5

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("측점 (m)", *self.columns)[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = index.column()
        messages = self.alerts.get(index.row())
        gap = col in (3, 4) and row.get("length_m") is not None and row[self.fields[col-1]] is None
        if role == Qt.ToolTipRole:
            if gap and not row["issue"]:
                return "구간 미산정 · 직전 단면과 현재 단면의 수량을 확인하세요."
            if messages:
                return "\n".join(messages)
            return row["issue"] or f'{row.get("block_id", row.get("template", ""))}   {row["station_m"]} m'
        if role == Qt.TextAlignmentRole:
            return Qt.AlignVCenter | (Qt.AlignRight if col else Qt.AlignLeft)
        if role == Qt.ForegroundRole and (gap or row["issue"] or messages):
            return QColor("#943d0a")
        if role == Qt.DisplayRole:
            if not col:
                face = {"before": " 전", "after": " 후", "single": ""}[row["face"]]
                return (row.get("block_id", "") + f' {row["station_m"]:.3f}'.rstrip("0").rstrip(".")+face).strip()
            value = row[self.fields[col-1]]
            if value is None:
                return "미산정" if gap or row["issue"] else ""
            return f"{value:,.2f}"


def _amount(value):
    return "미산정" if value is None else f"{value:,.2f} ㎥"


class DesignEditor(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KPG   |   도로·단지 설계 편집")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        size = self.screen().availableGeometry()
        self.resize(min(size.width()-24, 1320), min(size.height()-64, 894))
        self.doc = self.form = self.views = self.job = self.saved_folder = None
        self.record = self.selected_key = self.saved_report = None
        self.limits = self.saved_limits = {}
        self.warnings = []
        self.version = self.cursor = self.index = 0
        self.loading = self.invalid = self.pending = self.syncing = False
        self.history = []
        self.timer = QTimer(self, singleShot=True, interval=150)
        self.timer.timeout.connect(self._calculate)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 6)
        layout.setSpacing(5)

        bar = QHBoxLayout()
        bar.addWidget(label("설계 편집", "title"))
        self.name = label("", "muted")
        bar.addWidget(self.name, 1)
        self.open = button("설계 열기", "folder-open-outline", self.choose)
        self.demo = button("도로 예제", "", lambda: self.load(_example().with_name("road_edit.json")))
        self.site_demo = button("단지 예제", "", lambda: self.load(_example().with_name("site.json")))
        self.back = button("실행 취소", "undo", self.undo, tooltip="Ctrl+Z")
        self.forward = button("다시 실행", "redo", self.redo, tooltip="Ctrl+Y")
        self.history_button = button("판 이력", "history", self.show_history)
        self.ledger_button = button("엑셀 열기", "table-large", self.open_ledger,
                                    tooltip="현재 판으로 저장된 관보 표준 토적표")
        self.explore = button("저장 폴더", "folder-outline", self.browse)
        self.save = button("새 판 저장", "content-save-outline", self.save_as, "primary",
                           "Ctrl+S   설계, 변경 이력과 표준 토적표를 새 폴더에 저장")
        self.switchers = (self.open, self.demo, self.site_demo, self.history_button)
        for widget in (*self.switchers, self.back, self.forward, self.ledger_button, self.save):
            bar.addWidget(widget)
        layout.addLayout(bar)

        summary, top = panel("bottom", horizontal=True, margin=4, gap=10)
        self.scope = label("설계를 여세요.", "value")
        self.cut = label("", "reading")
        self.fill = label("", "reading")
        self.delta = label("", "muted")
        self.timing = label("", "muted")
        for w in (self.scope, self.cut, self.fill, self.delta):
            top.addWidget(w)
        top.addStretch()
        top.addWidget(self.timing)
        self.review_button = button("기준 검토", "clipboard-check-outline", self.review_geometry)
        self.warning_button = button("수량 검토", "alert-circle-outline", self.review_quantities)
        top.addWidget(self.warning_button)
        top.addWidget(self.review_button)
        layout.addWidget(summary)

        self.split = QSplitter(Qt.Horizontal)
        self.left = QSplitter(Qt.Vertical)
        self.left.addWidget(QWidget())
        quantities, body = panel("left", margin=6, gap=5)
        caption = QHBoxLayout()
        caption.addWidget(label("토적표", "title"))
        self.station = label("", "accent")
        caption.addWidget(self.station, 1)
        self.prev = button("", "chevron-left", lambda: self.select(self.index-1), "tool", "이전 횡단")
        self.next = button("", "chevron-right", lambda: self.select(self.index+1), "tool", "다음 횡단")
        self.profile_button = button("블록 종단", "chart-line", self.show_profile)
        caption.addWidget(self.profile_button)
        self.section_button = button("단면 편집", "pencil-outline", self.edit_section,
                                     tooltip="선택한 측점의 한 단면만 편집합니다.")
        self.ground_button = button("지반선 확인", "chart-line", self.review_ground)
        self.changes_button = button("증감", "", None, tooltip="선택 단면과 앞뒤 구간의 편집 전후 수량 비교")
        self.changes_button.setCheckable(True)
        caption.addWidget(self.changes_button)
        caption.addWidget(self.ground_button)
        caption.addWidget(self.section_button)
        caption.addWidget(self.prev)
        caption.addWidget(self.next)
        body.addLayout(caption)
        from .road_navigation import StationTable
        self.table = StationTable()
        self.table.enter.connect(self._open_section)
        self.model = Quantities(self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setMinimumHeight(85)
        self.table.selectionModel().currentRowChanged.connect(self._selected)
        body.addWidget(self.table, 1)
        self.impact = label()
        self.impact.setTextFormat(Qt.RichText)
        self.impact.setStyleSheet("background:#14272f; padding:3px 7px; font-size:12px; color:#d8e6ec;")
        self.impact.setAccessibleName("편집 전과 비교한 단면과 앞뒤 구간 증감")
        self.impact.hide()
        self.changes_button.toggled.connect(self.impact.setVisible)
        body.addWidget(self.impact)
        self.left.addWidget(quantities)
        self.left.setSizes([430, 255])
        self.split.addWidget(self.left)
        self.split.addWidget(QWidget())
        self.split.setSizes([465, 807])
        self.split.setStretchFactor(1, 1)
        for splitter in (self.split, self.left):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(8)
        layout.addWidget(self.split, 1)
        self.notice = label("", "muted")
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.notice)
        footer = QHBoxLayout()
        self.note = QLineEdit()
        self.note.setObjectName("fieldValue")
        self.note.setPlaceholderText("변경 사유 (선택)")
        self.note.setAccessibleName("변경 사유")
        self.note.setMaxLength(240)
        self.note.setMinimumWidth(150)
        self.note.setMaximumWidth(420)
        self.note.textChanged.connect(self._actions)
        footer.addWidget(self.note, 1)
        footer.addStretch(1)
        self.drawing = button("DXF 열기", "vector-polyline", self.open_drawing)
        self.outputs = button("이 판의 성과품 열기", "folder-open-outline", self.open_outputs,
                              tooltip="저장한 토적표와 종횡단 DXF를 함께 엽니다")
        self.book = button("도로 도서", "book-open-outline", self.open_book,
                           tooltip="이 판과 선택한 측점으로 평면·종단·횡단 도서 작성 및 검산")
        self.site_review = button("단지 수량 대조", "book-open-outline", self.compare_site)
        footer.addWidget(self.site_review)
        self.mass_button = button("토공량조정", "", self.open_mass,
                                  tooltip="현재 측점에서 공종별 토적표와 횡단도를 엽니다.")
        footer.addWidget(self.mass_button)
        footer.addWidget(self.book)
        footer.addWidget(self.outputs)
        footer.addWidget(self.drawing)
        footer.addWidget(self.explore)
        self.recover = button("자동 사본", "history", self._restore_copy)
        footer.addWidget(self.recover)
        layout.addLayout(footer)
        from .road_workspace import PAPER, RoadBar
        self.road_bar = RoadBar(self)
        layout.insertWidget(0, self.road_bar)
        self.table.setStyleSheet(PAPER)
        self.setStyleSheet("""
            QTableView { background:#172128; alternate-background-color:#1d2932; gridline-color:#31424e;
                selection-background-color:#17665f; selection-color:#ffffff; border:1px solid #374854; }
            QHeaderView::section { background:#2a3944; color:#c3d3dd; padding:4px; border:none; }
            QTabWidget::pane { border:1px solid #374854; }
            QTabBar::tab { padding:7px 11px; background:#293640; color:#b6c8d4; }
            QTabBar::tab:selected { color:#76edda; background:#214541; border-bottom:2px solid #56d9c4; }
            QSplitter::handle:hover { background:#3d6470; }
            QLabel#muted {font-size:13px;color:#d3e0e9;}
            QLabel#accent {font-size:14px;}
            QPushButton {padding:5px 8px; font-size:14px;}
            QLineEdit { background:#18242e; color:#f4f8f9; selection-background-color:#237a80; }
        """)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        for key, action in (("Ctrl+Z", self.back), ("Ctrl+Y", self.forward),
                            ("Ctrl+Shift+Z", self.forward), ("Ctrl+S", self.save), ("Ctrl+O", self.open)):
            QShortcut(QKeySequence(key), self, activated=action.click)
        self._actions()

    def _message(self, text, alert=False):
        self.notice.setToolTip(text)
        self.notice.setText(text)
        self.notice.setStyleSheet("color:#ffbf70;" if alert else "color:#b2c4cf;")

    def _actions(self):
        available = self.doc is not None and not self.loading
        ready = available and self.record is not None
        for button_ in self.switchers:
            button_.setEnabled(not self.job and not self.timer.isActive())
        self.back.setEnabled(available and (self.cursor > 0 or self.invalid))
        self.forward.setEnabled(available and not self.invalid and self.cursor+1 < len(self.history))
        self.save.setEnabled(ready and not self.job and not self.invalid)
        self.recover.setEnabled(available and not self.job and not self.timer.isActive() and not self.invalid)
        self.explore.setEnabled(bool(self.saved_folder) and not self.loading)
        self.note.setEnabled(available)
        self.profile_button.setVisible(bool(self.doc and self.doc.site))
        self.profile_button.setEnabled(bool(ready and not self.job and self.index >= 0 and self.model.rows))
        self.drawing.setEnabled(bool(ready and not self.job and self.saved_folder and not self._unsaved()))
        self.section_button.setVisible(bool(self.doc and not self.doc.site))
        self.section_button.setEnabled(bool(ready and not self.job and self.model.rows))
        self.warning_button.setEnabled(ready and not self.job)
        self.ground_button.setVisible(bool(available and not self.doc.site and
                                           getattr(self.doc.terrain, "mesh", None)))
        self.ground_button.setEnabled(bool(ready and self.model.rows and not self.job
                                           and not self.timer.isActive() and not self.invalid))
        self.ledger_button.setEnabled(bool(ready and not self.job and self.saved_report
                                           and self.saved_report["ledger"]["path"]
                                           and not self._unsaved()))
        self.outputs.setEnabled(self.ledger_button.isEnabled() and self.drawing.isEnabled())
        self.site_review.setVisible(bool(self.doc and self.doc.site))
        self.site_review.setEnabled(bool(ready and not self.job and not self.invalid
                                         and not self.timer.isActive() and self.model.rows))
        self.book.setVisible(bool(self.doc and not self.doc.site))
        self.book.setEnabled(self.drawing.isEnabled() and bool(self.model.rows) and not self.doc.site)
        self.mass_button.setVisible(bool(self.doc and not self.doc.site))
        self.mass_button.setEnabled(self.book.isEnabled() and self.index >= 0)
        self.split.setEnabled(not self.loading)
        self.table.setEnabled(ready)
        self.review_button.setVisible(self.doc is not None and not self.doc.site)
        self.review_button.setEnabled(bool(ready and not self.job and self.record.get("reviews")))
        self.prev.setEnabled(ready and self.index > 0)
        self.next.setEnabled(ready and self.index+1 < len(self.model.rows))
        if self.views:
            self.views.setEnabled(ready)
        self.road_bar.sync()

    @property
    def state(self):
        return self.history[self.cursor]

    def _unsaved(self):
        return self.invalid or self.state != self.saved or self.limits != self.saved_limits or bool(self.note.text().strip())

    def _open_section(self):
        if not self.doc or self.timer.isActive() or self.job or self.invalid:
            return
        if self.doc.site:
            self.compare_site()
        else:
            self.edit_section()

    def review_ground(self):
        from .ground_review_dialog import GroundDialog
        self._commit_focus()
        if self.ground_button.isEnabled():
            dialog = GroundDialog(self)
            dialog.exec()
            self.select(dialog.index)
            dialog.deleteLater()
            if dialog.open_book:
                self.open_book()

    def edit_section(self, checked=False, *, side_change=None):
        from .design_edit_dialogs import SectionDialog
        self._commit_focus()
        if not self.section_button.isEnabled() or self.doc.site:
            return
        dialog = SectionDialog(self, side_change)
        try:
            if dialog.exec() == QDialog.Accepted:
                self._change(dialog.updated)
        finally:
            dialog.deleteLater()

    def _alerts(self, record):
        self.warnings = self.doc.warnings(self.state, record, self.limits)
        n = len(self.warnings)
        self.warning_button.setText(f"수량 검토 · {n:,}건" if n else "수량 검토")
        self.warning_button.setStyleSheet("color:#ffbf70" if n else "")
        self.warning_button.setToolTip("경고값 설정과 단면별 검토 사유 확인")
        self.model.update_rows(rows_of(record), self.warnings)

    def review_quantities(self):
        from .design_edit_dialogs import QuantityDialog
        self._commit_focus()
        if not self.warning_button.isEnabled():
            return
        dialog = QuantityDialog(self)
        try:
            if dialog.exec() == QDialog.Accepted:
                self.limits = dialog.limits
                self._alerts(self.record)
                self.select(self.index if dialog.choice is None else dialog.choice)
                self._message(f"수량 검토 {len(self.warnings)}건. 새 판을 저장하면 경고 조건과 사유를 함께 기록합니다.",
                              bool(self.warnings))
        finally:
            dialog.deleteLater()

    def show_history(self):
        from .design_edit_dialogs import HistoryDialog
        self._commit_focus()
        if not self.history_button.isEnabled():
            return
        dialog = HistoryDialog(self)
        try:
            if dialog.exec() == QDialog.Accepted:
                self.load(dialog.path)
        finally:
            dialog.deleteLater()

    def open_ledger(self):
        self._commit_focus()
        if not self.ledger_button.isEnabled():
            return
        path = self.saved_folder / "output" / "ledger.xlsx"
        try:
            digest = self.saved_report["ledger"]["files"]["ledger.xlsx"]
            if path.is_symlink() or path.parent.is_symlink() or sha256(path) != digest:
                self._message("저장한 엑셀이 변경되었습니다. 저장 폴더를 확인하세요.", True)
                return
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self._message("엑셀 연결 프로그램을 확인하세요.", True)
        except (OSError, KeyError):
            self._message("저장한 엑셀 또는 파일 지문을 확인할 수 없습니다.", True)

    def show_profile(self):
        from .site_profile import show
        self._commit_focus()
        if self.profile_button.isEnabled():
            try:
                show(self)
            except (ValueError, OSError) as exc:
                self._message(str(exc), True)

    def _capture_history(self):
        try:
            self.saved_digest = sha256(self.saved_folder / "history.json")
            home = getattr(self.parent(), "design_home", None)
            if home:
                kind = "단지" if self.doc.site else "도로"
                home.remember(self.saved_folder, f'{self.state.project["name"]}   ·   {kind} 설계')
        except OSError:
            self.saved_digest = None

    def compare_site(self):
        self._commit_focus()
        if not self.site_review.isEnabled() or self.timer.isActive() or not self.doc.site:
            return
        from .site_review_dialog import SiteReviewDialog
        try:
            SiteReviewDialog(self).exec()
        except ValueError as exc:
            QMessageBox.warning(self, "단지 대조 보류", str(exc))

    def open_mass(self, *, command=None):
        from .design_road_dialog import RoadDialog
        from .road_link import same_section
        from .road_mass import from_history
        self._commit_focus()
        if not self.mass_button.isEnabled():
            return
        dialog = RoadDialog(self)
        dialog.from_editor = True
        dialog.earth_command = command
        try:
            if not self.mass_folder:
                prompt = QMessageBox(self)
                prompt.setWindowTitle("공종별 계산판 만들기")
                prompt.setText(
                    "같은 지형·노선과 단면으로 별도 계산판을 만듭니다. 원 설계판은 유지됩니다.\n"
                    "포장 총두께와 노상 0 m를 적용합니다. 토사절토 수동 면적은 소수 첫째 자리로 채택합니다.\n"
                    "선형 검토 이력은 원 설계판에서 확인하세요. 계속하시겠습니까?")
                create = prompt.addButton("계산판 만들기", QMessageBox.AcceptRole)
                prompt.addButton("취소", QMessageBox.RejectRole)
                prompt.exec()
                if prompt.clickedButton() != create:
                    return
                self.mass_folder = from_history(self.saved_folder, self.saved_digest)
            from .road_mass import reopen
            record = reopen(self.mass_folder)
            if record["input"]["alignment_id"] != self.state.project["alignment_id"]:
                raise ValueError("공종별 계산판의 노선이 변경되었습니다.")
            rows = record["sections"]
            current = rows[same_section(rows, self.model.rows[self.index])]
            dialog.resume_result(self.mass_folder, current, record)
            dialog.exec()
            if dialog.record and dialog.record.get("format") == record["format"]:
                if dialog.record["input"]["alignment_id"] != self.state.project["alignment_id"]:
                    raise ValueError("다른 노선으로 전환되어 원 측점을 유지합니다.")
                self.mass_folder = dialog.folder
                if dialog.selected:
                    self.select(same_section(self.model.rows, dialog.selected))
                totals = dialog.record["summaries"][0]
                self.scope.setText(f"원 설계판   ·   {len(self.model.rows):,}단면")
                self.delta.setText(f'공종판   절토 {totals["cut_m3"]:,.3f} ㎥   성토 {totals["fill_m3"]:,.3f} ㎥')
                self._message("원 설계판입니다. 공종판은 토공 메뉴 또는 최근 설계 과업에서 다시 엽니다.")
        except (ValueError, OSError, TypeError, KeyError, ArithmeticError) as exc:
            self._message(f"토공량조정 연결 보류   {exc}", True)
        finally:
            dialog.deleteLater()

    def open_book(self, *, sections=False):
        from .road_sheets_dialog import RoadSheetsDialog
        self._commit_focus()
        if not self.book.isEnabled():
            return
        dialog = RoadSheetsDialog(self)
        try:
            dialog.connect_editor(self, sections=sections)
            dialog.exec()
            if dialog.return_index is not None:
                self.select(dialog.return_index)
                self._message("도서에서 선택한 단면으로 돌아왔습니다. 검산 사본은 설계에 반영하지 않았습니다.")
        except (ValueError, OSError) as exc:
            self._message(str(exc), True)
        finally:
            dialog.deleteLater()

    def open_outputs(self):
        from .design_history import deliverables
        self._commit_focus()
        if not self.outputs.isEnabled():
            return
        try:
            paths = deliverables(self.saved_folder, self.doc.site)
        except (ValueError, OSError) as exc:
            self._message(f"저장한 판의 성과품을 확인하세요. {exc}", True)
            return
        failed = [p.name for p in paths if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))]
        if failed:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved_folder / "output")))
            self._message("연결 프로그램 확인   " + ", ".join(failed)
                          + ("   결과 폴더를 열었습니다." if opened else "   저장 폴더의 output을 확인하세요."), True)
        else:
            self._message("열기 요청   " + "   /   ".join(p.name for p in paths))

    def open_drawing(self):
        self._commit_focus()
        if not self.drawing.isEnabled():
            return
        path = self.saved_folder/"output"/("site.dxf" if self.doc.site else "road.dxf")
        if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self._message("DXF 파일과 CAD 연결 프로그램을 확인하세요.", True)

    def review_geometry(self):
        from .design_review_dialog import ReviewDialog
        self._commit_focus()
        if not self.review_button.isEnabled():
            return
        dialog = ReviewDialog(self)
        try:
            if dialog.exec() == QDialog.Accepted:
                self._change(dialog.updated)
        finally:
            dialog.deleteLater()

    def _commit_focus(self):
        field = QApplication.focusWidget()
        if self.form and field and self.form.isAncestorOf(field):
            field.clearFocus()

    def _discard(self):
        self._commit_focus()
        if self.doc is None or not self._unsaved():
            return True
        return QMessageBox.question(self, "저장하지 않은 변경",
                                    "현재 창에서 저장하지 않은 변경을 버리시겠습니까? 이미 만든 자동 사본은 유지됩니다.",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def choose(self):
        path = QFileDialog.getOpenFileName(self, "설계 입력 또는 저장한 판", "", "설계 입력 및 이력 (*.json)")[0]
        if path:
            self.load(path)

    def _start(self, kind, task):
        from .desktop import Job
        self.job = Job(task, self)
        self.job_key = kind, self.version
        self.job.finished.connect(self._finished)
        self._actions()
        self.job.start()

    def load(self, path, *, background=None):
        if Path(path).suffix.lower() == ".nrp":
            from .design_history import NRP_NOTICE
            self._message(NRP_NOTICE, alert=True)
            return
        if self.job or not self._discard():
            return
        self.timer.stop()
        self.loading = True
        self._message("지형과 설계 조건을 확인하고 있습니다.")
        path = Path(path)
        if path.name == "history.json":
            from .design_history import restore_history
            self._start("history", lambda job: (path.absolute().parent, restore_history(path)))
        else:
            def load_document(job):
                document = Document(path)
                if background:
                    source, digest = background
                    if sha256(source) != digest:
                        raise ValueError("현황도 사본이 달라졌습니다. 계획을 다시 확인하세요.")
                    document.background = source
                    document.tracked[source] = digest
                return document
            self._start("open", load_document)

    def _mount(self, document, restored=None):
        self.ground_inputs = None
        self.quick_start = self.quick_output = None
        self.changes_button.setVisible(not document.site)
        self.changes_button.setChecked(False)
        self.edition = self.saved_digest = None
        self.mass_folder = None
        self.note.setPlaceholderText("변경 사유 (선택)")
        if document.site:
            from .design_site_widgets import SiteForms, SiteViews

            form, views = SiteForms(), SiteViews()
            views.set_comparison(document.baseline, document.initial.project)
            form.blockSelected.connect(self._block)
            views.vertexMoved.connect(self._vertex)
        else:
            from .design_forms import RoadForms
            from .design_views import DesignViews

            form, views = RoadForms(), DesignViews()
            from .section_cad import SectionCad
            views.cad = SectionCad(self.road_bar, views)
            from .road_workspace import PAPER
            form.ground.connect_editor(self)
            form.currentChanged.connect(self.road_bar.tab_changed)
            for group in (form.ips, form.profile, form.changes, form.overrides):
                group.table.setStyleSheet(PAPER)
                group.table.verticalHeader().setDefaultSectionSize(31)
            views.set_comparison(document.baseline, getattr(document, "overlay_reference", ()),
                                 document.initial.project.get("profile"))
            views.ipMoved.connect(self._ip)
            views.profileMoved.connect(self._vpi)
            views.widthMoved.connect(self._width)
            views.referenceRequested.connect(self.attach_reference)
        for item in form.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.left.replaceWidget(0, form).deleteLater()
        self.split.replaceWidget(1, views).deleteLater()
        self.form, self.views, self.doc = form, views, document
        self.prev.setVisible(document.site)
        self.next.setVisible(document.site)
        self.left.setSizes([465, 238] if document.site else [322, 230])
        self.split.setSizes([467, 803])
        self.history = [document.initial]
        self.cursor, self.invalid = 0, False
        self.saved_folder = self.saved_report = None
        self.limits = self.saved_limits = {}
        record = document.baseline
        if restored:
            self.saved_folder, (_, state, record, limits, self.saved_report) = restored
            self._capture_history()
            self.limits = self.saved_limits = limits
            self._remember(state)
        self.saved = self.state
        self.note.clear()
        self.name.setText(document.initial.project["name"][:24])
        self.setWindowTitle(f"KPG   |   {document.initial.project['name'][:48]}   |   "
                            + ("단지 설계" if document.site else "도로 설계"))
        self.name.setToolTip(str(document.source))
        self.name.setMinimumWidth(0)
        self._set_form()
        if not document.site and self.state.alignment is None:
            form.setCurrentWidget(form.ground)
        form.edited.connect(self._edited)
        views.stationSelected.connect(self.select)
        self.selected_key = None
        if restored:
            from .site_review_dialog import recalled
            self.selected_key = recalled(self.saved_digest, rows_of(record))
        self._display(record, follow=True)
        if restored:
            self._message(f"저장한 판 {self.saved_report['revision']} 복원 완료. 원본과 현재 수량을 다시 계산했습니다.",
                          not record["quantity_complete"])
        self.copies = Backups(document)
        self._copy_status()

    def _set_form(self):
        s = self.state
        if self.doc.site:
            self.form.set_data(s.project)
        else:
            self.form.set_data(s.project, s.alignment)

    def _clear(self):
        self.record = None
        self.warnings = []
        self.warning_button.setText("수량 검토")
        self.warning_button.setStyleSheet("")
        self.scope.setText("편집 중")
        self.impact.clear()
        self.station.clear()
        for item in (self.cut, self.fill, self.timing, self.delta):
            item.clear()
        self.model.update_rows([])
        if not self.doc.site:
            self.form.ground.fill([], self.state.project)
        self.views.clear()
        self._actions()

    def _edited(self):
        if self.loading:
            return
        try:
            if self.doc.site:
                new = State(self.form.values())
            else:
                new = State(*self.form.values())
        except (ValueError, TypeError, OverflowError) as exc:
            self.version += 1
            self.timer.stop()
            self.pending, self.invalid = False, True
            self._clear()
            self._message(str(exc), True)
            return
        self._change(new, from_form=True)

    def _change(self, state, *, from_form=False):
        if state == self.state and not self.invalid:
            return
        self._remember(state)
        self._queue(from_form)

    def _remember(self, state):
        if state != self.state:
            self.history = (self.history[:self.cursor+1] + [state])[-101:]
            self.cursor = len(self.history)-1

    def _queue(self, from_form=False):
        self.follow = not from_form
        self.version += 1
        self.invalid = False
        self.pending = False
        self.timer.start()
        self._clear()
        if not from_form:
            self._set_form()
        self._message("변경한 설계로 다시 계산하고 있습니다.")

    def undo(self):
        if not self.invalid:
            if self.cursor == 0:
                return
            self.cursor -= 1
        self._queue()

    def redo(self):
        if self.cursor+1 < len(self.history):
            self.cursor += 1
            self._queue()

    def _calculate(self):
        if self.job:
            self.pending = True
            return
        self.pending = False
        state = self.state
        self.started = perf_counter()
        self._start("preview", lambda job: self._with_copy(job, state))

    def _with_copy(self, job, state, parent=None, **options):
        """작업 스레드에서 계산 성공 직후와 새 판 저장 직전에 사본을 확보한다."""
        record = self.doc.preview(state) if parent is None else None
        if state != self.saved:
            try:
                self.copies.store(state)
                job.copy_error = ""
            except (OSError, ValueError, TypeError, RuntimeError, OverflowError) as exc:
                job.copy_error = str(exc) or "사본을 기록하지 못했습니다."
        return record if parent is None else self.doc.save(state, parent, **options)

    def _copy_status(self, error=""):
        try:
            count = len(self.copies.entries())
            tip = f"최근 설계 사본을 선택해 복원합니다.\n{self.copies.folder}"
        except (OSError, ValueError, RuntimeError) as exc:
            error = str(exc) or "보관 폴더를 확인하지 못했습니다."
        self.copy_error = error
        self.recover.setText("자동 사본 오류" if error else f"자동 사본  {count}")
        self.recover.setToolTip(error or tip)
        self.recover.setStyleSheet("color:#ffbf70;" if error else "")

    def _pick_copy(self):
        entries = self.copies.entries()
        if not entries:
            if self.copy_error:
                self._message(self.copy_error, True)
            else:
                self._copy_status()
                self._message("이 원본의 자동 사본이 없습니다. 편집 후 계산이 끝나면 사본을 만듭니다.")
            return None
        dialog = QInputDialog(self)
        dialog.setWindowTitle("자동 사본 복원")
        dialog.setLabelText("현재 원본과 참조 파일을 검증한 뒤 편집기에 불러옵니다.\n"
                            "실행 취소로 돌아갈 수 있습니다. 원본은 바뀌지 않습니다.")
        options = [f"{i}.  {Backups.label(p)}" for i, p in enumerate(entries, 1)]
        dialog.setComboBoxItems(options)
        dialog.setComboBoxEditable(False)
        dialog.setOkButtonText("선택한 사본 복원")
        dialog.setCancelButtonText("취소")
        try:
            if dialog.exec():
                return entries[options.index(dialog.textValue())]
        finally:
            dialog.deleteLater()

    def _restore_copy(self):
        self._commit_focus()
        if not self.recover.isEnabled():
            return
        try:
            path = self._pick_copy()
        except (OSError, ValueError, RuntimeError) as exc:
            self._message(f"자동 사본 목록을 확인하지 못했습니다. {exc}", True)
            return
        if path:
            self.loading = True
            self._message("자동 사본과 원본을 확인하고 다시 계산하고 있습니다.")
            self._start("restore", lambda job: self.copies.restore(path))

    def _finished(self):
        kind, version = self.job_key
        job, self.job = self.job, None
        job.deleteLater()
        self.loading = False
        if version == self.version:
            if hasattr(job, "copy_error"):
                self._copy_status(job.copy_error)
            if job.error:
                if kind == "preview":
                    self.scope.setText("계산 보류")
                self._message(str(job.error), True)
            elif kind == "open":
                self._mount(job.result)
            elif kind == "history":
                self._mount(job.result[1][0], job.result)
                self.quick_output = self.saved_folder.parent
            elif kind == "restore":
                state, record = job.result
                self._remember(state)
                self._set_form()
                self._display(record, follow=True)
                self._message("자동 사본 복원 완료. " + self.notice.text(), not record["quantity_complete"])
            elif kind == "preview":
                self._display(job.result, follow=self.follow)
                self.timing.setText(f"계산  {(perf_counter()-self.started)*1000:,.0f} ms")
            else:
                self.saved_folder, report = job.result
                self.mass_folder = None
                self.saved = self.state
                self.saved_limits = self.limits
                self.saved_report = report
                self._capture_history()
                self.note.clear()
                if self.index >= 0:
                    from .site_review_dialog import remember
                    remember(self.saved_digest, self.model.rows[self.index])
                result = report["ledger"]
                info = result.get("reason") or f"표준 토적표 생성 · 검토 사항 {result['issue_count']}건"
                self._message(f"새 판 저장 완료   {info}", result["status"] == "review")
                self._copy_status(self.copy_error)
        if self.pending and not self.timer.isActive():
            self._calculate()
        self._actions()

    def _display(self, record, *, follow):
        rows = rows_of(record)
        self.record = record
        self._alerts(record)
        name = f"단지  {len(record['summaries'])}블록" if self.doc.site else "도로"
        self.scope.setText(f"{name}   ·   {len(rows):,}단면")
        self.cut.setText("절토  "+_amount(record["cut_m3"]))
        self.fill.setText("성토  "+_amount(record["fill_m3"]))
        self.timing.clear()
        base = self.doc.baseline
        if record["quantity_complete"] and base["quantity_complete"]:
            a = record["cut_m3"]-base["cut_m3"]
            b = record["fill_m3"]-base["fill_m3"]
            self.delta.setText(f"열었을 때보다   절토 {a:+,.2f} ㎥   성토 {b:+,.2f} ㎥")
        else:
            self.delta.setText("전체 수량 비교 보류")
        if self.selected_key is None:
            first = rows[0].get("block_id") if rows else None
            related = [i for i, row in enumerate(rows) if row.get("block_id") == first]
            index = related[len(related)//2] if related else -1
        else:
            block, station, face = self.selected_key
            index = min(range(len(rows)), key=lambda i: (
                rows[i].get("block_id") != block, abs(rows[i]["station_m"]-station),
                rows[i]["face"] != face), default=-1)
        if self.doc.site:
            self.views.set_data(record, self.state.project, index)
            note = "경계 꼭짓점을 끌어 블록을 조정하세요. 기선에 수직인 횡단에서 사면을 계산합니다."
            if self.selected_key and index >= 0:
                selected = rows[index]
                if self.selected_key != (selected["block_id"], selected["station_m"], selected["face"]):
                    note = "선택했던 측선이 없어 가까운 단면을 표시합니다. 비교 기준은 바뀌지 않습니다."
        else:
            self.review = Review(self.doc.baseline, record)
            self.form.ground.fill(rows, self.state.project)
            self.views.set_data(record, self.state.alignment, self.state.project, index)
            note = "반폭 절점을 끌면 현재 측점만 바뀝니다. 여러 측점의 공통 치수는 구간 표준에서 수정하세요."
            if boundary_controls_width(self.state.project):
                note = "포장 폭은 경계 DXF에서 읽습니다. 설계 폭을 바꾸려면 경계 파일을 수정하고 다시 여세요."
            checks = record.get("reviews", [])
            stale = sum(bool(r.get("stale")) for r in checks)
            unreviewed = sum(r["status"] == "미검토" for r in checks)
            self.review_button.setText(f"기준 검토 · 재검토 필요 {stale}" if stale else
                                       f"기준 검토 · 미검토 {unreviewed}" if unreviewed else "기준 검토")
            self.review_button.setToolTip(f"설계기준 검토 {len(checks)}건   ·   항목별 조건과 예외 이력 열기"
                                          if checks else "검토할 평면·종단 곡선이 없습니다.")
            self.review_button.setStyleSheet("color: #ffc58a;" if stale else "")
            if self.state.project.get("ground_levels"):
                note = "직접 입력 지반고가 있습니다. 원지형과 대조하세요. " + note
            if any(f["role"] in ("drawing", "trial") for f in self.state.project.get("ground_features", [])):
                note = "도면 또는 시험 표고가 포함된 조건부 수량입니다. 독립 검증에서 제외하세요. " + note
        self.select(index, follow=follow)
        QTimer.singleShot(0, self._reveal)
        issues = [r for r in rows if r["issue"]]
        if issues:
            note = f'{len(issues)}개 단면 미산정   ·   {issues[0]["station_m"]:.3f} m   {issues[0]["issue"]}'
        self._message(note, not record["quantity_complete"])

    def _reveal(self):
        if self.table.currentIndex().isValid():
            self.table.scrollTo(self.table.currentIndex(), QAbstractItemView.PositionAtCenter)

    def _selected(self, current, previous):
        if current.isValid() and not self.syncing:
            self.select(current.row())

    def select(self, index, *, follow=True):
        if not 0 <= index < len(self.model.rows):
            return
        row = self.model.rows[index]
        self.index = index
        self.selected_key = row.get("block_id"), row["station_m"], row["face"]
        self.views.select(index)
        if self.saved_folder and not self._unsaved():
            from .site_review_dialog import remember
            remember(self.saved_digest, row)
        if not self.doc.site:
            self._impact(index)
        if follow:
            self.form.select(row)
        if self.table.currentIndex().row() != index:
            self.syncing = True
            self.table.selectRow(index)
            self.syncing = False
            self.table.scrollTo(self.model.index(index, 0))
        text = self.model.data(self.model.index(index, 0))
        self.station.setText(f"{text} m   {row.get('template', '')}" + (" · 개별" if row.get("section_edit") else ""))
        self.section_button.setText("개별 편집" if row.get("section_edit") else "단면 편집")
        self.station.setToolTip(row["issue"] or self.station.text())
        self.section_button.setToolTip("현재 측점만 변경합니다. 반폭 절점을 끌어도 구간 표준은 유지합니다.")
        self._actions()

    def _impact(self, index):
        rows = []
        hints = []
        for change in self.review.changes(index):
            cut, fill = change.display()
            if change.reason:
                cut, fill = change.reason, ""
            rows.append(f'<tr><td>{change.label}</td><td align="right">{cut}</td>'
                        f'<td align="right">{fill}</td></tr>')
            hints.append(change.label + "   " + (change.reason or "   /   ".join(
                f"{a:.4f} → {b:.4f}" if None not in (a, b) else "미산정"
                for a, b in zip(change.old, change.new))))
        self.impact.setText('<table width="100%" cellspacing="0" cellpadding="0">'
                            '<tr style="color:#67decc"><td>편집 전 대비 · 구간 ㎥</td><td align="right">절토 증감</td>'
                            '<td align="right">성토 증감</td></tr>' + "".join(rows) + '</table>')
        self.impact.setToolTip("선택 단면은 ㎡, 앞뒤 구간과 합계는 ㎥입니다.\n절토 / 성토\n" + "\n".join(hints))

    def attach_reference(self):
        self._commit_focus()
        if not self.section_button.isEnabled() or self.doc.site:
            return
        path = QFileDialog.getOpenFileName(self, "검토용 기준 횡단 야장", "", "야장 CSV (*.csv)")[0]
        if not path:
            return
        p = self.state.project
        answer = QMessageBox.question(
            self, "기준 야장 확인",
            f"노선 {p['alignment_id']}   |   {p['horizontal_crs']}   |   {p['vertical_datum']}\n"
            "좌표계, 표고 기준, 기점과 측선 방향이 모두 일치합니까?\n"
            "이번 화면에서만 비교합니다. 설계와 수량은 바뀌지 않습니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        try:
            ref = read_fieldbook(Path(path), p["alignment_id"], self.model.rows,
                                 confirmed=answer == QMessageBox.Yes)
        except (ValueError, OSError) as exc:
            self._message(f"기준 야장 연결 보류. {exc}", True)
            return
        self.views.set_comparison(self.doc.baseline, ref, self.doc.initial.project["profile"])
        self.views.overlay_mode.setCurrentIndex(self.views.overlay_mode.findData("reference"))
        self._message(f"비교 전용 야장   {Path(path).name}   ·   종단의 토공고는 포장 아래 기준입니다.")

    def _block(self, name):
        station = self.selected_key[1] if self.selected_key else 0
        self.selected_key = name, station, "single"
        indices = [i for i, row in enumerate(self.model.rows) if row.get("block_id") == name]
        if indices:
            self.select(min(indices, key=lambda i: abs(self.model.rows[i]["station_m"]-station)))

    def _ip(self, index, e, n):
        if self.state.alignment is not None:
            new = deepcopy(self.state)
            new.alignment["ips"][index].update(e_m=e, n_m=n)
            self._change(new)

    def _vpi(self, index, z):
        new = deepcopy(self.state)
        new.project["profile"][index]["elevation_m"] = z
        self._change(new)

    def _width(self, side, width):
        if self.record is not None and not boundary_controls_width(self.state.project):
            row = self.model.rows[self.index]
            values = {**row.get("section_edit", {}), side + "_width_m": round(width, 3)}
            try:
                self._change(with_edit(self.state, row, values))
            except ValueError as exc:
                self._message(str(exc), True)

    def _vertex(self, name, index, e, n):
        new = deepcopy(self.state)
        block = next(b for b in new.project["blocks"] if b["id"] == name)
        boundary = block["boundary"]
        if boundary[0] == boundary[-1] and index in (0, len(boundary)-1):
            boundary[0] = boundary[-1] = [e, n]
        else:
            boundary[index] = [e, n]
        self._change(new)

    def save_as(self):
        self._commit_focus()
        if not self.save.isEnabled():
            self._message("입력값을 확인한 후 계산이 끝나면 다시 저장하세요.", True)
            return
        folder = self.quick_output or QFileDialog.getExistingDirectory(self, "새 판을 저장할 상위 폴더")
        if folder:
            self.save_to(Path(folder))

    def save_to(self, parent):
        if not self.save.isEnabled():
            return
        self.loading = True
        state = self.state
        self._message("입력 사본을 다시 계산해 화면과 대조하고 있습니다.")
        limits, note = self.limits, self.note.text()
        self._start("save", lambda job: self._with_copy(job, state, parent, limits=limits, note=note,
                                                       work_start=self.quick_start))

    def browse(self):
        if self.saved_folder and (not self.saved_folder.is_dir()
                                  or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved_folder)))):
            self._message("저장 폴더를 열 수 없습니다.", True)

    def done(self, result):
        if self.job:
            self._message("계산을 마친 뒤 창을 닫을 수 있습니다.")
        elif self._discard():
            self.timer.stop()
            super().done(result)


def launch(window):
    if getattr(window, "job", None):
        return None
    dialog = DesignEditor(window)
    try:
        dialog.exec()
        return dialog.saved_folder
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
