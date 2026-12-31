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
from designcore.project import parse_json, parse_project
from designcore.quantity import calculate
from designcore.comparison import compare
from designcore.earthwork_table import build_table
from designcore.revisions import fingerprint, input_fingerprint, resolve, split
from designcore.transitions import TRANSITION_SOURCE, apply_transitions

from . import __version__
from .report import sha256


_DIFFERENCE_BASIS = "순토량(환산계수 미적용) = 절토량 - 성토량"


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
        if source["source_id"] == TRANSITION_SOURCE:
            raise ValueError("전환점 전용 자료 ID는 원본에 사용할 수 없습니다")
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
        result = build(folder)
        folder.rename(target)
    return target, result


def _verify_inputs(inputs):
    for source, digest in inputs.items():
        if source.is_symlink() or sha256(source) != digest:
            raise ValueError(f"실행 중 원본이 바뀌었습니다. {source.name}")


def _save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def _render(folder, project, sections, original, original_sha, *, terrain_notice="", ground_notes=()):
    from .design_workbook import write_table

    policy = project["quantity_policy"]
    selected = apply_transitions(sections, project.get("accepted_transitions", []))
    result = calculate(selected, policy["transition_mode"])
    # 도로 검토 대상은 사용자가 입력한 측점으로 한정한다.
    checks = evaluate(project, sections)
    positive_length = set()
    for row in result.rows:
        if row.length_m:
            positive_length.add(row.section.alignment_id)
        if row.issue:
            s = row.section
            checks.append({"item": f"{s.alignment_id} / {s.station_id} / {s.face}",
                           "status": "미산정", "message": row.issue})
    for key in dict.fromkeys(s.alignment_id for s in selected):
        if key not in positive_length:
            checks.append({"item": key, "status": "미산정", "message": "양의 거리를 가진 구간이 없습니다"})
    input_sha = input_fingerprint(project)
    table = build_table(result, project | {"input_sha256": input_sha}, checks)
    totals = [asdict(total) for total in table.totals]
    resources = files("designcore")
    record = {
        "format": "KPG-design-result/2", "kpg_version": __version__,
        "project_sha256": original_sha, "project": project,
        "input_sha256": input_sha, "base_revision": original.get("base_revision") or original["revision"],
        "original_transition_mode": original["quantity_policy"]["transition_mode"],
        "resource_sha256": {name: _digest(resources.joinpath(name).read_bytes()) for name in
                            ("schema/design-v1.schema.json", "schema/design-v2.schema.json",
                             "resources/rules.json", "resources/workbook.json")},
        "quantity_complete": all(t["cut_m3"] is not None for t in totals),
        "checks": checks, "summaries": totals,
        "difference_basis": _DIFFERENCE_BASIS,
        **asdict(result),
    }
    record["revision_sha256"] = fingerprint(record)
    _save(folder / "result.json", record)
    _save(folder / "table.json", {"format": "KPG-earthwork-table/1", **asdict(table)})
    if terrain_notice:
        from dataclasses import replace
        table = replace(table, name=terrain_notice + "   |   " + table.name)
    # 채택한 전환점이 끼어들어도 입력 단면의 확인 문구가 옆 행으로 밀리지 않게 단면으로 찾는다.
    notes = {(s.alignment_id, s.station_id, s.face): note
             for s, note in zip(sections, ground_notes, strict=True)} if ground_notes else {}
    write_table(folder / "earthwork.xlsx", table, notes)
    return record


def run(project_path, output, transition_mode=None):
    path = _file(Path(project_path))
    original, sections, inputs = _inputs(path)
    project = resolve(original, transition_mode)

    def build(folder):
        result = _render(folder, project, sections, original, inputs[path])
        _verify_inputs(inputs)
        return result

    return _publish(output, "design-run", build)


def _comparison(folder, before, after):
    from .design_comparison import write_comparison

    change = compare(before, after)
    change["difference_basis"] = _DIFFERENCE_BASIS
    _save(folder / "comparison.json", change)
    write_comparison(folder / "comparison.xlsx", change)
    return change


def pair(project_path, output):
    path = _file(Path(project_path))
    original, sections, inputs = _inputs(path)
    before, after = split(original)

    def build(folder):
        records = []
        for project in (before, after):
            child = folder / project["revision_kind"]
            child.mkdir()
            records.append(_render(child, project, sections, original, inputs[path]))
        change = _comparison(folder, *records)
        _verify_inputs(inputs)
        return change

    return _publish(output, "design-pair", build)


def _read_revision(path):
    """저장한 결과만 대조한다. 기록에 든 원본 경로나 외부 링크는 열지 않는다."""
    raw = path.read_bytes()
    try:
        record = parse_json(raw.decode("utf-8"))
        if not isinstance(record, dict) or record.get("format") != "KPG-design-result/2":
            raise ValueError("33차 이후 생성한 result.json이 필요합니다. 구판 설계 원본은 다시 실행하세요")
        expected = record.pop("revision_sha256", None)
        if expected != fingerprint(record):
            raise ValueError(f"계산판 지문이 다릅니다. {path.name}")
        record["revision_sha256"] = expected
        project = parse_project(json.dumps(record["project"]))
        if input_fingerprint(project) != record["input_sha256"]:
            raise ValueError("야장 입력 지문과 기록된 지문이 다릅니다")
        return record, _digest(raw)
    except (KeyError, TypeError, RecursionError) as error:
        raise ValueError(f"유효한 설계 결과가 아닙니다. {path.name}") from error


def compare_files(before_path, after_path, output):
    paths = [_file(Path(p)) for p in (before_path, after_path)]
    before, first = _read_revision(paths[0])
    after, last = _read_revision(paths[1])

    def build(folder):
        change = _comparison(folder, before, after)
        _verify_inputs(dict(zip(paths, [first, last])))
        return change

    return _publish(output, "design-compare", build)


def command(args):
    folder, record = run(args.project, args.output, args.transition_mode)
    inserted = len(record["project"].get("accepted_transitions", []))
    print(f"야장 단면 {len(record['rows'])-inserted}개, 보간 단면 {inserted}개, 전환 검토 {len(record['suggestions'])}건")
    for check in record["checks"]:
        print(f"{check['item']} [{check['status']}] {check['message']}")
    policy = record["project"]["quantity_policy"]
    print(f"토량환산계수 C {policy.get('C') or '미검토'} / L {policy.get('L') or '미검토'}")
    print(record["difference_basis"])
    print(f"토적표(임시 양식)  {folder / 'earthwork.xlsx'}")
    if not record["quantity_complete"]:
        print("미산정 구간이 있습니다. 결과를 확인하고 입력을 보완하세요.")
        return 3
    print("입력 단면 기준 수량 계산 완료. 설계기준과 현장 적합성은 별도 검토가 필요합니다.")
    return 0


def comparison_command(args):
    if args.command == "design-pair":
        folder, change = pair(args.project, args.output)
    else:
        folder, change = compare_files(args.before, args.after, args.output)
    print(f"판 비교 {change['before_revision']} -> {change['after_revision']}")
    print(f"같은 입력 지문  {change['input_sha256']}")
    print(change["difference_basis"])
    print(f"증감표(임시 양식)  {folder / 'comparison.xlsx'}")
    if not change["quantity_complete"]:
        print("미산정 구간이 있습니다. 합계를 확정하지 마세요.")
        return 3
    return 0


def hatch_command(args):
    from .design_hatch import build_sample

    folder, _ = _publish(args.output, "design-hatch", build_sample)
    print(f"ZWCAD 연관 해칭 편집 시험용 합성 예제  {folder}")
    return 0
