"""측점 대응표와 두 공제 방식의 계산 기록을 임시 검산표로 옮긴다."""
from importlib.resources import files
import json
from math import ceil
from pathlib import Path
from unicodedata import east_asian_width

from xlsxwriter import Workbook

from .design_workbook import _FACE, _HEADER_ROWS, _MAX_ROWS, _formats, _number, _sheet, _text


_MODES = {"post_demo_ground": "철거 후 지반", "cut_clip_only": "절토만 공제"}
_SCOPE = {"trial": "동일 범위 가정 시험", "same": "동일 범위", "unknown": "비교 범위 미확인"}
_REGIONS = {"common": "공통", "original_left": "원도 전용 좌측", "original_right": "원도 전용 우측",
            "kpg_left": "KPG 전용 좌측", "kpg_right": "KPG 전용 우측"}
_VOLUME = (("cut_m3", "절토"), ("fill_m3", "성토"), ("waste_m3", "철거 폐기물"),
           ("deduction_m3", "정책 공제"), ("cut_deduction_m3", "절토 공제"), ("topsoil_m3", "표토 제거"))
_COMPONENTS = (("original", "원도"), ("kpg", "KPG"), ("delta", "증감"),
               ("ground", "지반차 적분"), ("lower", "하부선차 적분"),
               ("width_effect", "순차 1\n폭"), ("lower_effect", "순차 2\n하부선"), ("ground_effect", "순차 3\n지반"),
               ("lower_alone", "단독\n하부선"), ("ground_alone", "단독\n지반"))
_LEG = ("시점 (m)", "시점 구분", "종점 (m)", "종점 구분")
_SECTION = (("측점 ID", 20), "구분", "표기 측점 (m)")
_WIDTH_NOTE = ("철거 전, KPG - 원도. 폭, 하부선, 지반 순으로 바꾼 효과만 더합니다. "
               "높이차 적분과 원도 폭을 고정한 단독 효과는 순차 합계에서 제외합니다. 외측의 빈칸은 미확인입니다.")


def _summary(mapping, result):
    source = mapping["source"]
    policy = _MODES.get(result.get("demolition_policy"), "미선정")
    work = {"cut": "절토", "fill": "성토"}.get(source["work_item"], source["work_item"])
    yield "대조 기준", "산정 범위", None, None, None, _SCOPE[result["scope"]]
    yield "대조 기준", "공종 및 재료", None, None, None, f"{work} / {source.get('material_class', '미지정')}"
    yield "대조 기준", "철거 공제 방식", None, None, None, f"{policy} · 두 방식은 나란히 비교하며 합산하지 않습니다."
    status = "전체 재현" if mapping["quantity_complete"] else "전체 물량 보류"
    yield "대조 기준", "원표 재현 상태", None, None, None, f"{status} · 검토 기록 {len(result['messages']):,}건"
    totals = [result["totals"].get(mode) or {} for mode in _MODES]
    states = ["전체 비교 보류" if row.get("summary", {}).get("delta") is None
              else "가정 시험" if result["scope"] == "trial" else "산출 · 검토 필요" for row in totals]
    yield "대조 기준", "검산판 대조 상태", None, *states, "유효 구간의 소계와 전체 대조 결과를 구분합니다."
    yield "원표 재현", "유효 연장", "m", mapping["valid_length_m"], None, "시점에 도착하기 전의 거리와 체적은 제외합니다."
    yield "원표 재현", "유효분 소계", "㎥", mapping["subtotal_m3"], None, "원표 단면적과 저장 거리로 다시 계산한 유효 구간입니다."
    yield "원표 재현", "전체 재현량", "㎥", mapping["volume_m3"], None, "미산정 구간이 있으면 전체 재현량은 비웁니다."
    for key, name, unit, note in (
            ("valid_rows", "대조 구간", "건", "원표 저장량과 검산량이 모두 있는 구간입니다."),
            ("missing_rows", "미대조 구간", "건", "미확인 값은 0으로 대체하지 않습니다."),
            ("valid_original", "저장량 소계", "㎥", ""), ("valid_baseline", "검산량 소계", "㎥", ""),
            ("valid_delta", "증감 소계", "㎥", "검산량 - 원표 저장량"),
            ("valid_absolute_sum", "절대차 소계", "㎥", "구간마다 차이의 절댓값을 더한 값입니다."),
            ("original", "원표 저장량", "㎥", "원표 기입값입니다. 단면적에서 재현한 수량과 구분합니다."),
            ("baseline", "검산판 수량", "㎥", "공제 방식별 검산량입니다."),
            ("delta", "순증감", "㎥", "검산량 - 원표 저장량"),
            ("rate_pct", "차이율", "%", "순증감 / 원표 저장량 × 100. 원표가 0이면 차이율을 비웁니다."),
            ("absolute_sum", "구간 절대차 합", "㎥", "구간별 증감이 서로 상쇄되는지 순증감과 함께 확인하세요.")):
        group = "유효분" if key.startswith("valid") or key == "missing_rows" else "전체 대조"
        yield group, name, unit, *(row.get("summary", {}).get(key) for row in totals), note
    for key, name in (*_VOLUME, ("demo_area_m2", "철거 면적")):
        yield "공종별", name, "㎡" if key == "demo_area_m2" else "㎥", *(row.get(key) for row in totals), ""
    for message in result["messages"]:
        yield "검토 사항", None, None, None, None, message


