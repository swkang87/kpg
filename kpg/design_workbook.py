"""입력 단면의 양단면평균법 계산과 전환점 가정을 분리한 수식 토적표."""
from importlib.resources import files
import json
from pathlib import Path

from xlsxwriter import Workbook

from designcore.earthwork_table import EarthworkTable, build_table
from designcore.model import Result


_HEADER_ROWS = 3
_MAX_ROWS = 1_048_576 - _HEADER_ROWS
_FACE = {"single": "일반", "before": "직전", "after": "직후"}


def _formats(book, theme):
    def style(**options):
        return book.add_format({"font_name": "맑은 고딕", "font_size": 10, "valign": "vcenter",
                                "font_color": theme["ink"], "bottom": 1, "bottom_color": "#DAE5E9",
                                **options})

    def header(color):
        return style(bg_color=theme[color], bold=True, font_color="white", align="center", text_wrap=True)

    return {
        "title": style(bg_color=theme["ink"], font_color="white", bold=True, font_size=14, indent=1),
        "note": style(bg_color="#E5F1F2", font_color=theme["teal"], text_wrap=True, indent=1),
        "header": header("teal"), "cut": header("cut"), "fill": header("fill"),
        "text": style(text_wrap=True, indent=1),
        "alert": style(bg_color="#FFF1DC", font_color="#813404", text_wrap=True, indent=1),
        "integer": style(align="center"),
        "number": style(num_format="#,##0.000###"),
        "total": style(num_format="#,##0.000###", bg_color="#E8F4F3", bold=True),
        "small": style(num_format="0.0000E+00"),
    }


def _sheet(book, theme, fmt, name, title, labels, widths, freeze):
    ws = book.add_worksheet(name)
    ws.hide_gridlines(2)
    ws.set_landscape()
    ws.set_paper(8)  # A3
    ws.fit_to_pages(1, 0)
    ws.repeat_rows(0, _HEADER_ROWS - 1)
    ws.freeze_panes(_HEADER_ROWS, freeze)
    ws.set_footer("&LKPG   /   &A&R&P   /   &N")
    ws.set_default_row(22)
    ws.set_row(0, 33)
    ws.set_row(1, 32)
    ws.set_row(2, 35)
    ws.set_tab_color(theme["teal"] if name == "본표" else theme["ink"])
    ws.merge_range(0, 0, 0, len(labels) - 1, "KPG    /    임시 양식    /    " + title, fmt["title"])
    ws.merge_range(1, 0, 1, len(labels) - 1, theme["notes"][name], fmt["note"])
    for col, (label, width) in enumerate(zip(labels, widths, strict=True)):
        ws.set_column(col, col, width)
        key = "cut" if "절토" in label else "fill" if "성토" in label else "header"
        ws.write_string(2, col, label, fmt[key])
    return ws


def _text(ws, row, col, value, style):
    # write()는 {=...} 꼴의 외부 입력을 배열 수식으로 해석할 수 있다.
    if ws.write_string(row, col, value, style) < 0:
        raise ValueError(f"엑셀 {ws.name} {row+1}행의 글자 수가 셀 한도를 넘습니다.")


def _number(ws, fmt, row, col, value, formula=None, *, total=False):
    if value is None:
        return  # 결측을 0이나 수식의 임시 결과로 채우지 않는다.
    style = fmt["total" if total else "number"]
    if value and (abs(value) < 0.0000005 or abs(value) >= 1e10):
        style = fmt["small"]
    if formula:
        ws.write_formula(row, col, formula, style, value)
    else:
        ws.write_number(row, col, value, style)


def _identity(ws, fmt, row, section):
    for col, text in enumerate((section.alignment_id, section.station_id, section.station_label,
                                _FACE[section.face])):
        _text(ws, row, col, text, fmt["text"])
    _number(ws, fmt, row, 4, section.station_m)


