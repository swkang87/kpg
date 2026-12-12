"""정리한 측점·단면의 공제 검산. 입력은 고정하고 결과는 실행별로 발행한다."""
from pathlib import Path

from designcore.project import parse_json
from designcore.reconcile import MODES, reconcile
from designcore.revisions import fingerprint
from designcore.station_map import build
from . import __version__
from .design_task import _digest, _file, _publish, _save, _verify_inputs


def _read(path, tracked, expected):
    path = _file(Path(path))
    if path.stat().st_size > 192 * 1024**2:
        raise ValueError("검산 입력은 192 MiB까지 지원합니다")
    raw = path.read_bytes()
    data = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("format") != expected:
        raise ValueError(f"{expected} 형식의 검산 입력을 지정하세요")
    tracked[path] = _digest(raw)
    return data


def _link(project, report):
    """단일 원표 블록의 연속한 행만 연결한다. 숫자가 모순되면 어느 쪽도 덮어쓰지 않는다."""
    if report.get("source", {}).get("source_sha256") != project.get("source_sha256"):
        raise ValueError("검수 보고서 원표 지문이 다릅니다")
    block = project.get("block", 0)
    if type(block) is not int or block < 0:
        raise ValueError("원표 블록 번호를 확인하세요")
    rows = {}
    for record in report["rows"]:
        if (record["block"] == block and record["work_item"] == project["work_item"]
                and record["material_class"] == project.get("material_class", "unspecified")):
            if record["row"] in rows or record["unit"] != "m3":
                raise ValueError("검수 원표의 공종 중복 또는 단위를 확인하세요")
            rows[record["row"]] = record
    previous = None
    for target in project["stations"]:
        index = target.get("source_row")
        if type(index) is not int or index not in rows or previous is not None and index != previous + 1:
            raise ValueError("같은 원표 블록의 연속한 행과 공종·재료를 확인하세요")
        previous = index
        row = rows[index]
        for key, source in (("station_m", "station_m"), ("face", "face"), ("area_m2", "area_value"),
                            ("distance_m", "distance_m"), ("stored_m3", "stored"),
                            ("distance_formula", "distance_formula"), ("volume_formula", "formula"),
                            ("area_cell", "area_cell"), ("distance_cell", "distance_cell"),
                            ("volume_cell", "volume_cell"), ("sheet", "sheet")):
            if key in target and target[key] != row[source]:
                raise ValueError(f"검수 원표와 정리 입력이 다릅니다. {index}행 {key}")
            target[key] = row[source]
    project["ledger_project_sha256"] = report["project_sha256"]


def _decision(mapping, result):
    lines = ["# 측점·포장 철거 검산", "", f"노선 {mapping['alignment_id']} · 판본 {mapping['revision']}",
             "", "아스콘은 별도 폐기물입니다. 토공량과 중복 계상하지 않습니다.",
             "원표 저장량과 역산량, 재계산량은 각각 검토 대상입니다. 이 출력으로 납품을 승인하지 않습니다.",
             "", "구간 차이는 검산량에서 원표 저장량을 뺍니다. 구간별 공제와 반올림 전 수치는 comparison.json에 있습니다.", ""]
    for policy in MODES:
        t = result["totals"][policy]
        summary = t["summary"]
        lines.extend([f"## {policy}", ""])
        for label, value in (("절토", t["cut_m3"]), ("성토", t["fill_m3"]), ("포장 폐기물", t["waste_m3"]),
                             ("절토에서 공제", t["cut_deduction_m3"]), ("대상 공종 차이", summary["delta"]),
                             ("구간 차이 절댓값 합", summary["absolute_sum"])):
            lines.append(f"- {label} " + ("미산정" if value is None else f"{value:.6f} ㎥"))
        lines.append("")
    if result["effects"]:
        lines.extend(["## 공제 해제 반증 시험", "", "고정한 토공선에서 지반 대입과 공제 해제를 각각 적용하고 순서를 바꿔 대조했습니다.",
                      "공제 해제는 채택할 수 없습니다. 순차 기여량을 실제 원인으로 확정하지 않습니다.", ""])
    lines.extend(["## 검토 기록", "", "잔차 수용 기준과 담당자 판단은 미검토입니다. 원표·원도 자체의 오류도 확인하세요.", ""])
    return "\n".join(lines + ["- " + m for m in result["messages"]]) + "\n"


def run(path, output, *, previous=None, ledger=None, reverse=False):
    from .reconcile_workbook import write

    tracked = {}
    project = _read(path, tracked, "KPG-reconcile/1")
    prior = _read(previous, tracked, "KPG-station-map/1") if previous else None
    report = _read(ledger, tracked, "KPG-preflight-result/1") if ledger else None
    try:
        if report is not None:
            _link(project, report)
        elif "source_sha256" not in project:
            # 정리표 직접 입력 시 그 표의 원문만 지문화한다. 실제 원본 파일 검증과 구별한다.
            fields = ("source_row", "station_id", "station_m", "face", "distance_m", "area_m2", "stored_m3")
            project["source_sha256"] = fingerprint([{k: s.get(k) for k in fields} for s in project["stations"]])
            project["embedded_ledger"] = True
        mapping = build(project, prior, reverse=reverse)
        result = reconcile(mapping)
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("측점·원표의 필수 항목과 수치 범위를 확인하세요") from exc
    result.update(format="KPG-reconcile-result/1", version=__version__, station_map_sha256=mapping["record_sha256"],
                  input_sha256=tracked[Path(path).resolve()], ledger_sha256=tracked[Path(ledger).resolve()] if ledger else None)
    if report is not None and report["issue_count"]:
        result["messages"].append("연결한 원표에 검수 지적이 있습니다. 원본 검수 보고서에서 관련 구간을 확인하세요.")

    def render(folder):
        _save(folder / "station_map.json", mapping)
        _save(folder / "comparison.json", result)
        write(folder / "comparison.xlsx", mapping, result)
        (folder / "decision.md").write_text(_decision(mapping, result), encoding="utf-8")
        _verify_inputs(tracked)
        return result

    return _publish(output, "design-reconcile", render)


def command(args):
    folder, result = run(args.project, args.output, previous=args.previous, ledger=args.ledger, reverse=args.reverse)
    print(f"검산 결과 {folder}")
    if result["messages"]:
        print(f"확인할 기록 {len(result['messages'])}건. 검토 기록과 공제 방식을 확인하세요.")
        return 3
    return 0
