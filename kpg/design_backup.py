"""설계 편집기에서 계산한 변경분의 로컬 안전 사본. 원본과 결과물은 읽기만 한다."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from designcore.project import parse_json

from .design_document import State
from .design_task import _digest, _verify_inputs
from .project_io import _install, _locked, _read


KEEP = 5
MAX_BYTES = 8 * 1024 * 1024
_FORMAT = "KPG-design-backup/1"
_TIME = "%Y%m%dT%H%M%S%fZ"
_NAME = re.compile(r"([0-9]{8}T[0-9]{12}Z)-([0-9a-f]{64})\.json")
_ROAD = {"profile", "templates", "template", "changes", "overrides", "section_edits", "additional_stations_m",
         "standards", "geometry_checks", "geometry_reviews", "ground_levels", "cross_detail"}
_SITE = {"axis", "blocks"}


def location():
    """원본 폴더나 배포 폴더에 임의의 파일을 만들지 않는다."""
    from . import office_trial
    if office_trial.root is not None:
        return office_trial.root / "자동사본"
    windows = os.name == "nt"
    path = os.environ.get("LOCALAPPDATA" if windows else "XDG_STATE_HOME")
    if path and Path(path).is_absolute():
        base = Path(path)
    else:
        base = Path.home() / ("AppData/Local" if windows else ".local/state")
    return base / "KPG" / "DesignRecovery"


def _identity(path):
    return _digest(os.path.normcase(str(path)).encode("utf-8"))


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


class Backups:
    """한 원본 경로별로 보관한다. 원본과 참조의 내용은 별도 지문으로 구별한다."""

    def __init__(self, document):
        self.doc = document
        self.key = _identity(document.source)
        self.base = _digest(_encode(sorted((_identity(p), h) for p, h in document.tracked.items())))
        self.fields = _SITE if document.site else _ROAD

    @property
    def folder(self):
        path = location() / self.key[:32]
        if path.resolve() != path:
            raise ValueError("자동 사본 보관 폴더에 링크가 있습니다.")
        return path

    def entries(self):
        """파일을 선택한 뒤에는 그 이름에 포함된 내용 지문까지 대조한다."""
        try:
            names = [p for p in self.folder.iterdir() if _NAME.fullmatch(p.name)]
        except FileNotFoundError:
            return []
        return sorted(names, reverse=True)

    @staticmethod
    def label(path):
        stamp, digest = path.stem.split("-")
        try:
            dt = datetime.strptime(stamp, _TIME).replace(tzinfo=timezone.utc).astimezone()
        except (ValueError, OverflowError, OSError):
            return f"잘못된 시각    ·    {digest[:8]}"
        return f"{dt:%Y-%m-%d  %H:%M:%S}    ·    {digest[:8]}"

    def _read(self, path):
        if path.parent != self.folder or not (match := _NAME.fullmatch(path.name)):
            raise ValueError("이 설계의 자동 사본을 선택하세요.")
        raw = _read(path)
        if raw is None:
            raise ValueError("선택한 자동 사본이 없습니다. 목록을 다시 확인하세요.")
        if len(raw) > MAX_BYTES or _digest(raw) != match[2]:
            raise ValueError("자동 사본이 손상되었거나 변경되었습니다. 다른 사본을 선택하세요.")
        data = parse_json(raw.decode("utf-8"))
        if (not isinstance(data, dict) or data.keys() != {"format", "source", "base", "created", "project", "alignment"}
                or data["format"] != _FORMAT or data["source"] != self.key or data["created"] != match[1]
                or not isinstance(data["project"], dict) or not data["project"].keys() <= self.fields):
            raise ValueError("자동 사본의 형식이나 대상 설계가 다릅니다.")
        datetime.strptime(data["created"], _TIME)
        return data

    def store(self, state):
        """미리보기를 통과한 상태만 받는다. 편집 가능한 항목 밖의 변경은 누락시키지 않는다."""
        def fixed(obj):
            return {k: v for k, v in obj.items() if k not in self.fields}

        if fixed(state.project) != fixed(self.doc.initial.project):
            raise ValueError("자동 사본이 지원하지 않는 설계 항목이 바뀌었습니다.")
        _verify_inputs(self.doc.tracked)
        data = dict(format=_FORMAT, source=self.key, base=self.base,
                    project={k: v for k, v in state.project.items() if k in self.fields},
                    alignment=state.alignment)
        folder = self.folder
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _locked(folder / "save"):
            entries = self.entries()
            now = datetime.now(timezone.utc)
            if entries:
                try:
                    last = self._read(entries[0])
                except (ValueError, OSError):
                    pass  # 앞선 손상 사본 때문에 다음 백업까지 막지 않는다.
                else:
                    prior = datetime.strptime(last.pop("created"), _TIME).replace(tzinfo=timezone.utc)
                    if last == data:
                        return entries[0]
                    # 시간 동기화로 시계가 잠시 역행해도 새 사본이 먼저 정리되지 않는다.
                    if now <= prior:
                        now = prior + timedelta(microseconds=1)
            stamp = now.strftime(_TIME)
            raw = _encode(dict(data, created=stamp))
            if len(raw) > MAX_BYTES:
                raise ValueError("자동 사본이 8 MiB를 넘습니다. 새 판 저장을 이용하세요.")
            target = folder / f"{stamp}-{_digest(raw)}.json"
            stream = NamedTemporaryFile(dir=folder, prefix=".kpg-", delete=False)
            staged = Path(stream.name)
            try:
                with stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                _install(staged, target, raw, None)
            finally:
                staged.unlink(missing_ok=True)
            # 발행 후에만 정리한다. 타 파일, 링크, 손상 사본은 삭제하지 않는다.
            for old in entries[KEEP-1:]:
                try:
                    self._read(old)
                except (ValueError, FileNotFoundError):
                    continue
                old.unlink()
        return target

    def restore(self, path):
        """사본의 계산값은 사용하지 않고 열어 둔 원본으로 다시 계산한다."""
        data = self._read(path)
        if data["base"] != self.base:
            raise ValueError("자동 사본을 만들 때와 원본 또는 참조 파일이 다릅니다.")
        initial = self.doc.initial
        axis = data["alignment"]
        if (initial.alignment is None and axis is not None
                or initial.alignment is not None and not isinstance(axis, dict)):
            raise ValueError("자동 사본의 평면선형 형식이 다릅니다.")
        project = deepcopy(initial.project)
        for key in self.fields - data["project"].keys():
            project.pop(key, None)
        project.update(data["project"])
        state = State(project, axis)
        return state, self.doc.preview(state)
