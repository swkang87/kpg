"""기입 원표의 구간별 반올림을 재현하되 원정밀도와 판정값을 함께 남긴다."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from math import isfinite, fsum, sqrt

from .design_road import _fields, _label

ITEMS = {"cut": "절토", "fill": "성토", "removal": "아스콘 철거"}
MODES = {"nearest": ROUND_HALF_UP, "truncate": ROUND_DOWN}


def validate(plan):
    limits = plan.get("limits", {})
    _fields(limits, "", "extent_rate cut fill removal")
    for item in ITEMS:
        rule = limits.get(item, {})
        _fields(rule, "", "volume_rate max_abs_m3 max_rate small_below_m3 small_max_m3 "
                "max_total_m3 max_total_rate rounding")
        for key, v in rule.items():
            if key == "rounding":
                _fields(v, "mode digits basis", "allowance_k")
                if (not isinstance(v["mode"], str) or v["mode"] not in MODES or type(v["digits"]) is not int or not 0 <= v["digits"] <= 9):
                    raise ValueError("원표 반올림·절사 방식과 소수 자릿수를 지정하세요")
                _label(v["basis"], "원표 반올림 근거")
                if "allowance_k" in v:
                    k = v["allowance_k"]
                    if (v["mode"] != "nearest" or type(k) not in (int, float)
                            or not isfinite(k) or k < 0):
                        raise ValueError("통계 여유 계수는 최근접 반올림과 음이 아닌 유한값만 허용합니다")
            elif (type(v) not in (float, int) or not isfinite(v) or v < 0 or
                  key == "volume_rate" and v > 1):
                raise ValueError("공종별 허용값·수량 비교율 오류")
        if "small_max_m3" in rule and "small_below_m3" not in rule:
            raise ValueError("소량 기준을 함께 등록하세요")
    if "removal_scope" in plan:
        if plan["kind"] != "road" or len(plan["scope"]) != 1:
            raise ValueError("포장 철거는 도로 한 노선에 등록하세요")
        scope = plan["removal_scope"]
        _fields(scope, "boundary intervals")
        _label(scope["boundary"], "철거 산정 경계")
        idx = scope["intervals"]
        rows = next(iter(plan["scope"].values()))
        if (not isinstance(idx, list) or not idx or
                any(type(i) is not int or not 1 <= i < len(rows) or not rows[i]["extent"] for i in idx)
                or len(idx) != len(set(idx))):
            raise ValueError("사전 철거 범위는 양의 길이를 가진 구간 번호 목록입니다")


def applicable(plan, rows, design=None):
    design = design or {}
    removal = ("removal_scope" in plan or "removal" in plan.get("limits", {})
               or any(r["item"] == "removal" for r in rows)
               or design.get("removal_by_station")
               or any("removal" in v for v in design.get("templates", {}).values()))
    return tuple(ITEMS) if removal else ("cut", "fill")


def rounded(value, rule):
    if value is None or not rule:
        return value
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-rule["digits"]),
                                              rounding=MODES[rule["mode"]]))


def interval(row, bound):
    ref, actual = row["reference_m3"], row["kpg_m3"]
    rule = bound.get("rounding")
    value = rounded(actual, rule)
    row.update(adjusted_m3=value, judged_delta_m3=None, delta_rate=None, check="")
    if not row["compared"]:
        return
    if actual is None or ref < 0 or actual < 0:
        raise ValueError("원표와 설계의 구간량을 확인하세요")
    diff = value-ref
    rate = diff/ref if ref else None
    issues = []
    if rounded(ref, rule) != ref:
        issues.append("원표 기록 자릿수 불일치")
    if abs(diff) > bound.get("max_abs_m3", float("inf")) + 1e-10:
        issues.append("구간 절대차 초과")
    if max(ref, actual) < bound.get("small_below_m3", 0):
        if diff and "small_max_m3" not in bound:
            issues.append("소량 수동 검토")
        elif diff and abs(diff) > bound["small_max_m3"]+1e-10:
            issues.append("소량 절대차 초과")
    elif rate is not None and abs(rate) > bound.get("max_rate", float("inf"))+1e-12:
        issues.append("구간 상대차 초과")
    row.update(judged_delta_m3=diff, delta_rate=rate, check=" / ".join(issues))


def totals(item, entries, used, bound, reasons, strict):
    if item == "removal":
        if any(r["check"] == "철거 대상 밖 수량" for r in entries):
            reasons.append("철거 대상 밖 수량")
        if any(r["target"] and r["reference_m3"] is None for r in entries):
            reasons.append("철거 기준 미입력")
    for r in used:
        if r["check"] and r["check"] not in reasons:
            reasons.append(r["check"])
    if (strict or item == "removal" or "max_total_rate" in bound or "max_total_m3" in bound) and (
            "max_total_rate" not in bound or "max_total_m3" not in bound):
        reasons.append("총량 절대차·비율 한도 미입력")
    if strict and "max_rate" not in bound:
        reasons.append("구간 상대차 기준 미입력")
    ref = fsum(r["reference_m3"] for r in used)
    # 원표 기입 단위로 처리한 차이는 재현용이다. 총량을 반올림하면 같은 방향의 편차가 사라진다.
    delta = fsum(r["kpg_m3"] - r["reference_m3"] for r in used)
    recorded = fsum(r["judged_delta_m3"] for r in used)
    rate = delta/ref if ref else None
    positive = sum(r["delta_m3"] > 1e-10 for r in used)
    negative = sum(r["delta_m3"] < -1e-10 for r in used)
    rule = bound.get("rounding", {})
    allowance = 0.0
    if positive and negative and rule.get("mode") == "nearest" and rule.get("allowance_k"):
        allowance = rule["allowance_k"] * 10**(-rule["digits"]) * sqrt(len(used)/12)
        if not isfinite(allowance):
            raise ValueError("총량 통계 여유가 계산 범위를 벗어납니다")
    if abs(delta) > bound.get("max_total_m3", float("inf")) + allowance + 1e-10:
        reasons.append("총량 절대차 초과")
    if rate is not None and abs(rate) > bound.get("max_total_rate", float("inf"))+1e-12:
        reasons.append("총량 차율 초과")
    return dict(judged_delta_m3=delta if used else None, delta_rate=rate,
                recorded_delta_m3=recorded if used else None, allowance_m3=allowance,
                direction=f"증가 {positive} / 감소 {negative} / 대조 {len(used)}",
                basis=bound.get("rounding", {}).get("basis", "원정밀도"))
