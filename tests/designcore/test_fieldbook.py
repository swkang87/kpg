"""합성 야장만 사용해 단면 경계와 각 정점의 원본 행을 대조한다."""
from dataclasses import FrozenInstanceError
from pathlib import Path
import subprocess
import sys

import pytest

from designcore.fieldbook import COLUMNS, parse_fieldbook
from designcore.geometry import profile
from designcore.model import Point, Section
from designcore.quantity import calculate


HEADER = "alignment_id,station_id,station_m,face,station_label,line_role,point_seq,offset_m,elevation_m"
SOURCE = "합성 야장"


def _line(station="S0", m=0, face="single", *, alignment="본선", label="시점", role="ground"):
    prefix = f"{alignment},{station},{m},{face},{label},{role}"
    return [prefix+",1,-1,0", prefix+",2,1,0"]


def _parse(*rows):
    return parse_fieldbook("\r\n".join([HEADER, *rows])+"\r\n", SOURCE)


def _error(text, row, field):
    with pytest.raises(ValueError) as error:
        parse_fieldbook(text, SOURCE)
    message = str(error.value)
    assert SOURCE in message and f" {row}행 " in message and field in message
    message.encode("cp949")


def test_original_rows_interleaved_lines_and_vertical_edge():
    assert HEADER == ",".join(COLUMNS)
    prefix = '본선,S0,0,single,"시점, ""가""",'
    csv = "\ufeff" + HEADER + "\r\n" + "\r\n".join(prefix+r for r in (
        "ground,5,-2,10", "design,1,-2.0,0", "ground,6,-.01,0",
        "ground,10,-1e-2,0.019", "ground,11,2,0", "design,2,+2,0"))
    sections = parse_fieldbook(csv, SOURCE)
    ground = (Point(-2., 10., SOURCE, 2, 5), Point(-.01, 0., SOURCE, 4, 6),
              Point(-.01, .019, SOURCE, 5, 10), Point(2., 0., SOURCE, 6, 11))
    design = (Point(-2., 0., SOURCE, 3, 1), Point(2., 0., SOURCE, 7, 2))
    assert sections == (Section("본선", "S0", 0., "single", '시점, "가"', ground, design),)
    with pytest.raises(FrozenInstanceError):
        sections[0].ground[1].offset_m = 1.5


@pytest.mark.parametrize(("wall", "flat", "cut", "fill"), [
    ("ground", "design", 1, 6.5),
    ("design", "ground", 6.5, 1),
])
def test_csv_vertical_wall_keeps_both_heights_and_splits_crossings_on_each_side(wall, flat, cut, fill):
    # x=0에서 101 m에서 97 m로 내려가는 벽이 수평선 100 m를 통과한다.
    # 벽 자체의 폭은 0이다. 양옆 경사선의 교점은 각각 -1 m와 3 m다.
    rows = [f"본선,S{m},{m},single,측점{m},{point}" for m in (0, 8) for point in (
        f"{wall},1,-3,98", f"{wall},2,0,101", f"{wall},3,0,97", f"{wall},4,4,101",
        f"{flat},1,-3,100", f"{flat},2,4,100")]
    sections = _parse(*rows)
    points = getattr(sections[0], wall)
    assert points[1:3] == (Point(0, 101, SOURCE, 3, 2), Point(0, 97, SOURCE, 4, 3))
    shape, issue = profile(sections[0])
    assert not issue and shape.has_step
    assert [(s.left, s.right) for s in shape.pieces] == [(-3, -1), (-1, 0), (0, 3), (3, 4)]
    # 네 삼각형에서 높은 쪽은 (1+1)/2, 낮은 쪽은 (2*2+3*3)/2 ㎡다.
    first, last = calculate(sections).rows
    assert (first.cut_m2, first.fill_m2) == (last.cut_m2, last.fill_m2) == (cut, fill)
    assert (last.cut_m3, last.fill_m3) == (8*cut, 8*fill)


@pytest.mark.parametrize("role", ["ground", "design"])
@pytest.mark.parametrize(("bad", "field"), [("-0.1,97", "offset_m"), ("0.0,101.0", "elevation_m")])
def test_csv_wall_rejects_reversed_offset_or_identical_vertex(role, bad, field):
    rows = [f"본선,S0,0,single,시점,{role},{p}" for p in ("1,-3,98", "2,0,101", f"3,{bad}", "4,4,101")]
    flat = "ground" if role == "design" else "design"
    rows += [f"본선,S0,0,single,시점,{flat},{p}" for p in ("1,-3,100", "2,4,100")]
    _error("\n".join([HEADER, *rows]), 4, field)


def test_boundaries_preserve_ids_order_labels_and_small_intervals():
    sections = _parse(*_line(), *_line("S10", 10, "before", label="10 m 직전"),
                      *_line("S10", "10.0", "after", label="10 m 직후"),
                      *_line("S10.8", 10.8, label="10.8 m"), *_line(alignment="다른 노선"))
    assert [s.station_m for s in sections] == [0, 10, 10, 10.8, 0]
    assert [s.station_id for s in sections] == ["S0", "S10", "S10", "S10.8", "S0"]
    assert [s.face for s in sections] == ["single", "before", "after", "single", "single"]
    assert [s.ground[0].source_row for s in sections] == [2, 4, 6, 8, 10]
    assert sections[1].station_label == "10 m 직전" and sections[2].station_label == "10 m 직후"
    assert all(s.design == () for s in sections)


