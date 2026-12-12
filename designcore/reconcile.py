"""측점 대응 결과에 두 철거 공제 정책을 적용한다. 파일·화면·승인 판정과 독립적이다."""
from itertools import pairwise
from math import fsum

from .demolition import calculate
from .earthwork_compare import compare_interval, compare_section, effects, summarize
from .quantity import _volume
from .work_items import difference

MODES = ("post_demo_ground", "cut_clip_only")
_MEASURES = {k + "_m3": k + "_m2" for k in
             ("cut", "fill", "waste", "deduction", "cut_deduction", "topsoil")}
_MEASURES["demo_area_m2"] = "demo_width_m"


def _total(values):
    values = list(values)
    return fsum(values) if values and None not in values else None


def _amount(a, b, length):
    return None if None in (a, b, length) else _volume(a, b, length)


def _section(row, mode):
    return calculate(row.get("ground"), row.get("design"), strips=row.get("strips"),
                     mode=mode, ground_state=row.get("ground_state"), edges=row.get("edges"),
                     topsoil_m=row.get("topsoil_m", 0))


def _width(row, project):
    """철거 전 같은 측선에서의 두 형상만 비교한다. 사면 연장부를 임의로 채우지 않는다."""
    reference = row.get("reference")
    if reference is None or row["issues"] or project["scope"] == "unknown":
        return None
    line = row.get("design")
    bounds = row.get("boundary")
    material = project.get("material_class", "unspecified")
    return compare_section({"material_class": material, **reference},
                           dict(bounds=bounds, ground=row.get("ground"), lower=line, material_class=material),
                           work_item=project["work_item"])


def _sensitivity(mapping, sections, baseline):
    """같은 하부선·폭에서만 지반 대입과 공제 해제의 효과를 진단한다."""
    rows = mapping["stations"]
    if (baseline["summary"]["delta"] is None or
            any(r.get("edges") or r.get("topsoil_m") or r.get("ground_state") != "pre_demo"
                or not (r.get("reference") or {}).get("ground") for r in rows)):
        return None
    if not any(r.get("strips") for r in rows) or any(
            x["width"] is None or not x["width"]["bands"] for x in sections):
        return None

    def variant(replace, omit):
        areas = []
        for row, section in zip(rows, sections, strict=True):
            changes = {}
            if replace:
                changes["ground"] = row["reference"]["ground"]
            if omit:
                changes["strips"] = []
            proposed = _section(row | changes, MODES[0])
            if proposed["issues"] or proposed["design"] != section[MODES[0]]["design"]:
                return None
            areas.append(proposed["cut_m2"])
        return _total(_amount(x, y, leg["distance_m"])
                      for (x, y), leg in zip(pairwise(areas), mapping["intervals"], strict=True))

    return effects(baseline["summary"]["original"], baseline["cut_m3"],
                   {"원도 지반 대입": variant(True, False), "공제 해제(반증)": variant(False, True)},
                   variant(True, True))


def reconcile(mapping):
    """입력은 station_map.build가 보관한 원자료와 방향 변환된 행·구간이다."""
    project = mapping["source"]
    item = project["work_item"]
    mode, scope = project.get("demolition_policy"), project.get("scope")
    if mode is not None and mode not in MODES:
        raise ValueError("철거 공제 정책을 확인하세요")
    if item not in ("cut", "fill") or scope not in ("same", "trial", "unknown"):
        raise ValueError("단일 절토·성토 공종과 비교 범위 same, trial, unknown을 확인하세요")
    if type(project.get("diagnose_omission", False)) is not bool:
        raise ValueError("반증 시험 여부는 참 또는 거짓이어야 합니다")
    messages = [f"{v['station_id']} {v['face']} · {v['detail']}" for v in mapping["issues"]]
    if mode is None:
        messages.append("관통부 처리 방식 미선택. 두 결과는 대안이며 서로 더하지 않습니다.")
    if scope != "same":
        messages.append("공종·범위 확인 전 가정 시험입니다." if scope == "trial" else "산정 범위 미확인으로 비교를 보류합니다.")
    if not mapping["quantity_complete"]:
        messages.append("측점·원표가 불완전하여 전체 물량을 보류합니다.")
    sections, intervals = [], []
    for row in mapping["stations"]:
        name = f"{row['station_id']} {row['face']}"
        if row["stale"]:
            messages.append(f"{name} · 이전 검토 이후 변경된 단면입니다.")
        if row.get("reference") is not None and not isinstance(row["reference"], dict):
            raise ValueError("비교 횡단의 지반·하부선과 경계를 확인하세요")
        result = {policy: _section(row, policy) for policy in MODES}
        result["width"] = _width(row, project)
        for case, evidence in result.items():
            if evidence:
                messages.extend(f"{name} · {case} · {msg}" for msg in evidence["issues"] + evidence["warnings"])
        sections.append(result)

    field = item + "_m3"
    for (a, b), leg in zip(pairwise(sections), mapping["intervals"], strict=True):
        # 누락된 원표 구간의 양쪽을 연결하거나, 유효하지 않은 0 m를 계산에 넣지 않는다.
        length = leg["distance_m"] if leg["volume_m3"] is not None else None
        label = f"{leg['start_m']} ~ {leg['end_m']} m"
        if leg["stale"]:
            messages.append(f"{label} · 변경된 구간은 재검토가 필요합니다.")
        if leg["stored_m3"] is None:
            messages.append(f"{label} · 원표 저장량이 없습니다.")
        elif leg["volume_delta_m3"] is not None and abs(leg["volume_delta_m3"]) > 1e-9:
            messages.append(f"{label} · 원표 재현량과 저장량 차이 {leg['volume_delta_m3']:.9g} ㎥. 수식과 반올림을 확인하세요.")
        width = None
        if a["width"] is not None or b["width"] is not None:
            width = compare_interval(a["width"], b["width"], length)
        quantities = {"width": width}
        for policy in MODES:
            q = {key: _amount(a[policy][measure], b[policy][measure], length)
                 for key, measure in _MEASURES.items()}
            q["delta_m3"] = difference(q[field], leg["stored_m3"]) if scope != "unknown" else None
            quantities[policy] = q
        if mode and scope == "same" and quantities[mode]["delta_m3"] is not None:
            if abs(quantities[mode]["delta_m3"]) > 1e-9:
                messages.append(f"{label} · 검산량과 원표 저장량이 다릅니다. 원표·원도와 철거 조건을 함께 확인하세요.")
        intervals.append(quantities)

    totals = {}
    for policy in MODES:
        total = {key: _total(v[policy][key] for v in intervals) if mapping["quantity_complete"] else None
                 for key in _MEASURES}
        summary = summarize((leg["stored_m3"], v[policy][field] if scope != "unknown" else None)
                            for leg, v in zip(mapping["intervals"], intervals, strict=True))
        totals[policy] = dict(total, summary=summary, delta_m3=summary["delta"])
    trial = None
    if project.get("diagnose_omission"):
        if item == "cut" and scope != "unknown":
            trial = _sensitivity(mapping, sections, totals[MODES[0]])
        if trial is None or trial["issues"]:
            messages.append("동일 폭의 원도 지반·절토 비교 조건이 부족해 반증 시험을 보류합니다.")
        else:
            messages.append("공제 해제는 민감도 확인 전용입니다. 공제 해제량과 철거량은 같지 않을 수 있습니다.")
    return dict(scope=scope, demolition_policy=mode, sections=sections, intervals=intervals, totals=totals,
                effects=trial, messages=messages)