def _face(value):
    return _FACE.get(value, value)


def _identity(row):
    return row["station_id"], _face(row["face"]), row["station_m"]


def _endpoints(row):
    return row["start_m"], _face(row["start_face"]), row["end_m"], _face(row["end_face"])


def _notes(record):
    return "\n".join(record.get("issues", []) + record.get("warnings", []))


def _stations(mapping):
    state = {"matched": "대응", "missing": "결측", "ambiguous": "복수 후보"}
    for row in mapping["stations"]:
        yield (*_identity(row), row.get("station_label"), row["axis_m"], state[row["match"]],
               row["area_m2"], row.get("area_cell"),
               *(row.get(k) for k in ("gh_m", "reference_gh_m", "gh_delta_m", "fh_m", "reference_fh_m", "fh_delta_m")),
               row.get("basis"), _notes(row), row.get("sheet"), row.get("source_row"))


def _sources(mapping):
    for row in mapping["intervals"]:
        yield (*_endpoints(row), row["station_distance_m"], row["axis_distance_m"], row["distance_m"],
               row["distance_delta_m"], row["distance_cell"], row["distance_formula"], row["formula_distance_m"],
               row["volume_cell"], row["volume_formula"], row["stored_m3"], row["volume_m3"], row["volume_delta_m3"],
               _notes(row))


def _intervals(mapping, result):
    for leg, calculated in zip(mapping["intervals"], result["intervals"], strict=True):
        for mode, label in _MODES.items():
            row = calculated.get(mode) or {}
            yield (*_endpoints(leg), label, leg["distance_m"], leg["stored_m3"], leg["volume_m3"], row.get("delta_m3"),
                   *(row.get(key) for key, _ in _VOLUME), row.get("demo_area_m2"), _notes(row))


def _sections(mapping, result):
    def describe(strip):
        a, b, d = (strip[k] if strip.get(k) is not None else "미확인"
                   for k in ("start_m", "end_m", "depth_m"))
        return f"{a} ~ {b} / {d}"

    for station, calculated in zip(mapping["stations"], result["sections"], strict=True):
        strips = station.get("strips")
        evidence = "미확인" if strips is None else "\n".join(map(describe, strips)) or "없음"
        for mode, label in _MODES.items():
            row = calculated.get(mode) or {}
            yield (*_identity(station), label, station["area_m2"],
                   *(row.get(k) for k in ("cut_m2", "fill_m2", "demo_width_m", "waste_m2", "deduction_m2",
                                         "cut_deduction_m2", "topsoil_m2", "penetration_m")), evidence, _notes(row))


