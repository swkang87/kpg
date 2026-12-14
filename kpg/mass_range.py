"""표준횡단 구간 편집. 원판의 측점 순서와 전후 구분을 그대로 쓴다."""
from copy import deepcopy

from designcore.geometry import number
from designcore.road_materials import ITEMS
from designcore.road_slopes import positive
from . import design_road, road_mass
from .design_task import _save, _verify_inputs
from .mass_adjust import caption
from .report import write_csv

KINDS = {"lane": "차도", "shoulder": "길어깨", "extension": "확장", "walk": "보도"}
LAYERS = {"asphalt_m": "아스콘", "base_m": "기층", "subbase_m": "보조기층",
          "subgrade_m": "노상", "median_half_m": "중앙 반폭"}


def layers(template):
    if "plan_edges" not in template:
        return LAYERS
    if "total_m" in template["pavement"]:
        return {"total_m": "포장 합계", "subgrade_m": "노상"}
    return {k:v for k,v in LAYERS.items() if k != "median_half_m"}


def fields(template):
    result = {key: name+" (m)" for key, name in layers(template).items()}
    for side, title in (("left", "좌"), ("right", "우")):
        for n, band in enumerate(template[side]["bands"]):
            name = f"{title} {n+1} · {KINDS[band['kind']]}"
            result[side, n, "width_m"] = name+" 폭 (m)"
            result[side, n, "slope_pct"] = name+" 경사 (%)"
    return result


def _location(source, target, key):
    if isinstance(key, str):
        if key not in layers(target):
            raise ValueError("포장 층별 구성 또는 단면 방식이 다릅니다")
        return (target if key in target else target["pavement"]), key
    side, n, field = key
    expected, actual = ([b["kind"] for b in t[side]["bands"]] for t in (source, target))
    # 같은 구성은 안쪽부터 순서대로, 다르면 양쪽에서 유일한 종류만 대응한다.
    if expected != actual:
        kind = expected[n]
        if expected.count(kind) != 1 or actual.count(kind) != 1:
            raise ValueError("구성 없음 또는 중복")
        n = actual.index(kind)
    return target[side]["bands"][n], field


def targets(data, rows, reference, start, end, values):
    if not 0 <= start <= end < len(rows):
        raise ValueError("시작 단면부터 끝 단면까지 순서대로 지정하세요.")
    templates = data["templates"]
    source = templates[rows[reference]["template"]]
    labels = fields(source)
    for key, value in values.items():
        if key not in labels:
            raise ValueError("기준 단면의 항목을 선택하세요.")
        if isinstance(key, str):
            positive(value, labels[key], zero=True)
        elif key[2] == "width_m":
            positive(value, labels[key])
        else:
            number(value, labels[key])
    result = []
    for i in range(start, end+1):
        row = rows[i]
        template = templates[row["template"]]
        changes, blocked = [], []
        for key, value in values.items():
            try:
                owner, name = _location(source, template, key)
            except ValueError as exc:
                blocked.append(f"{labels[key]} · {exc}")
                continue
            if owner[name] != value:
                changes.append(dict(field=labels[key], before=owner[name], after=value))
        structures = sum(len(template[s].get("structures", [])) for s in ("left", "right"))
        result.append(dict(index=i, station_m=row["station_m"], face=row["face"], caption=caption(row),
                           template=row["template"], structures=structures, deduction=bool(row["deduction"]),
                           manual_m2=row["manual_m2"], previous_note=row["note"], changes=changes, blocked=blocked))
    return result


