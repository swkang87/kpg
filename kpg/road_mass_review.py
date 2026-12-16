"""공종별 계산 사본과 도서를 측점·직전·직후 단위로 함께 검토한다."""
import re
from types import SimpleNamespace

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView,
                               QTableView, QVBoxLayout, QWidget)

from designcore.project import parse_json
from designcore.revisions import fingerprint
from . import design_road
from .design_tools_dialog import _Results
from .desktop_widgets import button, label
from .mass_drawings import revision, local_digest
from .mass_review_page import legend, material_rows
from .report import sha256
from .road_drawing_changes import _pages
from .road_link import match_index, outside, check_edition
from .road_navigation import StationField, StationTable, remember
from .road_review_page import _Page


def _matches(row, tokens):
    for part in tokens:
        if re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?m?", part):
            if float(part.rstrip("m").replace(",", "")) != row["station_m"]:
                return False
        elif part not in row["terms"]:
            return False
    return True


class _Chart(QWidget):
    lines = ()

    def paintEvent(self, event):
        if self.lines:
            with QPainter(self) as painter:
                _Page(painter, 330).chart(33, "횡거리 · 표고  m", self.lines, 0.)


def _table(parent, table_type=QTableView):
    table = table_type(parent)
    table.setModel(_Results(table))
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setStyleSheet("QTableView {background:#17232d; alternate-background-color:#1c2c37;"
                        "color:#e2edf2; gridline-color:#334450; selection-background-color:#12665e;}"
                        "QHeaderView::section {background:#283c49; color:#cce2ed; padding:7px; border:0;}")
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    return table


