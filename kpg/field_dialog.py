"""측량 후처리 공통 대화상자. 입력 경로와 표고 기준은 다른 현장에 자동 적용하지 않는다."""
from concurrent.futures import CancelledError
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QScrollArea, QVBoxLayout)

from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .field_tasks import TASKS, execute, read_preset
from .tin_window import FIELDS as AREA_FIELDS


def _choose(parent, caption, pattern):
    if pattern:
        return QFileDialog.getOpenFileName(parent, caption, "", pattern)[0]
    return QFileDialog.getExistingDirectory(parent, caption)


class Settings(QDialog):
    def __init__(self, parent, command, initial=None, *, task=None):
        super().__init__(parent)
        self.command = command
        self.task = task = task or TASKS[command]
        self.setWindowTitle("현장 작업  |  " + task.title)
        self.resize(620, 568)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.addWidget(label(task.title, "hero"))
        note = label(task.note, "muted")
        note.setWordWrap(True)
        box.addWidget(note)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        page, body = panel("work", margin=5, gap=12)
        scroller.setWidget(page)
        scroller.setFrameShape(QScrollArea.Shape.NoFrame)
        box.addWidget(scroller, 1)
        self.paths = {}
        self.values = {}
        form = QFormLayout()
        form.setVerticalSpacing(8)
        body.addLayout(form)
        for src in task.sources:
            self._path(form, src.key, src.label, src.pattern)
        if initial:
            self.paths["source"].setText(str(initial))
        self._path(form, "output", "결과 상위 폴더", "")
        if command == "cad-sheets":
            body.addWidget(button("점군과 중심선으로 현장 YAML 만들기", "file-plus-outline", self._setup_route))
        elif command == "civil-sheets":
            body.addWidget(button("도곽·표제란과 축척 설정", "file-edit-outline", self._template))
        area_index = body.count()
        if task.options:
            body.addWidget(rule())
            row = QHBoxLayout()
            row.addWidget(label("계산 조건", "title"))
            row.addStretch()
            if command in TASKS:
                row.addWidget(button("조건 불러오기", "folder-outline", self.load_preset, "tool",
                                     "이전에 저장한 settings.json을 불러옵니다"))
            body.addLayout(row)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        body.addLayout(form)
        for key, option in task.options.items():
            if option.choices:
                control = QComboBox()
                for code, title in option.choices:
                    control.addItem(title, code)
                control.setCurrentIndex(control.findData(option.default))
            else:
                control = QLineEdit()
                control.setObjectName("fieldValue")
                if option.default is None:
                    control.setPlaceholderText("선택")
                elif option.local:
                    control.setPlaceholderText({"dates": "예) 2026-03-01, 2026-06-15", "epsg": "예) 5187"}.get(
                        key, "공통 표고 기준을 확인한 후 직접 입력"))
                else:
                    control.setText(str(option.default))
                if option.kind is not str:
                    control.setToolTip(f"{option.minimum} ~ {option.maximum}")
            if command != "tin" or key not in AREA_FIELDS:
                form.addRow(option.label, control)
            self.values[key] = control
        self.area = None
        if command == "tin":
            from .field_area import AreaInputs
            self.area = AreaInputs(self)
            body.insertWidget(area_index, self.area)
        body.addStretch()
        if command in ("terrain", "tin"):
            from .field_grid import GridGuide
            self.grid_guide = GridGuide(command, self.paths["source"], self.values, self.area)
            box.addWidget(self.grid_guide)
            if self.area:
                self.resize(745, 770)
            else:
                self.resize(640, 650)
        self.notice = label("결과는 매번 새 폴더에 저장됩니다.", "muted")
        self.notice.setWordWrap(True)
        box.addWidget(self.notice)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(button("취소", "", self.reject))
        self.run_button = button("실행", "play", self.accept, "primary")
        bottom.addWidget(self.run_button)
        box.addLayout(bottom)
        for action in self.findChildren(type(self.run_button)):
            action.setAutoDefault(False)
        self.run_button.setDefault(True)

    def _template(self):
        from .civil_template_dialog import launch

        entry = self.paths["template"]
        path = launch(self, entry.text().strip())
        if path:
            entry.setText(str(path))
            self.notice.setText("새 도면 서식을 적용합니다. 표고 기준과 축척을 확인하세요.")

    def _setup_route(self):
        from .route_setup import launch

        data = self.parent().data
        path = launch(self, data.cloud_file if data else None)
        if path:
            self.paths["source"].setText(str(path))

    def _path(self, form, key, title, pattern):
        entry = QLineEdit()
        entry.setObjectName("fieldValue")
        entry.setClearButtonEnabled(True)
        self.paths[key] = entry

        def choose():
            name = _choose(self, title, pattern)
            if name:
                entry.setText(name)

        row = QHBoxLayout()
        row.addWidget(entry, 1)
        row.addWidget(button("", "folder-open-outline", choose, "tool", title))
        form.addRow(title, row)

    def warn(self, message):
        self.notice.setStyleSheet("color: #f5c17f")
        self.notice.setText(message)

    def load_preset(self):
        name = _choose(self, "계산 조건 불러오기", "저장한 설정 (settings.json)")
        if not name:
            return
        try:
            settings = read_preset(self.command, Path(name))
        except (OSError, ValueError) as exc:
            self.warn(str(exc))
            return
        for key, value in settings.items():
            w = self.values[key]
            if isinstance(w, QComboBox):
                w.setCurrentIndex(w.findData(value))
            else:
                w.setText("" if value is None else str(value))
        self.notice.setStyleSheet("")
        self.notice.setText("계산 조건을 불러왔습니다. 입력 자료와 현장 기준을 확인하세요.")

    def parameters(self):
        task = self.task
        inputs = {}
        for s in task.sources:
            path = self.paths[s.key].text().strip()
            if not path and s.optional:
                continue
            if not path or not (Path(path).is_file() if s.pattern else Path(path).is_dir()):
                raise InputError(f"{s.label} 경로를 확인하세요")
            inputs[s.key] = Path(path)
        output = self.paths["output"].text().strip()
        if not output:
            raise InputError("결과 상위 폴더를 선택하세요")
        settings = {}
        for key, opt in task.options.items():
            w = self.values[key]
            if opt.choices:
                value = w.currentData()
            else:
                text = w.text().strip()
                try:
                    value = None if not text and opt.default is None else opt.kind(text)
                except ValueError:
                    raise InputError(f"{opt.label} 숫자를 확인하세요") from None
            settings[key] = opt.validate(value)
        if self.area:
            self.grid_guide.validate_area()
        return dict(inputs=inputs, output=Path(output), options=settings)

    def reject(self):
        if not self.area or not self.area.job:
            super().reject()

    def accept(self):
        try:
            self.request = self.parameters()
        except InputError as exc:
            self.warn(str(exc))
            return
        super().accept()


