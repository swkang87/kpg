"""고정한 도로 연장·단지 면적과 원표 수량을 각 공종의 분모로 유지한다."""
from collections import defaultdict
from math import fsum, isfinite, isclose

from .design_road import _fields, _label
from .report import write_csv

ITEMS = {"cut": "절토", "fill": "성토"}
COLUMNS = {
    "line": "노선 / 블록", "item": "공종", "unit": "범위 단위", "total": "전체", "target": "사전 대상",
    "compared": "실제 대조", "extent_rate": "범위 비교율", "target_m3": "원표 대상 ㎥",
    "reference_m3": "원표 대조 ㎥", "excluded_m3": "대상 중 제외 ㎥", "volume_rate": "수량 비교율",
    "kpg_m3": "KPG 대조 ㎥", "delta_m3": "차이 ㎥", "absolute_m3": "절대차 합 ㎥",
    "max_m3": "최대 절대차 ㎥", "peak": "최대 위치 m", "status": "판정", "reasons": "보류·미검토 사유",
}


def _number(v):
    if type(v) not in (int, float) or not isfinite(v):
        raise ValueError("측점·면적·거리·하한에 유한한 숫자를 입력하세요")
    return v


def validate(plan):
    scope = plan["scope"]
    if plan["kind"] not in ("road", "site") or not isinstance(scope, dict) or not scope:
        raise ValueError("도로 또는 단지의 사전 비교 범위가 필요합니다")
    for line, rows in scope.items():
        _label(line, "노선·블록")
        if not isinstance(rows, list) or len(rows) < 2:
            raise ValueError("블록마다 처음과 끝 단면을 포함하세요")
        previous = None
        target = 0
        for row in rows:
            _fields(row, "station_m face extent", "exclude")
            s, f, size = _number(row["station_m"]), row["face"], row["extent"]
            if f not in ("single", "before", "after"):
                raise ValueError("단면 전후 식별 오류")
            if previous is None:
                if size is not None or "exclude" in row:
                    raise ValueError("첫 단면 앞 범위는 공란이어야 합니다")
            else:
                length = s-previous["station_m"]
                if (length < 0 or (length == 0 and (previous["face"], f) != ("before", "after"))
                        or _number(size) < 0 or (length == 0) != (size == 0)
                        or plan["kind"] == "road" and not isclose(size, length, rel_tol=0, abs_tol=1e-6)):
                    raise ValueError("사전 측점 순서·구간 연장·면적을 확인하세요")
                if "exclude" in row:
                    _label(row["exclude"], "사전 제외 사유")
                else:
                    target += size
            previous = row
        if target <= 0:
            raise ValueError("각 블록의 비교 대상 범위가 비어 있습니다")
    limits = plan.get("limits", {})
    _fields(limits, "", "extent_rate cut fill")
    if "extent_rate" in limits and not 0 <= _number(limits["extent_rate"]) <= 1:
        raise ValueError("범위 비교율은 0~1입니다")
    for key in ITEMS:
        values = limits.get(key, {})
        _fields(values, "", "volume_rate max_abs_m3")
        if not 0 <= _number(values.get("volume_rate", 0)) <= 1 or _number(values.get("max_abs_m3", 0)) < 0:
            raise ValueError("수량 비교율 또는 구간 절대차 허용값 오류")


def score(plan, rows, adjustments=None):
    validate(plan)
    groups = defaultdict(list)
    for row in rows:
        groups[row["alignment_id"], row["item"], row["station_m"], row["face"]].append(row)
    limits = plan.get("limits", {})
    adjustments = dict(adjustments or {})
    result, details = [], []
    for line, scope in plan["scope"].items():
        for item in ITEMS:
            entries = []
            for i, region in enumerate(scope[1:], 1):
                s, f = region["station_m"], region["face"]
                group = groups.get((line, item, s, f), [])
                row = group[0] if len(group) == 1 else {}
                ref = row.get("reference_volume_m3")
                exclusion = region.get("exclude")
                skip = adjustments.pop((line, i, item), None)
                reason = (exclusion or skip or row.get("issue") or
                          ("원표 구간량 누락·중복" if ref is None else "") or
                          ("측점 대응 또는 수량 미확인" if row.get("delta_volume_m3") is None else ""))
                entries.append(dict(line=line, item=item, station_m=s, face=f, extent=region["extent"],
                                    target=not exclusion, compared=not reason, reason=reason,
                                    reference_m3=ref, kpg_m3=row.get("kpg_volume_m3"),
                                    delta_m3=None if reason else row["delta_volume_m3"],
                                    note=row.get("note", "")))
            details.extend(entries)
            result.append(_summary(line, item, entries, plan["kind"], limits))
    if adjustments:
        raise ValueError("사전 대상에 없는 조정 구간입니다")
    return result, details


