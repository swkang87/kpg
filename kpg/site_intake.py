"""단지 원표의 판과 근거를 등록하고 원표 셀에서 설계 단면까지 연결한다."""
from pathlib import Path
from shutil import copyfile

from . import design_audit, preflight_convert, site_source
from .design_audit_io import COLUMNS, _csv_report, _number
from .design_road import _fields, _label
from .design_task import _file, _publish, _save, _verify_inputs
from .evidence import read_record, fingerprint
from .report import sha256


REQUIRED = dict(drawing="평면도", survey="야장", sections="기준 횡단", terrain="기준 지형", policy="산정·공제 근거")
FACES = {"직전": "before", "직후": "after", "일반": "single", **{f: f for f in ("before", "after", "single")}}
SWAP = {"before": "after", "after": "before", "single": "single"}


def _cell(key, cached, recalculated, changed, decisions, submitted):
    original = cached.get(key, {})
    saved = original.get("value")
    other = recalculated.get(key, {}) if recalculated is not None else {}
    updated = other.get("value")
    reasons = []
    if original.get("error"):
        reasons.append(original["error"])
    if other.get("error"):
        reasons.append("재계산 사본 "+other["error"])
    differing = recalculated is not None and (saved != updated or original.get("formula") != other.get("formula"))
    if differing:
        reasons.append("저장값과 재계산값 또는 수식 불일치")
    if key in changed:
        reasons.append("인접 수식과 다른 " + ("수식" if original.get("formula") else "상수"))
    selected, basis = saved, "저장값"
    decision = decisions.get(key)
    if decision is not None:
        _fields(decision, "value reviewer reason")
        _label(decision["reviewer"], "하류 반영값 검토자")
        _label(decision["reason"], "제출본 위치")
        value = decision["value"]
        if (not submitted or value is None or type(value) not in (int, float, str)
                or value not in (saved, updated) or not reasons or other.get("error")
                or original.get("error") or updated is None and differing):
            raise ValueError(f"{key} 제출·하류 근거와 저장값 또는 재계산값을 확인하세요")
        selected = value
        basis = "제출본 대조 · " + ("저장값" if value == saved else "재계산값")
    return dict(cell=key, saved=saved, recalculated=updated, selected=selected, basis=basis,
                formula=original.get("formula"), functions=original.get("functions", []),
                other_formula=other.get("formula"), other_functions=other.get("functions", []),
                decision=decision, alerts=reasons, holds=[] if decision else reasons)


def _read_group(b, saved, other, decisions, submitted):
    changed = site_source.exceptions(b, saved)
    raw = []
    for n in range(b["first"], b["last"]+1):
        fields = {key: _cell(f'{b["sheet"]}!{b[key]}{n}', saved, other, changed, decisions, submitted)
                  for key in ("station", "face", "area", "length", "volume") if key in b}
        values, errors = {}, []
        for key, field in fields.items():
            if key == "face":
                continue
            try:
                x = _number(field["selected"])
                if x is not None and x < 0:
                    raise ValueError
            except (ValueError, OverflowError, TypeError):
                x = None
                errors.append(field["cell"]+" 수치 오류")
            values[key] = x
        face = FACES.get(fields.get("face", {}).get("selected", "single"))
        if face is None or values["station"] is None:
            raise ValueError(f'{fields["station"]["cell"]} 측점과 전후를 확인하세요')
        if values["area"] is None:
            errors.append("단면적 누락")
        first = n == b["first"]
        for k in ("length", "volume"):
            if first != (values[k] is None):
                errors.append(fields[k]["cell"]+(" 첫 행 공란 필요" if first else " 거리·구간량 누락"))
        if raw:
            prev = raw[-1]
            if (values["station"] < prev["station"] or values["station"] == prev["station"]
                    and (prev["face"], face) != ("before", "after")):
                raise ValueError("원표 측점 증가 방향과 직전·직후를 확인하세요")
            if values["station"] == prev["station"] and (values["length"] != 0 or values["volume"] != 0):
                errors.append("직전·직후 구간은 거리·수량 모두 0이어야 합니다")
            if values["station"] > prev["station"] and values["length"] == 0:
                errors.append("거리 0인 일반 구간")
        raw.append(dict(**values, face=face, fields=fields, errors=errors))
    # 진행 방향이 바뀌면 단면 정점과 구간 끝 행의 대응을 분리한다.
    reverse = b.get("reverse", False)
    for i, node in enumerate(reversed(raw) if reverse else raw):
        edge = (raw[-i] if i else raw[0]) if reverse else node
        fields = {k: (edge if k in ("length", "volume") else node)["fields"][k] for k in node["fields"]}
        errors = []
        for val in fields.values():
            errors.extend(val["cell"]+" "+msg for msg in val["holds"])
        errors.extend(node["errors"]+edge["errors"])
        s = node["station"]
        if reverse:
            from decimal import Decimal
            s = float(Decimal(str(raw[0]["station"])) + Decimal(str(raw[-1]["station"])) - Decimal(str(s)))
        yield dict(alignment_id=b["line"], item=b["item"], station_m=s,
                   face=SWAP[node["face"]] if reverse else node["face"], area_m2=node["area"],
                   length_m=edge["length"] if not fields["length"]["holds"] else None,
                   volume_m3=edge["volume"] if not fields["volume"]["holds"] else None,
                   source_station_m=node["station"],
                   source_cell=fields["volume" if i else "area"]["cell"], fields=fields,
                   scope="unknown" if any(fields[k]["holds"] for k in ("area", "station", "face") if k in fields)
                   else "same", holds=list(dict.fromkeys(errors)))


