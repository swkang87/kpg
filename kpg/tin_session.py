"""검증한 TIN 결과와 원본으로 편집을 이어가며, 원본 격자 결측과 검사 조건을 유지한다."""
import csv
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import evidence, field_tasks, tin
from .cloud_index import hash_file
from .config import InputError
from .tin_mesh import check


@dataclass(frozen=True)
class Session:
    folder: Path
    nodes: dict
    lines: list
    options: dict
    source: Path
    checks: Path | None
    _digest: str
    _prior: list


def _inputs(record, cancel):
    inputs = record["inputs"]
    if "source" not in inputs or set(inputs)-{"source", "plan", "checks"}:
        raise InputError("TIN 작업 입력 기록이 올바르지 않습니다")
    paths = {}
    for key, data in inputs.items():
        if not isinstance(data, dict) or not isinstance(data.get("path"), str):
            raise InputError("TIN 원본 경로 기록을 확인하세요")
        path = Path(data["path"])
        if not path.is_absolute() or not path.is_file():
            raise InputError(f"기록된 위치에 TIN 입력이 없습니다. {path.name}\n"
                             "원본 위치를 복원하거나 입력을 다시 지정해 삼각망을 계산하세요. "
                             "배포 실습 자료는 시기별 점검.yaml을 다시 실행하고 새 TIN 결과를 여세요.")
        if path.is_symlink() or hash_file(path, cancel) != data.get("sha256"):
            raise InputError(f"TIN 입력이 변경되었습니다. {path.name}")
        paths[key] = path
    return paths


def _lines(path, nodes, summary, cancel):
    lines = []
    count = 0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            check(cancel)
            start, end = row.get("start"), row.get("end")
            if start not in nodes or end not in nodes or row.get("adjacent_faces") not in ("1", "2"):
                raise InputError("제약 변의 절점 또는 인접 면 기록이 다릅니다")
            if row.get("line") == str(len(lines)+1):
                lines.append([start])
            if not lines or row.get("line") != str(len(lines)) or start != lines[-1][-1]:
                raise InputError("제약선이 연결되지 않았습니다")
            lines[-1].append(end)
            count += 1
    if count != summary.get("constraints") or len(lines) != summary.get("breaklines"):
        raise InputError("제약선 수와 연결 기록이 다릅니다")
    return lines


def open_result(folder: Path, cancel=None) -> Session:
    """편집이 적용된 절점·제약선을 재구성하고 실행 당시의 입력까지 대조한다."""
    check(cancel)
    folder = Path(folder).absolute()
    record = evidence.verify_result(folder, cancel)
    required = {"nodes.csv", "faces.csv", "constraints.csv"}
    if record["command"] != "tin" or not required <= record.get("artifacts", {}).keys():
        raise InputError("검증 가능한 TIN 결과 폴더를 선택하세요")
    options = record["options"]
    expected = field_tasks.TASKS["tin"].options
    if options.keys() != expected.keys():
        raise InputError("원래 TIN의 계산 조건이 없습니다")
    for key, option in expected.items():
        option.validate(options[key])
    paths = _inputs(record, cancel)
    source = paths["source"]
    crs = tin._options(**options)
    nodes, grid = tin._initial(source, crs, options["datum"], options["stride"], cancel)
    summary = record["summary"]
    if grid and grid.identity() != summary.get("grid"):
        raise InputError("지형의 격자 또는 보조 파일이 변경되었습니다")
    previous = []
    if "plan" in paths:
        plan = paths["plan"]
        original = set(nodes)
        tin._plan(plan, grid, nodes, cancel)
        raw = evidence.read_record(plan)
        if raw.get("format") == "KPG-surface-1":
            # 구역 변위는 이미 원본 edited.tif에 있다. 원래 제약선에서 추가된 절점만 이어받는다.
            previous = [dict(kind="add", id=k, xyz=v) for k, v in nodes.items() if k not in original]
        else:
            previous = raw.get("edits", [])
    saved = tin._csv(folder / "nodes.csv", tin.MAX_NODES, cancel)
    if nodes != saved or len(nodes) != summary.get("nodes"):
        raise InputError("원래 입력에 편집을 반영한 절점이 결과와 일치하지 않습니다")
    lines = _lines(folder / "constraints.csv", nodes, summary, cancel)
    if grid:
        grid.check()
    return Session(folder, saved, lines, options, source, paths.get("checks"), record["record_sha256"], previous)


def rebuild(session: Session, output: Path, edits, lines, cancel=None) -> Path:
    """누적 편집 지시를 별도 파일로 남긴다. 원본과 같은 조건으로 재계산한 뒤 한 번에 공개한다."""
    current = open_result(session.folder, cancel)
    if current._digest != session._digest:
        raise InputError("편집 도중 원래 TIN 작업 기록이 변경되었습니다")
    if not isinstance(edits, list) or not isinstance(lines, list):
        raise InputError("절점 변경 내역과 제약선 목록을 확인하세요")
    controls = dict(edits=current._prior+edits, breaklines=lines)
    root = Path(output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".kpg-tin-", dir=root) as work:
        work = Path(work)
        plan = work / "tin_plan.json"
        inputs = dict(source=current.source)
        if current.checks:
            inputs["checks"] = current.checks
        if controls["edits"] or lines:
            plan.write_text(json.dumps(controls, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf-8")
            inputs["plan"] = plan
        folder = field_tasks.execute("tin", work, inputs=inputs, options=current.options, cancel=cancel)
        target = root / folder.name
        before = evidence.verify_result(current.folder, cancel)
        after = evidence.verify_result(folder, cancel)
        if (before.get("record_sha256") != current._digest
                or any(after["inputs"].get(k) != before["inputs"].get(k) for k in ("source", "checks"))
                or after["summary"].get("grid") != before["summary"].get("grid")):
            raise InputError("편집 처리 중 지형 원본이나 검증점이 변경되었습니다")
        _inputs(before, cancel)
        if "plan" in inputs:
            plan.rename(folder / plan.name)
            after["inputs"]["plan"]["path"] = str(target / plan.name)
        after["parent_record_sha256"] = current._digest
        after.pop("record_sha256")
        (folder / "task.json").unlink()
        evidence.seal(folder, after, cancel)
        check(cancel)
        if target.exists():
            raise InputError("같은 이름의 결과 폴더가 이미 있습니다")
        folder.rename(target)
    return target
