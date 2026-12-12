"""입력 단면의 양단면평균법 계산과 전환점 가정을 분리한 수식 토적표."""
from importlib.resources import files
import json
from pathlib import Path

from xlsxwriter import Workbook

from designcore.model import Result


_HEADER_ROWS = 3
_MAX_ROWS = 1_048_576 - _HEADER_ROWS
_FACE = {"single": "일반", "before": "직전", "after": "직후"}
_STANDARD = {
    "standard_id": "기준 ID", "title": "기준명", "edition": "판본", "clause": "조항",
    "source": "출처", "scope": "적용 구간", "contract_notes": "과업 특기사항",
    "exception_reason": "예외 사유", "reviewer": "검토자", "review_note": "검토 메모",
    "applicability_confirmed": "적용 조건 확인",
}
_SOURCE = {
    "source_id": "자료 ID", "role": "자료 용도", "path": "파일", "sha256": "SHA-256",
    "vertical_datum": "표고 기준", "horizontal_crs": "수평 좌표계", "length_unit": "길이 단위",
    "positive_offset": "횡거리 양의 방향", "encoding": "인코딩",
}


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
    ws.merge_range(0, 0, 0, len(labels) - 1, "KPG    /    " + title, fmt["title"])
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


def _main(book, theme, fmt, result, project):
    title = f"토적표    ·    양단면평균법       {project['name']}    /    {project['revision']}"
    ws = _sheet(book, theme, fmt, "본표", title,
                ["노선 ID", "측점 ID", "측점명", "구분", "누가거리\n(m)", "절토 면적\n(㎡)", "성토 면적\n(㎡)",
                 "구간 거리\n(m)", "절토 평균\n(㎡)", "성토 평균\n(㎡)", "구간 절토\n(㎥)", "구간 성토\n(㎥)",
                 "누가 절토\n(㎥)", "누가 성토\n(㎥)", "비고"],
                [14, 14, 21, 9, 15, 14, 14, 14, 14, 14, 15, 15, 16, 16, 34], 4)
    intervals = {}
    prev = None
    for r, item in enumerate(result.rows, _HEADER_ROWS):
        sec = item.section
        _identity(ws, fmt, r, sec)
        _number(ws, fmt, r, 5, item.cut_m2)
        _number(ws, fmt, r, 6, item.fill_m2)
        first = prev is None or prev.section.alignment_id != sec.alignment_id
        n = r + 1  # 엑셀에서 현재 행은 n, 바로 위 행은 r이다.
        if not first:
            _number(ws, fmt, r, 7, item.length_m, f'=IF(COUNT(E{r}:E{n})=2,E{n}-E{r},"")')
            if result.suggestions and item.length_m:
                intervals[sec.alignment_id, prev.section.station_id, sec.station_id] = (n, item)
        for j, (area, avg, volume, cum, field) in enumerate((("F", "I", "K", "M", "cut"),
                                                            ("G", "J", "L", "N", "fill"))):
            if not first:
                a, b = getattr(prev, field + "_m2"), getattr(item, field + "_m2")
                if a is not None and b is not None:
                    pair = f"{area}{r}:{area}{n}"
                    _number(ws, fmt, r, 8+j, (a+b)/2, f'=IF(COUNT({pair})=2,AVERAGE({pair}),"")')
                _number(ws, fmt, r, 10+j, getattr(item, field + "_m3"),
                        f'=IF(COUNT(H{n},{avg}{n})=2,H{n}*{avg}{n},"")')
            formula = "=0" if first else f'=IF(COUNT({cum}{r},{volume}{n})=2,{cum}{r}+{volume}{n},"")'
            _number(ws, fmt, r, 12+j, getattr(item, f"cumulative_{field}_m3"), formula, total=True)
        if item.issue or item.cumulative_cut_m3 is None:
            note = item.issue or ("구간 미산정" if item.cut_m3 is None else "이전 결측으로 누가 미산정")
            _text(ws, r, 14, note, fmt["alert"])
            ws.set_row(r, 42)
        elif first or item.length_m == 0:
            _text(ws, r, 14, "노선 시작" if first else "전후 경계", fmt["note"])
        prev = item
    return intervals


def _suggestions(book, theme, fmt, result, intervals, mode):
    ws = _sheet(book, theme, fmt, "전환점 검산", "전환점 검산    ·    본표 미반영",
                ["노선 ID", "시점 ID", "종점 ID", "후보 거리\n(m)", "본표 절토\n(㎥)", "본표 성토\n(㎥)",
                 "가정 절토\n(㎥)", "가정 성토\n(㎥)", "절토 증감\n(㎥)", "성토 증감\n(㎥)", "검토 내용"],
                [15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 54], 3)
    if not result.suggestions:
        note = "입력 측점만 사용해 후보를 찾지 않았습니다." if mode == "existing_only" else "제안된 구간이 없습니다."
        ws.merge_range(3, 0, 3, 10, note, fmt["note"])
    for r, s in enumerate(result.suggestions, _HEADER_ROWS):
        key = s.alignment_id, s.start_id, s.end_id
        if key not in intervals:
            raise ValueError("전환점 검산 구간을 토적표에서 찾을 수 없습니다.")
        main_row, item = intervals[key]
        for col, text in enumerate(key):
            _text(ws, r, col, text, fmt["text"])
        _number(ws, fmt, r, 3, s.station_m)
        for j, (ref, base, alt, original, alternative) in enumerate((
                ("K", "E", "G", item.cut_m3, s.alternative_cut_m3),
                ("L", "F", "H", item.fill_m3, s.alternative_fill_m3))):
            cell = f"'본표'!{ref}{main_row}"
            _number(ws, fmt, r, 4+j, original, f'=IF(ISNUMBER({cell}),{cell},"")')
            _number(ws, fmt, r, 6+j, alternative)
            if original is not None and alternative is not None:
                a, b = f"{alt}{r+1}", f"{base}{r+1}"
                _number(ws, fmt, r, 8+j, alternative-original, f'=IF(COUNT({a},{b})=2,{a}-{b},"")')
        _text(ws, r, 10, s.message, fmt["alert"] if s.station_m is None else fmt["text"])
        ws.set_row(r, 58)