def _widths(mapping, result, sections):
    records = mapping["stations"] if sections else mapping["intervals"]
    unit = "_m2" if sections else "_m3"
    widths = ("left_m", "right_m", "width_m") if sections else ("start_width_m", "end_width_m")
    for row, calculated in zip(records, result["sections" if sections else "intervals"], strict=True):
        identity = _identity(row) if sections else _endpoints(row)
        width = calculated.get("width") or {}
        for band in width.get("bands") or [{}]:
            kind = band.get("kind")
            reason = band.get("issue") if kind else (_notes(width) or "폭 비교 미실시")
            yield (*identity, _REGIONS.get(kind, "미대조"), *(band.get(k) for k in widths),
                   *(band.get(k+unit) for k, _ in _COMPONENTS), reason)


def _trials(effect):
    if not effect:
        return
    yield "조건", "원표 O", effect["original"], None, None, None, None, "비교 기준이 되는 원표 기입량입니다."
    yield ("조건", "기준판 B", effect["baseline"], effect["baseline_delta"], effect["baseline_rate_pct"],
           None, None, "B - O")
    for key, value in effect["singles"].items():
        low, high = effect["ranges"].get(key, (None, None))
        yield "단독 시험", key, value, effect["individual"][key], None, low, high, "단독 효과 = 단독 시험판 - B"
    yield ("조건", "일괄판 A", effect["combined"], effect["combined_delta"], effect["combined_rate_pct"],
           None, None, "A - O. 원표 초과 여부를 확인하세요.")
    yield ("조건", "확인판", effect["confirmed"], effect["confirmed_residual"], None, None, None,
           "확인된 변경만 반영한 판 - O. 미확인 시 잔차도 비웁니다.")
    yield "분해", "총상호작용 I", None, effect["interaction"], None, None, None, "A - B - 단독 효과 합계"
    for i, path in enumerate(effect["orders"], 1):
        for step, key in enumerate(path["order"], 1):
            yield (f"경로 {i} · {step}차", key, None, path["contributions"][key], None, None, None,
                   "같은 경로 안의 두 기여량을 합하면 A - B입니다.")
    yield "검산", "원정밀도 잔차", None, effect["raw_residual"], None, None, None, "(A - O) - [(B - O) + 단독 효과 합계 + I]"
    yield ("검산", "개별 표시값 합계", None, effect["displayed_sum"], None, None, None,
           f"분해 항목을 각각 소수 {effect['digits']}자리로 반올림한 뒤 더했습니다.")
    yield ("검산", "표시 편차", None, effect["display_gap"], None, None, None,
           "일괄판과 원표의 차이를 반올림한 값에서 개별 표시값 합계를 뺀 값입니다.")


def _reviews(mapping, result):
    source = mapping["source"]
    for title, value in (("노선", mapping["alignment_id"]), ("판번호", mapping["revision"]),
                         ("판 구분", mapping["scenario_role"]), ("기준판", source.get("base_revision")),
                         ("변경 사유", source.get("change_note")), ("자료 ID", source["source_id"]),
                         ("좌표계", source.get("horizontal_crs")), ("표고 기준", source.get("vertical_datum")),
                         ("진행 방향", mapping["direction"]), ("기존 측점 정책", mapping["quantity_policy"]),
                         ("구간 반올림 방식", source.get("rounding")), ("소수 자릿수", source.get("digits")),
                         ("정리표 SHA-256" if source.get("embedded_ledger") else "원자료 SHA-256", mapping["source_sha256"]),
                         ("검산 입력 SHA-256", result.get("input_sha256")),
                         ("원표 검수 보고서 SHA-256", result.get("ledger_sha256")),
                         ("대응표 SHA-256", mapping["record_sha256"])):
        yield "입력", title, None, value
    for row in mapping["issues"]:
        yield "측점 검토", row["station_id"], _face(row["face"]), row["detail"]
    for group, data, keys in (("단면", mapping["stations"], result["sections"]),
                              ("구간", mapping["intervals"], result["intervals"])):
        for row, calc in zip(data, keys, strict=True):
            if group == "단면":
                name, face = _identity(row)[:2]
            else:
                name = f"{row['start_m']} {_face(row['start_face'])} ~ {row['end_m']} {_face(row['end_face'])}"
                face = None
            review = row.get("review") or {}
            if row["stale"]:
                yield group+" 재검토", name, face, "입력 변경으로 기존 검토를 다시 확인하세요."
            if review:
                yield group+" 검토", name, face, "   /   ".join(filter(None, (
                    review.get("status"), review.get("reviewer"), review.get("note"))))
            for note in (calc.get("width") or {}).get("warnings", []):
                yield "폭 비교", name, face, note
    for note in (result.get("effects") or {}).get("issues", []):
        yield "조건 검토", None, None, note


