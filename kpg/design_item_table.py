"""도로 공종별 면적과 양단면평균법 구간량을 본체 토적표와 대조해 별도로 기록한다."""
from math import fsum, isclose, isfinite
from pathlib import Path

from xlsxwriter import Workbook
from xlsxwriter.utility import xl_col_to_name

from designcore.geometry import number
from designcore.quantity import _volume
from designcore.work_items import WorkItemKey
from .report import write_csv


_ITEMS = {
    "cut": "절토", "fill": "성토", "subgrade": "노상", "embankment": "노체",
    "removal": "기존 포장 철거", "pavement": "계획 포장", "topsoil": "표토 제거",
}
_ROAD_KEYS = {name: WorkItemKey(name) for name in _ITEMS}
_FACES = {"single": "일반", "before": "직전", "after": "직후"}
_FIELDS = ["측점명", "구분", "누가거리(m)", "구간 거리(m)"]
_FIELDS += [f"{item} {measure}" for item in _ITEMS.values() for measure in ("면적(㎡)", "구간량(㎥)")]
_CAUTION = "면적은 횡단면적(㎡)입니다. 노상과 노체는 성토의 내역입니다. 철거·포장·표토는 설계 참조 물량입니다. 절토·성토 합계에 더하지 마세요."


def _check(value, expected, label):
    if (type(value) not in (int, float) or value < 0 or not isfinite(value)
            or not isclose(value, expected, rel_tol=1e-10, abs_tol=1e-9)):
        raise ValueError(f"{label} 값이 공종별 계산 결과와 다릅니다.")


def _calculate(rows):
    if not 2 <= len(rows) <= 1_048_573:
        raise ValueError("공종별 수량표의 단면 수를 확인하세요.")
    data = []
    previous = None
    prior_face, prior_areas, has_split = None, {}, None
    for row in rows:
        label, face = row["station_label"], row["face"]
        station = number(row["station_m"], "누가거리")
        if station < 0 or face not in _FACES or row.get("issue"):
            raise ValueError(f"{label} 측점 또는 미산정 단면을 확인하세요.")
        length = None
        if previous is None:
            if face == "after" or any(row[k] is not None for k in ("length_m", "cut_m3", "fill_m3")):
                raise ValueError("첫 단면에는 앞 구간의 거리와 수량을 입력할 수 없습니다.")
        else:
            length = float(station - previous)
            if (length < 0 or (length == 0) != (face == "after")
                    or (prior_face == "before") != (face == "after")):
                raise ValueError(f"{label} 누가거리와 직전·직후 순서를 확인하세요.")
            _check(row["length_m"], length, f"{label} 구간 거리")

        values = [label, _FACES[face], row["station_m"], length]
        areas = row["work_items"]
        by_item = {}
        volumes = {}
        split = areas["subgrade_m2"] is not None
        if split != (areas["embankment_m2"] is not None) or (has_split is not None and split != has_split):
            raise ValueError(f"{label} 노상과 노체 분리 적용 여부가 일치하지 않습니다.")
        for key, title in _ITEMS.items():
            field = key + "_m2"
            item = _ROAD_KEYS[key]
            area = by_item[item] = areas[field]
            if not split and key in ("subgrade", "embankment"):
                values.extend((None, None))
                continue
            if type(area) not in (float, int) or area < 0 or not isfinite(area):
                raise ValueError(f"{label} {title} 단면적을 확인하세요.")
            volume = volumes[key] = None if length is None else _volume(prior_areas[item], area, length)
            if key in ("cut", "fill"):
                _check(row[field], area, f"{label} {title} 단면적")
                if length is not None:
                    _check(row[key + "_m3"], volume, f"{label} {title} 구간량")
            values.extend((area, volume))
        if split:
            _check(areas["fill_m2"], areas["subgrade_m2"] + areas["embankment_m2"], f"{label} 노상·노체 면적 합")
            if length is not None:
                _check(volumes["fill"], volumes["subgrade"] + volumes["embankment"], f"{label} 노상·노체 구간량 합")
        data.append(values)
        previous, prior_face, prior_areas, has_split = station, face, by_item, split
    if prior_face == "before" or data[0][2] == data[-1][2]:
        raise ValueError("직후 단면 또는 양의 길이 구간이 필요합니다.")
    totals = {key + "_m3": None if data[1][col] is None else fsum(r[col] for r in data[1:])
              for col, key in zip(range(5, len(_FIELDS), 2), _ITEMS, strict=True)}
    if has_split:
        _check(totals["fill_m3"], totals["subgrade_m3"] + totals["embankment_m3"], "노상·노체 체적 합")
    return data, totals


