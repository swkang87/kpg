"""설계 입력과 결과 파일을 처리하는 KPG 쪽 어댑터."""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
from importlib.resources import files
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from designcore.checks import evaluate
from designcore.fieldbook import parse_fieldbook
from designcore.project import parse_project
from designcore.quantity import calculate

from . import __version__
from .report import sha256


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"일반 입력 파일을 선택하세요. {path}")
    return path.resolve()


def _inputs(path):
    path = _file(path)
    raw = path.read_bytes()
    project = parse_project(raw.decode("utf-8-sig"))
    tracked = {path: _digest(raw)}
    roles = {}
    for source in project["sources"]:
        item = _file(path.parent / source["path"])
        role = source["role"]
        if role == "fieldbook":
            data = item.read_bytes()
            digest = _digest(data)
        else:
            # 검사점 등은 내용 지문만 확인하며 지형이나 수량 계산에 전달하지 않는다.
            digest = sha256(item)
        if digest in roles or item == path:
            raise ValueError(f"같은 파일을 여러 용도로 쓸 수 없습니다. {source['source_id']}")
        if digest != source.get("sha256", digest):
            raise ValueError(f"입력 파일의 SHA-256이 다릅니다. {source['source_id']}")
        roles[digest] = role
        source["sha256"] = digest
        tracked[item] = digest
        if role == "fieldbook":
            encoding = source.setdefault("encoding", "utf-8-sig")
            try:
                text = data.decode(encoding)
            except UnicodeError as exc:
                raise ValueError(f"야장 문자 인코딩 {encoding}을 확인하세요") from exc
            sections = parse_fieldbook(text, source["source_id"])
    return project, sections, tracked


def _publish(parent, command, build):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    target = parent / f"{command}-{now:%Y%m%d-%H%M%S}-{uuid4().hex[:10]}"
    with TemporaryDirectory(dir=parent, prefix=".kpg-") as temp:
        folder = Path(temp) / "result"
        folder.mkdir()
        build(folder)
        folder.rename(target)
    return target


def run(project_path, output, transition_mode=None):
    from .design_workbook import write_workbook

    path = Path(project_path)
    project, sections, inputs = _inputs(path)
    policy = project["quantity_policy"]
    original_mode = policy["transition_mode"]
    if transition_mode is not None:
        policy["transition_mode"] = transition_mode
    result = calculate(sections, policy["transition_mode"])
    checks = evaluate(project, sections)
    complete = not any(row.issue for row in result.rows)
    for row in result.rows:
        if row.issue:
            s = row.section
            checks.append({"item": f"{s.alignment_id} / {s.station_id} / {s.face}",
                           "status": "미산정", "message": row.issue})
    for key in dict.fromkeys(s.alignment_id for s in sections):
        if not any(row.section.alignment_id == key and row.length_m for row in result.rows):
            complete = False
            checks.append({"item": key, "status": "미산정", "message": "양의 거리를 가진 구간이 없습니다"})
    resources = files("designcore")
    record = {
        "format": "KPG-design-result/1", "kpg_version": __version__,
        "project_sha256": inputs[path.resolve()], "project": project,
        "original_transition_mode": original_mode,
        "resource_sha256": {name: _digest(resources.joinpath(name).read_bytes()) for name in
                            ("schema/design-v1.schema.json", "resources/rules.json", "resources/workbook.json")},
        "quantity_complete": complete, "checks": checks, **asdict(result),
    }

    def build(folder):
        (folder / "result.json").write_text(
            json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
        write_workbook(folder / "earthwork.xlsx", result, project, checks)
        for source, digest in inputs.items():
            if source.is_symlink() or sha256(source) != digest:
                raise ValueError(f"실행 중 원본이 바뀌었습니다. {source.name}")

    return _publish(output, "design-run", build), record


def command(args):
    folder, record = run(args.project, args.output, args.transition_mode)
    print(f"야장 단면 {len(record['rows'])}개, 전환 검토 {len(record['suggestions'])}건")
    for check in record["checks"]:
        print(f"{check['item']} [{check['status']}] {check['message']}")
    print(f"토적표  {folder / 'earthwork.xlsx'}")
    if not record["quantity_complete"]:
        print("미산정 구간이 있습니다. 결과를 확인하고 입력을 보완하세요.")
        return 3
    print("입력 단면 기준 수량 계산 완료. 설계기준과 현장 적합성은 별도 검토가 필요합니다.")
    return 0


def hatch_command(args):
    from .design_hatch import build_sample

    folder = _publish(args.output, "design-hatch", build_sample)
    print(f"ZWCAD 연관 해칭 편집 시험용 합성 예제  {folder}")
    return 0
