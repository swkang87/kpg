"""한 행에 정점 하나를 기록한 m 단위 합성 야장 CSV. 오른쪽 횡거리가 양수다."""
import csv
from io import StringIO
from itertools import groupby, zip_longest
from math import isfinite
import re

from .model import Point, Section


COLUMNS = ("alignment_id", "station_id", "station_m", "face", "station_label",
           "line_role", "point_seq", "offset_m", "elevation_m")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_CELL = re.compile(r'(?:[^",]*|"(?:[^"]|"")*")(?=,|$)')


def _error(source, row, field, message):
    raise ValueError(f"야장 {source} {row}행 {field} 열 - {message}")


def _fields(line, source, row):
    # csv.reader의 strict 모드도 따옴표 없는 셀 중간의 따옴표를 허용한다.
    # 행 번호를 유지하기 위해 줄바꿈을 포함한 여러 줄짜리 셀도 받지 않는다.
    if '"' in line:
        pos = 0
        for field in COLUMNS:
            match = _CELL.match(line, pos)
            if not match:
                _error(source, row, field, "CSV 따옴표와 줄바꿈을 확인하세요")
            pos = match.end()+1
            if pos > len(line):
                break
    try:
        return next(csv.reader([line], strict=True))
    except csv.Error as exc:
        _error(source, row, "CSV", f"CSV 형식 또는 열 길이를 확인하세요 ({exc})")


def _number(value, source, row, field):
    if _NUMBER.fullmatch(value):
        n = float(value)
        # 지나치게 작은 수가 실제 0으로 읽히는 것도 막는다.
        if isfinite(n) and (n or not re.search("[1-9]", value.lower().split("e")[0])):
            return n
    _error(source, row, field, "표현 가능한 유한한 숫자를 입력하세요")


def _rows(text, source):
    lines = StringIO(text.removeprefix("\ufeff"), newline="")
    header = _fields(next(lines, "").rstrip("\r\n"), source, 1)
    for expected, actual in zip_longest(COLUMNS, header):
        if expected != actual:
            _error(source, 1, expected or "CSV", "열 이름과 순서를 확인하세요")
    for i, line in enumerate(lines, 2):
        values = _fields(line.rstrip("\r\n"), source, i)
        if len(values) != len(COLUMNS):
            field = COLUMNS[len(values)] if len(values) < len(COLUMNS) else "CSV"
            _error(source, i, field, f"열이 {len(COLUMNS)}개 필요합니다. 현재 {len(values)}개입니다")
        for field, value in zip(COLUMNS, values):
            if not value.strip():
                _error(source, i, field, "빈칸을 채우세요")
            if not value.isprintable() or value != value.strip():
                _error(source, i, field, "앞뒤 공백 또는 제어 문자를 확인하세요")
        alignment, station, raw_m, face, label, role, seq, offset, elevation = values
        m = _number(raw_m, source, i, "station_m")
        if m < 0:
            _error(source, i, "station_m", "누가거리는 0 이상이어야 합니다")
        if face not in ("single", "before", "after"):
            _error(source, i, "face", "single, before, after 중 하나를 입력하세요")
        if role not in ("ground", "design"):
            _error(source, i, "line_role", "지반선 ground 또는 토공선 design을 입력하세요")
        if len(seq) > 15 or not seq.isascii() or not seq.isdecimal() or not seq.strip("0"):
            _error(source, i, "point_seq", "점 순번은 15자리 이하의 양의 정수여야 합니다")
        point = Point(_number(offset, source, i, "offset_m"), _number(elevation, source, i, "elevation_m"),
                      source_id=source, source_row=i, point_seq=int(seq))
        yield (alignment, station, face), m, label, role, point


