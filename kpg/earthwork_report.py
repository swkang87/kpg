"""토공량의 비교 범위와 부호를 명시한 계산서, 표와 차이도."""
from math import isclose, isnan
from pathlib import Path

import numpy as np
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image

from .earthwork_sections import check
from .report import write_csv


SECTION = {
    "station_m": "누가거리 (m)", "coordinate_m": "진행축 좌표 (m)",
    "valid_width_m": "유효 폭 (m)", "cut_m2": "절토 면적 (m²)", "fill_m2": "성토 면적 (m²)",
}
INTERVAL = {
    "start_m": "시점 (m)", "end_m": "종점 (m)", "length_m": "길이 (m)",
    "area_m2": "겹침 (m²)", "valid_m2": "유효 (m²)",
    "cut_m3": "전체 격자 절토 (m³)", "fill_m3": "전체 격자 성토 (m³)", "net_m3": "전체 격자 순량 (m³)",
    "comparable_m2": "비교 면적 (m²)", "comparable_cut_m3": "비교 격자 절토 (m³)",
    "comparable_fill_m3": "비교 격자 성토 (m³)", "comparable_net_m3": "비교 격자 순량 (m³)",
    "start_cut_m2": "비교 시점 절토 (m²)", "end_cut_m2": "비교 종점 절토 (m²)",
    "start_fill_m2": "비교 시점 성토 (m²)", "end_fill_m2": "비교 종점 성토 (m²)",
    "section_cut_m3": "단면 절토 (m³)", "section_fill_m3": "단면 성토 (m³)", "section_net_m3": "단면 순량 (m³)",
    "delta_cut_m3": "절토 차이 (m³)", "delta_fill_m3": "성토 차이 (m³)", "delta_net_m3": "순량 차이 (m³)",
}


def preview(folder, src, maximum):
    scale = min(1., 2048 / max(src.width, src.height))
    shape = max(1, round(src.height * scale)), max(1, round(src.width * scale))
    data = src.read(1, out_shape=shape)
    rgba = np.zeros((*shape, 4), dtype=np.uint8)
    valid = np.isfinite(data)
    level = data[valid] / (maximum or 1.)
    for channel, stops in enumerate(((24, 244, 190), (99, 244, 48), (186, 244, 31))):
        rgba[valid, channel] = np.rint(np.interp(level, (-1., 0., 1.), stops))
    rgba[valid, 3] = 255
    Image.fromarray(rgba).save(folder / "difference.png")