def _compare(rows, source, folder, holds, files, limits):
    path, _, data = design_audit._source(source)
    if data["format"] != "KPG-site-result/1":
        raise ValueError("단지 설계 결과를 선택하세요")
    _, audit = design_audit.run(path, folder/"reference.csv", folder)
    if not audit["quantity_complete"]:
        holds.append("설계 단면과 원표의 대상·수량 미확인")
    lookup = {r["source_cell"]: r for r in rows}
    for item in audit["rows"]:
        row = lookup.get(item.get("source_cell"))
        if row is not None:
            row["kpg_m3"] = item.get("kpg_volume_m3")
            row["delta_m3"] = item.get("delta_volume_m3")
            if item.get("issue"):
                row["holds"].append(item["issue"])
    if "terrain" in files and data["source_sha256"]["terrain"] != files["terrain"]["sha256"]:
        holds.append("기준 지형과 설계에 사용한 지형의 지문 불일치")
    if "sections" in files and limits:
        from .trial_sections import compare
        checks = compare(data, read_record(Path(files["sections"]["path"]), 192*1024**2), limits)
        issues = {(s["line"], s["station_m"], s["face"]): s["holds"] for s in checks if s["holds"]}
        if issues:
            holds.append("기준 횡단과 설계 불일치 또는 누락")
            for r in rows:
                r["holds"].extend(issues.get((r["alignment_id"], r["station_m"], r["face"]), []))
        return checks
    holds.append("기준 횡단·허용값 미검토")
    return [dict(line=r["block_id"], station_m=r["station_m"], face=r["face"], holds=["기준 횡단 미검토"],
                 computed={k: r[k] for k in ("ground", "design") if r.get(k)}) for r in data["rows"]]


