"""프로젝트 본문과 수동 저장 전의 복구 사본을 구분해 기록한다."""
from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .config import InputError


MAX_BYTES = 32 * 1024 * 1024


def _read(path):
    """없는 파일과 링크를 구별하고 특수 파일이나 지나치게 큰 파일은 열지 않는다."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise InputError(f"링크가 아닌 일반 프로젝트 파일이 필요합니다. {path}")
    if info.st_size > MAX_BYTES:
        raise InputError(f"프로젝트 파일이 너무 큽니다. {path}")
    with path.open("rb") as stream:
        raw = stream.read(info.st_size + 1)
    if len(raw) != info.st_size:
        raise InputError(f"읽는 도중에 프로젝트 파일이 바뀌었습니다. {path}")
    return raw


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("유한한 숫자만 허용됩니다")
    return value


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("중복된 JSON 항목입니다")
    return result


def _decode(raw, path):
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_object,
                          parse_float=_finite, parse_constant=_finite)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"프로젝트 JSON을 읽을 수 없습니다. {path} ({exc})") from exc
    if not isinstance(data, dict):
        raise InputError(f"프로젝트 JSON 최상위에 객체가 필요합니다. {path}")
    return data


def _encode(data):
    if not isinstance(data, dict):
        raise InputError("프로젝트 내용은 JSON 객체여야 합니다")
    try:
        raw = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise InputError(f"프로젝트 내용을 JSON으로 저장할 수 없습니다. {exc}") from exc
    if len(raw) > MAX_BYTES:
        raise InputError("프로젝트 파일이 너무 큽니다")
    return raw


def _digest(raw):
    return sha256(raw).hexdigest() if raw is not None else None


@contextmanager
def _locked(path):
    """다른 창의 검사와 교체가 엇갈리지 않게 한다. 비정상 종료 시에도 OS가 잠금을 푼다."""
    if os.name == "nt":
        try:
            fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_EXCL | os.O_TEMPORARY | os.O_RDWR)
        except FileExistsError as exc:
            raise InputError("다른 창에서 프로젝트를 저장하고 있습니다") from exc
    else:
        import fcntl
        fd = os.open(path.parent, os.O_RDONLY)
    try:
        if os.name != "nt":
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class ProjectFile:
    def __init__(self, path: Path):
        self.path = Path(os.path.abspath(path))
        if self.path.suffix.lower() != ".kpg":
            raise InputError("프로젝트 파일 확장자는 .kpg입니다")
        self.backup = self.path.with_suffix(self.path.suffix + ".autosave")
        self._revision = None
        self._seen = None

    def _check_folder(self):
        if self.path.parent.resolve() != self.path.parent:
            raise InputError(f"링크를 거치지 않는 실제 폴더를 선택하세요. {self.path.parent}")

    def read(self) -> dict:
        self._check_folder()
        raw = _read(self.path)
        if raw is None:
            raise InputError(f"프로젝트 파일이 없습니다. {self.path}")
        data = _decode(raw, self.path)
        self._revision = _digest(raw)
        self._seen = None
        return data

    def recovery(self) -> dict | None:
        self._check_folder()
        if self._revision is None or _digest(_read(self.path)) != self._revision:
            return None
        raw = _read(self.backup)
        self._seen = _digest(raw)
        if raw is None:
            return None
        data = _decode(raw, self.backup)
        base = data.get("base")
        if (not isinstance(base, str) or len(base) != 64 or any(c not in "0123456789abcdef" for c in base)
                or not isinstance(data.get("payload"), dict)):
            raise InputError(f"자동저장 파일 형식이 올바르지 않습니다. {self.backup}")
        return data["payload"] if base == self._revision else None

    def _check_revisions(self):
        if _digest(_read(self.path)) != self._revision:
            raise InputError("기존 프로젝트가 있거나 다른 창에서 변경했습니다. 다시 열거나 다른 이름으로 저장하세요")
        if _digest(_read(self.backup)) != self._seen:
            raise InputError("다른 창에서 자동저장 파일을 변경했습니다. 프로젝트를 다시 확인하세요")

    def _publish(self, target, data):
        """교체 직전에 두 파일을 확인한다. 임시 파일은 대상과 같은 디스크에 쓴다."""
        self._check_folder()
        raw = _encode(data)
        temp = NamedTemporaryFile(dir=target.parent, prefix=".kpg-", delete=False)
        staged = Path(temp.name)
        try:
            with temp:
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
            with _locked(self.path):
                self._check_revisions()
                if target == self.path:
                    self._revision = _install(staged, target, raw, self._revision)
                    self._discard()
                else:
                    self._seen = _install(staged, target, raw, self._seen)
        finally:
            staged.unlink(missing_ok=True)

    def save(self, payload: dict) -> None:
        self._publish(self.path, payload)

    def autosave(self, payload: dict) -> None:
        if not self._revision or not isinstance(payload, dict):
            raise InputError("프로젝트를 먼저 열거나 저장하고 JSON 객체를 자동저장하세요")
        # 같은 편집 내용도 매번 다른 기록으로 구별해 이전 창이 새 사본을 지우지 않게 한다.
        self._publish(self.backup, {"base": self._revision, "id": uuid4().hex, "payload": payload})

    def _discard(self):
        if self._seen:
            self.backup.unlink()
            self._seen = None

    def discard_recovery(self) -> None:
        self._check_folder()
        with _locked(self.path):
            self._check_revisions()
            self._discard()


def _install(staged, target, raw, previous):
    if previous:
        os.replace(staged, target)
    elif os.name == "nt":
        os.rename(staged, target)  # Windows의 rename은 기존 대상을 덮어쓰지 않는다.
    else:
        os.link(staged, target)
        staged.unlink()
    return _digest(raw)
