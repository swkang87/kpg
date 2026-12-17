"""새 판과 함께 이동하는 원본, 편집 상태 및 순서대로 누적한 저장 이력."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from math import isclose, isfinite
from pathlib import Path
import re
import stat

from designcore.project import parse_json
from designcore.quantity_warnings import validate_limits
from designcore.revisions import fingerprint

from .design_document import Document, State
from .report import sha256


_FORMAT = "KPG-design-history/1"
NRP_NOTICE = ("RP5 원본(.nrp)은 열기와 저장을 지원하지 않습니다. "
              "RP5에서 원본 사본을 열거나 KPG 저장판 폴더를 선택하세요.")
_JSON_LIMIT = 64 * 1024**2
_REFERENCES = {"alignment", "terrain", "reference", "pavement_boundary"}
# 발행할 때 Document._write_sources가 새 판번호와 검토 기록 등으로 대체한 편집기 값.
_REPLACED = {"revision", "scenario_role", "base_revision", "change_note",
             "geometry_checks", "geometry_reviews"}
_ENTRY = {"saved_at", "original_revision", "revision", "note", "cut_m3", "fill_m3", "change_sha256"}
_FILE = re.compile(r"changes\.(?:json|csv)|(?:input|output)/[A-Za-z0-9_][A-Za-z0-9_.-]*")
_HEX = re.compile("[a-f0-9]{64}")


def _require(condition, reason):
    if not condition:
        raise ValueError(f"설계 작업 기록을 확인하세요. {reason}")


def _regular(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.resolve(strict=True) == path,
             f"링크가 아닌 일반 파일이 필요합니다. {path.name}")
    return info


def _bytes(path):
    _require(_regular(path).st_size <= _JSON_LIMIT, f"JSON이 64 MiB를 넘습니다. {path.name}")
    with path.open("rb") as f:
        raw = f.read(_JSON_LIMIT + 1)
    _require(len(raw) <= _JSON_LIMIT, "읽는 중 파일 크기가 달라졌습니다.")
    return raw


def _read(path):
    data = parse_json(_bytes(path).decode("utf-8-sig"))
    _require(isinstance(data, dict), f"JSON 객체가 필요합니다. {path.name}")
    return data


def _write(path, data):
    if not isinstance(data, bytes):
        data = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    _require(len(data) <= _JSON_LIMIT, f"JSON이 64 MiB를 넘습니다. {path.name}")
    with path.open("xb") as f:
        f.write(data)


def _folders(folder):
    for root in (folder, folder/"input", folder/"output"):
        _require(root.resolve(strict=True) == root and root.is_dir(), "실제 작업 폴더를 선택하세요.")


def _files(folder, names):
    # 사용자가 선택한 폴더 안에서 발행한 두 하위 폴더의 파일만 확인한다.
    files = {}
    for name in names:
        _require(_FILE.fullmatch(name) and not name.endswith("."), "파일 이름 또는 상대경로 오류")
        path = folder/name
        _regular(path)
        files[name] = sha256(path)
    return files


def _names(original):
    """원문에 적힌 외부 경로를 열지 않는다. 사본 이름은 형식과 역할로 결정한다."""
    version = original["schema_version"]
    _require(version in ("KPG-road/1", "KPG-site/1"), "원본 형식 오류")
    keys = _REFERENCES.intersection(original)
    site = version == "KPG-site/1"
    _require(keys == {"terrain"} if site else {"terrain", "alignment"} <= keys, "원본 참조 목록 오류")
    names = {}
    for key in keys:
        source = original[key]["path"]
        _require(isinstance(source, str) and source.strip(), "원본 참조 파일명 오류")
        ext = ".dxf" if source.lower().endswith(".dxf") else ".json" if key == "alignment" else ".csv"
        if key == "terrain" and original[key].get("kind") == "tin_link":
            ext = ".kpgtin"
        names[key] = key + ext
    return ("site.json" if site else "road.json"), names


def _relocate(original, names, digests):
    data = deepcopy(original)
    _require(digests.keys() == names.keys(), "원본 참조 지문 목록 오류")
    for key, name in names.items():
        if name == "alignment.json":
            name = "initial_alignment.json"
        spec = data[key]
        _require(spec.get("sha256", digests[key]) == digests[key], "참조 지문 불일치")
        spec.update(path=name, sha256=digests[key])
    return data


def _summary(report, saved_at, digest):
    return dict(saved_at=saved_at, original_revision=report["original_revision"], revision=report["revision"],
                note=report.get("note", ""), cut_m3=report["cut_m3"]["after"],
                fill_m3=report["fill_m3"]["after"], change_sha256=digest)


def _entries(records):
    _require(isinstance(records, list) and records, "저장 이력 누락")
    prior = None
    for row in records:
        _require(isinstance(row, dict) and row.keys() == _ENTRY, "저장 이력 항목 오류")
        when = datetime.fromisoformat(row["saved_at"])
        _require(when.tzinfo is not None and (prior is None or when > prior), "저장 순서 오류")
        prior = when
        _require(row["original_revision"] == records[0]["original_revision"]
                 and all(isinstance(row[k], str) and row[k].isprintable() and row[k].strip()
                         for k in ("revision", "original_revision"))
                 and isinstance(row["note"], str) and row["note"].isprintable() and len(row["note"]) <= 240
                 and _HEX.fullmatch(row["change_sha256"]), "판번호, 메모 또는 지문 오류")
        for key in ("cut_m3", "fill_m3"):
            value = row[key]
            _require(value is None or type(value) in (float, int) and isfinite(value) and value >= 0,
                     "과거 판의 물량 오류")
    return prior


def _history(path):
    _require(path.name == "history.json", "해당 판의 history.json을 선택하세요.")
    data = _read(path)
    check = data.pop("history_sha256", None)
    _require(data.keys() == {"format", "editing", "entries", "limits", "files"}
             and data["format"] == _FORMAT and check == fingerprint(data), "형식 또는 지문 불일치")
    _require(isinstance(data["files"], dict) and isinstance(data["limits"], dict)
             and isinstance(data["editing"], dict) and data["editing"].keys() <= _REPLACED, "필드 오류")
    _entries(data["entries"])
    return data


def _ledger(report, files, filename):
    summary = report.get("ledger", {})
    paths = {"path": "ledger.xlsx", "json_path": "ledger.json", "project_path": "ledger_project.json"}
    if summary.get("previous_path") is not None:
        paths["previous_path"] = "ledger_previous.json"
    if summary.get("path") is None:
        _require(not any(summary.get(k) for k in paths), "발행되지 않은 토적표의 경로 오류")
        return
    for key, name in paths.items():
        _require(summary.get(key) == "output/" + name, "토적표 경로 오류")
    _require(summary["files"] == {name: files["output/" + name] for name in paths.values()}
             and summary["source_sha256"] == report["source_sha256"]
             and summary["design_sha256"] == files["output/" + filename], "토적표 지문 불일치")


def save_history(folder: Path, document: Document, state: State, report: dict, limits: dict) -> None:
    """발행 전 작업 폴더에 기록한다. 지형, 대조 야장과 DXF는 input의 사본을 공유한다."""
    root = Path(folder).absolute()
    _folders(root)
    inputs = root/"input"
    source = getattr(document, "_history_source", document.source)
    _write(inputs/"source.txt", _bytes(source))
    if document.initial.alignment is not None:
        _write(inputs/"initial_alignment.json", _bytes(document.files["alignment"]))
    original = _read(inputs/"source.txt")
    filename, names = _names(original)
    baseline = _relocate(original, names, report["original_files"])
    _write(inputs/"initial.json", baseline)
    members = ["changes.json", "changes.csv"]
    for name in ("input", "output"):
        members.extend(f"{name}/{p.name}" for p in (root/name).iterdir())
    files = _files(root, members)
    _require(files["input/source.txt"] == report["source_sha256"], "원본 JSON 변경")
    for key in names:
        _require(files["input/" + baseline[key]["path"]] == report["original_files"][key], "원본 참조 변경")
    _require(_read(root/"changes.json") == report, "변경 내역 불일치")
    _ledger(report, files, filename)
    entries = list(getattr(document, "history_entries", []))
    now = datetime.now(timezone.utc)
    if entries:
        now = max(now, _entries(entries) + timedelta(microseconds=1))
    entries.append(_summary(report, now.isoformat(), files["changes.json"]))
    _entries(entries)
    editing = {k: v for k, v in state.project.items() if k in _REPLACED}
    record = dict(format=_FORMAT, entries=entries, editing=editing, files=files, limits=validate_limits(limits))
    _write(root/"history.json", dict(record, history_sha256=fingerprint(record)))


def commit_history(document: Document, folder: Path) -> None:
    """작업 폴더의 발행 성공 후에만 현재 세션의 저장 목록을 갱신한다."""
    document.history_entries = _history(Path(folder).absolute()/"history.json")["entries"]


def _inputs(root, record, report):
    files = record["files"]
    _require(_files(root, files) == files, "사본 또는 결과 파일의 지문 불일치")
    _require({"changes.json", "changes.csv", "input/initial.json", "input/source.txt"} <= files.keys(),
             "변경 이력 또는 원본 사본 누락")
    inputs = root/"input"
    original = _read(inputs/"source.txt")
    filename, names = _names(original)
    baseline = _relocate(original, names, report["original_files"])
    saved = _read(inputs/filename)
    _require(f"output/{filename}" in files and f"input/{filename}" in files
             and _read(inputs/"initial.json") == baseline and names.keys() == _REFERENCES.intersection(saved),
             "원본과 복원용 입력이 다릅니다.")
    for key, name in names.items():
        spec = baseline[key]
        _require(files["input/"+spec["path"]] == spec["sha256"]
                 and saved[key] == dict(spec, path=name, sha256=files["input/"+name]),
                 "참조 파일의 이름 또는 지문 불일치")
    _require(report["format"] == "KPG-edit/1" and report["source_sha256"] == files["input/source.txt"]
             and original["revision"] == report["original_revision"] and saved["revision"] == report["revision"],
             "원본 또는 저장한 판번호 불일치")
    entry = record["entries"][-1]
    _require(entry == _summary(report, entry["saved_at"], files["changes.json"]), "마지막 저장 이력 불일치")
    _ledger(report, files, filename)
    return saved


def _restore(path):
    root = path.parent
    _folders(root)
    record = _history(path)
    limits = validate_limits(record["limits"])
    report = _read(root/"changes.json")
    saved = _inputs(root, record, report)
    inputs = root/"input"
    doc = Document(inputs/"initial.json")
    if "input/existing.dxf" in record["files"]:
        doc.background = inputs/"existing.dxf"
        doc.tracked[doc.background] = record["files"]["input/existing.dxf"]
    state = State({k: v for k, v in saved.items() if k not in _REPLACED})
    state.project.update(record["editing"])
    for key in doc.files:
        state.project[key] = deepcopy(doc.initial.project[key])
    if doc.initial.alignment is not None:
        state.alignment = _read(inputs/"alignment.json")
    _require(state.project["revision"] == doc.initial.project["revision"], "편집 전 판번호 불일치")
    preview = doc.preview(state)
    for key in ("cut_m3", "fill_m3"):
        before, after = doc.baseline[key], preview[key]
        delta = None if before is None or after is None else after-before
        for field, value in (("before", before), ("after", after), ("delta", delta)):
            expected = report[key][field]
            _require(expected is value or value is not None and type(expected) in (int, float)
                     and isclose(expected, value, rel_tol=0, abs_tol=1e-6), "원본 또는 편집판 재계산 불일치")
    doc._history_source = inputs/"source.txt"
    doc.original_source_sha256 = report["source_sha256"]
    doc.tracked[doc._history_source] = doc.original_source_sha256
    doc.tracked[path] = sha256(path)
    doc.tracked[root/"changes.json"] = record["files"]["changes.json"]
    doc.history_entries = record["entries"]
    return doc, state, preview, limits, report


def deliverables(folder, site):
    """같은 저장판의 토적표와 도면을 모두 대조한 뒤 함께 연다."""
    root = Path(folder).absolute()
    files = _history(root / "history.json")["files"]
    names = ["ledger.xlsx", "site.dxf", "site_profile.dxf"] if site else ["ledger.xlsx", "road.dxf"]
    result = []
    for name in names:
        key = "output/" + name
        if name == "site_profile.dxf" and key not in files:
            continue  # 블록 종단을 만들기 전 저장판
        path = root / key
        _regular(path)
        _require(sha256(path) == files.get(key), f"{name} 파일이 변경되었습니다.")
        result.append(path)
    return result


def open_folder(folder):
    """직원이 옮긴 저장판의 상대 파일 목록을 확인하고 기존 지문 대조와 재계산을 호출한다."""
    root = Path(folder).absolute()
    path = root/"history.json"
    if not path.is_file():
        if root.is_dir() and any(f.suffix.lower() == ".nrp" and f.is_file() for f in root.iterdir()):
            raise ValueError(NRP_NOTICE)
        raise ValueError("새 판 저장으로 만든 design-edit 폴더를 선택하세요.")
    expected = set(_history(path)["files"]) | {"history.json"}
    found = {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_symlink() or not f.is_dir()}
    for names, label in ((expected-found, "누락"), (found-expected, "목록 외 파일")):
        if names:
            raise ValueError(f"인계 폴더 {label}   {min(names)}  /  총 {len(names)}건")
    return restore_history(path)


def restore_history(path: Path):
    """원본 입력부터 재계산한다. 저장된 미리보기와 외부 경로를 실행에 사용하지 않는다."""
    try:
        return _restore(Path(path).absolute())
    except (OSError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RuntimeError) as exc:
        raise ValueError("설계 작업 기록의 형식과 사본 파일의 누락 또는 변경을 확인하세요.") from exc
