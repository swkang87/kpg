"""공종별 채택 면적, 양단면 평균, 구간별 환산, 누가 및 운반 수량."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
from math import fsum

from .ledger_balance import _validate_pipe, _confirmed
from .pipe_deduction import calculate as deduction
from .road_materials import ITEMS
from .road_slopes import fields, positive

CUT = tuple(ITEMS)[:3]
FILL = tuple(ITEMS)[3:]


def _d(value):
    return Decimal(str(value))


def rounded(value, digits):
    if digits is None:
        return float(value)
    with localcontext() as ctx:
        ctx.prec = 60
        return float(_d(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _values(data, keys):
    fields(data, " ".join(keys))
    return {k: positive(data[k], k) for k in keys}


def _deduct(raw, length, volume, route, seen):
    if raw is None:
        return None
    fields(raw, "target evidence", "pipes extras")
    target = raw["target"]
    if target not in FILL or not length or not _confirmed(raw["evidence"]):
        raise ValueError("공제할 성토 공종, 구간 길이와 공제 근거를 확인하세요")
    data = dict(format="KPG-pipe/1", alignment_id=route, method="length",
                gross_m3=volume[target], evidence=raw["evidence"],
                pipes=raw.get("pipes", []), extras=raw.get("extras", []))
    _validate_pipe(data)
    result = deduction(data)
    if result["issues"]:
        raise ValueError(" / ".join(result["issues"]))
    for item in result["pipes"]+result["extras"]:
        key = item["id"].strip()
        if key in seen:
            raise ValueError(f"노선에 공제 번호가 중복됩니다. {key}")
        seen.add(key)
    volume[target] = result["net_m3"]
    return dict(target=target, amount_m3=result["deduction_m3"], gross_m3=result["gross_m3"],
                pipes=result["pipes"], extras=result["extras"], evidence=raw["evidence"])


def _split(adjusted):
    """동일 기준으로 환산한 구간 절토 구성비에 따라 구간 내 유용량을 나눈다."""
    available = fsum(adjusted[k] for k in CUT)
    need = fsum(adjusted[k] for k in FILL)
    ratio = min(available, need)/available if available else 0.
    used = {k: adjusted[k]*ratio for k in CUT}
    left = {k: adjusted[k]-used[k] for k in CUT}
    return used, left, max(0., need-available)


def ledger(rows, policy, route):
    fields(policy, "area_digits converted_digits", "factors loose_factors soil_manual_digits")
    if "soil_manual_digits" in policy and (type(policy["soil_manual_digits"]) is not int
                                           or policy["soil_manual_digits"] != 1):
        raise ValueError("토사절토 수동 면적은 소수 첫째 자리만 지원합니다.")
    for name in ("area_digits", "converted_digits"):
        n = policy[name]
        if n is not None and (type(n) is not int or not 0 <= n <= 8):
            raise ValueError("반올림 자릿수는 0~8 또는 null입니다")
    factors = policy.get("factors")
    loose = policy.get("loose_factors")
    if factors is not None:
        factors = _values(factors, ITEMS)
    if loose is not None:
        loose = _values(loose, CUT)
        if not factors:
            raise ValueError("운반량 산정에는 공종별 환산계수가 필요합니다")
    seen = set()
    last = None
    mass = Decimal(0)
    for row in rows:
        raw = row["raw_m2"]
        manual = row.get("manual_m2", {})
        if isinstance(manual, dict) and any(x is not None for x in manual.values()) and not row.get("note", "").strip():
            raise ValueError("수동 면적의 변경 사유를 적으세요")
        if not isinstance(manual, dict) or not manual.keys() <= ITEMS.keys():
            raise ValueError("수동 면적의 공종을 확인하세요")
        auto = {k: rounded(raw[k], policy["area_digits"]) for k in ITEMS}
        area = auto.copy()
        for k, value in manual.items():
            if value is not None:
                area[k] = positive(value, "수동 면적", zero=True)
                if k == "soil" and "soil_manual_digits" in policy:
                    area[k] = rounded(area[k], policy["soil_manual_digits"])
        delta = _d(row["station_m"])-_d(last["station_m"]) if last else Decimal(0)
        if delta < 0 or (last and not delta and (last["face"], row["face"]) != ("before", "after")):
            raise ValueError("측점 순서와 직전·직후를 확인하세요")
        def mean(a, b):
            return float((_d(a)+_d(b))*delta/2)
        prev = last["area_m2"] if last else area
        volume = {k: mean(area[k], prev[k]) for k in ITEMS}
        waste = mean(row["waste_m2"], last["waste_m2"] if last else 0)
        take = _deduct(row.get("deduction"), delta, volume, route, seen)
        adjusted = used = left = borrow = None
        if factors:
            adjusted = {k: rounded(_d(v)*_d(factors[k]), policy["converted_digits"]) for k, v in volume.items()}
            used, left, borrow = _split(adjusted)
            mass += sum((_d(v) if k in CUT else -_d(v)) for k, v in adjusted.items())
        row.update(auto_m2=auto, area_m2=area, length_m=float(delta), volume_m3=volume,
                   cut_m2=fsum(area[k] for k in CUT), fill_m2=fsum(area[k] for k in FILL),
                   cut_m3=fsum(volume[k] for k in CUT), fill_m3=fsum(volume[k] for k in FILL),
                   waste_m3=waste, deducted=take, converted_m3=adjusted, used_m3=used,
                   surplus_m3=left, borrow_m3=borrow, cumulative_m3=float(mass) if factors else None)
        last = row
    totals = {k: fsum(r["volume_m3"][k] for r in rows) for k in ITEMS}
    cut, fill = (fsum(totals[k] for k in group) for group in (CUT, FILL))
    result = dict(volume_m3=totals, cut_m3=cut, fill_m3=fill, net_m3=cut-fill,
                  waste_m3=fsum(r["waste_m3"] for r in rows),
                  deduction_m3=fsum(r["deducted"]["amount_m3"] for r in rows if r["deducted"]),
                  converted_m3=None, cumulative_m3=None, haul_m3=None, reuse_loose_m3=None)
    if factors:
        combined = {k: fsum(r["converted_m3"][k] for r in rows) for k in ITEMS}
        used, left, borrow = _split(combined)
        result.update(converted_m3=combined, cumulative_m3=float(mass),
                      reuse_m3=used, surplus_m3=left, borrow_m3=borrow)
        # 전량 유용 가능 가정. 구간 내 잔량을 합산하면 구간 간 이동을 누락한다.
        if loose:
            result["reuse_loose_m3"] = {k: used[k]/factors[k]*loose[k] for k in CUT}
            result["haul_m3"] = {k: left[k]/factors[k]*loose[k] for k in CUT}
    return result
