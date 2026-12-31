"""도로 설계 JSON을 실행하고 단면 결측과 토공량을 구분해 보여 준다."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
                               QProgressBar, QPushButton, QScrollArea, QVBoxLayout)

from .desktop_widgets import button, label, panel


def _example():
    root = Path(__file__).resolve().parents[1]
    if root.name.casefold() == "runtime":
        root = root.parent
    return root / "examples" / "design" / "road.json"


class RoadDialog(QDialog):
    def __init__(self, window=None):
        super().__init__(window)
        self.job = self.folder = None
        self.from_editor = False
        self.earth_command = None
        self.pixmap = QPixmap()
        self.setWindowTitle("현장 작업  |  도로 종횡단 및 토공량")
        self.resize(910, 704)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        self.form, body = panel("work", margin=0, gap=8)
        layout.addWidget(self.form)
        head = QHBoxLayout()
        head.addWidget(label("도로 종횡단 및 토공량", "hero"))
        head.addStretch()
        self.demo = button("합성 예제 선택", "file-document-outline", self.example)
        head.addWidget(self.demo)
        self.detail = button("단차·사면 예제", "file-document-outline", lambda: self.example(True))
        head.addWidget(self.detail)
        self.mass = button("공종별 예제", "", self.mass_example)
        head.addWidget(self.mass)
        self.edit = button("표준횡단·수량 편집", "", self.edit_mass)
        head.addWidget(self.edit)
        body.addLayout(head)
        resume = QHBoxLayout()
        resume.addWidget(label("평면선형, 지형, 종단 계획과 횡단 조건을 지정한 설계 JSON을 선택하세요.", "muted"))
        resume.addStretch()
        resume.addWidget(button("공종별 도서 이어 열기", "", self.pick_book))
        body.addLayout(resume)
        form = QFormLayout()
        body.addLayout(form)
        self.project = self._path(form, "설계 JSON", True)
        self.output = self._path(form, "결과 상위 폴더", False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.notice = label("", "reading")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.location = label("", "muted")
        self.location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.location.setWordWrap(True)
        layout.addWidget(self.location)
        self.extras, actions = panel("work", horizontal=True, margin=0, gap=8)
        self.ledger = button("토적표에서 단면·도서 보기", "", self.review, "primary")
        actions.addWidget(self.ledger)
        self.items = button("공종별 수량", "", lambda: self.open_result("work_items.xlsx"))
        self.view = button("횡단 대조 보기", "", self.switch_view)
        self.detail_table = button("대조표", "", lambda: self.open_result("overlay.csv"))
        self.detail_dxf = button("중첩 도면", "", lambda: self.open_result("overlay.dxf"))
        for item in (self.items, self.view, self.detail_table, self.detail_dxf):
            actions.addWidget(item)
        actions.addStretch()
        layout.addWidget(self.extras)
        self.preview = label("", "muted")
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll.setWidget(self.preview)
        layout.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        self.files = {}
        for title, name in (("토적표", "earthwork.xlsx"), ("도면", "road.dxf"),
                            ("종단표", "profile.csv"), ("그림", "road.png"), ("결과 폴더", "")):
            item = button(title, "", lambda checked=False, key=name: self.open_result(key), tooltip=name)
            self.files[name] = item
            row.addWidget(item)
        row.addStretch()
        self.close_button = button("닫기", "", self.reject)
        self.calculate = button("계산", "play", self.start, "primary")
        row.addWidget(self.close_button)
        row.addWidget(self.calculate)
        layout.addLayout(row)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self.project.textChanged.connect(self.clear_result)
        self.output.textChanged.connect(self.clear_result)
        self.clear_result()

    def _path(self, form, title, is_file):
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setClearButtonEnabled(True)

        def choose():
            selected = (QFileDialog.getOpenFileName(self, title, field.text(), "설계 JSON (*.json)")[0]
                        if is_file else QFileDialog.getExistingDirectory(self, title, field.text()))
            if selected:
                field.setText(selected)

        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(button("", "folder-open-outline", choose, "tool", title))
        form.addRow(title, row)
        return field

    def example(self, detail=False):
        path = _example().with_name("road_detail.json") if detail else _example()
        if path.is_file():
            self.project.setText(str(path))
        else:
            self.message(f"합성 예제 {path.name}을 찾을 수 없습니다.", True)

    def choose_parent(self):
        if not self.output.text().strip():
            self.output.setText(QFileDialog.getExistingDirectory(self, "결과 상위 폴더"))
        return self.output.text().strip()

    def mass_example(self):
        from .road_mass_example import example
        target = self.choose_parent()
        if target:
            try:
                self.project.setText(str(example(target)))
                self.start()
            except OSError as exc:
                self.message(str(exc), True)

    def pick_book(self):
        folder = QFileDialog.getExistingDirectory(self, "공종별 도서 폴더 선택", self.output.text())
        if folder:
            try:
                self.resume_book(Path(folder))
            except (ValueError, OSError, TypeError, IndexError, KeyError) as exc:
                self.message(f"도서 연결 보류   {exc}", True)

    def resume_book(self, folder):
        from .road_link import Edition
        from .road_navigation import recalled
        from .road_drawing_changes import _read, _index
        folder = folder.resolve()
        report = _read(folder/"road_sheets.json")
        if "basis" not in report:
            raise ValueError("공종별 판을 선택하세요. 기존 도로판은 설계 편집기에서 여세요.")
        _index(report)
        self.project.setText(str(folder/"input/project.json"))
        self.output.setText(str(folder.parent))
        edition = Edition.capture(folder, report)
        self.start(station=recalled(edition, report), edition=edition, reopen=True)

    def review(self):
        from .road_mass_review import MassReview
        try:
            view = MassReview(self, self.folder, self.record, self.selected, self.edition, self.query)
            if self.earth_command:
                command, self.earth_command = self.earth_command, None
                QTimer.singleShot(0, view, lambda: view.execute(command))
            view.exec()
            view.remember_selection()
            self.query = view.find.text()
            self.selected = view.model.rows[view.index] if view.table.currentIndex().isValid() else None
            if self.selected:
                from .site_review_dialog import remember
                remember(view.saved_digest, self.selected)
            self.edition = view.edition
            if view.saved:
                saved, selected, edition, query = view.saved, self.selected, self.edition, self.query
                self.project.setText(str(saved))
                self.start(station=selected, edition=edition, reopen=True, query=query)
            elif self.from_editor and view.result() == QDialog.Accepted:
                self.accept()
            view.deleteLater()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.message(f"도서 또는 측점 연결 보류   {exc}", True)

    def edit_mass(self):
        from .road_mass_dialog import MassDialog
        if not Path(self.project.text().strip()).is_file():
            self.message("공종별 예제 또는 설계 JSON을 먼저 선택하세요.", True)
            return
        target = self.choose_parent()
        if target:
            try:
                dialog = MassDialog(self, self.project.text().strip(), target, self.record)
                if self.selected is not None and dialog.rows:
                    from .road_link import match_index
                    dialog.section.setCurrentIndex(match_index(dialog.rows, self.selected))
                if dialog.exec() and dialog.saved:
                    selected = dialog.rows[dialog.saved_index] if dialog.rows else None
                    edition, query = self.edition, self.query
                    self.project.setText(str(dialog.saved))
                    self.start(station=selected, edition=edition, query=query, reopen=bool(selected))
                dialog.deleteLater()
            except (ValueError, TypeError, KeyError, OSError, OverflowError) as exc:
                self.message(f"공종별 입력 확인   {exc}", True)

    def message(self, text, warning=False):
        self.notice.setStyleSheet("color: #f5c17f" if warning else "")
        self.notice.setText(text)

    def clear_result(self):
        self.folder = self.record = None
        self.selected = self.edition = None
        self.query = ""
        self.location.clear()
        self.extras.hide()
        self.overlay = False
        self.pixmap = QPixmap()
        self.preview.clear()
        self.scroll.hide()
        for item in self.files.values():
            item.setEnabled(False)
        self.message("계산할 때마다 새 결과 폴더를 만듭니다.")

    def start(self, *, station=None, edition=None, reopen=False, query=""):
        from .desktop import Job
        from .design_road import run
        if self.job:
            return
        self.clear_result()
        self.selected, self.edition, self.reopen = station, edition, reopen
        self.query = query
        project = Path(self.project.text().strip())
        target = self.output.text().strip()
        if not project.is_file():
            self.message("설계 JSON 파일을 선택하세요.", True)
            return
        if not target or (Path(target).exists() and not Path(target).is_dir()):
            self.message("결과 상위 폴더를 지정하세요.", True)
            return
        self.form.setEnabled(False)
        self.close_button.setEnabled(False)
        self.calculate.setEnabled(False)
        self.progress.show()
        self.message("종단과 횡단을 계산하고 도면을 만들고 있습니다.")
        self.job = Job(lambda job: run(project, Path(target)), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.progress.hide()
        self.form.setEnabled(True)
        self.calculate.setEnabled(True)
        self.close_button.setEnabled(True)
        if job.error:
            self.message(f"계산 실패   {job.error}", True)
            return
        self.display_result(*job.result)

    def resume_result(self, folder, station=None, record=None):
        from .road_mass import reopen
        from .site_review_dialog import recalled, _selection
        from .road_link import match_index
        folder = Path(folder).resolve()
        if record is None:
            record = reopen(folder)
        rows = record["sections"]
        if station is None:
            key = recalled(record["project_sha256"], rows)
            station = next((r for r in rows if _selection(r)[:3] == key), None)
        else:
            match_index(rows, station)
        self.project.setText(str(folder/"input/project.json"))
        self.output.setText(str(folder.parent))
        self.selected, self.reopen = station, True
        self.display_result(folder, record)

    def display_result(self, folder, record):
        self.folder = folder
        self.location.setText(str(self.folder))
        self.record = record
        mass = record.get("format") == "KPG-road-mass-result/1"
        complete = record["quantity_complete"]
        for name, item in self.files.items():
            item.setEnabled((name != "earthwork.xlsx" or complete or mass) and (self.folder / name).exists())
        rows = record["sections"]
        if mass:
            parent = self.parent()
            home = getattr(parent, "design_home", None) or getattr(parent.parent() if parent else None, "design_home", None)
            totals = record["summaries"][0]
            if home:
                project = record["input"]
                home.remember(folder, f'{project["name"]}   /   {project["alignment_id"]}   ·   토적표   '
                                      f'절토 {totals["cut_m3"]:,.2f} ㎥')
            self.message(f'공종별 시산   ·   {len(rows)}단면   ·   절토 {totals["cut_m3"]:,.3f} ㎥'
                         f'   ·   성토 {totals["fill_m3"]:,.3f} ㎥   ·   검토 사항 {len(record["issues"])}건')
        elif complete:
            totals = record["summaries"][0]
            self.message(f'단면 {len(rows):,}개    ·    절토 {totals["cut_m3"]:,.3f} ㎥'
                         f'    ·    성토 {totals["fill_m3"]:,.3f} ㎥')
        else:
            missing = [r for r in rows if r["issue"]]
            reason = f'   {missing[0]["station_label"]}  {missing[0]["issue"]}' if missing else ""
            self.message(f"토공량 미산정   ·   결측 단면 {len(missing):,}개   ·   전체 토적표를 만들지 않았습니다. "
                         "산정한 구간은 결과 폴더의 earthwork_partial.xlsx에서 확인하세요."
                         + reason, True)
        from .terrain_link import notice
        warning = notice(record.get("terrain_review"))
        if warning and not mass:
            self.message(self.notice.text() + "\n" + warning, True)
        if record.get("review_notice"):
            self.message(self.notice.text() + "\n" + record["review_notice"], not mass or not complete)
        has_overlay = (self.folder / "overlay.png").is_file()
        has_items = complete and (self.folder / "work_items.xlsx").is_file()
        self.extras.setVisible(has_items or has_overlay or mass)
        self.ledger.setVisible(mass)
        self.items.setVisible(has_items)
        for widget in (self.view, self.detail_table, self.detail_dxf):
            widget.setVisible(has_overlay)
        self._preview()
        if mass and self.reopen:
            QTimer.singleShot(0, self.review)

    def switch_view(self):
        self.overlay = not self.overlay
        self._preview()

    def _preview(self):
        self.view.setText("종횡단 보기" if self.overlay else "횡단 대조 보기")
        self.pixmap = QPixmap(str(self.folder / ("overlay.png" if self.overlay else "road.png")))
        if self.pixmap.isNull():
            self.message(self.notice.text() + "   미리보기 파일을 확인하세요.", True)
        else:
            self.scroll.show()
            self._fit()
            self.scroll.verticalScrollBar().setValue(0)

    def _fit(self):
        if not self.pixmap.isNull():
            width = max(1, min(self.pixmap.width(), self.scroll.viewport().width()))
            self.preview.setPixmap(self.pixmap.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation))
            self.preview.adjustSize()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def open_result(self, name):
        if self.folder and name in self.files and self.files[name].isEnabled():
            path = self.folder / name
            if path.is_symlink() or not (path.is_file() if name else path.is_dir()) or not QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(path))):
                self.message("결과를 열 수 없습니다. 폴더 위치와 파일 연결 프로그램을 확인하세요.", True)

    def done(self, result):
        if self.job:
            self.message("계산을 마친 뒤 창을 닫을 수 있습니다.")
        else:
            super().done(result)


def launch(window, folder=None):
    if getattr(window, "job", None):
        return None
    dialog = RoadDialog(window)
    try:
        if folder is not None:
            try:
                if (folder/"road_sheets.json").is_file():
                    dialog.resume_book(folder)
                else:
                    dialog.resume_result(folder)
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                dialog.message(f"저장판 열기 보류   {exc}", True)
        dialog.exec()
        return dialog.folder
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
