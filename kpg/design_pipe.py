"""정리한 관로 단면과 연장표를 같은 공제 전 수량에서 검산한다."""
from math import fsum, isclose, isfinite
from pathlib import Path
from re import fullmatch

from designcore import material_balance, pipe_deduction
from designcore.work_items import difference

from . import __version__
from .design_reconcile import _read
from .design_task import _publish, _save, _verify_inputs

_FIELDS = {"format", "alignment_id", "note", "method", "evidence", "ledger_m3", "ledger",
           "gross_m3", "sections", "pipes", "extras", "balance"}


def _ledger(project, parent, tracked):
    """원표 거리와 실제 측점 간격을 분리한다. 첫 측점 앞의 구간은 제외한다."""
    link = project["ledger"]
    if not isinstance(link, dict) or link.keys() != {
            "file", "source_sha256", "block", "first_row", "last_row", "material_class"}:
        raise ValueError("검수 보고서 파일, 원표 지문, 블록·범위와 재료를 지정하세요")
    if (not isinstance(link["file"], str) or not link["file"].strip() or
            any(type(link[k]) is not int for k in ("block", "first_row", "last_row")) or
            link["block"] < 0 or not 0 < link["first_row"] < link["last_row"]):
        raise ValueError("검수 보고서의 블록과 행 범위를 확인하세요")
    path = parent / link["file"]
    report = _read(path, tracked, "KPG-preflight-result/1")
    if (not isinstance(link["source_sha256"], str) or not fullmatch(r"[0-9a-f]{64}", link["source_sha256"])
            or report["source"]["source_sha256"] != link["source_sha256"]):
        raise ValueError("검수 보고서와 원표 지문이 다릅니다")
    selected = [r for r in report["rows"] if r["block"] == link["block"] and r["work_item"] == "backfill"
                and r["material_class"] == link["material_class"] and link["first_row"] <= r["row"] <= link["last_row"]]
    if (len(selected) != link["last_row"] - link["first_row"] + 1 or
            len(selected) != len(project.get("sections", []))):
        raise ValueError("원표 되메우기 행과 단면 범위가 다릅니다")
    for i, (s, r) in enumerate(zip(project["sections"], selected, strict=True)):
        if (type(r["block"]) is not int or type(r["row"]) is not int or type(r["station_m"]) not in (int, float)
                or r["row"] != link["first_row"]+i or r["unit"] != "m3" or r["face"] != s.get("face", "single")
                or r["station_m"] != s["station_m"]):
            raise ValueError("원표 되메우기 측점, 직전·직후, 공종 단위 또는 행 순서를 확인하세요")
        for key in ("distance_m", "stored"):
            if r[key] is not None and (type(r[key]) not in (int, float) or not isfinite(r[key]) or r[key] < 0):
                raise ValueError("원표 거리 또는 저장 수량을 확인하세요")
    volumes = [r["stored"] for r in selected[1:]]
    total = fsum(volumes) if None not in volumes else None
    claim = project.get("ledger_m3")
    if claim is not None and (type(claim) not in (float, int) or total is None
                              or not isclose(claim, total, rel_tol=0, abs_tol=1e-9)):
        raise ValueError("기입한 원표 합계와 검수 보고서의 구간 저장량 합이 다릅니다")
    project["ledger_m3"] = total
    return dict(report_sha256=tracked[path.resolve()], source_sha256=link["source_sha256"],
                rows=selected, issue_count=report["issue_count"])


def _compare_rows(result):
    ledger = result["ledger"]
    if ledger is None:
        return
    messages = result["warnings"]
    if ledger["issue_count"]:
        messages.append("검수 보고서에 지적 사항이 있습니다. 공종과 관련 셀을 확인하세요.")
    if result["ledger_m3"] is None:
        messages.append("구간 저장량 누락으로 원표 합계와 차이를 보류합니다.")
    for i, (s, r) in enumerate(zip(result["sections"], ledger["rows"])):
        if not i:
            continue
        distance = r["distance_m"]
        if distance is None or not isclose(distance, s["distance_m"], rel_tol=0, abs_tol=1e-9):
            messages.append(f"{r['distance_cell']} 원표 거리와 단면 간격이 달라 각 기준을 따로 기록합니다.")
        if result["section_net_m3"] is not None:
            s["ledger_delta_m3"] = difference(s["net_m3"], r["stored"])


def run(path, output):
    from .pipe_workbook import write

    tracked = {}
    path = Path(path)
    project = _read(path, tracked, "KPG-pipe/1")
    name = project.get("alignment_id")
    if not isinstance(name, str) or not name.strip() or len(name) > 150 or not name.isprintable():
        raise ValueError("노선 식별자를 확인하세요")
    if extra := project.keys() - _FIELDS:
        raise ValueError("지원하지 않는 관로 항목 " + ", ".join(sorted(extra)))
    for key in ("note", "evidence", "method"):
        if project.get(key) is not None and not isinstance(project[key], str):
            raise ValueError(f"{key} 항목은 문자열로 지정하세요")
    try:
        ledger = _ledger(project, path.resolve().parent, tracked) if "ledger" in project else None
        result = pipe_deduction.calculate(project)
        result.update(format="KPG-pipe-result/1", version=__version__, project_sha256=tracked[path.resolve()],
                      alignment_id=name, note=project.get("note"), evidence=project.get("evidence"),
                      ledger=ledger, balance=None)
        _compare_rows(result)
        if project.get("balance") is not None:
            result["balance"] = material_balance.calculate(project["balance"], result["net_m3"])
            result["issues"].extend(result["balance"]["issues"])
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("단면, 관별 연장 또는 원표 항목을 확인하세요") from exc
    if result["diff_m3"] is not None and abs(result["diff_m3"]) > 1e-9:
        result["warnings"].append("선택한 방식의 되메우기량과 원표 합이 다릅니다. 공제 근거와 반올림을 확인하세요.")
    result["status"] = "review" if result["issues"] or result["warnings"] else "calculated"

    def publish(folder):
        _save(folder / "pipe.json", result)
        write(folder / "pipe.xlsx", result)
        _verify_inputs(tracked)
        return result

    return _publish(output, "design-pipe", publish)


def command(args):
    folder, report = run(args.project, args.output)
    for key, label in (("gross", "공제 전"), ("section_net", "단면 공제 후"),
                       ("length_net", "실연장 공제 후"), ("net", "선택 방식 적용 후")):
        amount = report[key+"_m3"]
        print(label, "미산정" if amount is None else f"{amount:.6f} ㎥")
    print(f"관로 검산 결과 {folder}")
    if report["status"] == "review":
        print("확인할 사항이 있습니다. 검산 요약과 근거를 확인하세요.")
        return 3
    return 0
