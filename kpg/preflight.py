"""납품 전 토적표·횡단 검수. 실제 수량이나 승인 상태는 변경하지 않는다."""
from math import fsum
from pathlib import Path

from jsonschema import Draft202012Validator

from designcore.project import parse_json, resource
from designcore.work_items import WorkItemKey, adjacent_impacts, difference, rounded

from . import __version__
from .design_task import _digest, _file, _publish, _save, _verify_inputs
from .preflight_convert import prepare_xlsx, reuse_xlsx
from .preflight_ledger import read_ledger
from .report import sha256


def _load(project):
    raw = project.read_bytes()
    spec = parse_json(raw.decode("utf-8-sig"))
    schema = Draft202012Validator(resource("schema/preflight-v1.schema.json"))
    error = next(schema.iter_errors(spec), None)
    if error:
        raise ValueError(f"검수 JSON {error.json_path} 항목의 형식·필수값을 확인하세요")
    tracked = {project: _digest(raw)}

    def source(entry):
        path = _file(project.parent / entry["source"])
        if path not in tracked:
            tracked[path] = sha256(path)
        if tracked[path] != entry.get("source_sha256", tracked[path]):
            raise ValueError("원표 또는 도면이 지정한 SHA-256과 일치하지 않습니다")
        return path

    book = source(spec)
    drawings = [(source(c), c) for c in spec.get("cad", [])]
    frozen = None
    if "frozen" in spec:
        if book.suffix.lower() != ".xls":
            raise ValueError("변환 사본은 XLS에만 지정하세요")
        frozen = project.parent / spec["frozen"]
        for name in ("converted.xlsx", "meta.json"):
            p = _file(frozen / name)
            tracked[p] = sha256(p)
    return spec, book, drawings, frozen, tracked


def _section(path, digest, drawing, rows):
    from .preflight_cad import read_section

    key = WorkItemKey.read(drawing)
    if any(type(drawing[k]) is not int for k in ("block", "row", "label_digits")):
        raise ValueError("도면 대응 블록, 행과 표기 자릿수는 정수로 기입하세요")
    group = [r for r in rows if r["block"] == drawing["block"] and WorkItemKey.read(r) == key]
    index = next((i for i, row in enumerate(group) if row["row"] == drawing["row"]), None)
    if index is None or group[index]["unit"] != "m3":
        raise ValueError("도면과 비교할 단면적(㎡)의 블록, 행, 공종, 재료를 확인하세요")
    row, digits = group[index], drawing["label_digits"]
    spec = drawing["spec"]
    result = read_section(path, spec)
    result.update({k: row[k] for k in ("block", "sheet", "row", "station_m", "face",
                                       "work_item", "material_class", "area_cell")})
    geometry, label, book = result["area_m2"], result["label_m2"], row["area_value"]
    result.update(source_sha256=digest, scale_x=spec["scale_x"], scale_y=spec["scale_y"],
                  ledger_m2=book, label_digits=digits, impacts=[], delta_m3=None,
                  label_minus_ledger_m2=difference(label, book),
                  geometry_minus_label_m2=difference(geometry, label))
    issues = result["issues"]
    if geometry is None or label is None or book is None or row["input_used"] is None:
        issues.append("도형, 도면 문자, 원표 중 미확인 값이 있어 시산 보류")
        return result
    if rounded(geometry, digits) != label:
        issues.append("도형 면적과 도면 표기가 지정한 자릿수에서 다릅니다")
    if label != book:
        issues.append("도면 표기와 원표 입력이 다릅니다")
        if rounded(geometry, digits) == label:
            changes = adjacent_impacts(group, index, label)
            if changes:
                result.update(impacts=changes, delta_m3=fsum(v["delta"] for v in changes))
            else:
                issues.append("인접 구간 거리·수식·저장값 미확인으로 시산 보류")
    return result


def _summary(report):
    rows = [r for r in report["rows"] if r["state"] != "start"]
    known = [r for r in rows if r["diff"] is not None]
    lines = [f"구간 공종 {len(rows)}칸 중 산술 대조 {len(known)}칸, "
             f"일치 {sum(r['diff'] == 0 for r in known)}칸, 공란 {sum(r['state'] == 'blank' for r in rows)}칸",
             f"확인할 사항 {report['issue_count']}건. 기입분 검산이며 설계나 납품 승인 판정에 사용할 수 없습니다."]
    blanks = sum(r["area_state"] == "blank" and r["input_used"] == 0 for r in report["rows"])
    if blanks:
        lines.append(f"입력 공란 {blanks}칸은 설정에 따라 산식에서만 0으로 처리했습니다.")
    for c in report["cad"][:3]:
        def display(k):
            return "-" if c[k] is None else f"{c[k]:.8g}"
        lines.append(f"{c['station_m']:g} m  도형 {display('area_m2')} / 도면 {display('label_m2')} / "
                     f"원표 {display('ledger_m2')} ㎡")
        if c["delta_m3"] is not None:
            lines.append(f"도면 표기 대입 시 인접 구간 증감 {c['delta_m3']:+.2f} ㎥ (가정, 원본 유지)")
    lines.extend(report["source"]["warnings"])
    return "\n".join(lines)


def run(project: Path, output: Path) -> tuple[Path, dict]:
    from .preflight_workbook import write

    project = _file(Path(project))
    spec, book, drawings, frozen, tracked = _load(project)

    def build(folder):
        path, source = (reuse_xlsx(book, folder, frozen) if frozen is not None
                        else prepare_xlsx(book, folder))
        if source["source_sha256"] != tracked[book]:
            raise ValueError("검수 전 원표 지문이 변경되었습니다")
        report = read_ledger(path, spec)
        report.update(format="KPG-preflight-result/1", version=__version__, source=source,
                      project_sha256=tracked[project], cad=[], frozen=frozen is not None)
        issues = report["issues"]
        for message in source["warnings"]:
            issues.append(dict(code="source", sheet="", cell="", detail=message))
        for dxf, entry in drawings:
            cad = _section(dxf, tracked[dxf], entry, report["rows"])
            report["cad"].append(cad)
            for message in cad["issues"]:
                issues.append(dict(code="cad", sheet=cad["sheet"], cell=cad["area_cell"], detail=message))
        report.update(issue_count=len(issues), status="review" if issues else "ready")
        report["summary"] = _summary(report)
        _save(folder / "report.json", report)
        write(folder / "report.xlsx", report)
        first = next((c for c in report["cad"] if c["outlines"]), None)
        if first:
            from .preflight_image import render
            render(folder / "overlay.png", first)
        if sha256(path) != source["xlsx_sha256"]:
            raise ValueError("검수 중 XLSX 사본이 바뀌었습니다")
        _verify_inputs(tracked)
        return report

    return _publish(Path(output), "design-preflight", build)


def command(args):
    folder, report = run(args.project, args.output)
    print(report["summary"])
    print(f"검수 결과  {folder}")
    return 3 if report["issue_count"] else 0
