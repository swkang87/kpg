"""철거 후 본체와 관로의 재료별 토량을 자연·다짐·느슨한 상태로 나누어 정산한다."""
from math import fsum, isclose

from .factors import _convert, _factor, _finite


_MATERIALS = {"soil": "토사", "ripping": "리핑암", "blasting": "발파암"}
_ALIASES = {"ripping_rock": "ripping", "blasting_rock": "blasting"}
_FIELDS = {"material_class", "cut_m3", "excavation_m3", "overlap", "overlap_m3", "reusable_bank_m3",
           "backfill_m3", "other_fill_m3", "C", "L"}


def _volume(value, label, *, optional=False):
    if optional and value is None:
        return None
    if not _finite(value) or value < 0:
        raise ValueError(f"{label}은 0 이상의 유한한 숫자로 입력하세요")
    return float(value)


def _sum(values):
    """미확인 행을 뺀 소계를 전체로 내지 않는다."""
    if None in values:
        return None
    try:
        return fsum(values)
    except OverflowError as exc:
        raise ValueError("토량 합계가 계산 범위를 벗어났습니다") from exc


def _intersection(row, cut, excavation):
    kind = row.get("overlap", "unknown")
    shared = _volume(row.get("overlap_m3"), "중첩량", optional=True)
    if kind == "unknown" and shared is None:
        return None
    if kind == "included" and excavation <= cut and shared in (None, excavation):
        return excavation
    if kind == "separate" and shared in (None, 0):
        return 0.
    if kind == "partial" and shared is not None and 0 < shared < excavation and shared <= cut:
        return shared
    raise ValueError("본체 절토와 터파기의 중첩 구분, 교집합 물량을 확인하세요")


def _read(row):
    if not isinstance(row, dict) or not row.keys() <= _FIELDS:
        raise ValueError("재료별 토량 항목을 확인하세요")
    material = row.get("material_class")
    if not isinstance(material, str):
        raise ValueError("재료 코드를 입력하세요")
    material = _ALIASES.get(material, material)
    if material not in _MATERIALS:
        raise ValueError("재료는 토사, 리핑암, 발파암으로 구분하세요")
    cut = _volume(row.get("cut_m3"), "본체 절토량")
    trench = _volume(row.get("excavation_m3"), "터파기량")
    shared = _intersection(row, cut, trench)
    generated = _sum([cut, trench - shared]) if shared is not None else None
    usable = _volume(row.get("reusable_bank_m3"), "재사용 가능량", optional=True)
    if usable is not None and usable > (generated if generated is not None else _sum([cut, trench])):
        raise ValueError("재사용 가능량이 발생토량을 넘습니다")
    return dict(material_class=material, cut_m3=cut, excavation_m3=trench,
                overlap=row.get("overlap", "unknown"), overlap_m3=shared,
                generated_bank_m3=generated, reusable_bank_m3=usable,
                backfill_m3=_volume(row.get("backfill_m3"), "되메우기 배분량", optional=True),
                other_fill_m3=_volume(row.get("other_fill_m3"), "기타 성토량"),
                C=_factor(row, "C"), L=_factor(row, "L"))


def _allocation(rows, net):
    if net is None:
        return "관로 공제 후 되메우기량 미확인"
    supplied = [r["backfill_m3"] for r in rows if r["backfill_m3"] is not None]
    total = _sum(supplied)
    # 계산 중 생긴 실수 표현 차이만 허용한다. 0과 양수는 같은 값으로 보지 않는다.
    complete = len(supplied) == len(rows)
    if (complete or total > net) and not isclose(total, net, rel_tol=1e-12):
        raise ValueError("재료별 배분 합계와 관로 공제 후 되메우기량이 다릅니다")
    return None if complete else "되메우기 재료별 배분 미확인"


def _balance(row, allocation_issue):
    issues = []
    for key, label in (("overlap_m3", "중첩량"), ("reusable_bank_m3", "재사용 가능량"),
                       ("C", "토량 변화율 C"), ("L", "토량 변화율 L")):
        if row[key] is None:
            issues.append(f"{label} 미확인")
    if allocation_issue:
        issues.append(allocation_issue)

    backfill = None if allocation_issue else row["backfill_m3"]
    row["backfill_bank_m3"] = _convert(backfill, row["C"], "C", divide=True)
    row["other_fill_bank_m3"] = _convert(row["other_fill_m3"], row["C"], "C", divide=True)
    required = _sum([row["backfill_bank_m3"], row["other_fill_bank_m3"]])
    generated, usable = row["generated_bank_m3"], row["reusable_bank_m3"]
    reuse = surplus = imported = None
    if None not in (generated, required, usable):
        reuse = min(usable, required)
        surplus = generated - reuse
        imported = required - reuse
    row.update(required_bank_m3=required, reuse_bank_m3=reuse, surplus_bank_m3=surplus,
               import_bank_m3=imported, status="미검토" if issues else "계산", issues=issues)
    for key in ("generated", "backfill", "other_fill", "required", "reuse", "surplus", "import"):
        row[key + "_loose_m3"] = _convert(row[key + "_bank_m3"], row["L"], "L")


def calculate(data: dict, net_backfill_m3: float | None) -> dict:
    """되메우기 다짐 체적을 배분한 뒤 같은 재료 안에서만 사용 가능한 자연 상태 토량을 전용한다."""
    if not isinstance(data, dict) or set(data) != {"ground_state", "materials"}:
        raise ValueError("토공 정산에는 지반 상태와 재료 목록이 필요합니다")
    if data["ground_state"] != "post_demo":
        raise ValueError("아스콘 철거분을 별도 처리한 철거 후 지반(post_demo)만 정산할 수 있습니다")
    if not isinstance(data["materials"], list) or not data["materials"]:
        raise ValueError("정산할 재료별 물량을 입력하세요")
    net = _volume(net_backfill_m3, "관로 공제 후 되메우기량", optional=True)
    rows = [_read(item) for item in data["materials"]]
    if len({r["material_class"] for r in rows}) != len(rows):
        raise ValueError("같은 재료를 중복해서 정산할 수 없습니다")
    allocation_issue = _allocation(rows, net)
    issues = []
    for row in rows:
        _balance(row, allocation_issue)
        label = _MATERIALS[row["material_class"]]
        issues.extend(f"{label} - {reason}" for reason in row["issues"])
    totals = {key: _sum([row[key] for row in rows]) for key in rows[0] if key.endswith("_m3")}
    return dict(status="미검토" if issues else "계산", issues=issues, ground_state="post_demo",
                net_backfill_m3=net, materials=rows, totals=totals)