def _records(project, checks, mode):
    yield "설계", "사업명", project["name"]
    yield "설계", "판번호", project["revision"]
    yield "설계", "입력 규격", project.get("schema_version", "미기록")
    yield "설계", "대상", {"road": "도로", "site": "단지"}.get(project.get("mode"), "미기록")
    yield "산출", "전환점 정책", mode
    yield "산출", "면적과 거리", "지반고에서 토공고를 뺍니다. 양수는 절토, 음수는 성토로 나누고 각각 양의 면적을 씁니다. 거리는 누가거리의 차입니다."
    yield "산출", "계산 순서", "두 단면적의 평균에 구간 거리를 곱합니다. 계산 중 절사와 반올림은 없으며 엑셀 표시 자릿수만 제한했습니다."
    yield "산출", "재계산 범위", "본표 거리와 면적에서 구간량과 누가량이 계산됩니다. 정점 변경이나 후보 채택 시 설계 원본으로 다시 산출하세요."
    for check in checks:
        yield check["status"], check["item"], check["message"]
    if not project.get("standards"):
        yield "미검토", "적용 기준", "기준이 등록되지 않았습니다."
    for group, entries, labels in (("기준", project.get("standards", []), _STANDARD),
                                   ("자료", project.get("sources", []), _SOURCE)):
        for i, entry in enumerate(entries, 1):
            for key, label in labels.items():
                value = entry.get(key)
                if isinstance(value, bool):
                    value = "확인" if value else "미확인"
                missing = "미검토" if key in ("edition", "clause", "scope", "source", "applicability_confirmed") else "미기록"
                yield f"{group} {i:02d}", label, value or missing


def _metadata(book, theme, fmt, records):
    ws = _sheet(book, theme, fmt, "기준과 입력", "기준과 입력    ·    검토 기록",
                ["구분 / 상태", "항목", "내용"], [23, 36, 101], 1)
    for r, record in enumerate(records, _HEADER_ROWS):
        for col, value in enumerate(record):
            style = fmt["alert"] if value == "미검토" else fmt["note" if col == 0 else "text"]
            _text(ws, r, col, value, style)
        ws.set_row(r, min(405, 21 * max(1 + len(record[1])//16, 1 + len(record[2])//46)))


def _points(book, theme, fmt, result, count):
    ws = _sheet(book, theme, fmt, "원본 점", "원본 점    ·    단면 정점과 야장 행",
                ["노선 ID", "측점 ID", "측점명", "구분", "누가거리 (m)", "선 구분", "점 순번",
                 "횡거리 (m)", "표고 (m)", "자료 ID", "원본 행"],
                [16, 16, 23, 11, 17, 13, 13, 15, 15, 22, 12], 4)
    if count:
        ws.autofilter(_HEADER_ROWS-1, 0, _HEADER_ROWS-1+count, 10)
    r = _HEADER_ROWS
    for row in result.rows:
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
                ws.write_number(r, 10, pt.source_row, fmt["integer"])
                r += 1


def write_workbook(path: Path, result: Result, project: dict, checks: list[dict]) -> None:
    """새 파일에 계산식과 캐시를 함께 기록한다. 재계산이 없는 뷰어도 수량을 읽을 수 있다."""
    theme = json.loads(files("designcore").joinpath("resources", "workbook.json").read_text(encoding="utf-8"))
    mode = project.get("quantity_policy", {}).get("transition_mode", "warn_and_suggest")
    count = sum(len(row.section.ground) + len(row.section.design) for row in result.rows)
    for name, size in (("본표", len(result.rows)), ("전환점 검산", len(result.suggestions)),
                       ("원본 점", count), ("기준과 입력", sum(1 for _ in _records(project, checks, mode)))):
        if size > _MAX_ROWS:
            raise ValueError(f"엑셀 '{name}' 시트의 자료 {size:,}행이 한도 {_MAX_ROWS:,}행을 넘습니다.")
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    output = path.open("xb")
    try:
        with output, Workbook(output, options) as book:
            fmt = _formats(book, theme)
            intervals = _main(book, theme, fmt, result, project)
            _suggestions(book, theme, fmt, result, intervals, mode)
            _metadata(book, theme, fmt, _records(project, checks, mode))
            _points(book, theme, fmt, result, count)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
