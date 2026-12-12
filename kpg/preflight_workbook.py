"""납품 전 검수 결과를 읽기용 Excel 표로 옮긴다. 원표 수식은 실행하지 않는다."""
from functools import lru_cache
from pathlib import Path
from unicodedata import east_asian_width

from xlsxwriter import Workbook

from .config import InputError
from .design_item_table import _ITEMS


_NAVY, _TEAL, _AMBER = "#102E49", "#006F73", "#9E481B"
_STATES = {"start": "시점", "blank": "공란", "formula": "수식", "literal": "직접 입력",
           "dash": "대시", "uncached": "저장값 없음", "error": "오류",
           "invalid": "형식 확인", "external": "외부 참조"}
_NAMES = {"face": {"single": "일반", "before": "직전", "after": "직후"},
          "work_item": {"cut": "흙깎기", "fill": "흙쌓기"},
          "material_class": {"ripping": "리핑암", "unspecified": "미지정"},
          "unit": {"m2": "㎡", "m3": "㎥"}, "rounding": {"round": "반올림", "truncate": "절사"},
          "state": _STATES, "area_state": _STATES}
_JOB = [("work_item", "공종", 15), ("material_class", "재료 구분", 15)]
_LOCATION = [("sheet", "원표 시트", 18), ("area_cell", "면적 셀", 12),
             ("station_m", "누가거리 (m)", 15), ("face", "구분", 10)]
_CHECK = [("stored", "원표 저장값", 17), ("expected", "검산값", 17),
          ("diff", "검산 - 저장", 17)]
_DELTA = {"delta", "delta_m3", "diff", "label_minus_ledger_m2", "geometry_minus_label_m2"}


def _styles(book):
    @lru_cache(None)
    def style(kind, shade=False):
        base = dict(font_name="맑은 고딕", font_size=10, font_color=_NAVY,
                    bg_color="#F0F5F8" if shade else "#FFFFFF", valign="vcenter",
                    bottom=1, bottom_color="#D9E5ED", right=1, right_color="#D9E5ED")
        if kind in ("title", "head", "key"):
            base.update(bg_color=_NAVY if kind == "title" else _TEAL,
                        font_color="white", bold=True, text_wrap=True,
                        align="left" if kind == "title" else "center",
                        font_size=15 if kind == "title" else 10, right_color=_NAVY if kind == "title" else _TEAL)
        elif kind in ("number", "delta", "sci", "integer", "missing"):
            base["num_format"] = {"number": "#,##0.00########", "integer": "#,##0", "missing": "#,##0",
                                  "delta": "+#,##0.00########;-#,##0.00########;0.00",
                                  "sci": "0.000000E+00"}[kind]
            if kind in ("delta", "missing"):
                base.update(font_color=_AMBER, bg_color="#FFF2E2", bold=True)
        elif kind in ("count", "flag"):
            base.update(font_color=_TEAL if kind == "count" else _AMBER, bold=True,
                        bg_color="#E2F5F2" if kind == "count" else "#FFF1E3",
                        font_size=19, align="center", num_format="#,##0")
        else:
            base.update(text_wrap=True, align="left", indent=1)
            if kind == "note":
                base.update(bg_color="#E4F3F3", font_color="#08575F")
            elif kind == "warning":
                base.update(bg_color="#FFF2E2", font_color=_AMBER, bold=True)
        return book.add_format(base)
    return style


def _write(ws, row, col, value, fmt):
    if value is None:
        ws.write_blank(row, col, None, fmt)
    elif type(value) in (int, float):
        ws.write_number(row, col, value, fmt)
    else:
        # 외부에서 온 {=...}도 배열 수식으로 해석되지 않게 한다.
        text = ("예" if value else "아니요") if isinstance(value, bool) else str(value)
        if ws.write_string(row, col, text, fmt) < 0:
            raise InputError(f"검수 보고서 {ws.name} {row+1}행이 Excel 셀 한도를 넘습니다")