def _main(book, theme, fmt, table, notes):
    title = f"토적표    ·    양단면평균법       {table.name}    /    {table.revision}"
    ws = _sheet(book, theme, fmt, "본표", title,
                ["노선 ID", "측점 ID", "측점명", "구분", "누가거리\n(m)", "절토 면적\n(㎡)", "성토 면적\n(㎡)",
                 "구간 거리\n(m)", "절토 평균\n(㎡)", "성토 평균\n(㎡)", "구간 절토\n(㎥)", "구간 성토\n(㎥)",
                 "누가 절토\n(㎥)", "누가 성토\n(㎥)", "비고"],
                [14, 14, 21, 9, 15, 14, 14, 14, 14, 14, 15, 15, 16, 16, 34], 4)
    for r, item in enumerate(table.rows, _HEADER_ROWS):
        sec = item.section
        _identity(ws, fmt, r, sec)
        _number(ws, fmt, r, 5, item.cut_m2)
        _number(ws, fmt, r, 6, item.fill_m2)
        first = item.length_m is None
        n = r + 1  # 엑셀에서 현재 행은 n, 바로 위 행은 r이다.
        if not first:
            _number(ws, fmt, r, 7, item.length_m, f'=IF(COUNT(E{r}:E{n})=2,E{n}-E{r},"")')
        for j, (area, avg, volume, cum, field) in enumerate((("F", "I", "K", "M", "cut"),
                                                            ("G", "J", "L", "N", "fill"))):
            if not first:
                pair = f"{area}{r}:{area}{n}"
                _number(ws, fmt, r, 8+j, getattr(item, f"average_{field}_m2"),
                        f'=IF(COUNT({pair})=2,AVERAGE({pair}),"")')
                _number(ws, fmt, r, 10+j, getattr(item, field + "_m3"),
                        f'=IF(COUNT(H{n},{avg}{n})=2,H{n}*{avg}{n},"")')
            formula = "=0" if first else f'=IF(COUNT({cum}{r},{volume}{n})=2,{cum}{r}+{volume}{n},"")'
            _number(ws, fmt, r, 12+j, getattr(item, f"cumulative_{field}_m3"), formula, total=True)
        if item.issue or item.cumulative_cut_m3 is None:
            note = item.issue or ("구간 미산정" if item.cut_m3 is None else "이전 결측으로 누가 미산정")
            _text(ws, r, 14, note, fmt["alert"])
            ws.set_row(r, 42)
        elif note := notes.get((sec.alignment_id, sec.station_id, sec.face)):
            _text(ws, r, 14, note, fmt["alert"])
            ws.set_row(r, 42)
        elif item.is_transition:
            _text(ws, r, 14, "채택한 전환점 (보간)", fmt["note"])
        elif first or item.length_m == 0:
            _text(ws, r, 14, "노선 시작" if first else "전후 경계", fmt["note"])


def _suggestions(book, theme, fmt, table):
    ws = _sheet(book, theme, fmt, "전환점 검산", "전환점 검산    ·    본표 미반영",
                ["노선 ID", "시점 ID", "종점 ID", "후보 거리\n(m)", "본표 절토\n(㎥)", "본표 성토\n(㎥)",
                 "가정 절토\n(㎥)", "가정 성토\n(㎥)", "절토 증감\n(㎥)", "성토 증감\n(㎥)", "검토 내용"],
                [15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 54], 3)
    if not table.suggestions:
        note = "입력 측점만 사용해 후보를 찾지 않았습니다." if table.transition_mode == "existing_only" else "제안된 구간이 없습니다."
        ws.merge_range(3, 0, 3, 10, note, fmt["note"])
    for r, s in enumerate(table.suggestions, _HEADER_ROWS):
        key = s.alignment_id, s.start_id, s.end_id
        main_row = _HEADER_ROWS + 1 + s.row_index
        for col, text in enumerate(key):
            _text(ws, r, col, text, fmt["text"])
        _number(ws, fmt, r, 3, s.station_m)
        for j, (ref, base, alt, original, alternative, delta) in enumerate((
                ("K", "E", "G", s.cut_m3, s.alternative_cut_m3, s.delta_cut_m3),
                ("L", "F", "H", s.fill_m3, s.alternative_fill_m3, s.delta_fill_m3))):
            cell = f"'본표'!{ref}{main_row}"
            _number(ws, fmt, r, 4+j, original, f'=IF(ISNUMBER({cell}),{cell},"")')
            _number(ws, fmt, r, 6+j, alternative)
            a, b = f"{alt}{r+1}", f"{base}{r+1}"
            _number(ws, fmt, r, 8+j, delta, f'=IF(COUNT({a},{b})=2,{a}-{b},"")')
        _text(ws, r, 10, s.message, fmt["alert"] if s.station_m is None else fmt["text"])
        ws.set_row(r, 58)


