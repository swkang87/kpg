"""보관 대장과 복구 범위가 다른 증거를 대조한다. 접수증에는 현장명·경로·좌표가 없다."""
import json
import os
from pathlib import Path

from .design_road import _fields
from .evidence import read_record


def locations(path, cfg):
    _fields(cfg, "archive receipts")
    result = {}
    for name, raw in cfg.items():
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("별도 기록·제출자 접수증 경로를 지정하세요")
        folder = Path(path).resolve().parent / raw
        if folder.is_symlink():
            raise ValueError("접수증 경로에는 링크를 쓸 수 없습니다")
        result[name] = str(folder.resolve())
    a, b = map(Path, (result["archive"], result["receipts"]))
    if (a.is_relative_to(b) or b.is_relative_to(a) or
            any(Path(path).resolve().is_relative_to(f) for f in (a, b))):
        raise ValueError("보관 대장, 별도 기록과 제출자 접수증을 분리하세요")
    return result


def receipt(book, event):
    return dict(format="KPG-receipt/1", registry=book.config["id"], number=event["number"],
                sha256=event["sha256"], received=event["received"])


def verify(book, evidence):
    number = evidence.get("number")
    if (type(number) is not int or not 1 <= number <= len(book.events)
            or receipt(book, book.events[number-1]) != evidence):
        raise ValueError("대장 되돌림 의심 · 제출자 접수증이 현재 대장에 없습니다")


def _copies(book, key):
    return Path(book.config["custody"][key]) / book.config["id"]


def _records(book, key):
    # 묶음별 마지막 접수는 보관자 쪽에만 둔다. 제출자에게는 순번과 지문만 반환한다.
    latest = {}
    for event in book.events:
        entry = receipt(book, event)
        if key == "archive":
            if event["action"] == "observation":
                latest[event["stream"]] = dict(sequence=event["data"]["sequence"], sha256=event["sha256"])
            entry["bundles"] = latest.copy()
        yield f'{event["number"]:09}.json', entry


def check(book):
    if "custody" not in book.config:
        return
    for key in ("archive", "receipts"):
        folder = _copies(book, key)
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("별도 기록 또는 제출자 접수증 없음 · 독립 대조 보류")
        actual = set(folder.iterdir())
        count = len(book.events)
        if len(actual) != count:
            raise ValueError(f"대장 되돌림 의심 · {key} {len(actual)}건, 대장 {count}건, "
                             f"차이 {abs(len(actual)-count)}건")
        for name, value in _records(book, key):
            path = folder / name
            if path not in actual or path.is_symlink() or not path.is_file() or read_record(path) != value:
                raise ValueError(f"대장 되돌림 의심 · {key} {name} 순번·지문 불일치")


def publish(book, start):
    if len(book.events) == start or "custody" not in book.config:
        return
    # 외부 기록을 먼저 내구화한다. 쓰기·DB 커밋 도중 중단되면 자동 복구하지 않고 다음 대조에서 보류한다.
    for key in ("archive", "receipts"):
        folder = _copies(book, key)
        if not start:
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, value in _records(book, key):
            if value["number"] > start:
                with (folder / name).open("x", encoding="utf-8") as f:
                    json.dump(value, f, ensure_ascii=False, allow_nan=False)
                    f.flush()
                    os.fsync(f.fileno())


def inspect(registry, copies=()):
    from .trial_register import transaction
    with transaction(registry) as book:
        if "custody" not in book.config:
            raise ValueError("별도 기록 없는 대장 · 독립 대조 보류")
        for path in copies:
            verify(book, read_record(Path(path)))
        return receipt(book, book.events[-1])


def witness(book, latest, copies):
    """자동 기록과 분리해 제출자가 제시한 해당 시험의 마지막 제출 접수증만 센다."""
    paths = [Path(p) for p in book.config["custody"].values()]
    found = False
    for path in map(Path, copies):
        doc = read_record(path)
        verify(book, doc)
        if doc["number"] != latest["number"]:
            continue
        if (path.is_symlink() or path.stat().st_nlink != 1
                or any(path.resolve().is_relative_to(folder) for folder in paths)):
            raise ValueError("자동 보관 폴더 밖에 따로 받은 제출자 접수증이 필요합니다")
        found = True
    return found