def _summary(line, item, entries, kind, limits):
    target = [r for r in entries if r["target"]]
    used = [r for r in target if r["compared"]]
    extent = fsum(r["extent"] for r in target)
    compared = fsum(r["extent"] for r in used)
    amount = (fsum(r["reference_m3"] for r in target)
              if all(r["reference_m3"] is not None for r in target) else None)
    reference = fsum(r["reference_m3"] for r in used)
    peak = max(used, key=lambda r: abs(r["delta_m3"]), default=None)
    ratio = reference / amount if amount else None
    reasons = []
    bound = limits.get(item, {})
    missing = ("extent_rate" not in limits or "volume_rate" not in bound or "max_abs_m3" not in bound)
    if missing:
        reasons.append("사전 하한·허용값 미입력")
    if amount is None:
        reasons.append("원표 수량 누락")
    if not used or compared <= 0:
        reasons.append("대조 구간 없음")
    if compared/extent + 1e-12 < limits.get("extent_rate", 0):
        reasons.append("범위 비교율 미달")
    if ratio is not None and ratio + 1e-12 < bound.get("volume_rate", 0):
        reasons.append("원표 수량 비교율 미달")
    if amount == 0 and len(used) != len(target):
        reasons.append("원표 0 구간의 절대차 미확인")
    if peak and abs(peak["delta_m3"]) > bound.get("max_abs_m3", float("inf")):
        reasons.append("구간 절대차 초과")
    if any("역산량 차이" in r["note"] for r in target):
        reasons.append("원표 역산 차이 검토")
    return dict(line=line, item=item, unit="m" if kind == "road" else "㎡",
                total=fsum(r["extent"] for r in entries), target=extent, compared=compared,
                extent_rate=compared/extent, target_m3=amount, reference_m3=reference if used else None,
                excluded_m3=amount-reference if amount is not None else None, volume_rate=ratio,
                kpg_m3=fsum(r["kpg_m3"] for r in used) if used else None,
                delta_m3=fsum(r["delta_m3"] for r in used) if used else None,
                absolute_m3=fsum(abs(r["delta_m3"]) for r in used) if used else None,
                max_m3=abs(peak["delta_m3"]) if peak else None,
                peak=f'{peak["station_m"]:g} {peak["face"]}' if peak else None,
                status="미검토" if missing else "보류" if reasons else "수치 충족", reasons=" / ".join(reasons))


def write(folder, record):
    import xlsxwriter

    summaries = record["summaries"]
    write_csv(folder/"coverage.csv", tuple(COLUMNS), summaries)
    write_csv(folder/"intervals.csv", tuple(record["intervals"][0]), record["intervals"])
    with xlsxwriter.Workbook(folder/"comparison.xlsx", {"strings_to_formulas": False,
                                                        "strings_to_urls": False}) as book:
        sheet = book.add_worksheet("비교 범위")
        sheet.set_landscape()
        sheet.set_paper(8)
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(0, 2)
        sheet.freeze_panes(3, 2)
        title = book.add_format(dict(bg_color="#163653", font_color="white", bold=True, valign="vcenter"))
        header = book.add_format(dict(bg_color="#E1F1F1", font_color="#125450", bold=True, text_wrap=True))
        rate = book.add_format(dict(num_format="0.00%"))
        volume = book.add_format(dict(num_format="#,##0.000"))
        hold = book.add_format(dict(font_color="#9B3521", text_wrap=True))
        end = len(COLUMNS)-1
        sheet.merge_range(0, 0, 0, end, f'KPG   /   {record["edition"]}    ·    {record["classification"]}    |    수치 대조   ·   현장 승인 전', title)
        sheet.set_row(0, 28)
        sheet.merge_range(1, 0, 1, end, "KPG - 원표    |    비교율의 분모는 사전 대상입니다. 원표가 0이면 수량 비교율을 비웁니다.    " +
                          " / ".join(record["holds"]), hold)
        sheet.set_row(1, 32)
        sheet.write_row(2, 0, list(COLUMNS.values()), header)
        sheet.set_row(2, 34)
        sheet.set_column(0, end, 13)
        sheet.set_column(end, end, 38)
        sheet.set_column(0, 0, 21)
        for j, summary in enumerate(summaries, 3):
            sheet.set_row(j, 42)
            for i, key in enumerate(COLUMNS):
                v = summary[key]
                style = rate if key.endswith("_rate") else volume if isinstance(v, (int, float)) else None
                if key == "item":
                    v = ITEMS[v]
                sheet.write(j, i, v, hold if key == "reasons" else style)