def _text(value):
    # 파일명과 표고 기준명, 외부 태그가 Excel의 수식으로 해석되지 않게 한다.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _summary(inputs, stats):
    rows = []

    def add(key, name, value, unit=""):
        rows.append(dict(key=key, label=name, value=_text(value), unit=unit))

    for (path, tags), (key, title) in zip(inputs, (("source", "기존"), ("reference", "계획/시공 후"))):
        add(key, title, Path(path).name)
        for field, label, unit in (("gap_m", "허용 보간 거리", "m"), ("interpolated_cells", "보간 칸 수", "칸")):
            if field in tags:
                add(key + "_" + field, title + " 원본 " + label, tags[field], unit)
    add("sign", "표고 차이", "기존 - 계획/시공 후. 양수 절토(빨강), 음수 성토(파랑), 0 회색")
    add("method", "산출 범위", "격자법은 공통 유효 칸, 단면법은 구간 양 끝과 내부가 모두 유효한 띠")
    add("delta", "산출량 차이", "단면법 - 비교 범위 격자법. 순량은 절토 - 성토")
    add("missing", "결측 처리", "빈칸은 산출 불가, 0은 유효한 산출량. 차이도에서 결측은 투명")
    add("direction", "진행 방향", "서쪽에서 동쪽(E)" if stats["axis"] == "x" else "남쪽에서 북쪽(N)")
    add("overlap_status", "원본 범위", "부분 겹침. 겹침 밖 제외" if stats["partial_overlap"] else "전체 일치")
    add("grid_status", "격자법 범위", "겹침 중 결측 제외" if stats["missing_cells"] else "겹침 전체")
    comparison = "유효 면적 전체" if isclose(stats["comparable_area"], stats["covered_area"]) else "유효 면적 일부"
    add("comparison_status", "단면법 비교 범위", comparison if stats["comparable_area"] else "비교 불가")
    for key, title, unit in (
        ("crs", "좌표계", ""), ("datum", "공통 표고 기준(사용자 확인)", ""),
        ("spacing", "단면 간격", "m"), ("intervals", "전체 구간", "개"),
        ("comparable_intervals", "일부라도 비교 가능한 구간", "개"), ("max_abs_m", "차이도 최대 절댓값", "m"),
        ("west", "겹침 서쪽 경계 E", "m"), ("north", "겹침 북쪽 경계 N", "m"),
        ("width", "열 수", "칸"), ("height", "행 수", "칸"), ("dx", "동서 셀 폭", "m"), ("dy", "남북 셀 폭", "m"),
        ("source_area", "기존 전체 범위", "m²"), ("reference_area", "계획/시공 후 전체 범위", "m²"),
        ("cells", "겹침", "칸"), ("source_missing", "겹침 중 기존 결측", "칸"),
        ("reference_missing", "겹침 중 계획/시공 후 결측", "칸"), ("missing_cells", "한쪽 이상 결측", "칸"),
        ("valid_cells", "양쪽 유효", "칸"), ("area", "겹침 면적", "m²"), ("covered_area", "유효 면적", "m²"),
        ("coverage", "유효 면적 / 겹침 면적", "0~1"), ("comparable_area", "단면법과 격자법 비교 면적", "m²"),
    ):
        add(key, title, stats[key], unit)
    for prefix, method in (("", "격자법(전체 유효)"), ("comparable_", "격자법(비교)"),
                           ("section_", "평균단면법(비교)"), ("delta_", "산출량 차이")):
        for name, label in (("cut", "절토"), ("fill", "성토"), ("net", "순량")):
            add(prefix + name, method + " " + label, stats[prefix + name], "m³")
    return rows


def _rows(columns, data, cancel):
    for i, row in enumerate(zip(*(data[key] for key in columns))):
        if i % 256 == 0:
            check(cancel)
        yield dict(zip(columns, (None if isnan(x) else float(x) for x in row)))


def _sheet(book, title, headers, widths, count):
    sheet = book.create_sheet(title)
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{count + 1}"
    sheet.row_dimensions[1].height = 24
    row = []
    for i, (label, width) in enumerate(zip(headers, widths), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        cell = WriteOnlyCell(sheet, label)
        cell.fill = PatternFill("solid", fgColor="23526A")
        cell.font = Font(bold=True, color="FFFFFF")
        row.append(cell)
    sheet.append(row)
    return sheet


def report(folder, inputs, stats, sections, intervals, cancel):
    summary = _summary(inputs, stats)
    write_csv(folder / "summary.csv", summary[0].keys(), summary)
    write_csv(folder / "sections.csv", SECTION, _rows(SECTION, sections, cancel))
    write_csv(folder / "intervals.csv", INTERVAL, _rows(INTERVAL, intervals, cancel))
    book = Workbook(write_only=True)
    sheet = _sheet(book, "요약", ["항목", "결과", "단위"], [37, 88, 10], len(summary))
    for row in summary:
        sheet.append([row["label"], row["value"], row["unit"]])
    # 수치 결과는 Excel 재계산 전에도 읽을 수 있도록 저장하고 마지막 두 열에서 별도로 검산한다.
    for title, columns, data in (("구간별 토공량", INTERVAL, intervals), ("측점별 단면", SECTION, sections)):
        labels = list(columns.values())
        if columns is INTERVAL:
            labels += ["절토 검산차 (m³)", "성토 검산차 (m³)"]
        sheet = _sheet(book, title, labels, [23] * len(labels), len(next(iter(data.values()))))
        for i, row in enumerate(_rows(columns, data, None), 2):
            if cancel is not None and cancel.is_set():
                break  # 통합 문서를 닫아 임시 XML을 정리한 뒤 호출자가 결과 폴더를 회수한다.
            values = list(row.values())
            if columns is INTERVAL and row["comparable_m2"] > 0:
                values += [f"=C{i}*(M{i}+N{i})/2-Q{i}", f"=C{i}*(O{i}+P{i})/2-R{i}"]
            sheet.append(values)
    book.save(folder / "earthwork.xlsx")