def _tables(mapping, result):
    yield ("검산 요약", "원표 저장량과 재현량을 구분합니다. 빈칸은 미산정 또는 미적용이며 0은 계산된 값입니다. 납품 승인 여부는 담당자가 검토합니다.",
           [("구분", 17), ("항목", 25), ("단위", 9), ("철거 후 지반", 23), ("절토만 공제", 23), ("해석 및 검토 사항", 72)],
           2, _summary(mapping, result))
    yield ("측점 대응", "표기 측점과 평면 축상 위치를 구분합니다. GH는 지반고, FH는 계획고입니다. 표고차는 입력 - 참조입니다.",
           [*_SECTION, ("원문 측점", 22), "축상 위치 (m)", "대응 상태", "원표 면적 (㎡)", "면적 셀", "GH (m)", "참조 GH (m)",
            "GH 차 (m)", "FH (m)", "참조 FH (m)", "FH 차 (m)", ("측선 근거", 40), ("검토 코드", 27),
            ("원표 시트", 25), "원표 행"], 3, _stations(mapping))
    yield ("원표 근거", "표기 차와 축상 거리는 수량 산출 거리와 다를 수 있습니다. 원표 수식은 실행하지 않고 문자로 보존합니다.",
           [*_LEG, "표기 차 (m)", "축상 거리 (m)", "저장 거리 (m)", "저장 - 표기 (m)", "거리 셀", ("거리 수식", 35),
            "수식 거리 (m)", "체적 셀", ("체적 수식", 35), "저장량 (㎥)", "재현량 (㎥)", "재현 - 저장 (㎥)", ("검토 코드", 27)],
           4, _sources(mapping))
    yield ("구간 검산", "증감은 해당 공종의 검산판 수량 - 원표 저장량입니다. 두 공제 방식은 대안입니다. 합산하지 마세요.",
           [*_LEG, "공제 방식", "저장 거리 (m)", "원표 저장 (㎥)", "원표 재현 (㎥)", "증감 (㎥)",
            *(name+" (㎥)" for _, name in _VOLUME), "철거 면적 (㎡)", ("검토 사항", 46)], 4, _intervals(mapping, result))
    yield ("단면과 공제", "철거 폭은 산정 폭과 겹치는 부분만 셉니다. 폐기물, 정책 공제 및 절토 공제는 서로 다른 값이며 합산하지 않습니다.",
           [*_SECTION, "공제 방식", "원표 면적 (㎡)", "절토 (㎡)", "성토 (㎡)", "철거 폭 (m)", "폐기물 (㎡)", "정책 공제 (㎡)",
            "절토 공제 (㎡)", "표토 (㎡)", "최대 관통 (m)", ("철거 횡거리 / 깊이 (m)", 37), ("검토 사항", 46)], 3, _sections(mapping, result))
    for sections in (True, False):
        unit = "㎡" if sections else "㎥"
        widths = ["좌측 (m)", "우측 (m)", "폭 (m)"] if sections else ["시점 폭 (m)", "종점 폭 (m)"]
        yield ("폭별 단면" if sections else "폭별 구간", _WIDTH_NOTE,
               [*(_SECTION if sections else _LEG), ("비교 범위", 23), *widths,
                *(f"{label} ({unit})" for _, label in _COMPONENTS), ("검토 사항", 48)],
               3 if sections else 4, _widths(mapping, result, sections))
    yield ("조건 시험", "폭과 토공선을 고정합니다. 공제 해제는 가정 반증용입니다. 단독 효과와 순서별 기여량은 합산하지 않습니다. 차이율은 원표가 0이면 비웁니다.",
           [("구분", 19), ("항목 및 조건", 36), "수량 (㎥)", "증감·기여량 (㎥)", "원표 대비 (%)", "기여량 최소 (㎥)",
            "기여량 최대 (㎥)", ("검산 방법", 60)], 2, _trials(result.get("effects")))
    yield ("검토 기록", "판본·입력 지문과 재검토 사유를 보존합니다. 전체 이력은 station_map.json을 확인하세요.",
           [("구분", 21), ("항목·측점·구간", 35), "구분면", ("기록", 95)], 1, _reviews(mapping, result))


