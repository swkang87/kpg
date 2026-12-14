"""계산 단면의 지반·계획 교점을 보존해 본체와 좌우 사면을 검산한다."""
from math import fsum, isclose

from .geometry import number, profile
from .model import Point, Section

PARTS = ("left", "body", "right")
KINDS = ("cut", "fill")


def identity(row):
    return (row["block_id"], row["station_m"], row["face"],
            row["e_m"], row["n_m"], row["right_e"], row["right_n"])


def same_axis(before, after):
    a, b = before["input"], after["input"]
    return (all(a[k] == b[k] for k in ("horizontal_crs", "vertical_datum", "length_unit"))
            and all(a["axis"][k] == b["axis"][k] for k in ("start", "end")))


def _check(values, total, where):
    if total is not None and (None in values or not isclose(
            fsum(values), total, rel_tol=0, abs_tol=1e-6)):
        raise ValueError(f"{where} 본체와 좌우 사면 합계가 전체 토공량과 다릅니다")


def _areas(row):
    values = {part: {k: [] for k in KINDS} for part in PARTS}
    if len(row["design"]) > 1 and not row["issue"]:
        section = Section(row["block_id"], "", row["station_m"], row["face"], "",
                          tuple(Point(*p) for p in row["ground"]),
                          tuple(Point(*p) for p in row["design"]))
        curve, reason = profile(section)
        if not curve:
            raise ValueError(reason)
        left, right = (number(row[k], "본체 경계") for k in ("left_m", "right_m"))
        # 본체 끝은 계획선 정점이다. profile은 모든 정점과 영점에서 이미 분할한다.
        for span in curve.pieces:
            if span.right <= left:
                part = "left"
            elif span.left >= right:
                part = "right"
            elif left <= span.left and span.right <= right:
                part = "body"
            else:
                raise ValueError("본체 경계가 계획선 정점에서 누락됐습니다")
            area = span.signed_area()
            values[part]["cut" if area >= 0 else "fill"].append(abs(area))
    return {p: {k+"_m2": fsum(values[p][k]) if row[k+"_m2"] is not None else None
                for k in KINDS} for p in PARTS}


def _blocks(record):
    blocks = {b["block_id"]: dict(summary=b, rows=[]) for b in record["summaries"]}
    for row in record["rows"]:
        rows = blocks[row["block_id"]]["rows"]
        previous = rows[-1] if rows else None
        parts = _areas(row)
        for k in KINDS:
            a, v = k+"_m2", k+"_m3"
            for p in PARTS:
                parts[p][v] = None
                if row[v] is not None:
                    parts[p][v] = (parts[p][a]+previous["parts"][p][a])*row["length_m"]/2
            for field in (a, v):
                _check([parts[p][field] for p in PARTS], row[field], identity(row)[:3])
        rows.append(dict(row=row, parts=parts, start=previous["row"] if previous else None))
    for name, block in blocks.items():
        block["parts"] = {p: {} for p in PARTS}
        for k in KINDS:
            v = k+"_m3"
            for p in PARTS:
                nums = [r["parts"][p][v] for r in block["rows"][1:]]
                block["parts"][p][v] = fsum(nums) if None not in nums and block["summary"][v] is not None else None
            _check([block["parts"][p][v] for p in PARTS], block["summary"][v], name)
    return blocks


def _changed(a, b):
    return any(a[k] != b[k] for k in ("ground", "design", "left_m", "right_m", "issue"))


def compare(before, after):
    """전폭 단면 비교와 구간 비교를 분리한다. 구간은 두 측선이 모두 같아야 한다."""
    old, new = _blocks(before) if before is not None else {}, _blocks(after)
    aligned = before is not None and same_axis(before, after)
    previous = {identity(i["row"]): i for b in old.values() for i in b["rows"]}
    items = []
    for name, block in new.items():
        block["old"] = old.get(name) if aligned else None
        for item in block["rows"]:
            row, start = item["row"], item["start"]
            prior = previous.pop(identity(row), None) if aligned else None
            first = prior and prior["start"]
            same = bool(start and first and identity(start) == identity(first)
                        and row["length_m"] == prior["row"]["length_m"])
            if before is None:
                status = "원판 비교 보류"
            elif not aligned:
                status = "기선·좌표 기준 변경"
            elif not prior:
                status = "측선 추가" if name in old else "블록 추가"
            elif _changed(row, prior["row"]):
                status = "경계 이동" if any(row[k] != prior["row"][k] for k in ("left_m", "right_m")) else "단면 변경"
            elif same and _changed(start, first):
                status = "앞 단면 영향"
            else:
                status = "동일"
            if prior and (first or start) and not same:
                status = ("구간 변경" if status == "동일" else status+" · 구간 변경")
            reason = row["issue"] or (start and start["issue"] and "앞 단면 · "+start["issue"])
            if start and row["cut_m3"] is None and not reason:
                reason = "구간 지형 피복 확인"
            item.update(old=prior, status=status, matched=same, reason=reason or "")
            items.append(item)
    return dict(rows=items, blocks=new, removed=list(previous.values()), aligned=aligned)


def delta(item, field, part=None):
    previous = item["old"]
    if not previous or (field.endswith("_m3") and "row" in item and not item["matched"]):
        return None
    def value(target):
        return (target["parts"][part] if part else
                target["row"] if "row" in target else target["summary"])[field]
    a, b = value(previous), value(item)
    return b-a if a is not None and b is not None else None