def summary_line(folder):
    record = folder / "task.json"
    if record.exists():
        data = json.loads(record.read_text(encoding="utf-8"))
        stats = data["summary"]
        if data["command"] == "civil-sheets":
            return (f"평면 {stats['plan_pages']}장   ·   종단 {stats['profile_pages']}장   ·   횡단 {stats['section_pages']}장"
                    f"   ·   승인 지형지물 {stats['features']}점   ·   인쇄 점검 {stats['print_warnings']}건")
        if "assessment" in stats and data["command"] != "cad-sheets":
            return stats["assessment"]
        if data["command"] == "cad-sheets":
            return (f"횡단 {stats['drawn']}/{stats['stations']}개   ·   실측 대조 {stats['compared']}/{stats['measured']}점"
                    f"   ·   {stats['assessment']}   ·   경고 {stats['warnings']}건")
        if data["command"] == "earthwork":
            return (f"절토 {stats['cut']:,.3f} ㎥   ·   성토 {stats['fill']:,.3f} ㎥"
                    f"   ·   유효 면적 {stats['coverage']:.1%}   ·   단면 비교 면적 {stats['comparable_area']:,.1f} ㎡")
        if data["command"] == "quality-report":
            return (("합성 자료   ·   " if stats["synthetic"] else "")
                    + f"기준점 {stats['gcp']['points']}개   ·   검사점 {stats['check']['points']}개"
                    f"   ·   {stats['status']}   ·   검토 후보 {stats['candidates']}건")
        if data["command"] == "terrain":
            return (f"지면 관측 {stats['dtm_observed_cells']:,}칸   ·   보간 {stats['dtm_filled_cells']:,}칸"
                    f"   ·   삼각형 {stats['tin_faces']:,}개   ·   등고선 {stats['contours']:,}개")
    return ""


