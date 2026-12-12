"""한 현장의 사진 묶음, 검증 입력, 결과 파일과 마지막 화면을 연결하는 KPG 문서."""
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

from . import cloud_index, engine
from .config import InputError
from .measure_record import Record
from .photo_identity import check_identity, make_identity, validate_identity
from .workspace import Workspace

FORMAT = "KPG"
VERSION = 1


@dataclass(frozen=True)
class Options:
    quality: str = "high"
    ground: bool = True
    resolution: float = 5.0
    concurrency: int = 4

    def __post_init__(self):
        engine.validate_options(self.quality, self.ground, self.resolution, self.concurrency)


def _relative(path, base):
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # Windows의 다른 드라이브
        return str(path)


def _file(path, role):
    if role == "photos":
        return path.is_dir() and not (path / "process.json").is_file()
    if role == "verified":
        return path.name == "ab_manifest.json"
    if role == "result":
        return path.name == "process.json"
    return role == "external" and path.suffix.lower() in {".las", ".laz", ".tif", ".tiff"}


def _options(data):
    return Options(**{key: data.info[key] for key in asdict(Options()) if key in data.info})


def _digest(path, role, mode, *, source_hash=None, cancel=None):
    if role == "photos":
        return ""
    if role != "result":
        return source_hash.get(path, cancel) if source_hash else cloud_index.hash_file(path, cancel)
    # 결과를 옮긴 경우 처리 기록뿐 아니라 연결한 사본과 두 산출물까지 같은지 확인한다.
    root = path.parent
    files = [path, root / engine.CLOUD, root / engine.ORTHO]
    if mode in ("A", "B"):
        files.extend(root / name for name in engine.INPUT_FILES)
    files.extend(sorted(engine.photo_files(root / "images"), key=lambda p: p.name))
    digest = hashlib.sha256()
    for item in files:
        if item.is_symlink() or not item.is_file():
            raise InputError(f"처리 폴더에 필요한 파일이 없습니다. {item}")
        digest.update(item.relative_to(root).as_posix().encode("utf-8") + b"\0")
        if item == root / engine.CLOUD and source_hash:
            value = source_hash.get(item, cancel)
        else:
            value = cloud_index.hash_file(item, cancel)
        digest.update(bytes.fromhex(value))
    if source_hash:
        source_hash.check(root / engine.CLOUD)
    return digest.hexdigest()