def _section(key, records):
    alignment, station, face = key
    lines = {"ground": [], "design": []}
    for index, (_, m, label, role, point) in enumerate(records):
        source, row = point.source_id, point.source_row
        if not index:
            first, distance, name = row, m, label
        elif m != distance:
            _error(source, row, "station_m", f"같은 단면의 {first}행과 누가거리가 다릅니다")
        elif label != name:
            _error(source, row, "station_label", f"같은 단면의 {first}행과 표시명이 다릅니다")
        line = lines[role]
        if line:
            prev = line[-1]
            if point.point_seq <= prev.point_seq:
                _error(source, row, "point_seq", f"{role} 점 순번이 중복되거나 역순입니다. 이전 {prev.source_row}행")
            if point.offset_m < prev.offset_m:
                _error(source, row, "offset_m", f"{role} 횡거리는 왼쪽에서 오른쪽 순서로 입력하세요")
            if point.offset_m == prev.offset_m:
                if point.elevation_m == prev.elevation_m:
                    _error(source, row, "elevation_m", f"{prev.source_row}행과 같은 정점이 중복됐습니다")
                if len(line) >= 2 and line[-2].offset_m == point.offset_m:
                    _error(source, row, "offset_m", "같은 횡거리에는 수직 단차의 두 정점만 허용합니다")
        line.append(point)
    if not lines["ground"]:
        _error(source, first, "line_role", "지반선 ground가 없습니다")
    for role, line in lines.items():
        if len(line) == 1:
            _error(source, line[0].source_row, "point_seq", f"{role} 선에 정점이 두 개 이상 필요합니다")
        if line and line[0].offset_m == line[-1].offset_m:
            _error(source, line[-1].source_row, "offset_m", f"{role} 선의 폭이 0입니다")
    return Section(alignment, station, distance, face, name, tuple(lines["ground"]), tuple(lines["design"])), first


def parse_fieldbook(text: str, source_id: str) -> tuple[Section, ...]:
    """정렬·보간 없이 읽는다. 한 노선과 한 단면은 각각 연속된 행으로 기록한다."""
    if not isinstance(source_id, str) or not source_id or source_id != source_id.strip() or not source_id.isprintable():
        _error("", 1, "source_id", "야장 자료 식별자를 확인하세요")
    if not isinstance(text, str):
        _error(source_id, 1, "CSV", "문자열로 해독한 야장이 필요합니다")
    sections = []
    alignments = set()
    station_ids = set()
    prev = None
    for key, records in groupby(_rows(text, source_id), key=lambda r: r[0]):
        section, row = _section(key, records)
        if prev and prev.face == "before":
            if section.face != "after" or section.alignment_id != prev.alignment_id:
                _error(source_id, row, "face", f"{prev_row}행의 before 바로 뒤에 같은 측점의 after가 필요합니다")
            if section.station_id != prev.station_id:
                _error(source_id, row, "station_id", "직전과 직후의 측점 ID가 다릅니다")
            if section.station_m != prev.station_m:
                _error(source_id, row, "station_m", "직전과 직후의 누가거리가 다릅니다")
        else:
            if section.face == "after":
                _error(source_id, row, "face", "after 앞에 같은 측점의 before가 필요합니다")
            if not prev or section.alignment_id != prev.alignment_id:
                if section.alignment_id in alignments:
                    _error(source_id, row, "alignment_id", "같은 노선은 연속으로 입력하세요")
                alignments.add(section.alignment_id)
                station_ids.clear()
            elif section.station_m <= prev.station_m:
                _error(source_id, row, "station_m", "누가거리는 오름차순이며 같은 위치에는 before와 after 쌍만 허용합니다")
            if section.station_id in station_ids:
                _error(source_id, row, "station_id", "노선에서 측점 ID가 중복됐습니다")
            station_ids.add(section.station_id)
        sections.append(section)
        prev, prev_row = section, row
    if not sections:
        _error(source_id, 2, "alignment_id", "야장에 단면 자료가 없습니다")
    if prev.face == "before":
        _error(source_id, prev_row, "face", "before와 짝을 이룰 after가 없습니다")
    return tuple(sections)
