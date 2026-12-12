"""삼각망·격자·평균단면의 산출 범위와 같은 범위에서의 차이를 구분한 계산서."""
from math import fsum

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .field_tasks import _check
from .report import write_csv
from .volume_report_plot import render

METHODS = {"tin": "삼각망법", "grid": "격자법", "section": "평균단면법"}
QUANTITIES = {"cut": "절토", "fill": "성토", "net": "순량"}
STATION = {"distance_m": "누가거리 (m)", "coordinate_m": "진행축 좌표 (m)", "width_m": "유효 폭 (m)",
           "cut_m2": "절토 면적 (㎡)", "fill_m2": "성토 면적 (㎡)"}
ENDS = {"valid_width_m": "공통 폭 (m)", "start_cut_m2": "시점 절토 (㎡)", "end_cut_m2": "종점 절토 (㎡)",
        "start_fill_m2": "시점 성토 (㎡)", "end_fill_m2": "종점 성토 (㎡)"}
CHECKS = {"check_cut_m3": "절토 검산차 (㎥)", "check_fill_m3": "성토 검산차 (㎥)"}
BASE = {"start_m": "시점 (m)", "end_m": "종점 (m)", "length_m": "구간 길이 (m)"}
APPLIED = {"area_m2": "적용 면적 (㎡)"}


def _columns(prefix="", title=""):
    return {f"{prefix}{q}_m3": f"{title}{label} (㎥)" for q, label in QUANTITIES.items()}


COMPARE = {**_columns("tin_", "같은 범위 TIN "), **_columns("delta_", "TIN 대비 차이 ")}
SUMMARY = {"method": "구분", "label": "방법", **APPLIED, "missing_m2": "미적용 (㎡)",
           "coverage": "적용률", **_columns(), **COMPARE, "valid_intervals": "산출 구간 수"}


def _amounts(row, method):
    """면적이 없는 구간에서는 값 0과 산출 불가를 구분한다."""
    area = row[method + "_area"]
    result = dict(area_m2=area)
    for q in QUANTITIES:
        value = row[method+"_"+q] if area else None
        result[q+"_m3"] = value
        if method != "tin":
            same = row[method+"_tin_"+q] if area else None
            result["tin_"+q+"_m3"] = same
            result["delta_"+q+"_m3"] = value - same if area else None
    return result


def _summary(stats, intervals):
    for method, label in METHODS.items():
        row = _amounts(stats, method)
        missing = 0. if method == "tin" else stats[method+"_missing"]
        yield dict(method=method, label=label, **row, missing_m2=missing,
                   coverage=row["area_m2"]/stats["common_area"],
                   valid_intervals=sum(r[method+"_area"] > 0 for r in intervals))


def _intervals(data, cancel):
    running = {m: dict.fromkeys(QUANTITIES, (0., 0.)) for m in METHODS}
    for i, row in enumerate(data):
        if i % 256 == 0:
            _check(cancel)
        out = {k: row[k] for k in BASE}
        for method in METHODS:
            amounts = _amounts(row, method)
            for q in QUANTITIES:
                value = amounts[q+"_m3"]
                cumulative = None
                if value is not None:
                    # 큰 절토와 성토가 상쇄될 때 앞 구간의 작은 순량이 사라지지 않게 한다.
                    total, residual = running[method][q]
                    new = total + value
                    residual = fsum((total, value, residual, -new))
                    running[method][q] = new, residual
                    cumulative = new + residual
                amounts["cumulative_"+q+"_m3"] = cumulative
            out.update({method+"_"+k: value for k, value in amounts.items()})
        out.update({k: row[k] for k in ENDS})
        for q in ("cut", "fill"):
            check = None
            if row["section_area"]:
                a, b = row["start_"+q+"_m2"], row["end_"+q+"_m2"]
                check = (a+b)*.5*row["length_m"] - row["section_"+q]
            out["check_"+q+"_m3"] = check
        yield out