def _band(ws, row, left, right, value, fmt):
    ws.merge_range(row, left, row, right, "", fmt)
    _write(ws, row, left, value, fmt)


def _page(book, name, widths, heading, fmt, freeze=0):
    ws = book.add_worksheet(name)
    ws.hide_gridlines(2)
    ws.set_tab_color(_AMBER if name == "보류" else _TEAL if freeze else _NAVY)
    ws.set_landscape()
    ws.set_paper(8 if sum(widths) > 180 else 9)
    ws.set_margins(.3, .3, .45, .5)
    ws.center_horizontally()
    ws.fit_to_pages(2 if sum(widths) > 360 else 1, 0 if freeze else 1)
    ws.set_footer("&LKPG   /   &A&C담당자 검토용&R&P   /   &N")
    for col, width in enumerate(widths):
        ws.set_column(col, col, width)
    ws.set_row(0, 36)
    _band(ws, 0, 0, len(widths)-1, "   KPG     /     " + heading, fmt("title"))
    if freeze:
        ws.freeze_panes(3, freeze)
        ws.repeat_rows(0, 2)
        ws.repeat_columns(0, freeze-1)
    return ws


def _overview(book, fmt, report):
    ws = _page(book, "요약", [15]*8, "납품 전 검수     /     토적표와 횡단도", fmt)
    issues = report.get("issues") or []
    count = report.get("issue_count")
    review = report.get("status") != "ready" or bool(count or issues)
    ws.set_row(1, 32)
    status = "보류 사유를 먼저 확인하세요" if review else "검산 완료 · 담당자 확인 필요"
    _band(ws, 1, 0, 7, "   " + status, fmt("warning" if review else "note"))
    ws.set_row(2, 10)
    ws.set_row(3, 24)
    ws.set_row(4, 40)
    cards = [("보류 건수", count), ("검산 대상 행 · 시점 포함", len(report.get("rows") or [])),
             ("횡단 대조 건수", len(report.get("cad") or [])), ("합계 검산 행", len(report.get("totals") or []))]
    for i, (title, _) in enumerate(cards):
        _band(ws, 3, i*2, i*2+1, title, fmt("key"))
    for i, (_, value) in enumerate(cards):
        _band(ws, 4, i*2, i*2+1, value, fmt("flag" if review and not i else "count"))
    ws.set_row(5, 12)

    def line(row, title, value, kind="text", height=40):
        ws.set_row(row, min(350, max(height, 18 * _lines(str(value), 80) + 10)))
        _band(ws, row, 0, 1, title, fmt("key"))
        _band(ws, row, 2, 7, value, fmt(kind, row % 2))

    line(6, "검수 요약", report.get("summary"), "note", 54)
    if issues:
        first = issues[0]
        location = " · ".join(str(first[k]) for k in ("sheet", "cell") if first.get(k))
        line(7, "첫 보류 사유", "  ".join(filter(None, (location, first.get("detail")))),
             "warning", 52)
    else:
        line(7, "보류 목록", "기록된 보류 사유가 없습니다. 원본 자료와 대조한 뒤 승인 여부를 결정하세요.")
    line(8, "3자 대조", "도형에서 계산한 면적, 도면에 적힌 면적, 토적표 기입 면적을 비교하세요.")
    line(9, "인접 구간 가정", "해당 단면에 도면 표기값만 대입한 시산입니다. 서로 인접한 단면의 증감을 합산하지 마세요.")
    line(10, "구간검산과 합계", "차이는 검산값에서 원표 저장값을 뺀 값입니다. 공종과 단위를 구별하고, 빈칸은 0과 구분하세요.")
    line(11, "수식경로와 출처", "수식은 검토용 문자로 보존했습니다. 변환 사본을 사용한 경우 원본의 수식과 저장값을 다시 확인하세요.")
    line(12, "사용 범위", "이 보고서는 검수용입니다. 검산 결과와 시산만으로 원표를 수정하거나 납품을 승인하지 마세요.", "note")