def _metadata(book, theme, fmt, records):
    ws = _sheet(book, theme, fmt, "기준과 입력", "기준과 입력    ·    검토 기록",
                ["구분 / 상태", "항목", "내용"], [23, 36, 101], 1)
    for r, record in enumerate(records, _HEADER_ROWS):
        for col, value in enumerate(record):
            style = fmt["alert"] if value == "미검토" else fmt["note" if col == 0 else "text"]
            _text(ws, r, col, value, style)
        ws.set_row(r, min(405, 21 * max(1 + len(record[1])//16, 1 + len(record[2])//46)))


def _points(book, theme, fmt, table, count):
    ws = _sheet(book, theme, fmt, "원본 점", "원본 점    ·    단면 정점과 야장 행",
                ["노선 ID", "측점 ID", "측점명", "구분", "누가거리 (m)", "선 구분", "점 순번",
                 "횡거리 (m)", "표고 (m)", "자료 ID", "원본 행"],
                [16, 16, 23, 11, 17, 13, 13, 15, 15, 22, 12], 4)
    if count:
        ws.autofilter(_HEADER_ROWS-1, 0, _HEADER_ROWS-1+count, 10)
    r = _HEADER_ROWS
    for row in table.rows:
        sec = row.section
        for label, points in (("지반선", sec.ground), ("토공선", sec.design)):
            for pt in points:
                _identity(ws, fmt, r, sec)
                _text(ws, r, 5, label, fmt["note" if label == "토공선" else "text"])
                if pt.point_seq >= 10**15:  # 엑셀의 유효 숫자 15자리 한도
                    _text(ws, r, 6, str(pt.point_seq), fmt["text"])
                else:
                    ws.write_number(r, 6, pt.point_seq, fmt["integer"])
                _number(ws, fmt, r, 7, pt.offset_m)
                _number(ws, fmt, r, 8, pt.elevation_m)
                _text(ws, r, 9, pt.source_id, fmt["text"])
                if row.is_transition:
                    _text(ws, r, 10, "보간", fmt["note"])
                else:
                    ws.write_number(r, 10, pt.source_row, fmt["integer"])
                r += 1


def _totals(book, theme, fmt, table):
    ws = _sheet(book, theme, fmt, "토량 검토", "노선별 토량 검토    ·    참고 환산량",
                ["노선 ID", "절토 합계\n(㎥)", "성토 합계\n(㎥)", "순토량(환산계수 미적용)\n절토 - 성토 (㎥)",
                 "C\n다짐 / 자연", "C 상태", "절토의 다짐량\n절토 × C (㎥)", "성토 필요 자연량\n성토 ÷ C (㎥)",
                 "L\n느슨한 / 자연", "L 상태", "절토의 느슨한 양\n절토 × L (㎥)", "산출 상태"],
                [18, 17, 17, 30, 16, 13, 22, 22, 17, 13, 22, 15], 1)
    for r, entry in enumerate(table.totals, _HEADER_ROWS):
        n = r + 1
        _text(ws, r, 0, entry.alignment_id, fmt["text"])
        for col, letter, value in ((1, "M", entry.cut_m3), (2, "N", entry.fill_m3)):
            cell = f"'본표'!{letter}{_HEADER_ROWS + 1 + entry.last_row_index}"
            _number(ws, fmt, r, col, value, f'=IF(ISNUMBER({cell}),{cell},"")')
        _number(ws, fmt, r, 3, entry.simple_difference_m3, f'=IF(COUNT(B{n}:C{n})=2,B{n}-C{n},"")')
        for col, factor, status in ((4, entry.C, entry.C_status), (8, entry.L, entry.L_status)):
            _number(ws, fmt, r, col, factor)
            _text(ws, r, col+1, status, fmt["alert" if factor is None else "note"])
        for col, amount, op, factor, value in ((6, "B", "*", "E", entry.compact_cut_m3),
                                               (7, "C", "/", "E", entry.bank_for_fill_m3),
                                               (10, "B", "*", "I", entry.loose_cut_m3)):
            a, f = f"{amount}{n}", f"{factor}{n}"
            _number(ws, fmt, r, col, value, f'=IF(AND(COUNT({a},{f})=2,{f}>0),{a}{op}{f},"")', total=True)
        if entry.cut_m3 is None:
            _text(ws, r, 11, "미산정", fmt["alert"])
        else:
            _text(ws, r, 11, "검토용", fmt["note"])


def write_table(path: Path, table: EarthworkTable, notes: dict | None = None) -> None:
    """임시 양식에 표 데이터와 수식을 함께 기록한다. 재계산이 없는 뷰어도 수량을 읽을 수 있다."""
    theme = json.loads(files("designcore").joinpath("resources", "workbook.json").read_text(encoding="utf-8"))
    count = sum(len(row.section.ground) + len(row.section.design) for row in table.rows)
    for name, size in (("본표", len(table.rows)), ("전환점 검산", len(table.suggestions)),
                       ("원본 점", count), ("기준과 입력", len(table.records)), ("토량 검토", len(table.totals))):
        if size > _MAX_ROWS:
            raise ValueError(f"엑셀 '{name}' 시트의 자료 {size:,}행이 한도 {_MAX_ROWS:,}행을 넘습니다.")
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    output = path.open("xb")
    try:
        with output, Workbook(output, options) as book:
            fmt = _formats(book, theme)
            _main(book, theme, fmt, table, notes or {})
            _suggestions(book, theme, fmt, table)
            _metadata(book, theme, fmt, table.records)
            _points(book, theme, fmt, table, count)
            _totals(book, theme, fmt, table)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def write_workbook(path: Path, result: Result, project: dict, checks: list[dict]) -> None:
    """기존 호출부를 보존하고 출력 양식을 교체할 수 있도록 표 데이터를 먼저 만든다."""
    write_table(path, build_table(result, project, checks))