@dataclass
class Entry:
    path: Path
    role: str
    mode: str
    stamp: str
    identity: dict[str, str] = field(default_factory=dict)
    digest: str = ""
    options: Options = field(default_factory=Options)
    view: dict = field(default_factory=dict)
    measurements: list[Record] = field(default_factory=list)

    @property
    def key(self):
        return self.path, self.mode

    @property
    def title(self):
        if self.role == "photos":
            return self.path.name
        if self.role == "verified":
            return f"검증 입력 {self.mode}"
        if self.role == "external":
            return self.path.name
        mode = "예비" if self.mode == "raw" else self.mode
        return f"{mode} 결과  ·  {self.stamp[5:16].replace('T', ' ')}"

    @classmethod
    def create(cls, data: Workspace, *, cancel=None):
        path = data.path
        if data.info:
            path, role = path / "process.json", "result"
        elif data.verified:
            path, role = data.verified / "ab_manifest.json", "verified"
        else:
            role = "photos" if data.is_input else "external"
        stamp = datetime.now().astimezone()
        if data.info.get("started"):
            stamp = datetime.fromisoformat(data.info["started"]).astimezone()
        identity = make_identity(data.photos) if data.is_input else {}
        if data.verified and identity != json.loads(path.read_text(encoding="utf-8")).get("images"):
            raise InputError("검증한 비교시험의 사진과 다릅니다")
        source_hash = data.cloud.index.source_hash if data.cloud and data.cloud.index else None
        return cls(path, role, data.mode, stamp.isoformat(timespec="seconds"), identity,
                   _digest(path, role, data.mode, source_hash=source_hash, cancel=cancel), _options(data))

    def load(self, replacement: Path | None = None, *, cancel=None, log=lambda line: None):
        """경로를 바꿀 때에도 저장한 원본과 일치해야 한다. 성공 전에는 문서를 바꾸지 않는다."""
        path = replacement.absolute() if replacement else self.path
        if not _file(path, self.role):
            raise InputError(f"연결한 자료의 위치와 형식을 확인하세요. {path}")
        source_hash = None
        if self.role != "photos":
            if not path.is_file() or path.is_symlink():
                raise InputError(f"저장한 자료와 파일이 다르거나 이동했습니다. {path}")
            # 문서의 확인값은 비교에만 사용한다. 이번에 직접 읽은 원본만 색인과 공유한다.
            if self.role == "result":
                source_hash = cloud_index.SourceHash(path.parent / engine.CLOUD)
            elif path.suffix.lower() in (".las", ".laz"):
                source_hash = cloud_index.SourceHash(path)
            if _digest(path, self.role, self.mode, source_hash=source_hash, cancel=cancel) != self.digest:
                raise InputError(f"저장한 자료와 파일이 다르거나 이동했습니다. {path}")
        data = Workspace.open(path, self.mode if self.role == "verified" else None,
                              cancel=cancel, log=log, source_hash=source_hash)
        if source_hash:
            source_hash.check(data.cloud_file)
        if data.mode != self.mode:
            raise InputError("저장된 처리 방식과 자료가 일치하지 않습니다")
        if data.info and self.options != _options(data):
            raise InputError("결과의 처리 설정이 프로젝트 기록과 다릅니다")
        if data.is_input:
            check_identity(data.photos, self.identity)
        return data

    def encode(self, base):
        return dict(path=_relative(self.path, base), role=self.role, mode=self.mode, stamp=self.stamp,
                    identity=self.identity, digest=self.digest, options=asdict(self.options), view=self.view,
                    measurements=[m.encode() for m in self.measurements])

    @classmethod
    def decode(cls, item, base):
        path = item["path"]
        if not isinstance(path, str) or not path.strip() or "\0" in path:
            raise InputError("프로젝트의 자료 경로를 확인하세요")
        path = Path(os.path.abspath(base / path))
        role, mode = item["role"], item["mode"]
        modes = {"photos": ("raw",), "verified": ("A", "B"), "result": ("raw", "A", "B"),
                 "external": ("external",)}
        if mode not in modes[role] or (role != "photos" and not _file(path, role)):
            raise InputError("프로젝트의 입력과 처리 방식이 일치하지 않습니다")
        stamp = item["stamp"]
        datetime.fromisoformat(stamp)
        identity, digest = item["identity"], item["digest"]
        if role in ("photos", "verified"):
            validate_identity(identity)
        elif identity != {}:
            raise InputError("결과에는 입력 사진 목록을 지정할 수 없습니다")
        if (role == "photos" and digest != "") or (role != "photos" and not re.fullmatch("[a-f0-9]{64}", digest)):
            raise InputError("프로젝트의 파일 확인값을 읽을 수 없습니다")
        options = Options(**item["options"])
        if mode in ("A", "B") and options != Options():
            raise InputError("비교시험의 처리 설정을 바꿀 수 없습니다")
        view = item["view"]
        if not isinstance(view, dict) or type(view.get("tab", 0)) is not int or view.get("tab", 0) not in range(3):
            raise InputError("프로젝트의 화면 기록을 읽을 수 없습니다")
        for key in ("height", "marks"):
            if key in view and type(view[key]) is not bool:
                raise InputError("프로젝트의 표시 방식을 확인하세요")
        saved = item.get("measurements", [])
        cloud = role == "result" or (role == "external" and path.suffix.lower() in (".las", ".laz"))
        if not isinstance(saved, list) or (saved and not cloud):
            raise InputError("점군에 연결된 측정 기록을 확인하세요")
        return cls(path, role, mode, stamp, identity, digest, options, view, [Record.decode(m) for m in saved])


@dataclass
class Project:
    entries: list[Entry] = field(default_factory=list)
    index: int = -1

    @property
    def current(self):
        return self.entries[self.index] if self.index >= 0 else None

    def attach(self, entry):
        for i, previous in enumerate(self.entries):
            if previous.key == entry.key:
                if entry.identity != previous.identity or entry.digest != previous.digest:
                    raise InputError("같은 경로의 자료가 바뀌었습니다. 원본을 확인하거나 새 프로젝트를 만드세요")
                self.index = i
                return
        self.index = len(self.entries)
        self.entries.append(entry)

    def encode(self, path):
        return dict(format=FORMAT, version=VERSION, index=self.index,
                    entries=[entry.encode(path.parent) for entry in self.entries])

    @classmethod
    def decode(cls, payload, path):
        try:
            if payload["format"] != FORMAT or type(payload["version"]) is not int or payload["version"] != VERSION:
                raise InputError("KPG 프로젝트 형식 또는 버전을 지원하지 않습니다")
            items, index = payload["entries"], payload["index"]
            if not isinstance(items, list) or type(index) is not int or index not in (range(len(items)) if items else [-1]):
                raise InputError("프로젝트의 작업 목록과 선택 위치를 확인하세요")
            entries = [Entry.decode(item, path.parent) for item in items]
            if len({entry.key for entry in entries}) != len(entries):
                raise InputError("같은 자료가 프로젝트에 두 번 등록됐습니다")
            return cls(entries, index)
        except InputError:
            raise
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            raise InputError("KPG 프로젝트에 필요한 항목이 없거나 형식이 올바르지 않습니다") from exc