def _workbook(stream, data, totals, notes):
    options = {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False}
    with Workbook(stream, options) as book:
        def style(**kw):
            return book.add_format({"font_name": "맑은 고딕", "font_size": 10, "valign": "vcenter",
                                    "bottom": 1, "bottom_color": "#DEEAEC", **kw})

        title = style(bg_color="#17344C", font_color="white", font_size=14, bold=True, indent=1)
        headers = [style(bg_color=c, font_color="white", bold=True, text_wrap=True, align="center")
                   for c in ("#32566C", "#A15035", "#165F69", "#555682")]
        text = style(indent=1)
        notice = style(bg_color="#FFF2DB", font_color="#784203", text_wrap=True, indent=1)
        numeric = style(num_format="#,##0.000###")
        total = style(bg_color="#E4F2F1", bold=True, num_format="#,##0.000###")
        summary = book.add_worksheet("공종별 집계")
        detail = book.add_worksheet("단면별 수량")
        for sheet, last, name in ((summary, 2, "공종별 집계"), (detail, len(_FIELDS)-1, "단면별 수량")):
            sheet.hide_gridlines(2)
            sheet.set_default_row(23)
            sheet.set_row(0, 35)
            sheet.set_row(1, 42)
            sheet.merge_range(0, 0, 0, last, f"KPG    /    임시 양식    /    {name}", title)
            sheet.merge_range(1, 0, 1, last, _CAUTION, notice)
            sheet.fit_to_pages(1, 0)
            sheet.set_footer("&LKPG   /   &A&R&P   /   &N")
        detail.set_landscape()
        detail.set_paper(8)
        detail.repeat_rows(0, 2)
        detail.freeze_panes(3, 4)
        detail.set_row(2, 42)
        for j, field in enumerate(_FIELDS):
            detail.set_column(j, j, 20 if j == 0 else 14)
            group = 0 if j < 4 else 1 if j < 6 else 2 if j < 12 else 3
            detail.write_string(2, j, field, headers[group])
        for i, row in enumerate(data, 3):
            n = i + 1
            for j, value in enumerate(row):
                if value is None:
                    continue
                if j < 2:
                    detail.write_string(i, j, value, text)
                elif j == 3:
                    formula = f'=IF(COUNT(C{i}:C{n})=2,C{n}-C{i},"")'
                    detail.write_formula(i, j, formula, numeric, value)
                elif j > 3 and j % 2:
                    col = xl_col_to_name(j-1)
                    pair = f"{col}{i}:{col}{n}"
                    formula = f'=IF(COUNT({pair},D{n})=3,AVERAGE({pair})*D{n},"")'
                    detail.write_formula(i, j, formula, numeric, value)
                else:
                    detail.write_number(i, j, value, numeric)
        summary.set_column("A:A", 22)
        summary.set_column("B:B", 20)
        summary.set_column("C:C", 48)
        for j, field in enumerate(("공종", "수량(㎥)", "적용 구분")):
            summary.write_string(2, j, field, headers[0])
        for i, (key, name) in enumerate(_ITEMS.items()):
            value = totals[key + "_m3"]
            summary.write_string(i+3, 0, name, text)
            scope = "토적표 대조" if i < 2 else "성토에 포함" if i < 4 else "설계 참조 물량"
            summary.write_string(i+3, 2, scope if value is not None else "분리 미적용", text)
            if value is not None:
                col = xl_col_to_name(5+2*i)
                cells = f"'단면별 수량'!{col}5:{col}{len(data)+3}"
                formula = f'=IF(COUNT({cells})={len(data)-1},SUM({cells}),"")'
                summary.write_formula(i+3, 1, formula, total, value)
        detail_note = "표기 누가거리 차와 양단면 평균으로 계산합니다. 시점 구간과 미적용 분리는 공란, 직전·직후 구간은 0입니다."
        for i, note in enumerate((detail_note, *notes), 11):
            summary.set_row(i, 42)
            summary.merge_range(i, 0, i, 2, "", notice)
            summary.write_string(i, 0, note, notice)


def write_items(folder: Path, rows: list[dict], notes: tuple[str, ...]) -> dict[str, float | None]:
    """계산 완료된 노선 한 개를 받아 공종별 표 두 개와 공종별 합계만 만든다."""
    try:
        data, totals = _calculate(rows)
    except KeyError as exc:
        raise ValueError(f"공종별 수량표에 필요한 값이 없습니다. {exc.args[0]}") from exc
    except OverflowError as exc:
        raise ValueError("공종별 수량이 계산 범위를 벗어났습니다.") from exc
    message = " ".join((_CAUTION, *notes))
    fields = [*_FIELDS, "검토 사항"]

    def records():
        for label, *values in data:
            safe = "'" + label if label.lstrip().startswith(("=", "+", "-", "@")) else label
            yield dict(zip(fields, (safe, *values, message), strict=True))

    csv_path, book_path = folder / "work_items.csv", folder / "work_items.xlsx"
    created = []
    try:
        with book_path.open("xb") as stream:
            created.append(book_path)
            _workbook(stream, data, totals, notes)
        csv_path.touch(exist_ok=False)
        created.append(csv_path)
        write_csv(csv_path, fields, records())
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return totals
