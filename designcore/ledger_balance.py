"""토적표에서 확정 가능한 범위만 관로 공제와 재료별 정산으로 넘긴다."""
from itertools import chain
from math import isclose

from . import material_balance as material
from . import pipe_deduction
from .factors import _factor


_PIPE = {"format", "alignment_id", "note", "method", "evidence", "ledger_m3",
         "gross_m3", "sections", "pipes", "extras"}
_PIPE_SIZE = {"outer_diameter_m", "inner_diameter_m"}
_POLYGON = {"outer", "holes"}
_MATERIAL = material._FIELDS - {"cut_m3", "excavation_m3"}


def _confirmed(text):
    return isinstance(text, str) and text.isprintable() and text.strip().casefold() not in {
        "", "-", "?", "미정", "불명", "미확인", "미지정", "없음", "unknown", "null", "none", "n/a",
        "미상", "미기재", "미검증", "미입력", "미검토", "unverified",
    }


def _same(a, b):
    if a is None or b is None:
        return a is b
    return isclose(a, b, rel_tol=1e-12)


def _check(row, fields, label):
    if not isinstance(row, dict) or not row.keys() <= fields:
        raise ValueError(f"{label}의 입력 항목을 확인하세요")


def _rows(data, field):
    rows = data.get(field, [])
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError(f"{field}에는 항목 목록이 필요합니다")
    return rows


def _validate_pipe(data):
    """파일 연결, 이중 정산 및 이름이 잘못된 선택 항목을 계산 전에 걸러낸다."""
    _check(data, _PIPE, "관로")
    if data.get("format") != "KPG-pipe/1":
        raise ValueError("관로 입력은 KPG-pipe/1 형식이어야 합니다")
    if not isinstance(data.get("alignment_id"), str) or not data["alignment_id"].strip():
        raise ValueError("관로의 노선 식별자가 필요합니다")
    if any(data.get(k) is not None and not isinstance(data[k], str) for k in ("method", "evidence", "note")):
        raise ValueError("관로 공제 방식과 근거는 문자열로 입력하세요")
    if "sections" in data and "gross_m3" in data:
        raise ValueError("관로 단면과 공제 전 총량을 중복 입력할 수 없습니다")
    for field in ("gross_m3", "ledger_m3"):
        if field in data:
            material._volume(data[field], field, optional=(field == "ledger_m3"))
    for row in _rows(data, "sections"):
        _check(row, {"station_m", "face", "source", "boundary", "objects"}, "관로 단면")
        for boundary in _rows(row, "boundary"):
            _check(boundary, _POLYGON, "되메우기 경계")
        for obj in _rows(row, "objects"):
            shape = _PIPE_SIZE | {"center"} if obj.get("kind") == "pipe" else _POLYGON
            _check(obj, {"id", "kind", "source"} | shape, "단면 공제 대상")
    for pipe in _rows(data, "pipes"):
        _check(pipe, {"id", "source", "actual_length_m", "excluded_length_m"} | _PIPE_SIZE, "관 실연장")
    for extra in _rows(data, "extras"):
        _check(extra, {"id", "kind", "volume_m3", "source"}, "별도 공제")


def _backfill(project, table, issues):
    totals = table["totals"]
    data = project.get("pipe")
    evidence = project.get("no_pipe_evidence", "")
    if not isinstance(evidence, str):
        raise ValueError("관로 공제가 없는 근거는 문자열로 입력하세요")
    if data is not None:
        _validate_pipe(data)
        if evidence.strip():
            raise ValueError("관로 공제와 공제 없음 근거를 함께 지정할 수 없습니다")
        target = data["alignment_id"]
        scope = [r for r in table["rows"] if r["alignment_id"] == target]
        if not scope:
            raise ValueError("토적표에 관로와 같은 노선이 없습니다")
    elif "backfill_m3" not in totals:
        return None, 0.

    gross = totals.get("backfill_m3")
    if gross is None:
        issues.append("토적표 공제 전 되메우기량 미확인")
        return None, None
    if data is None:
        if _confirmed(evidence):
            return None, gross
        issues.append("되메우기 공제 방식 또는 공제 없음 근거 미확인")
        return None, None

    if any(r["alignment_id"] != target and r["backfill_m2"] != 0 for r in table["rows"]):
        issues.append("다른 노선에도 되메우기가 있습니다. 노선별 관로 공제 범위를 확인하세요")
        return None, None
    if "gross_m3" not in data and "sections" not in data:
        data = dict(data, gross_m3=gross)
    if not _confirmed(data.get("evidence")) or any(
            not _confirmed(item.get("source"))
            for key in ("sections", "pipes", "extras") for item in data.get(key, [])):
        data = dict(data, evidence=None)
    result = pipe_deduction.calculate(data)
    issues.extend(result["issues"])
    issues.extend(result["warnings"])
    if result["gross_m3"] is None:
        return result, None
    if "sections" in data:
        if len(scope) != len(result["sections"]):
            raise ValueError("관로 단면과 토적표의 단면 수가 다릅니다")
        for row, part in zip(scope, result["sections"]):
            if (row["face"] != part["face"] or row["station_m"] != part["station_m"] or
                    not _same(row["distance_m"], part["distance_m"]) or
                    not _same(row["backfill_m2"], part["gross_m2"])):
                raise ValueError("관로 단면의 측점, 전후, 거리 또는 공제 전 면적이 토적표와 다릅니다")
    if not _same(result["gross_m3"], gross):
        if "sections" in data:
            issues.append("관로 단면 적산량과 토적표 되메우기량의 반올림 차이로 정산 보류")
            return result, None
        raise ValueError("관로 공제 전 총량과 토적표 되메우기량이 다릅니다")
    if result["diff_m3"] is not None and not _same(result["ledger_m3"], result["net_m3"]):
        issues.append("관로 공제 후 되메우기량과 원표 기입량이 다릅니다")
    return result, result["net_m3"]