def _render(book, theme, fmt, name, note, columns, freeze, records):
    specs = [(col, 19) if isinstance(col, str) else col for col in columns]
    headers, widths = zip(*specs)
    theme["notes"][name] = note
    sheet = _sheet(book, theme, fmt, name, name+"    ·    "+theme["caption"], headers, widths, freeze)
    if name in ("검산 요약", "조건 시험"):
        sheet.set_tab_color(theme["teal"])
    last = _HEADER_ROWS-1
    for r, row in enumerate(records, _HEADER_ROWS):
        if r >= _HEADER_ROWS+_MAX_ROWS:
            raise ValueError(f"{name} 자료가 엑셀 행 한도를 넘습니다.")
        last = r
        lines = 1
        for c, (value, header, width) in enumerate(zip(row, headers, widths, strict=True)):
            if value is None or value == "":
                continue
            if isinstance(value, (dict, list, tuple, bool)):
                value = json.dumps(value, ensure_ascii=False)
            if isinstance(value, str):
                widths_used = (sum(2 if east_asian_width(ch) in "FW" else 1 for ch in line)
                               for line in value.splitlines())
                lines = max(lines, sum(max(1, ceil(n/(width-4))) for n in widths_used))
                warning = "검토" in header and name != "검산 요약" or row[0] == "검토 사항"
                style = "alert" if warning else "note" if c == 0 else "text"
                _text(sheet, r, c, value, fmt[style])
            elif header == "원표 행" or row[2] == "건":
                sheet.write_number(r, c, value, fmt["integer"])
            else:
                total = "증감" in header or (name == "검산 요약" and row[0] == "전체 대조")
                _number(sheet, fmt, r, c, value, total=total)
        sheet.set_row(r, min(405, 8+18*lines))
    if last < _HEADER_ROWS:
        sheet.merge_range(_HEADER_ROWS, 0, _HEADER_ROWS, len(headers)-1, "산정할 자료가 없습니다.", fmt["alert"])
    else:
        sheet.autofilter(_HEADER_ROWS-1, 0, last, len(headers)-1)


def write(path: Path, mapping: dict, result: dict) -> None:
    caption = f"{mapping['alignment_id']}    /    {mapping['revision']}    /    {_SCOPE[result['scope']]}"
    write_review_sheets(path, caption, _tables(mapping, result))


def write_review_sheets(path: Path, caption: str, tables) -> None:
    """새 파일에만 기록한다. 외부 수식, URL과 원문 식별자는 모두 문자열로 저장한다."""
    theme = json.loads(files("designcore").joinpath("resources", "workbook.json").read_text(encoding="utf-8"))
    theme["caption"] = caption
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    output = path.open("xb")
    try:
        with output, Workbook(output, options) as book:
            fmt = _formats(book, theme)
            for table in tables:
                _render(book, theme, fmt, *table)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