class Results(QDialog):
    """방금 계산한 실제 산출물 목록과 미리보기. 실행 파일은 열지 않는다."""
    def __init__(self, parent, title, folder, *, base=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("KPG  |  " + title)
        self.resize(920, 620)
        self.folder = folder
        self.base = base
        self.job = None
        record = json.loads((folder / "task.json").read_text(encoding="utf-8"))
        self.command = record["command"]
        self.hashes = record.get("artifacts", {})
        self.summary = record["summary"]
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.addWidget(label(title, "hero"))
        location = label(str(folder), "muted")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        location.setWordWrap(True)
        box.addWidget(location)
        summary = summary_line(folder)
        if summary:
            reading = label(summary, "reading")
            reading.setWordWrap(True)
            box.addWidget(reading)
        self.continue_button = None
        if self.command == "terrain" and "dtm.tif" in self.hashes:
            self.continue_button = button("이 결과로 삼각망 만들기", "vector-triangle",
                                          lambda: self._next("tin"), "primary")
        elif self.command == "tin" and "terrain.kpgtin" in self.hashes:
            self.continue_button = button("이 삼각망으로 설계 시작", "map-outline", self._design, "primary")
        if self.continue_button:
            line = QHBoxLayout()
            line.addWidget(self.continue_button)
            if self.command == "terrain":
                from .tin import MAX_NODES
                n = self.summary.get("dtm_cells")
                text = f"설계 절점 한도 {MAX_NODES:,}점"
                if n is not None:
                    text = f"DTM 유효 {n:,}칸   /   " + text
                if n is not None and n > MAX_NODES:
                    text += "   작업 범위를 지정하세요."
            else:
                text = ("현황 DXF가 연결됩니다. " if self.base else "현황 DXF를 고르세요. ")
                text += "측량 시점과 지형 선택 근거를 확인하세요."
                if self.summary.get("clipped"):
                    text += "  원본 밖의 범위는 제외했습니다."
            line.addWidget(label(text, "muted"))
            line.addStretch()
            box.addLayout(line)
        body = QHBoxLayout()
        self.files = QListWidget()
        self.files.setObjectName("results")
        self.files.setFixedWidth(235)
        body.addWidget(self.files)
        self.preview = label("미리보기", "muted")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(50, 50)
        self.preview.setStyleSheet("background:#121c24; padding:8px;")
        self.preview.setWordWrap(True)
        body.addWidget(self.preview, 1)
        box.addLayout(body, 1)
        self.message = label("파일을 두 번 클릭하면 연결된 프로그램에서 엽니다.", "muted")
        self.message.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.message, 1)
        if self.command == "cad-sheets":
            row.addWidget(button("지형지물 추출", "map-marker-outline", lambda: self._next("road-features")))
            row.addWidget(button("도면 세트", "file-outline", lambda: self._next("civil-sheets")))
        elif self.command == "road-features":
            row.addWidget(button("지형지물 검토", "map-marker-outline", self._features))
            if "feature_approved.csv" in self.hashes:
                row.addWidget(button("도면 세트", "file-outline", lambda: self._next("civil-sheets")))
            else:
                self.message.setText("검토에서 승인한 점만 도면과 납품에 사용할 수 있습니다.")
        elif self.command == "tin":
            row.addWidget(button("토공량 비교", "chart-bar", lambda: self._next("volume-methods")))
        if (folder / "tin.png").is_file() and (folder / "nodes.csv").is_file():
            row.addWidget(button("삼각망 편집", "vector-triangle", self._tin))
        if (folder / "dtm.tif").is_file() and not (folder / "dtm.tif").is_symlink():
            row.addWidget(button("DTM 편집과 단면", "terrain", self._surface))
        if self.command != "road-features" or "feature_approved.csv" in self.hashes:
            row.addWidget(button("납품 ZIP", "archive-outline", self._delivery))
        row.addWidget(button("결과 폴더", "folder-open-outline", lambda: self._open(folder)))
        self.close_button = button("닫기", "", self.reject, "primary")
        row.addWidget(self.close_button)
        self.actions = [row.itemAt(i).widget() for i in range(1, row.count()-1)]
        if self.continue_button:
            self.actions.append(self.continue_button)
        box.addLayout(row)
        self.pixmap = QPixmap()
        self.files.currentTextChanged.connect(self._select)
        self.files.itemDoubleClicked.connect(lambda item: self._open(folder / item.text()))
        if self.command in ("cloud-tiles", "cloud-classify"):
            self.message.setText("LAS·LAZ 파일을 두 번 클릭하면 선택한 점군을 KPG에서 엽니다.")
        files = [p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink()
                 and ("artifacts" not in record or p.name == "task.json" or p.name in record["artifacts"])]
        first = record["summary"].get("preview")
        self.files.addItems(sorted(files, key=lambda s: (s != first, not s.endswith(".png"), s)))
        self.files.setCurrentRow(0)

    def _features(self):
        from .feature_dialog import launch
        folder = launch(self, self.folder)
        if folder:
            Results(self, TASKS["road-features"].title, folder).open()

    def _design(self):
        from .design_start_dialog import launch
        if not self.job:
            folder = launch(self, terrain=self.folder / "terrain.kpgtin",
                            expected=self.hashes["terrain.kpgtin"], base=self.base)
            if folder:
                self.message.setText(f"설계 저장 완료   {folder}")

    def _next(self, command):
        """일괄 작업에서 연 결과도 같은 창에서 검토하고 다음 단계로 보낸다."""
        from .desktop import Job
        if self.job:
            return
        approved = self.command == "road-features"
        dtm = self.folder / "dtm.tif" if command == "tin" else None
        dialog = Settings(self, command, None if approved else (dtm or self.folder))
        if dtm:
            dialog.grid_guide.linked = (dtm, self.summary.get("dtm_cells"))
            crs = self.summary.get("crs") or ""
            if crs.startswith("EPSG:") and crs[5:].isdigit():
                epsg = dialog.values["epsg"]
                epsg.setText(crs[5:])
                dialog.paths["source"].textChanged.connect(epsg.clear)
        if approved:
            dialog.paths["features"].setText(str(self.folder))
            dialog.paths["source"].setPlaceholderText("검토에 사용한 종횡단 결과 폴더를 선택하세요")
        dialog.paths["output"].setText(str(self.folder.parent))
        accepted = dialog.exec()
        dialog.deleteLater()
        if not accepted:
            return
        request = dialog.request
        self.next_base = dialog.area.base if dialog.area else None
        self.next_title = TASKS[command].title
        self.message.setText(self.next_title + " 작업 중")
        for item in self.actions:
            item.setEnabled(False)
        self.close_button.setText("중단")

        def run(job):
            if dtm and request["inputs"]["source"] == dtm:
                from .cloud_index import hash_file
                if dtm.is_symlink() or hash_file(dtm, job.cancel) != self.hashes["dtm.tif"]:
                    raise InputError("지형 결과의 dtm.tif가 변경되었습니다. 원본 결과를 확인하세요.")
            return execute(command, cancel=job.cancel, **request)

        self.job = Job(run, self)
        self.job.finished.connect(self._next_done)
        self.job.start()

    def _next_done(self):
        job, self.job = self.job, None
        job.deleteLater()
        for item in self.actions:
            item.setEnabled(True)
        self.close_button.setText("닫기")
        if isinstance(job.error, CancelledError):
            self.message.setText("작업을 중단했습니다.")
        elif job.error:
            self.message.setText(f"작업 오류   {job.error}")
        else:
            self.message.setText(self.next_title + " 완료")
            Results(self, self.next_title, job.result, base=self.next_base).open()

    def reject(self):
        if self.job:
            self.job.cancel.set()
            self.message.setText("작업을 중단하고 있습니다.")
            return
        super().reject()

    def _tin(self):
        from .tin_dialog import launch
        folder = launch(self, self.folder)
        if folder:
            Results(self, TASKS["tin"].title, folder).open()

    def _surface(self):
        from .surface_dialog import launch
        folder = launch(self, self.folder / "dtm.tif")
        if folder:
            Results(self, TASKS["surface-edit"].title, folder).open()

    def _delivery(self):
        from .delivery_dialog import launch
        launch(self, self.folder)

    def _open(self, path):
        if (self.command in ("cloud-tiles", "cloud-classify") and path.parent == self.folder and not path.is_symlink()
                and path.suffix in (".las", ".laz")):
            window = self.parent()
            while window and not hasattr(window, "open_path"):
                window = window.parent()
            if window and not window.job:
                self.accept()
                window.session.add(path, expected_digest=self.hashes.get(path.name))
            return
        allowed = (".png", ".csv", ".dxf", ".pdf", ".xlsx", ".json", ".tif", ".xml", ".txt", ".geojson")
        if (path != self.folder and (path.suffix.lower() not in allowed or path.is_symlink())
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))):
            self.message.setText("결과 폴더에서 파일을 확인하세요.")

    def _select(self, name):
        self.pixmap = QPixmap(str(self.folder / name)) if name.endswith(".png") else QPixmap()
        if self.pixmap.isNull():
            self.preview.setText(name + "\n\n파일을 두 번 클릭하거나 결과 폴더를 여세요.")
        else:
            self._fit()

    def _fit(self):
        if not self.pixmap.isNull():
            self.preview.setPixmap(self.pixmap.scaled(self.preview.contentsRect().size(),
                                   Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


def run_dialog(window, command):
    if window.job:
        return
    initial = None
    data = window.data
    if data and command in ("terrain", "cloud-tiles", "cloud-classify"):
        initial = data.cloud_file
    elif data and command == "photo-quality" and data.photos:
        initial = data.photos[0].path.parent
    elif data and command == "camera-audit" and data.info:
        initial = data.path
    dialog = Settings(window, command, initial)
    result = dialog.exec()
    dialog.deleteLater()
    if not result:
        return
    options = dialog.request
    base = dialog.area.base if dialog.area else None
    title = TASKS[command].title

    def done(folder):
        window.status.setText(f"{title} 완료   {folder}")
        window.console.appendPlainText(f"{title}   {folder}")
        Results(window, title, folder, base=base).open()

    window._run(f"{title} 작업 중", lambda job: execute(command, cancel=job.cancel, **options), done, field=True)


def _review_folder(folder, cancel):
    """저장한 실행의 의미를 확인한 뒤 GUI에서 읽을 수 있는 폴더를 돌려준다."""
    from .evidence import read_record, verify_result
    record = read_record(folder / "task.json")
    if record.get("command") == "pair-run":
        summary = record.get("summary")
        name = summary.get("comparison") if isinstance(summary, dict) else None
        if (record.get("status") != "success" or not isinstance(name, str)
                or not name.startswith("field-compare-") or any(c in name for c in "/\\:")):
            raise InputError("완료한 A/B 실행의 비교 폴더가 없습니다. task.json을 확인하세요")
        folder = folder / name
    record = verify_result(folder, cancel)
    try:
        summary_line(folder)
    except (TypeError, KeyError, ValueError) as exc:
        raise InputError("결과 요약을 읽을 수 없습니다") from exc
    return folder, TASKS[record["command"]].title, "artifacts" in record


def open_result(window, folder):
    def done(info):
        path, title, checked = info
        window.status.setText(f"{title}   {path}")
        dialog = Results(window, title, path)
        if not checked:
            dialog.message.setText("이전 버전의 결과입니다. 파일 생성 당시의 해시 기록이 없습니다.")
        dialog.open()

    window._run("저장한 결과와 파일을 대조하고 있습니다", lambda job: _review_folder(folder, job.cancel),
                done, field=True)


def run_pair_dialog(window):
    from .field_tasks import Task, Source
    from .pair_run import run_pair
    if window.job:
        return
    task = Task("A/B 연속 처리 및 검수",
                "Docker로 기준점만 쓰는 A와 사진 RTK 위치도 쓰는 B를 차례로 처리합니다. "
                "두 조건은 고품질, 지면 분류, 5 cm/픽셀, 동시 처리 수 4로 고정합니다. "
                "허용값을 비우면 초과 판정은 하지 않습니다.",
                "pair_run", (Source("source", "검증 기록", "검증된 비교시험 (ab_manifest.json)"),),
                TASKS["quality-report"].options)
    verified = window.data.verified if window.data else None
    dialog = Settings(window, "pair-run", verified / "ab_manifest.json" if verified else None, task=task)
    dialog.run_button.setText("A/B 처리 시작")
    ok = dialog.exec()
    dialog.deleteLater()
    if not ok:
        return
    request = dialog.request
    window.console.clear()
    window.log_button.setChecked(True)
    window.console.show()

    def process(job):
        return run_pair(request["inputs"]["source"], request["output"], **request["options"],
                        cancel=job.cancel, log=job.line.emit)

    window._run("검증된 입력을 확인하고 있습니다", process, lambda root: open_result(window, root), field=True)