def _classified(table, total_key, prefix, label, issues):
    totals = table["totals"]
    keys = [prefix + kind + "_m3" for kind in material._MATERIALS]
    if total_key == "excavation_m3" and total_key not in totals:
        return dict.fromkeys(material._MATERIALS, 0.)
    if totals.get(total_key) is None or any(totals.get(key) is None for key in keys):
        issues.append(f"{label} 합계 또는 재료별 수량 미확인")
        return None
    # 구간 간 반올림 잔차가 우연히 상쇄되어도 재료별로 배분하지 않는다.
    intervals = (r["amounts"] for r in table["rows"] if r["distance_m"] is not None)
    for values in chain((totals,), intervals):
        parts = material._sum([values[k] for k in keys])
        if parts is None or values[total_key] is None or not _same(parts, values[total_key]):
            issues.append(f"{label} 총량과 재료별 구간 합의 차이로 정산 보류")
            return None
    return dict(zip(material._MATERIALS, (totals[k] for k in keys)))


def _allocations(records, key, expected, label):
    values = [r[key] for r in records if r.get(key) is not None]
    total = material._sum(values)
    if expected is not None and (len(values) == len(records) or total > expected) and not _same(total, expected):
        raise ValueError(f"재료별 {label} 배분량과 토적표의 적용 물량이 다릅니다")
    return len(values) == len(records)


def _settle_materials(project, table, net, issues):
    source = project.get("materials")
    if source is None or source == []:
        issues.append("재료별 토량 정산 미검토")
        return None
    totals = table["totals"]
    records = {}
    for raw in _rows(project, "materials"):
        _check(raw, _MATERIAL, "재료별 정산")
        name = raw.get("material_class")
        if not isinstance(name, str):
            raise ValueError("정산할 재료를 지정하세요")
        name = material._ALIASES.get(name, name)
        if name not in material._MATERIALS or name in records:
            raise ValueError("정산할 재료 코드 또는 중복을 확인하세요")
        row = records[name] = dict(raw, material_class=name)
        if row.get("overlap", "unknown") not in ("included", "separate", "partial", "unknown"):
            raise ValueError("재료별 본체와 터파기의 중첩 구분을 확인하세요")
        if "backfill_m3" not in totals and project.get("pipe") is None:
            row.setdefault("backfill_m3", 0.)
        if "excavation_m3" not in totals:
            row.setdefault("overlap", "separate")
        for field in ("backfill_m3", "other_fill_m3", "reusable_bank_m3", "overlap_m3"):
            material._volume(row.get(field), field, optional=True)
        for key in ("C", "L"):
            _factor(row, key)
    rows = list(records.values())
    _allocations(rows, "backfill_m3", net, "되메우기")
    fill_known = _allocations(rows, "other_fill_m3", totals["fill_m3"], "기타 성토")
    cut = _classified(table, "cut_m3", "", "절토", issues)
    trench = _classified(table, "excavation_m3", "excavation_", "터파기", issues)
    if project["policy"]["ground_state"] != "post_demo":
        issues.append("아스콘 철거 후 지반 여부 미확인")
        return None
    if not fill_known or totals["fill_m3"] is None:
        issues.append("기타 성토량 또는 재료별 배분 미확인")
        return None
    if cut is None or trench is None:
        return None
    for name in material._MATERIALS:
        if name in records:
            records[name].update(cut_m3=cut[name], excavation_m3=trench[name])
        elif cut[name] or trench[name]:
            issues.append(f"{material._MATERIALS[name]} 발생량의 정산 조건 미확인")
            return None
    result = material.calculate(dict(ground_state="post_demo", materials=rows), net)
    issues.extend(result["issues"])
    return result


def settle(project: dict, table: dict) -> dict:
    """같은 프로젝트에서 ledger.calculate가 계산한 공제 전 수량을 사용한다."""
    issues = []
    pipe, net = _backfill(project, table, issues)
    balance = _settle_materials(project, table, net, issues)
    return dict(pipe=pipe, balance=balance, backfill_m3=net, issues=issues)
