"""L형 측구를 포함한 전단면 토사 절토의 공종별 검산표."""
from decimal import Decimal, ROUND_HALF_UP
from itertools import pairwise
from math import dist, fsum

FILE = "공종별토적표.csv"
FIELDS = ("측점", "누가거리(m)", "앞 구간(m)", "1 토사절토(㎡)", "18 노반준비공 절토(m)",
          "20 거적 절토(m)", "토사절토(㎥)", "노반준비공 절토(㎡)", "거적 절토(㎡)")


def _round(value, digits):
    return Decimal(str(value)).quantize(Decimal(digits), rounding=ROUND_HALF_UP)


def _values(row):
    left, right = row["cross_detail"]["slopes"]
    # 좌우 굴착선 교점 사이 포장 저면. 배면 쪽 두 절점과 사면은 제외한다.
    bottom = row["design"][len(left["points"])+2:-(len(right["points"])+2)]
    if len(bottom) != 9:
        raise ValueError("측구와 포장 저면 교점을 확인하세요.")
    base = fsum(dist(a, b) for a, b in pairwise(bottom))
    cover = fsum(dist(a, b) for side in (left, right) for a, b in pairwise(side["points"])
                 if a[1] != b[1])
    return tuple(_round(v, ".1") for v in (row["cut_m2"], base, cover))


def ledger(project, rows):
    """RP CSV와 같은 4자리 누가거리와 1자리 측점값으로 평균단면을 적산한다."""
    if ("cross_detail" not in project or project.get("work_items")
            or any(r.get("issue") or r["face"] != "single" or not r.get("cross_detail")
                   or r.get("feature_ids") or r["fill_m2"] != 0 or not r["cut_m2"]
                   or any(not s["cut"] for s in r["cross_detail"]["slopes"])
                   or any(z != r["ground_z_m"] for _, z in r["stripped"] + r["ground"])
                   for r in rows)):
        return []
    result = []
    total = [Decimal(0)] * 3
    for r in rows:
        station = _round(r["station_m"], ".0001")
        values = _values(r)
        length, quantities = "", [""] * 3
        if result:
            length = station - prev
            if length <= 0:
                return []
            quantities = [(a+b)*length/2 for a, b in zip(last, values)]
            total = [a+b for a, b in zip(total, quantities)]
        result.append([r["sheet_label"], station, length, *values, *quantities])
        prev, last = station, values
    result.append(["합계", "", "", "", "", "", *total])
    return [dict(zip(FIELDS, map(str, line), strict=True)) for line in result]


def drawing_rows(rows, table):
    for row, line in zip(rows, table[:-1], strict=True):
        soil, base, cover = (float(line[k]) for k in FIELDS[3:6])
        yield dict(row, area_m2={"soil": soil, "ripping": 0., "embankment": 0., "subgrade": 0.},
                   base_m=base, cover_m=cover, derived_mass=True,
                   auto_m2={"soil": soil}, volume_m3={"soil": float(line[FIELDS[6]] or 0)})
