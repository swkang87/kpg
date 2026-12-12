"""실행 기록과 결과 파일의 대응을 확인한다. 해시는 발행자 서명이 아니다."""
from hashlib import sha256
import json
from pathlib import Path
from stat import S_ISREG

from .cloud_index import hash_file
from .config import InputError
from .field_tasks import TASKS, _unique


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()


def regular(path):
    if not S_ISREG(path.lstat().st_mode) or path.is_symlink():
        raise InputError(f"일반 파일만 사용할 수 있습니다. {path.name}")
    return path


def read_record(path, limit=16 * 1024**2):
    if regular(path).stat().st_size > limit:
        raise InputError(f"기록 파일이 너무 큽니다. {path.name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
        if isinstance(data, dict):
            fingerprint(data)  # NaN, 무한대와 잘못된 문자열 거부
            return data
    except (ValueError, RecursionError) as exc:
        raise InputError(f"기록을 읽을 수 없습니다. {path.name} {exc}") from exc
    raise InputError(f"기록 형식이 다릅니다. {path.name}")


def seal(folder, record, cancel=None):
    artifacts = {f.name: hash_file(regular(f), cancel) for f in sorted(folder.iterdir())}
    if "task.json" in artifacts or "settings.json" not in artifacts:
        raise InputError("작업 기록 또는 설정 파일을 확인하세요")
    record["artifacts"] = artifacts
    record["record_sha256"] = fingerprint(record)
    (folder / "task.json").write_text(json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False)
                                     + "\n", encoding="utf-8")


def verify_result(folder: Path, cancel=None):
    """등록된 파일만 검사한다. 사용자가 추가한 메모는 성과품으로 취급하지 않는다."""
    folder = Path(folder)
    if not folder.is_dir() or folder.is_symlink():
        raise InputError("원본 결과 폴더를 선택하세요")
    record = read_record(folder / "task.json")
    command = record.get("command")
    if (record.get("format") != "KPG-result-1" or not isinstance(command, str) or command not in TASKS
            or any(not isinstance(record.get(k), dict) for k in ("options", "inputs", "summary"))):
        raise InputError("지원하는 현장 작업의 task.json을 선택하세요")
    if record.get("version") == "0.10.0" and "artifacts" not in record and "record_sha256" not in record:
        return record
    digest = record.pop("record_sha256", None)
    if not digest or digest != fingerprint(record):
        raise InputError("작업 기록(task.json)이 변경되었거나 해시가 없습니다")
    record["record_sha256"] = digest
    artifacts = record.get("artifacts")
    if not isinstance(artifacts, dict) or "settings.json" not in artifacts:
        raise InputError("성과품 목록이 없거나 손상됐습니다")
    for name, expected in artifacts.items():
        if (not name or name in (".", "..", "task.json") or any(c in name for c in "/\\:\0")
                or hash_file(regular(folder / name), cancel) != expected):
            raise InputError(f"성과품이 바뀌었습니다. 원본 결과를 확인하세요. {name}")
    return record