@pytest.mark.parametrize("field", COLUMNS)
def test_blank_cells_are_not_zero(field):
    start, last = _line()
    cells = last.split(",")
    cells[COLUMNS.index(field)] = "  "
    _error("\n".join([HEADER, start, ",".join(cells)]), 3, field)


@pytest.mark.parametrize(("field", "value"), [
    ("station_m", "-0.1"), ("station_m", "nan"), ("station_m", "1e309"),
    ("offset_m", "-inf"), ("offset_m", "0_2"), ("elevation_m", "1e-400"),
    ("elevation_m", "NaN"), ("elevation_m", "미측정"), ("line_role", "finish"),
    ("face", "left"), ("point_seq", "0"), ("point_seq", "-1"), ("point_seq", "1.0"),
    ("station_id", " S1"), ("station_label", "No.\x00"), ("alignment_id", '가"나'),
])
def test_invalid_cell_reports_source_row_and_field(field, value):
    first, last = _line()
    cells = first.split(",")
    cells[COLUMNS.index(field)] = value
    _error("\n".join([HEADER, ",".join(cells), last]), 2, field)


@pytest.mark.parametrize(("text", "row", "field"), [
    ("", 1, "alignment_id"), (HEADER, 2, "alignment_id"),
    (HEADER.replace("offset_m", "elevation_m"), 1, "offset_m"),
    (HEADER+",extra", 1, "CSV"),
    (HEADER+"\n\n", 2, "alignment_id"),
    (HEADER+"\n본선,S0,0,single,시점,ground,1,0", 2, "elevation_m"),
    (HEADER+"\n본선,S0,0,single,시점,ground,1,0,0,0", 2, "CSV"),
    (HEADER+'\n본선,S0,0,single,"시점,ground,1,0,0', 2, "station_label"),
    (HEADER+'\n본선,S0,0,single,"시점"X,ground,1,0,0', 2, "station_label"),
    (HEADER+'\n본선,S0,0,single,"시\n점",ground,1,0,0', 2, "station_label"),
])
def test_malformed_csv(text, row, field):
    _error(text, row, field)


@pytest.mark.parametrize(("rows", "row", "field"), [
    (_line(face="before"), 2, "face"),
    (_line(face="after"), 2, "face"),
    (_line(face="before")+_line("S1", 2), 4, "face"),
    (_line(face="before")+_line("S1", 0, "after"), 4, "station_id"),
    (_line(face="before")+_line("S0", 1, "after"), 4, "station_m"),
    (_line(face="before")+_line(face="after", alignment="지선"), 4, "face"),
    (_line()+_line("다른 측점", 0), 4, "station_m"),
    (_line()+_line(face="before")+_line(face="after"), 4, "station_m"),
    (_line("A", 8)+_line("B", 3), 4, "station_m"),
    (_line()+_line("A", 1)+_line("S0", 2), 6, "station_id"),
    (_line()+_line(alignment="지선")+_line("S1", 1), 6, "alignment_id"),
    (_line()+_line(m=3, role="design"), 4, "station_m"),
    (_line()+_line(label="다른 표기", role="design"), 4, "station_label"),
])
def test_invalid_section_order_or_metadata(rows, row, field):
    _error("\n".join([HEADER, *rows]), row, field)


@pytest.mark.parametrize(("observations", "row", "field"), [
    (["1,-1,10"], 2, "point_seq"),
    (["1,-1,10", "1,1,10"], 3, "point_seq"),
    (["3,-1,10", "2,1,10"], 3, "point_seq"),
    (["1,1,10", "2,-1,10"], 3, "offset_m"),
    (["1,0,10", "2,0,10", "3,1,10"], 3, "elevation_m"),
    (["1,0,10", "2,0,11"], 3, "offset_m"),
    (["1,0,10", "2,0,11", "3,0,12", "4,1,12"], 4, "offset_m"),
])
def test_bad_sequence_or_geometry(observations, row, field):
    rows = ["본선,S0,0,single,시점,ground,"+p for p in observations]
    _error("\n".join([HEADER, *rows]), row, field)


def test_design_needs_ground_and_two_points():
    _error("\n".join([HEADER, *_line(role="design")]), 2, "line_role")
    _error("\n".join([HEADER, *_line(), _line(role="design")[0]]), 4, "point_seq")
    with pytest.raises(ValueError, match="source_id"):
        parse_fieldbook(HEADER, " ")
    with pytest.raises(ValueError, match="CSV"):
        parse_fieldbook(b"", SOURCE)


def test_point_number_retains_up_to_fifteen_digits():
    first, last = _line()
    long_id = last.replace(",2,1,0", ",999999999999999,1,0")
    assert _parse(first, long_id)[0].ground[-1].point_seq == 999999999999999
    _error("\n".join([HEADER, first, last.replace(",2,1,0", ",1000000000000000,1,0")]), 3, "point_seq")


def test_independent_import_with_only_standard_library():
    script = (
        "import sys\nfrom designcore.fieldbook import parse_fieldbook\n"
        "assert not any(n.split('.')[0] in ('kpg', 'PySide6') for n in sys.modules)\n"
    )
    subprocess.run([sys.executable, "-S", "-c", script], cwd=Path(__file__).resolve().parents[2],
                   check=True, timeout=20)