def _conditions(s):
    direction = "서쪽에서 동쪽으로 (E)" if s["axis"] == "x" else "남쪽에서 북쪽으로 (N)"
    yield "표고 차이", "기존 지형에서 계획 또는 이후 지형을 뺍니다. 양수는 절토, 음수는 성토입니다."
    yield "수량 부호", "절토와 성토는 각각 양의 크기로 적습니다. 순량은 절토에서 성토를 뺀 값입니다."
    yield "방법별 차이", "해당 방법의 산출량에서 그 방법이 적용된 면적만의 삼각망(TIN) 적분량을 뺍니다."
    yield "산출 범위", "적용률은 공통 평면 면적에 대한 비율입니다. 적용 영역이 다른 총량은 직접 비교하지 마세요."
    yield "격자법", "공통 영역 안에 온전히 들어오는 칸의 중심 높이차에 실제 칸 면적을 곱합니다."
    yield "격자 경계", "동쪽·북쪽 끝 칸은 외접 범위까지 줄입니다. 구간에 걸친 칸은 면적 비율로 배분합니다."
    yield "평균단면법", "구간 전체에 걸쳐 유효한 공통 폭에서 양 끝 단면적의 평균에 실제 구간 길이를 곱합니다."
    yield "측점별 단면", "측점마다 전체 유효 폭을 씁니다. 평균단면법에 쓴 구간별 공통 폭과 다를 수 있습니다."
    yield "빈칸과 누적", "수량이 빈칸이면 미산정입니다. 0은 산출한 값입니다. 누적은 유효한 구간만 더합니다."
    yield "검산차", "구간별 합계에서 총량을 뺍니다. 평균단면 시트의 검산차는 양 끝으로 계산한 값에서 구간량을 뺍니다."
    yield "수치 표시", "계산에는 반올림 전 값을 씁니다. 현장 정합, 지표 상태와 표고 기준을 별도로 점검하세요."
    yield "좌표계", s["crs"]
    yield "공통 표고 기준", s["datum"]
    yield "진행 방향", direction
    for key, name in (("spacing", "단면 간격 (m)"), ("cell", "격자 한 변 (m)"), ("intervals", "전체 구간 수"),
                      ("source_area", "기존 TIN 평면 면적 (㎡)"), ("reference_area", "계획 TIN 평면 면적 (㎡)"),
                      ("common_area", "공통 평면 면적 (㎡)"), ("west", "외접 서쪽 E (m)"), ("east", "외접 동쪽 E (m)"),
                      ("south", "외접 남쪽 N (m)"), ("north", "외접 북쪽 N (m)"),
                      ("width", "격자 열 수"), ("height", "격자 행 수")):
        yield name, s[key]
    for key, label in (("source", "기존"), ("reference", "계획")):
        yield label + " TIN 면 수", s[key+"_faces"]
        yield label + " 제외 면 수", s[key+"_excluded"]
        options = s[key+"_options"]
        yield label + " 최대 변 길이 (m)", options["max_edge"]
        yield label + " 최대 경사각 (도)", options["max_slope"]
        yield label + " 격자 표본 간격 (칸)", options["stride"]
        yield label + " 기록 SHA-256", s[key+"_sha256"]
    for warning in s["warnings"]:
        yield "확인 사항", warning


