"""designcore.comparison.compare의 대조 결과를 읽기 전용 자료로 취급하는 임시 출력 양식."""
from importlib.resources import files
import json
from pathlib import Path

from xlsxwriter import Workbook

from .design_workbook import _FACE, _HEADER_ROWS, _MAX_ROWS, _formats, _number, _sheet, _text


_NOTES = {
    "노선 증감": "순토량(환산계수 미적용) = 절토 - 성토. 양수는 절토가, 음수는 성토가 더 큽니다. 증감 = 변경 후 - 변경 전. 빈칸은 미산정 또는 비교 불가입니다.",
    "참고 환산": "C는 다짐량 / 자연량, L은 느슨한 양 / 자연량입니다. 미입력 계수는 미검토로 두며 관련 참고량과 증감은 비웁니다.",
    "공통 구간": "같은 위치의 공통 측점 사이에서 양쪽 세부 구간량을 각각 합산해 비교합니다. 0 m 경계는 보존합니다. 빈칸은 미산정입니다.",
    "측점 대조": "노선과 측점 ID, 전후 구분으로 대조합니다. 추가·누락 또는 위치가 바뀐 단면은 면적 증감을 비웁니다. 구간량과 누가는 다음 시트에서 확인하세요.",
    "구간과 누가": "구간의 양 끝이 다르면 거리와 구간량의 증감을 비웁니다. 누가량은 같은 노선 기점에서 같은 측점까지 대조합니다. 세부 구간 합산은 공통 구간 시트를 확인하세요.",
    "판 정보": "모든 증감은 변경 후 - 변경 전입니다. 입력 지문은 양쪽의 자료 내용과 해석 조건을 대조한 값입니다. 판별 세부 조건은 각 판의 토적표를 확인하세요.",
}
_ROUTE = ("alignment_id", "노선 ID", 18)
_STATION = [_ROUTE, ("station_id", "측점 ID", 23), ("face", "구분", 10)]
_STATUS = ("status", "대조 상태", 15)
_PREFIX = (("before_", "변경 전"), ("after_", "변경 후"), ("delta_", "증감"))


def _triplet(field, label, width=16):
    return [(prefix + field, f"{label}\n{side}", width) for prefix, side in _PREFIX]


_VOLUMES = [*_triplet("cut_m3", "절토 (㎥)"), *_triplet("fill_m3", "성토 (㎥)")]
_COLUMNS = {
    "노선 증감": [_ROUTE, _STATUS, *_VOLUMES, *_triplet("simple_difference_m3", "순토량(환산계수 미적용) (㎥)", 35)],
    "참고 환산": [_ROUTE, _STATUS, ("version", "구분", 13),
              ("C", "C", 13), ("C_status", "C 상태", 13), ("L", "L", 13), ("L_status", "L 상태", 13),
              ("compact_cut_m3", "절토의 다짐량\n(㎥)", 23), ("loose_cut_m3", "절토의 느슨한 양\n(㎥)", 23),
              ("bank_for_fill_m3", "성토 필요 자연량\n(㎥)", 23)],
    "공통 구간": [_ROUTE, ("start_id", "시점 ID", 18), ("start_face", "시점 구분", 12),
              ("end_id", "종점 ID", 18), ("end_face", "종점 구분", 12),
              ("start_m", "시점 (m)", 14), ("end_m", "종점 (m)", 14), ("length_m", "거리 (m)", 14),
              ("before_count", "세부 구간 수\n변경 전", 15), ("after_count", "세부 구간 수\n변경 후", 15),
              _STATUS, *_VOLUMES],
    "측점 대조": [*_STATION, _STATUS, ("before_station_label", "측점명\n변경 전", 21),
              ("after_station_label", "측점명\n변경 후", 21), ("before_station_m", "누가거리 (m)\n변경 전", 17),
              ("after_station_m", "누가거리 (m)\n변경 후", 17), *_triplet("cut_m2", "절토 (㎡)"),
              *_triplet("fill_m2", "성토 (㎡)"), ("before_issue", "변경 전 검토 사항", 28),
              ("after_issue", "변경 후 검토 사항", 28)],
    "구간과 누가": [*_STATION, ("interval_status", "구간 상태", 15),
               ("before_start_id", "시점 ID\n변경 전", 21), ("before_start_face", "시점 구분\n변경 전", 12),
               ("after_start_id", "시점 ID\n변경 후", 21), ("after_start_face", "시점 구분\n변경 후", 12),
               *_triplet("length_m", "거리 (m)", 13), *_VOLUMES,
               *_triplet("cumulative_cut_m3", "누가 절토 (㎥)"), *_triplet("cumulative_fill_m3", "누가 성토 (㎥)")],
    "판 정보": [("version", "구분", 19), ("field", "항목", 30), ("value", "기록", 102)],
}