class MassReview(QDialog):
    def __init__(self, parent, folder, result, station=None, edition=None, query=""):
        super().__init__(parent)
        self.setWindowTitle("공종별 토적표   |   도서와 단면 검토")
        self.resize(1210, 720)
        self.saved_folder, self.record = folder, result
        self.source_file = folder/"input/project.json"
        self.saved_digest = sha256(self.source_file)
        project = result["input"]
        self.state = SimpleNamespace(project=project)
        self.verify_source()
        self.edition, self.book, self.saved = edition, None, None
        self.index = 0
        self.saved_report = dict(revision=revision(project, result["sections"]))
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 16, 20, 16)
        head = QHBoxLayout()
        head.addWidget(label("공종별 토적표", "hero"))
        head.addWidget(label(project["name"]+"    /    "+self.saved_report["revision"], "muted"))
        head.addStretch()
        self.forms = button("토공량 계산서", "", self.open_forms)
        head.addWidget(self.forms)
        self.drawings = button("평면·종단·횡단 도서", "", self.open_book, "primary")
        head.addWidget(self.drawings)
        self.edit_button = button("토공량조정 · 단면 편집", "", self.edit)
        head.addWidget(self.edit_button)
        box.addLayout(head)
        body = QHBoxLayout()
        box.addLayout(body, 1)
        left, right = QVBoxLayout(), QVBoxLayout()
        body.addLayout(left, 4)
        body.addSpacing(10)
        body.addLayout(right, 6)
        self.find = StationField()
        self.find.setObjectName("fieldValue")
        self.find.setPlaceholderText("측점·구분·표준횡단 검색    예) 40 직후")
        self.find.setMaxLength(128)
        self.find.setClearButtonEnabled(True)
        left.addWidget(self.find)
        self.table = _table(self, StationTable)
        self.table.setMinimumWidth(422)
        left.addWidget(self.table, 1)
        self.count = label("", "muted")
        left.addWidget(self.count)
        self.model = self.table.model()
        rows = []
        for i, r in enumerate(result["sections"], 1):
            face = {"single": "일반", "before": "직전", "after": "직후"}[r["face"]]
            manual = "수동" if any(v is not None for v in r["manual_m2"].values()) else ""
            flag = "확인" if r["warnings"] else manual
            terms = f'S{i:04d} {r["station_label"]} {face} {r["template"]} {flag} {manual}'.casefold()
            rows.append(dict(r, issue=" / ".join(r["warnings"]), flag=flag, terms=terms))
        self.model.reset(dict(station_m="측점 m", face="구분", cut_m3="절토 ㎥", fill_m3="성토 ㎥", flag="검토"), rows)
        totals = result["summaries"][0]
        left.addWidget(label(f'절토 {totals["cut_m3"]:,.3f} ㎥    성토 {totals["fill_m3"]:,.3f} ㎥', "reading"))
        self.station = label("", "hero")
        self.location = label("", "muted")
        right.addWidget(self.station)
        right.addWidget(self.location)
        self.chart = _Chart()
        self.chart.setMinimumSize(540, 174)
        right.addWidget(self.chart, 1)
        self.details = _table(self)
        self.details.setSelectionMode(QAbstractItemView.NoSelection)
        self.details.setFixedHeight(196)
        self.details.verticalHeader().setDefaultSectionSize(31)
        right.addWidget(self.details)
        self.balance = label("", "reading")
        self.notes = label("", "muted")
        for widget in (self.balance, self.notes):
            widget.setWordWrap(True)
            right.addWidget(widget)
        bottom = QHBoxLayout()
        self.notice = label("도형 적분과 공종 채택은 별도입니다. 수동란이 비면 자동값을 적용합니다.", "muted")
        if project["policy"].get("soil_manual_digits") == 1:
            self.notice.setText("토사절토는 수동 입력을 소수 첫째 자리로 채택합니다. 기존값 삭제는 0이며 자동값 복원은 별도입니다.")
        self.notice.setWordWrap(True)
        bottom.addWidget(self.notice, 1)
        bottom.addWidget(button("닫기", "", self.reject))
        box.addLayout(bottom)
        self.find.textChanged.connect(self.search)
        self.find.advance.connect(self.open_book)
        self.find.step.connect(self.table.step)
        self.table.enter.connect(self.open_book)
        self.table.doubleClicked.connect(self.open_book)
        self.table.selectionModel().currentRowChanged.connect(self.select)
        for btn in self.findChildren(type(self.drawings)):
            btn.setAutoDefault(False)
        if station is not None:
            self.index = match_index(rows, station)
        self.refresh()
        with QSignalBlocker(self.find):
            self.find.setText(query)
        self.search(query, self.index if station is not None else None)
        self.find.setFocus()
        self.find.selectAll()

    def verify_source(self):
        if (self.source_file.is_symlink() or sha256(self.source_file) != self.saved_digest or
                parse_json(self.source_file.read_text(encoding="utf-8")) != self.state.project):
            raise ValueError("계산한 입력 사본이 바뀌었습니다. 다시 계산하세요.")
        for key in ("terrain", "alignment"):
            spec = self.state.project[key]
            if "path" in spec:
                design_road._source(self.source_file.parent, spec, {})

    def verify_book(self, report):
        check_edition(report, self.saved_digest, self.saved_report["revision"], self.state.project)
        if ("basis" not in report or len(report["stations"]) != len(self.model.rows) or any(
                local_digest(row) != saved["fingerprint"] or any(row[k] != saved[k] for k in
                ("length_m", "cut_m3", "fill_m3", "cut_m2", "fill_m2", "cumulative_m3")) or
                fingerprint(row["volume_m3"]) != fingerprint(saved["ledger"]["volume_m3"])
                for row, saved in zip(self.model.rows, report["stations"]))):
            raise ValueError("보관한 도서와 계산판의 형상·채택 수량이 다릅니다.")

    def refresh(self):
        self.book = None
        if self.edition:
            try:
                data = self.edition.read()
                if self.saved_digest in (self.edition.source, data.get("snapshot_sha256")):
                    self.verify_book(data)
                    self.book = data
                else:
                    self.notice.setText("새 계산판입니다. 도면 일괄 작성을 누르면 직전 판과 비교합니다.")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.notice.setText("도서 연결 보류. "+str(exc))
        self.select(self.table.currentIndex())

    def search(self, text, target=None):
        text = re.sub(r"^sta(?=[-0-9])", "sta ", text.strip().casefold())
        tokens = re.sub(r"(?<=[0-9m])(?=일반|직전|직후)", " ", text).split()
        matches = [i for i, row in enumerate(self.model.rows) if _matches(row, tokens)]
        visible = set(matches)
        extra = target is not None and target not in visible
        if extra:
            visible.add(target)
        for i in range(len(self.model.rows)):
            self.table.setRowHidden(i, i not in visible)
        self.count.setText(f"{len(matches):,}건" + ("  ·  복귀 단면 1건 별도 표시" if extra else "")
                           + "     PgUp / PgDn   단면 이동     Enter   도서 열기")
        for action in (self.drawings, self.edit_button):
            action.setEnabled(bool(visible))
        if not visible:
            self.table.clearSelection()
            self.table.setCurrentIndex(self.model.index(-1, -1))
            self.station.setText("검색 결과가 없습니다")
            for widget in (self.location, self.notes, self.balance):
                widget.clear()
            self.details.model().reset({}, [])
            self.chart.lines = ()
            self.chart.update()
            return
        if target is None:
            target = self.index if self.index in visible else matches[0]
        self.table.selectRow(target)
        self.select(self.table.currentIndex())

    def remember_selection(self):
        if self.book and self.edition and self.table.currentIndex().isValid():
            remember(self.edition, self.book["stations"][self.index])

    def select(self, index):
        if not index.isValid():
            return
        self.index = i = index.row()
        row = self.model.rows[i]
        item = self.book["stations"][i] if self.book else None
        title = item["sheet_label"] if item else row["station_label"]+" "+self.model.index(i, 1).data()
        self.station.setText(title+"    /    "+row["template"])
        self.location.setText(f'GH {row["ground_z_m"]:.3f} m   FH {row["design_z_m"]:.3f} m      '
                              + (_pages(item) if item else "도서 작성 전"))
        self.chart.lines = legend(row, item.get("previous") if item else None)
        self.chart.update()
        headers = dict(name="공종", raw="산출 ㎡", auto="자동 ㎡", manual="수동 ㎡", area="채택 ㎡", volume="구간 ㎥")
        if self.state.project["policy"].get("soil_manual_digits") == 1:
            headers["manual"] = "수동 입력 ㎡"
        self.details.model().reset(headers, [dict(zip(headers, v)) for v in material_rows(row)])
        delta = item["delta_cumulative_m3"] if item else None
        total = "미검토" if row["cumulative_m3"] is None else f'{row["cumulative_m3"]:,.3f} ㎥'
        line = f'구간 {row["length_m"]:g} m    환산 누계 {total}'
        if delta is not None:
            line += f"   ({delta:+,.3f} ㎥)"
        if item:
            d = item["ledger"]
            line += f'\n도형 적분    절토 {d["geometry_cut_m2"]:.4f} ㎡    성토 {d["geometry_fill_m2"]:.4f} ㎡'
        self.balance.setText(line)
        self.notes.setText(" / ".join(filter(None, (row["issue"], row["note"]))) or "설계기준 미검토")

    def open_forms(self):
        from .mass_form_dialog import FormDialog
        dialog = FormDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def open_book(self):
        from .road_sheets_dialog import RoadSheetsDialog
        if not self.drawings.isEnabled():
            return
        book = RoadSheetsDialog(self)
        try:
            book.connect_editor(self)
            book.exec()
            self.refresh()
            if book.ledger_index is not None:
                self.search(self.find.text(), book.ledger_index)
            elif book.return_index is not None:
                self.search(self.find.text(), book.return_index)
                self.edit()
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.notice.setText(str(exc))
        finally:
            book.deleteLater()

    def editor(self):
        from .road_mass_dialog import MassDialog
        if not self.table.currentIndex().isValid() or self.table.isRowHidden(self.index):
            raise ValueError("표시된 단면을 선택하세요.")
        self.verify_source()
        target = self.saved_folder.parent
        outside(target, self.saved_folder, self.edition.path.parent if self.edition else None)
        dialog = MassDialog(self, self.source_file, target, dict(self.record, project_sha256=self.saved_digest))
        dialog.section.setCurrentIndex(self.index)
        return dialog

    def edit(self):
        try:
            dialog = self.editor()
            if dialog.exec() and dialog.saved:
                self.saved = dialog.saved
                self.index = dialog.saved_index
                self.accept()
            dialog.deleteLater()
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.notice.setText(str(exc))
