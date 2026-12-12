"""프로젝트 전환, 처리 이력과 자동저장. 자료 읽기와 해시 계산은 작업 스레드에서 한다."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QFileDialog, QMessageBox

from .config import InputError
from .project import Entry, Project
from .project_io import ProjectFile
from .workspace import Workspace


class Session:
    def __init__(self, window, settings=None):
        self.w = window
        self.settings = settings or QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Gwanbo", "KPG")
        self.file = None
        self.project = Project()
        self.dirty = False
        self.loading = False
        self.timer = QTimer(window)
        self.timer.setInterval(900)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.autosave)

    @property
    def current(self):
        return self.project.current

    @property
    def recents(self):
        paths = self.settings.value("recent", [], type=list)
        return [Path(p) for p in paths if isinstance(p, str) and p.lower().endswith(".kpg")][:8]

    def remember(self):
        path = self.file.path
        recent = [path] + [p for p in self.recents if p != path]
        self.settings.setValue("recent", list(map(str, recent[:8])))
        self.settings.sync()
        self.w.refresh_recent()

    def clear_recent(self):
        self.settings.remove("recent")
        self.settings.sync()
        self.w.refresh_recent()

    def snapshot(self):
        w = self.w
        if self.loading or not w.data or not self.current:
            return
        if w.data.is_input:
            self.current.options = w.read_options()
        row = w.photos.currentIndex().row()
        name = w.data.photos[row].path.name if 0 <= row < len(w.data.photos) else None
        self.current.view = dict(tab=w.view.currentIndex(), photo=name, marks=w.marks.isChecked(),
                                 height=w.elevation.isChecked(), image=w.photo.view_state(),
                                 cloud=w.cloud.view_state(), ortho=w.ortho.view_state())

    def changed(self):
        if self.loading or not self.file:
            return
        self.dirty = True
        self.w.save_status.setText("변경됨")
        self.timer.start()

    def autosave(self):
        if not self.dirty or self.loading or not self.file:
            return
        try:
            self.snapshot()
            self.file.autosave(self.project.encode(self.file.path))
            self.w.save_status.setText("자동저장됨")
        except (OSError, InputError) as exc:
            self.w.save_status.setText("자동저장 실패")
            self.w.status.setText(f"{exc}   /   다른 이름으로 저장하세요")
            self.w.console.appendPlainText(str(exc))

    def _commit(self):
        if self.file and self.dirty:
            return self.save()
        if not self.file and any(e.measurements for e in self.project.entries):
            buttons = QMessageBox.StandardButton
            choice = QMessageBox.question(
                self.w, "측정 기록 저장", "임시 프로젝트의 측정 기록을 저장할까요?\n"
                "아니요를 선택하면 측정 기록을 버립니다.",
                buttons.Yes | buttons.No | buttons.Cancel, buttons.Yes)
            return choice == buttons.No or (choice == buttons.Yes and self.save())
        return True

    def _destination(self, title):
        name, _ = QFileDialog.getSaveFileName(
            self.w, title, "", "KPG 프로젝트 (*.kpg)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not name:
            return None
        path = Path(name)
        if path.suffix.lower() != ".kpg":
            path = Path(name + ".kpg")
        return ProjectFile(path)

    def save(self, *, copy=False):
        if self.w.job:
            return False
        try:
            file = self._destination("새 이름으로 프로젝트 저장") if copy or not self.file else self.file
            if not file:
                return False
            self.snapshot()
            file.save(self.project.encode(file.path))
        except (OSError, InputError) as exc:
            self.w._error(str(exc))
            return False
        warning = ""
        if copy and self.file and self.dirty:
            try:
                self.file.discard_recovery()
            except (InputError, OSError) as exc:
                warning = f"   /   원래 프로젝트의 자동저장본은 유지했습니다. {exc}"
        self.timer.stop()
        self.file = file
        self.dirty = False
        self.remember()
        self.w.refresh_project()
        self.w.status.setText(f"프로젝트 저장 완료   /   {file.path}{warning}")
        return True

    def new(self):
        if self.w.job:
            return
        try:
            file = self._destination("새 프로젝트 만들기")
            if not file or not self._commit():
                return
            project = Project()
            file.save(project.encode(file.path))
        except (OSError, InputError) as exc:
            self.w._error(str(exc))
            return
        self._replace(file, project)
        self.w.status.setText("새 프로젝트에 사진 폴더나 기존 결과를 추가하세요")

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(self.w, "프로젝트 열기", "", "KPG 프로젝트 (*.kpg *.KPG)")
        if name:
            self.open(Path(name))

    def open(self, path):
        if self.w.job or not self._commit():
            return
        try:
            file = ProjectFile(path)
            project = Project.decode(file.read(), file.path)
            recovered = False
            try:
                payload = file.recovery()
                if payload is None and file.backup.exists():
                    raise InputError("자동저장본이 다른 버전의 프로젝트에서 만들어졌습니다")
                backup = Project.decode(payload, file.path) if payload is not None else None
            except (InputError, OSError) as exc:
                self.w._error("자동저장본을 보존하고 마지막 저장본을 임시 프로젝트로 엽니다. "
                              f"변경 사항은 새 파일로 저장하세요.\n{exc}")
                file = None
                backup = None
            if backup is not None:
                buttons = QMessageBox.StandardButton
                choice = QMessageBox.question(
                    self.w, "프로젝트 복구", "마지막 저장 이후의 자동저장본이 있습니다. 복구할까요?\n"
                    "아니요를 선택하면 자동저장본을 버리고 마지막 저장본을 엽니다.",
                    buttons.Yes | buttons.No | buttons.Cancel, buttons.Yes)
                if choice == buttons.Cancel:
                    return
                if choice == buttons.Yes:
                    project, recovered = backup, True
                else:
                    file.discard_recovery()
        except (OSError, InputError) as exc:
            self.w._error(str(exc))
            return
        self._replace(file, project)
        if recovered:
            self.dirty = True
            self.w.save_status.setText("복구됨")
        if self.current:
            self.select(project.index, reopening=True)

    def _replace(self, file, project):
        self.timer.stop()
        self.file, self.project = file, project
        self.dirty = False
        if file:
            self.remember()
        self.w.blank()
        self.w.refresh_project()

    def close(self):
        if not self.w.job and self._commit():
            self._replace(None, Project())

    def finish(self):
        if self._commit():
            return True
        if not self.file:
            return False
        return QMessageBox.question(
            self.w, "저장 실패", "최신 변경 사항을 저장하지 못했습니다. 그래도 종료할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def add(self, path, side=None, *, expected_digest=None):
        """일반 열기와 새 처리 결과를 같은 방식으로 등록한다."""
        def task(job):
            data = Workspace.open(path, side, cancel=job.cancel, log=job.line.emit)
            entry = Entry.create(data, cancel=job.cancel)
            if expected_digest is not None and entry.digest != expected_digest:
                raise InputError("결과 창을 연 뒤 점군이 변경되었습니다. 원본 결과를 다시 확인하세요")
            return data, entry

        def done(pair):
            data, entry = pair
            self.snapshot()
            try:
                self.project.attach(entry)
            except InputError as exc:
                self.w._error(str(exc))
                return
            # 임시 작업에서 파일을 직접 다시 열면 기본 화면으로, 목록에서 고르면 이전 화면으로 간다.
            if not self.file:
                self.current.view = {}
            self._display(data)
            self.changed()
            if data.info:
                self.autosave()

        self.w._run("자료와 원본 파일을 확인하고 있습니다", task, done, reading=True)

    def select(self, index, *, replacement=None, reopening=False):
        if self.w.job or not 0 <= index < len(self.project.entries):
            return
        target = self.project.entries[index]
        if replacement and any(other is not target and other.key == (replacement.absolute(), target.mode)
                               for other in self.project.entries):
            self.w._error("이미 등록된 자료입니다")
            return

        def done(data):
            self.snapshot()
            if replacement:
                self.project.entries[index] = replace(target, path=replacement.absolute())
            self.project.index = index
            self._display(data)
            if not reopening:
                self.changed()

        self.w._run("프로젝트 자료를 확인하고 있습니다",
                    lambda job: target.load(replacement, cancel=job.cancel, log=job.line.emit), done, reading=True)

    def relink(self, index=None):
        if self.w.job or not self.current:
            return
        index = self.project.index if index is None else index
        entry = self.project.entries[index]
        if entry.role == "photos":
            name = QFileDialog.getExistingDirectory(self.w, "이동한 원본 사진 폴더 선택")
        else:
            pattern = {"verified": "ab_manifest.json", "result": "process.json"}.get(
                entry.role, "*" + entry.path.suffix)
            name, _ = QFileDialog.getOpenFileName(self.w, "동일한 자료로 다시 연결", "", f"자료 ({pattern})")
        if name:
            self.select(index, replacement=Path(name))

    def remove(self, index):
        if self.w.job or not 0 <= index < len(self.project.entries):
            return
        target = self.project.entries[index]
        buttons = QMessageBox.StandardButton
        choice = QMessageBox.question(self.w, "프로젝트에서 제외",
                                      f"목록에서 다음 자료를 뺄까요? 디스크의 원본과 결과는 유지됩니다.\n{target.path}",
                                      buttons.Yes | buttons.No, buttons.No)
        if choice != buttons.Yes:
            return
        old_index = self.project.index
        del self.project.entries[index]
        if old_index == index:
            self.project.index = min(index, len(self.project.entries) - 1)
            self.w.blank()
        elif index < old_index:
            self.project.index -= 1
        self.w.refresh_project()
        self.changed()
        if self.current and old_index == index:
            self.select(self.project.index)

    def _display(self, data):
        w = self.w
        self.loading = True
        try:
            w._loaded(data)
            w.set_options(self.current.options)
            state = self.current.view
            if state:
                for i, photo in enumerate(data.photos):
                    if photo.path.name == state.get("photo"):
                        w.photos.setCurrentIndex(w.model.index(i))
                        break
                w.marks.setChecked(state.get("marks", True))
                if w.elevation.isEnabled():
                    w.elevation.setChecked(state.get("height", False))
                w._view(state.get("tab", w.view.currentIndex()))
                w.photo.restore_view(state.get("image"))
                w.cloud.restore_view(state.get("cloud"))
                w.ortho.restore_view(state.get("ortho"))
            w.refresh_project()
        finally:
            self.loading = False