def _factors(summaries):
    for record in summaries:
        for prefix, version in _PREFIX:
            row = {"alignment_id": record["alignment_id"], "status": record["status"], "version": version}
            for key, _, _ in _COLUMNS["참고 환산"][3:]:
                row[key] = record.get(prefix + key)  # 계수 상태는 변경 전과 후만 있다.
            yield row


def _metadata(change):
    yield dict(version="공통", field="입력 SHA-256", value=change["input_sha256"])
    state = "비교 가능" if change["quantity_complete"] else "일부 미산정 또는 범위 불일치"
    yield dict(version="공통", field="노선 합계 비교", value=state)
    for prefix, version in _PREFIX[:2]:
        for key, label in (("revision", "판번호"), ("revision_kind", "판 구분"),
                           ("transition_mode", "전환점 정책"), ("revision_sha256", "판 SHA-256")):
            yield dict(version=version, field=label, value=change[prefix+key])
        state = "산정" if change[prefix+"quantity_complete"] else "미산정"
        yield dict(version=version, field="노선 합계", value=state)
    for prefix, version in _PREFIX[:2]:
        for key, label in (("base_revision", "기준 판번호"), ("scenario_role", "시나리오 구분"),
                           ("change_note", "변경 메모")):
            value = change.get(prefix + key)
            if value:
                yield dict(version=version, field=label, value=value)


def _render(book, theme, fmt, name, revisions, records, count):
    columns = _COLUMNS[name]
    labels = [text for _, text, _ in columns]
    widths = [width for _, _, width in columns]
    freeze = 3 if name in ("측점 대조", "구간과 누가") else 1
    sheet = _sheet(book, theme, fmt, name, f"{name}    ·    {revisions}", labels, widths, freeze)
    sheet.set_tab_color(theme["teal"] if name == "노선 증감" else theme["ink"])
    if not count:
        sheet.merge_range(3, 0, 3, len(columns)-1, "대조할 공통 구간이 없습니다.", fmt["alert"])
        return
    sheet.autofilter(_HEADER_ROWS-1, 0, _HEADER_ROWS-1+count, len(columns)-1)
    for r, record in enumerate(records, _HEADER_ROWS):
        if name == "판 정보" or record.get("before_issue") or record.get("after_issue"):
            sheet.set_row(r, 52)
        for col, (key, _, _) in enumerate(columns):
            value = record[key]
            if value is None or value == "":
                continue
            if key.endswith("face"):
                value = _FACE[value]
            if isinstance(value, str):
                highlight = key.endswith("issue") or value in ("미검토", "미산정", "구간 변경", "추가", "누락", "위치 변경")
                style = "alert" if highlight else "note" if key in ("version", "status") else "text"
                _text(sheet, r, col, value, fmt[style])
            elif key.endswith("_count"):
                sheet.write_number(r, col, value, fmt["integer"])
            else:
                _number(sheet, fmt, r, col, value, total=key.startswith("delta_") or record.get("version") == "증감")


def write_comparison(path: Path, change: dict) -> None:
    """계산된 증감만 기록한다. 값이 없는 칸에 0을 넣거나 수식을 새로 만들지 않는다."""
    theme = json.loads(files("designcore").joinpath("resources", "workbook.json").read_text(encoding="utf-8"))
    theme["notes"] = _NOTES
    summaries, intervals, rows = change["summaries"], change["intervals"], change["rows"]
    metadata = list(_metadata(change))
    sheets = (("노선 증감", summaries, len(summaries)), ("참고 환산", _factors(summaries), 3*len(summaries)),
              ("공통 구간", intervals, len(intervals)), ("측점 대조", rows, len(rows)),
              ("구간과 누가", rows, len(rows)), ("판 정보", metadata, len(metadata)))
    for name, _, count in sheets:
        if count > _MAX_ROWS:
            raise ValueError(f"엑셀 '{name}' 시트의 자료 {count:,}행이 한도 {_MAX_ROWS:,}행을 넘습니다.")
    revisions = f"변경 전 {change['before_revision']}    /    변경 후 {change['after_revision']}"
    options = {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    output = path.open("xb")
    try:
        with output, Workbook(output, options) as book:
            fmt = _formats(book, theme)
            for name, records, count in sheets:
                _render(book, theme, fmt, name, revisions, records, count)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