def run(spec, output, root=Path(".")):
    from .site_workbook import write
    root = Path(root)
    _fields(spec, "ledger revision drawing_revision blocks", "evidence correspondence recalculated "
            "conversion decisions result synthetic section_limits")
    if type(spec.get("synthetic", False)) is not bool:
        raise ValueError("합성 자료 여부를 확인하세요")
    targets = site_source.layout(spec["blocks"])
    files, holds = {}, []

    def add(key, name):
        p = _file(root / name)
        files[key] = dict(path=str(p), sha256=sha256(p))
        return p

    rev = _label(spec["revision"], "원표 판")
    if rev != _label(spec["drawing_revision"], "원도 판"):
        if not spec.get("correspondence"):
            holds.append("원도와 원표 판 불일치 · 대응 근거 필요")
        else:
            _label(spec["correspondence"], "판 대응 근거")
    evidence = spec.get("evidence", {})
    _fields(evidence, "", " ".join(REQUIRED)+" submitted")
    for key, label in REQUIRED.items():
        if evidence.get(key):
            if not add(key, evidence[key]).stat().st_size:
                holds.append(label+" 근거 파일 비어 있음")
        else:
            holds.append(label+" 미입력")
    src = add("ledger", spec["ledger"])
    if src.suffix.lower() == ".xls":
        if not spec.get("conversion"):
            raise ValueError("구형 XLS는 승인한 변환 폴더가 필요합니다")
        frozen = root/spec["conversion"]
        add("conversion", frozen/"meta.json")
        add("converted", frozen/"converted.xlsx")
    if spec.get("recalculated"):
        copy = add("recalculated", spec["recalculated"])
        if copy.suffix.lower() != ".xlsx" or copy == src:
            raise ValueError("별도의 재계산 XLSX를 선택하세요")
    if evidence.get("submitted"):
        if not add("submitted", evidence["submitted"]).stat().st_size:
            raise ValueError("제출 근거 파일이 비었습니다")
        if any(files["submitted"]["sha256"] == f["sha256"] for k, f in files.items()
               if k in ("ledger", "converted", "recalculated")):
            raise ValueError("제출·하류 근거를 원표와 분리하세요")
    if spec.get("result"):
        result_path, _, _ = design_audit._source(root/spec["result"])
        add("result", result_path)
    else:
        holds.append("설계 결과 대조 전")
    decisions = spec.get("decisions", {})
    if not isinstance(decisions, dict):
        raise ValueError("셀별 결정은 시트!셀로 지정하세요")

    def build(folder):
        if "conversion" in files:
            original, meta = preflight_convert.reuse_xlsx(src, folder, frozen)
        else:
            original, meta = preflight_convert.prepare_xlsx(src, folder)
            copyfile(original, folder/"original.xlsx")
        settings, cached = site_source.extract(original, targets)
        other = other_flags = None
        if "recalculated" in files:
            _, copy_meta = preflight_convert.prepare_xlsx(copy, folder)
            other_flags, other = site_source.extract(copy, targets)
            copyfile(copy, folder/"recalculated.xlsx")
            if copy_meta["warnings"]:
                holds.append("재계산 파일 외부 연결 확인 필요")
        elif any(c["formula"] for c in cached.values()):
            holds.append("수식 원표의 별도 재계산 사본 필요")
        if meta["warnings"] and any("외부" in w for w in meta["warnings"]):
            holds.append("외부 연결 확인 필요")
        rows = [r for block in spec["blocks"] for r in _read_group(block, cached, other, decisions, "submitted" in files)]
        seen = {v["cell"] for row in rows for v in row["fields"].values()}
        if not decisions.keys() <= seen or len({r["source_cell"] for r in rows}) != len(rows):
            raise ValueError("원표의 중복 근거 또는 범위 밖 결정 셀을 확인하세요")
        # 원 방향 측점은 근거에 보존한다. 정리표에는 뒤집은 후의 측점과 해당 구간 거리만 넣는다.
        fields = COLUMNS + ("source_sha256",)
        for r in rows:
            r["source_sha256"] = meta["source_sha256"]
        _csv_report(folder/"reference.csv", fields, rows)
        sections = _compare(rows, result_path, folder, holds, files, spec.get("section_limits")) if "result" in files else []
        if any(r["holds"] for r in rows):
            holds.append("단면별 보류 항목 확인 필요")
        differences = [r for r in rows if r.get("delta_m3") is not None]
        peak = max(differences, key=lambda r: abs(r["delta_m3"]), default=None)
        report = dict(format="KPG-site-intake/1", spec=spec, files=files, conversion=meta,
                      peak_cell=peak["source_cell"] if peak and peak["delta_m3"] else None,
                      peak_m3=abs(peak["delta_m3"]) if peak else None,
                      settings_source="승인 변환본 · XLS 원본 설정 미확인" if meta["converted"] else "원본 XLSX",
                      settings=settings, recalculated_settings=other_flags, holds=holds, rows=rows,
                      sections=sections, ready=not holds, field_approved=False,
                      reference_sha256=sha256(folder/"reference.csv"))
        report["fingerprint"] = fingerprint(report)
        _save(folder/"intake.json", report)
        write(folder/"검토표.xlsx", report)
        _verify_inputs({Path(f["path"]): f["sha256"] for f in files.values()})
        return report
    return _publish(output, "site-intake", build)


def validate(path, reference):
    doc = read_record(path, 192*1024**2)
    digest = doc.pop("fingerprint", None)
    if (doc.get("format") != "KPG-site-intake/1" or fingerprint(doc) != digest
            or not doc.get("ready") or doc["holds"] or sha256(reference) != doc["reference_sha256"]):
        raise ValueError("단지 원표의 근거·정리표 지문 또는 검토 상태를 확인하세요")
    _verify_inputs({Path(f["path"]): f["sha256"] for f in doc["files"].values()})
    return doc


def repeat(intake, design, output):
    """원표와 설계 근거를 다시 확인한 뒤 새 폴더에 계산한다. 기존 계산 결과를 입력으로 쓰지 않는다."""
    from .design_site import run as calculate
    path = _file(Path(intake))
    reference = path.parent/"reference.csv"
    before = sha256(path)
    record = validate(path, reference)
    source = Path(record["files"]["result"]["path"])
    original = read_record(source, 192*1024**2)
    if sha256(_file(Path(design))) != original["source_sha256"]["site"]:
        raise ValueError("검토판의 단지 설계 입력이 다릅니다")

    def build(folder):
        _, other = calculate(design, folder)
        checked = {}
        for field in ("source_sha256", "rows", "summaries", "quantity_complete"):
            checked[field] = fingerprint(original[field]) == fingerprint(other[field])
        result = dict(format="KPG-site-repeat/1", intake_sha256=before, checked=checked,
                      matched=all(checked.values()), field_approved=False,
                      peak_cell=record["peak_cell"], peak_m3=record["peak_m3"])
        _save(folder/"repeat.json", result)
        _verify_inputs({path: before})
        validate(path, reference)
        return result
    return _publish(output, "site-repeat", build)