def _lines(text, width):
    return sum(1 + sum(2 if east_asian_width(c) in ("W", "F") else 1 for c in line)
               // max(1, width-2) for line in text.splitlines())


def _table(book, fmt, name, note, columns, records, freeze=2):
    ws = _page(book, name, [w for _, _, w in columns], name, fmt, freeze)
    last = len(columns)-1
    ws.set_row(1, 34)
    _band(ws, 1, 0, last, "   " + note, fmt("note"))
    ws.set_row(2, 36)
    for col, (_, title, _) in enumerate(columns):
        _write(ws, 2, col, title, fmt("head"))
    row = 2
    for row, record in enumerate(records, 3):
        if row >= 1_048_576:
            raise InputError(f"검수 보고서 {name}의 행 수가 Excel 한도를 넘습니다")
        height = 26
        for col, (key, _, width) in enumerate(columns):
            value = record.get(key)
            if isinstance(value, list):
                value = "\n".join(map(str, value)) or None
            if isinstance(value, str):
                value = _NAMES.get(key, {}).get(value, value)
                height = max(height, min(300, 17*_lines(value, width-3)+6))
            kind = "text"
            if type(value) in (int, float):
                if value and (abs(value) < 1e-7 or abs(value) >= 1e10):
                    kind = "sci"
                elif key == "missing" and value:
                    kind = "missing"
                elif key in {"row", "digits", "label_digits", "block", "missing"}:
                    kind = "integer"
                else:
                    kind = "delta" if key in _DELTA and value else "number"
            elif value and key in ("issues", "detail", "missing"):
                kind = "warning"
            _write(ws, row, col, value, fmt(kind, row % 2 == 0))
        ws.set_row(row, height)
    if row > 2:
        ws.autofilter(2, 0, row, last)
    else:
        ws.set_row(3, 32)
        _band(ws, 3, 0, last, "   표시할 항목이 없습니다.", fmt("text"))


def _sources(report):
    data = report.get("source") or {}
    for key, title in (("format", "보고서 형식"), ("version", "KPG 버전"),
                       ("project_sha256", "설정 파일 SHA-256"), ("frozen", "보관한 변환 사본 사용")):
        yield {"item": title, "value": report.get(key)}
    for key, title in (("source_format", "원본 형식"), ("source_sha256", "원본 SHA-256"),
                       ("xlsx_sha256", "판독 XLSX SHA-256"), ("converted", "변환 여부"),
                       ("converter", "변환 도구"), ("converter_version", "변환 도구 버전"),
                       ("converted_file", "변환 사본")):
        yield {"item": title, "value": data.get(key)}
    for note in data.get("warnings") or []:
        yield {"item": "원본 대조 사항", "value": note}
    for cad in report.get("cad") or []:
        yield {"item": "DXF SHA-256", "value": cad.get("source_sha256"),
               "sheet": cad.get("sheet"), "area_cell": cad.get("area_cell")}


def _tables(book, fmt, report):
    cad = report.get("cad") or []
    _table(book, fmt, "보류", "원표의 시트와 셀에서 해당 값을 찾고 보류 사유를 확인하세요.",
           [("sheet", "원표 시트", 22), ("cell", "셀", 14), ("detail", "보류 사유", 68),
            ("code", "사유 코드", 27)], report.get("issues") or [])
    _table(book, fmt, "3자 대조", "세 면적은 ㎡입니다. 도면의 표기값을 대입했을 때의 구간량 증감만 ㎥로 표시합니다.",
           _LOCATION + _JOB + [("area_m2", "도형 계산 (㎡)", 17), ("label_m2", "도면 표기 (㎡)", 17),
           ("ledger_m2", "토적표 기입 (㎡)", 17), ("delta_m3", "표기 대입 증감 (㎥)", 19),
           ("geometry_minus_label_m2", "도형 - 표기 (㎡)", 18), ("label_minus_ledger_m2", "표기 - 원표 (㎡)", 18),
           ("issues", "보류 사유", 42), ("label_digits", "표기 소수 자릿수", 12),
           ("boundary_handle", "경계 핸들", 18), ("label_handle", "문자 핸들", 18),
           ("scale_x", "가로 환산 (m/도면 단위)", 17), ("scale_y", "세로 환산 (m/도면 단위)", 17)], cad)
    _table(book, fmt, "인접 구간 가정", "한 단면의 도면 표기값을 대입한 시산입니다. 증감은 대입 후 구간량에서 대입 전 구간량을 뺀 값입니다.",
           _LOCATION + _JOB + [("start_m", "구간 시점 (m)", 16), ("end_m", "구간 종점 (m)", 16),
           ("before", "대입 전 (㎥)", 17), ("after", "대입 후 (㎥)", 17), ("delta", "증감 (㎥)", 17)],
           (row | impact for row in cad for impact in row.get("impacts") or []))
    _table(book, fmt, "구간검산", "입력은 구간 단위가 ㎥이면 면적(㎡), ㎡이면 폭(m)입니다. 차이는 원표 거리 기준 검산값에서 저장값을 뺀 값입니다.",
           [("sheet", "원표 시트", 18), ("row", "원표 행", 10), ("station_m", "누가거리 (m)", 15),
            ("face", "구분", 10)] + _JOB + [("unit", "구간 단위", 10),
            ("area_cell", "입력 셀", 10), ("area_value", "원표 입력", 16), ("input_used", "검산 입력", 16),
            ("distance_m", "원표 거리 (m)", 16), ("volume_cell", "구간 셀", 11)] + _CHECK +
           [("mapped_distance_m", "측점 간 거리 (m)", 17), ("mapped_expected", "측점 기준 검산", 17),
            ("distance_replay_expected", "저장값 차이 시 거리식 재현량", 20),
            ("area_state", "입력 상태", 15), ("state", "구간 상태", 15), ("digits", "소수 자릿수", 10),
            ("rounding", "끝수 처리", 16), ("can_simulate", "시산 가능", 12), ("block", "블록", 12),
            ("distance_cell", "거리 셀", 11), ("distance_formula", "원표 거리 수식", 42),
            ("formula", "원표 구간 수식", 54), ("area_formula", "원표 입력 수식", 40)], report.get("rows") or [], 3)
    _table(book, fmt, "합계", "원표 저장값과 검산값을 모두 확인한 구간만 더했습니다. 제외 구간이 있으면 전체 합계로 사용할 수 없습니다.",
           [("sheet", "원표 시트", 17), ("cell", "합계 셀", 11), ("block", "블록", 12)] + _JOB +
           [("unit", "단위", 10)] + _CHECK + [("missing", "제외 구간 수", 18), ("formula", "원표 합계 수식", 52)],
           report.get("totals") or [])
    _table(book, fmt, "수식경로", "원표 수식은 문자로 표시합니다. 참조 관계와 누락된 값을 원본 파일에서 확인하세요.",
           [("sheet", "원표 시트", 19), ("cell", "셀", 12), ("formula", "수식 원문", 57),
            ("stored", "저장값", 20), ("requires", "필요한 참조", 38), ("missing", "누락된 참조", 32)],
           report.get("trace") or [])
    _table(book, fmt, "출처", "SHA-256은 파일의 동일성을 대조하는 값입니다. 변환 사본의 내용은 원본에서 다시 확인하세요.",
           [("item", "항목", 25), ("value", "값 또는 확인 사항", 82),
            ("sheet", "원표 시트", 19), ("area_cell", "면적 셀", 13)], _sources(report), 1)


def write(path: Path, report: dict) -> None:
    """새 경로에 검수 통합 문서를 기록한다. 이미 있는 파일은 덮어쓰지 않는다."""
    options = dict(constant_memory=True, strings_to_formulas=False, strings_to_urls=False,
                   strings_to_numbers=False, tmpdir=str(path.parent))
    with path.open("xb") as output, Workbook(output, options) as book:
        book.set_properties({"title": "KPG 납품 전 검수", "author": "KPG"})
        fmt = _styles(book)
        _overview(book, fmt, report)
        _tables(book, fmt, report)