def revise(data, rows, reference, start, end, values, reason):
    reason = design_road._label(reason.strip(), "구간 변경 사유")
    selected = targets(data, rows, reference, start, end, values)
    for item in selected:
        if item["blocked"]:
            raise ValueError(item["caption"]+" 보류 · "+item["blocked"][0])
    if not any(item["changes"] for item in selected):
        raise ValueError("실제로 달라지는 치수가 없습니다.")
    project = deepcopy(data)
    source = data["templates"][rows[reference]["template"]]
    templates = project["templates"]
    edits = project.setdefault("edits", [])
    lookup = {(e["station_m"], e["face"]): e for e in edits}
    copies = {}
    for item in selected:
        if not item["changes"]:
            continue
        name = item["template"]
        if name not in copies:
            new = deepcopy(templates[name])
            for key, value in values.items():
                owner, field = _location(source, new, key)
                owner[field] = value
            n = len(templates)+1
            while f"구간 {n}" in templates:
                n += 1
            copies[name] = f"구간 {n}"
            templates[copies[name]] = new
        key = item["station_m"], item["face"]
        if key not in lookup:
            lookup[key] = dict(station_m=key[0], face=key[1])
            edits.append(lookup[key])
        edit = lookup[key]
        item["new_template"] = edit["template"] = copies[name]
        # 수동 채택 사유를 덮어쓰지 않는다. 구간 사유 전문은 별도 기록에도 남긴다.
        old = item["previous_note"]
        combined = f"{old} / {reason}" if old else reason
        edit["note"] = combined if len(combined) <= 128 else old
    review = dict(reason=reason, reference=caption(rows[reference]), start=selected[0]["caption"],
                  end=selected[-1]["caption"], targets=selected)
    return project, review


def _quantities(row):
    return {**row["volume_m3"], **{k: row[k] for k in ("cut_m3", "fill_m3", "waste_m3", "cumulative_m3")}}


QUANTITIES = {**ITEMS, "cut_m3": "절토", "fill_m3": "성토", "waste_m3": "폐기물", "cumulative_m3": "환산 누계"}


def preview(data, rows, totals, base, tracked, **selection):
    project, review = revise(data, rows, **selection)
    _verify_inputs(tracked)
    result = road_mass.compute(project, base, tracked.copy())
    _verify_inputs(tracked)
    start, end = selection["start"], selection["end"]
    changed = {t["index"] for t in review["targets"] if t["changes"]}
    impacts = []
    for i, (a, b) in enumerate(zip(rows, result["sections"], strict=True)):
        if (a["station_m"], a["face"]) != (b["station_m"], b["face"]):
            raise ValueError("원판과 측점 순서가 다릅니다. 다시 계산하세요.")
        if start <= i <= end:
            kind = "치수 변경" if i in changed else "구간 내 유지"
        elif i == end+1:
            kind = "밖 연결"
        elif a["cumulative_m3"] != b["cumulative_m3"]:
            kind = "누계만"
        else:
            continue
        def quantities(row):
            return dict(_quantities(row), cut_m2=row["cut_m2"], fill_m2=row["fill_m2"], area_m2=row["area_m2"])
        impacts.append(dict(caption=caption(a), kind=kind, length_m=a["length_m"],
                            before=quantities(a), after=quantities(b), warnings=b["warnings"]))
    review.update(impacts=impacts, before=_quantities(totals), after=_quantities(result["summaries"][0]),
                  issues=result["issues"])
    return project, review


def save_review(folder, review):
    _save(folder/"range.json", review)
    def display(v):
        return None if v is None else format(v, ".12g")

    records = []
    for r in [*review["impacts"], dict(review, caption="노선", kind="합계")]:
        def add(name, a, b):
            records.append({"위치": r["caption"], "구분": r["kind"], "항목": name,
                            "변경 전": display(a), "변경 후": display(b),
                            "차이": display(b-a) if a is not None and b is not None else None})
        if "length_m" in r:
            for key, name in ITEMS.items():
                add(name+" (㎡)", r["before"]["area_m2"][key], r["after"]["area_m2"][key])
            for key, name in (("cut_m2", "절토"), ("fill_m2", "성토")):
                add(name+" (㎡)", r["before"][key], r["after"][key])
        for key, name in QUANTITIES.items():
            add(name+" (㎥)", r["before"][key], r["after"][key])
    write_csv(folder/"구간 전후 비교.csv", list(records[0]), records)