def _sheet(book, title, labels, count, freeze="B2", widths=None):
    ws = book.create_sheet(title)
    ws.freeze_panes = freeze
    ws.auto_filter.ref = f"A1:{get_column_letter(len(labels))}{count+1}"
    ws.row_dimensions[1].height = 35
    header = []
    for i, label in enumerate(labels, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths[i-1] if widths else 19
        cell = WriteOnlyCell(ws, label)
        shade = "9B4727" if "절토" in label else "1C608F" if "성토" in label else "155D65"
        cell.fill = PatternFill("solid", fgColor=shade)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        header.append(cell)
    ws.append(header)
    return ws


def _append(ws, fields, values, formulas=()):
    data = []
    for key, value in zip(fields, values, strict=True):
        cell = WriteOnlyCell(ws, value)
        if isinstance(value, str):
            cell.data_type = "s"  # 외부 표고 기준명 등이 수식으로 해석되지 않게 한다.
        elif key == "coverage":
            cell.number_format = "0.00%"
        elif value is not None and key != "valid_intervals":
            if value and (abs(value) < .0005 or abs(value) >= 1e10):
                cell.number_format = "0.000E+00"
            else:
                cell.number_format = "#,##0.000000" if key.startswith("check_") else "#,##0.000"
        data.append(cell)
    ws.append(data + list(formulas))


def _workbook(path, stats, summary, rows, stations, cancel):
    # 최대 1만 구간의 각 방법을 별도 시트로 기록한다. 셀을 전부 메모리에 보관하지 않는다.
    book = Workbook(write_only=True)
    try:
        ws = _sheet(book, "방법별 총괄", SUMMARY.values(), len(summary), "C2")
        for row in summary:
            _append(ws, SUMMARY, [row.get(k) for k in SUMMARY])
        notes = list(_conditions(stats))
        ws = _sheet(book, "산출 조건", ["항목", "조건과 해석"], len(notes), widths=[33, 108])
        for i, (key, value) in enumerate(notes, 2):
            cell = WriteOnlyCell(ws, value)
            if isinstance(value, str):
                cell.data_type = "s"
                cell.alignment = Alignment(wrap_text=True, vertical="center")
                ws.row_dimensions[i].height = 32
            ws.append([key, cell])

        for method, label in METHODS.items():
            cols = {**APPLIED, **_columns(), **_columns("cumulative_", "누적 ")}
            if method != "tin":
                cols.update(COMPARE)
            keys = {**BASE, **{method+"_"+k: v for k, v in cols.items()}}
            if method == "section":
                keys.update(ENDS)
                keys.update(CHECKS)
            headings = list(keys.values())
            if method == "section":
                headings.extend(["Excel 절토 검산차 (㎥)", "Excel 성토 검산차 (㎥)"])
            ws = _sheet(book, label, headings, len(rows), "D2")
            col = {key: get_column_letter(i) for i, key in enumerate(keys, 1)}
            for i, row in enumerate(rows):
                if i % 128 == 0:
                    _check(cancel)
                formulas = []
                if method == "section" and row["section_area_m2"]:
                    for q in ("cut", "fill"):
                        a, b = col["start_"+q+"_m2"], col["end_"+q+"_m2"]
                        v = col["section_"+q+"_m3"]
                        n = i+2
                        formulas.append(f"=({a}{n}+{b}{n})*C{n}/2-{v}{n}")
                _append(ws, keys, [row[k] for k in keys], formulas)

        ws = _sheet(book, "측점별 단면", STATION.values(), len(stations))
        for i, row in enumerate(stations):
            if i % 128 == 0:
                _check(cancel)
            _append(ws, STATION, [row[k] for k in STATION])

        ws = _sheet(book, "구간 검산", ["방법", "항목", "전체 산출량", "구간 합계", "합계 - 전체", "Excel 검산차"],
                    len(summary)*4, "C2")
        line = 2
        for row in summary:
            for col, key in enumerate((*APPLIED, *_columns()), 4):
                name = "적용 면적 (㎡)" if key == "area_m2" else _columns()[key]
                values = [r[row["method"]+"_"+key] for r in rows]
                total = row[key]
                subtotal = fsum(v for v in values if v is not None) if total is not None else None
                check = formula = None
                if total is not None:
                    check = subtotal - total
                    c = get_column_letter(col)
                    formula = f"=SUM('{row['label']}'!{c}2:{c}{len(rows)+1})-C{line}"
                ws.append([row["label"], name, total, subtotal, check, formula])
                line += 1
    finally:
        # 취소하더라도 openpyxl이 만든 임시 XML을 닫는다. 실행기가 임시 결과 폴더를 회수한다.
        book.save(path)
    _check(cancel)


def publish(folder, stats, intervals, stations, grid, cancel=None, *, domain=None):
    _check(cancel)
    summary = list(_summary(stats, intervals))
    rows = list(_intervals(intervals, cancel))
    write_csv(folder/"methods.csv", SUMMARY, summary)
    write_csv(folder/"intervals.csv", rows[0].keys(), rows)
    write_csv(folder/"stations.csv", STATION, stations)
    _check(cancel)
    render(folder, stats, summary, stations, grid, cancel, domain)
    _workbook(folder/"volumes.xlsx", stats, summary, rows, stations, cancel)
