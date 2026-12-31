"""검산용 정리 원표와 KPG의 저장 수량을 노선·측점 전후·공종별로 비교한다."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import fsum, isclose, isfinite
from pathlib import Path

from designcore.geometry import number
from designcore.project import parse_json
from designcore.quantity import _volume

from . import __version__
from .design_audit_io import read_reference, write_reports
from .design_item_table import _ITEMS, _calculate
from .design_task import _digest, _file, _publish, _read_revision, _save, _verify_inputs

_ROAD = "KPG-road-result/1"
_SITE = "KPG-site-result/1"
_TABLE = "KPG-earthwork-table/1"
_RESULT = "KPG-design-result/2"
_NOTICES = (
    "사용자가 정리한 표와 저장된 KPG 결과의 검산입니다. 원도·원표의 독립 시험 또는 승인 판정에 쓰지 마세요.",
    "공종 경계는 사용자 기입입니다. same일 때만 수치를 대조합니다. 노상·노체를 성토에 더하지 마세요.",
    "차이는 KPG - 원표입니다. 차율은 차이 / 원표 × 100이며 원표가 0이면 비웁니다. 영점과 누락은 다릅니다.",
    "단면적(㎡)은 횡단면적입니다. 거리(m)는 앞 측점부터의 길이입니다. 역산량(㎥)은 양단면 평균 × 거리입니다.",
    "시점은 면적만 사용합니다. 직전과 직후 사이에는 거리와 구간량 모두 0을 기입합니다.",
    "공통으로 확인된 구간 소계는 해당 구간에만 적용합니다. 공종끼리 합산하거나 잔차를 상쇄해 판정하지 않습니다.",
    "수식은 실행하지 않습니다. XLSX의 저장값은 오래되었거나 임시값일 수 있습니다. 원본에서 재계산 후 대조하세요.",
    "검산표 숫자는 표시 자릿수와 다를 수 있습니다. audit.json에서 반올림 전 값과 행별 사유를 확인하세요.",
)


def _close(a, b):
    # 계산 과정의 부동소수점 오차만 흡수한다. 수량 합격 기준이 아니다.
    return (a == b if not a or not b else isclose(a, b, rel_tol=1.e-11))


def _check(value, expected, label):
    if expected is None:
        if value is None:
            return
    elif type(value) in (float, int) and value >= 0 and isfinite(value) and _close(value, expected):
        return
    raise ValueError(f"KPG {label}와 단면에서 역산한 값이 일치하지 않습니다")


def _location(row):
    return row["station_m"], row["face"]


def _ident(text):
    if not isinstance(text, str) or not text.isprintable() or not text.strip() or len(text) > 1024:
        raise ValueError("KPG 결과의 노선·블록 이름을 확인하세요")
    return text


def _source(path):
    path = Path(path)
    if path.is_dir():
        road, site, table, result = (path / f"{key}.json" for key in ("road", "site", "table", "result"))
        if site.exists() and any(f.exists() for f in (road, table, result)):
            raise ValueError("한 결과만 지정하세요. 도로와 단지 결과가 함께 있습니다")
        path = next((f for f in (road, site, table, result) if f.exists()), None)
        if path is None:
            raise ValueError("결과 폴더에 road.json, site.json, table.json 또는 result.json이 필요합니다")
    path = _file(path)
    if path.stat().st_size > 192*1024**2:
        raise ValueError("KPG 결과 JSON은 192 MiB까지 지원합니다")
    raw = path.read_bytes()
    data = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("format") not in (_ROAD, _SITE, _TABLE, _RESULT):
        raise ValueError("설계 입력 대신 KPG의 도로·단지 결과 또는 토적표 JSON을 지정하세요")
    digest = _digest(raw)
    if data["format"] == _RESULT:
        data, digest = _read_revision(path)
    return path, digest, data


def _check_group(line, item, rows, reported, site):
    prev = None
    for i, row in enumerate(rows):
        label = f"{line} {item} {i+1}행"
        station, face = _location(row)
        pos = number(station, label)
        if pos < 0:
            raise ValueError(f"KPG {label} 음수 누가거리")
        before = prev and prev["face"] == "before"
        allowed = ("after",) if before else ("single", "before")
        if site:
            allowed = ("after",) if not i else ("before",) if i+1 == len(rows) else ("single",)
        if face not in allowed or not site and i+1 == len(rows) and face == "before":
            raise ValueError(f"KPG {label} 측점 전후 구분을 확인하세요")
        length = None
        if prev:
            length = float(pos - number(prev["station_m"], label))
            if length < 0 or (length == 0) != bool(before):
                raise ValueError(f"KPG {label} 측점이 중복되거나 역전되었습니다")
        _check(row["length_m"], length, label + " 거리")
        area = row["area_m2"]
        if area is not None and number(area, label) < 0:
            raise ValueError(f"KPG {label} 음수 단면적")
        volume = None
        if prev and area is not None and prev["area_m2"] is not None:
            volume = _volume(prev["area_m2"], area, length)
        if row.get("held"):
            volume = None  # 양 끝 단면이 있어도 사이 지형이 비면 구간량이 없어야 한다.
        _check(row["volume_m3"], volume, label + " 구간량")
        prev = row
    complete = (any(r["length_m"] for r in rows)
                and all(not r["issue"] and not r.get("held") and r["area_m2"] is not None for r in rows))
    expected = fsum(r["volume_m3"] for r in rows[1:]) if complete else None
    _check(reported, expected, f"{line} {item} 합계")


def _groups(data):
    fmt = data["format"]
    road, site = fmt == _ROAD, fmt == _SITE
    meta = data["input"] if road or site else data if fmt == _TABLE else data["project"]
    if not all(isinstance(meta[k], str) and meta[k].strip() for k in ("name", "revision")):
        raise ValueError("KPG 설계 이름과 판번호를 확인하세요")
    rows = data["sections" if road else "rows"]
    if not isinstance(rows, list) or not rows or len(rows) > 100_000:
        raise ValueError("KPG 결과 단면은 1~100,000행이어야 합니다")
    groups, totals = defaultdict(list), {}
    for n, row in enumerate(rows, 1):
        origin = row if road or site else row["section"]
        line = _ident(meta["alignment_id"] if road else origin["block_id" if site else "alignment_id"])
        for item in ("cut", "fill"):
            groups[line, item].append(dict(kpg_row=n, station_m=origin["station_m"], face=origin["face"],
                                           length_m=row["length_m"], area_m2=row[item+"_m2"],
                                           volume_m3=row[item+"_m3"], issue=row["issue"],
                                           held=road and row.get("terrain_span", {}).get("blocked", False)))
    for total in data["totals" if fmt == _TABLE else "summaries"]:
        line = _ident(total["block_id" if site else "alignment_id"])
        for item in ("cut", "fill"):
            key = line, item
            if key in totals or key not in groups:
                raise ValueError("KPG 합계 노선이 중복되었거나 단면과 다릅니다")
            totals[key] = total[item+"_m3"]
    if not (road and not data["quantity_complete"]) and groups.keys() != totals.keys():
        raise ValueError("KPG 합계에 누락된 노선이 있습니다")
    complete = bool(totals) and all(val is not None for val in totals.values())
    if fmt != _TABLE and data["quantity_complete"] is not complete:
        raise ValueError("KPG 계산 완료 상태와 합계를 확인하세요")
    for (line, item), series in groups.items():
        _check_group(line, item, series, totals.get((line, item)), site)
    if site:
        for item in ("cut", "fill"):
            expected = fsum(v for (line, k), v in totals.items() if k == item) if complete else None
            _check(data[item+"_m3"], expected, f"단지 {item} 전체 합계")
    if road and complete and "work_items" in meta:
        detail, sums = _calculate(rows)
        line = meta["alignment_id"]
        for j, item in enumerate(_ITEMS):
            reported = data["work_item_totals"][item+"_m3"]
            _check(reported, sums[item+"_m3"], f"{item} 공종 합계")
            if item in ("cut", "fill") or reported is None:
                continue
            totals[line, item] = reported
            groups[line, item] = [dict(row, area_m2=values[4+2*j], volume_m3=values[5+2*j])
                                  for row, values in zip(groups[line, "cut"], detail, strict=True)]
    return groups, totals, meta, complete


def _pct(change, ref):
    if change is None or not ref:
        return None
    value = change / ref * 100
    if not isfinite(value) or change and value == 0:
        raise ValueError("차율이 수치 범위를 벗어났습니다")
    return value


def _compare(line, item, kpg, total, reference):
    common = dict(alignment_id=line, item=item, item_name=_ITEMS.get(item, "대응 미확인"))
    entries = [r for r in reference if r["face"] != "total"]
    entered = [r for r in reference if r["face"] == "total"]
    positions = {_location(r): i for i, r in enumerate(kpg)}
    counts = Counter(map(_location, entries))
    group_issues = []
    if not kpg:
        group_issues.append("KPG에 해당 노선·공종 없음")
    if not entries:
        group_issues.append("원표에 해당 노선·공종 없음")
    if total is None:
        group_issues.append("KPG 합계 미산정")
    original_stations = any(r.get("source_station_m") is not None for r in entries)
    results, prior, prior_index, prior_ok = [], None, None, False
    for row in entries:
        at, face = key = _location(row)
        idx = positions.get(key)
        measured = kpg[idx] if idx is not None else None
        issues = list(row["issues"])
        notes = []
        area, distance, volume = row["area_m2"], row["length_m"], row["volume_m3"]
        alt = row.get("formula_length_m")
        out = dict(common, station_m=at, face=face, reference_row=row["reference_row"],
                   source_cell=row["source_cell"], scope=row["scope"], reference_area_m2=area,
                   reference_length_m=distance, reference_volume_m3=volume, formula_length_m=alt)
        if measured:
            out.update(kpg_row=measured["kpg_row"], kpg_area_m2=measured["area_m2"],
                       kpg_length_m=measured["length_m"], kpg_volume_m3=measured["volume_m3"])
            if measured["issue"] or measured["area_m2"] is None:
                issues.append(measured["issue"] or "KPG 단면 미산정")
        else:
            issues.append("KPG에 같은 측점·전후·공종 없음")
        if counts[key] != 1:
            issues.append("중복 측점")
        if at is None:
            issues.append("누가거리 없음")
        if area is None:
            issues.append("원표 단면적 없음")
        if original_stations and row.get("source_station_m") is None:
            issues.append("원표 표기 측점 누락")
        area_ok = (measured and not measured["issue"] and measured["area_m2"] is not None
                   and counts[key] == 1 and area is not None and row["scope"] == "same"
                   and bool(row["source_cell"]) and not any("지문" in msg for msg in issues))
        if area_ok:
            out["delta_area_m2"] = measured["area_m2"] - area
            out["area_pct"] = _pct(out["delta_area_m2"], area)
            if not area:
                notes.append("원표 면적 0, 차율 없음")
        if prior is None:
            if idx != 0:
                issues.append("시점 단면 누락 또는 불일치")
            if any(v is not None for v in (volume, distance, alt)):
                issues.append("첫 단면의 앞 구간 수량·거리 제외")
        else:
            out["start_m"] = prior["station_m"]
            adjacent = idx is not None and prior_index is not None and idx == prior_index+1
            if not adjacent:
                issues.append("원표 순서 역전" if idx is not None and prior_index is not None
                              and idx < prior_index else "앞 단면 누락·불일치")
            if not prior_ok:
                issues.append("앞 단면 면적·근거 미확인")
            if distance is None or volume is None:
                issues.append("원표 구간 거리 또는 구간량 없음")
            if row.get("source_station_m") is not None and prior.get("source_station_m") is not None:
                raw_length = float(number(row["source_station_m"], "원표 측점") -
                                   number(prior["source_station_m"], "앞 원표 측점"))
                if distance is not None and not _close(raw_length, distance):
                    issues.append("원표 표기 측점 간격과 기입 거리 다름")
            if adjacent:
                expected = measured["length_m"]
                if expected == 0 and (distance != 0 or volume != 0):
                    issues.append("직전·직후의 거리와 구간량은 모두 0이어야 함")
                if distance is not None:
                    out["delta_length_m"] = expected-distance
                    if not _close(distance, expected):
                        issues.append("표기 누가거리와 원표 거리 불일치")
                if measured["volume_m3"] is None:
                    issues.append("KPG 구간 미산정")
            if alt is not None and distance is not None and not _close(alt, distance):
                issues.append("기입 거리와 수식 거리 다름")
            # 미지원 공종도 정리 원표끼리는 검산한다. 누락된 KPG 측점을 가로질러 잇지 않는다.
            if (adjacent or not kpg) and prior["area_m2"] is not None and area is not None:
                if distance is not None:
                    calculated = out["recalculated_m3"] = _volume(prior["area_m2"], area, distance)
                    if volume is not None:
                        out["residual_m3"] = calculated - volume
                        if not _close(calculated, volume):
                            notes.append("원표 구간량과 역산량 차이, 수식·반올림 확인")
                if alt is not None:
                    out["formula_volume_m3"] = _volume(prior["area_m2"], area, alt)
            if not issues:
                out["delta_volume_m3"] = measured["volume_m3"]-volume
                out["volume_pct"] = _pct(out["delta_volume_m3"], volume)
                if not volume:
                    notes.append("원표 구간량 0, 차율 없음")
        prior, prior_index, prior_ok = row, idx, area_ok
        results.append(dict(out, issue=" / ".join(issues), note=" / ".join(notes)))
    for point in kpg:
        if _location(point) not in counts:
            results.append(dict(common, station_m=point["station_m"], face=point["face"],
                                kpg_row=point["kpg_row"], kpg_area_m2=point["area_m2"],
                                kpg_length_m=point["length_m"], kpg_volume_m3=point["volume_m3"],
                                issue="원표 단면 누락"))
    if any(r["issue"] for r in results):
        group_issues.append("보류 단면·구간 있음")
    compared = [r for r in results if r.get("delta_volume_m3") is not None]
    if not any(r["kpg_length_m"] for r in compared):
        group_issues.append("대조 가능한 양의 거리 구간 없음")
    summary = dict(common, intervals=max(len(kpg)-1, 0), compared=len(compared),
                   compared_length_m=fsum(r["kpg_length_m"] for r in compared),
                   kpg_volume_m3=total, entered_total_m3=None,
                   reference_volume_m3=None, recalculated_m3=None,
                   delta_volume_m3=None, volume_pct=None, delta_sum_m3=None,
                   residual_m3=None, absolute_sum_m3=None)
    if compared:
        summary.update(partial_reference_m3=fsum(r["reference_volume_m3"] for r in compared),
                       partial_kpg_m3=fsum(r["kpg_volume_m3"] for r in compared))
    if not group_issues:
        summary.update(reference_volume_m3=summary["partial_reference_m3"],
                       recalculated_m3=fsum(r["recalculated_m3"] for r in compared))
    if len(entered) > 1:
        group_issues.append("원표 기입 합계 중복")
    elif entered:
        row = entered[0]
        group_issues += row["issues"]
        value = summary["entered_total_m3"] = row["volume_m3"]
        if any(row.get(k) is not None for k in ("area_m2", "station_m", "length_m", "formula_length_m")):
            group_issues.append("합계행에 거리 또는 면적 입력")
        if value is None:
            group_issues.append("기입 합계 없음")
        elif summary["reference_volume_m3"] is not None and not _close(value, summary["reference_volume_m3"]):
            group_issues.append("기입 합계와 원표 구간 합 불일치")
    if not group_issues:
        delta = total - summary["reference_volume_m3"]
        delta_sum = fsum(r["delta_volume_m3"] for r in compared)
        summary.update(delta_volume_m3=delta, volume_pct=_pct(delta, summary["reference_volume_m3"]),
                       delta_sum_m3=delta_sum, residual_m3=delta-delta_sum,
                       absolute_sum_m3=fsum(abs(r["delta_volume_m3"]) for r in compared))
    summary["issue"] = " / ".join(group_issues)
    return results, summary


def run(source: Path, reference: Path, output: Path):
    """원본 파일을 읽기만 하고 새 결과 폴더와 검산 기록을 반환한다."""
    path, digest, data = _source(source)
    reference = _file(Path(reference))
    if reference.stat().st_size > 32*1024**2:
        raise ValueError("정리 원표는 32 MiB까지 지원합니다")
    raw = reference.read_bytes()
    inputs = {path: digest, reference: _digest(raw)}
    refs, formulas, sheet, fields = read_reference(reference.suffix, raw)
    try:
        groups, totals, meta, ready = _groups(data)
        selected = {(line, item): [] for line, item in groups if item in ("cut", "fill")}
        for row in refs:
            selected.setdefault((row["alignment_id"], row["item"]), []).append(row)
        rows, summaries = [], []
        for key, entries in selected.items():
            detail, summary = _compare(*key, groups.get(key, []), totals.get(key), entries)
            rows.extend(detail)
            summaries.append(summary)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("KPG 저장 결과의 필드와 수치 범위를 확인하세요") from exc
    issues = sum(bool(r["issue"]) for r in rows) + sum(bool(s["issue"]) for s in summaries)
    notices = list(_NOTICES)
    if data.get("review_notice"):
        notices.append(data["review_notice"])
    notices.extend(data.get("work_item_notes", []))
    residual_count = sum("역산량 차이" in r.get("note", "") for r in rows)
    if residual_count:
        notices.append(f"기입 구간량과 독립 역산량이 다른 행 {residual_count}건의 수식·반올림 규칙을 확인하세요.")
    record = dict(format="KPG-design-audit/1", kpg_version=__version__, residual_count=residual_count,
                  inputs={"실행 시각 UTC": datetime.now(timezone.utc).isoformat(),
                          "설계": meta["name"], "판번호": meta["revision"],
                          "KPG 결과": path.name, "결과 형식": data["format"], "결과 SHA-256": digest,
                          "정리 원표": reference.name, "원표 SHA-256": inputs[reference],
                          "정리 시트": sheet or "CSV", "수식 수": len(formulas), "보류 행·합계 수": issues},
                  quantity_complete=ready and not issues, issue_count=issues, notices=notices,
                  reference_fields=fields, reference_rows=refs, formulas=formulas, rows=rows, totals=summaries)

    def build(folder):
        _save(folder / "audit.json", record)
        write_reports(folder, record)
        _verify_inputs(inputs)
        return record

    return _publish(output, "design-audit", build)


def command(args):
    folder, record = run(args.source, args.reference, args.output)
    print(f"원표 대조 {len(record['rows'])}행, 보류 행과 합계 {record['issue_count']}건")
    print(f"기입 구간량과 독립 역산량 차이 {record['residual_count']}건")
    print(f"원표 검산 결과  {folder / 'audit.xlsx'}")
    print("공종 경계와 차이 원인은 별도 검토가 필요합니다. 자동 승인 판정은 하지 않습니다.")
    return 0 if record["quantity_complete"] else 3
