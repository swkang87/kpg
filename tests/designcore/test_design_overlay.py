"""합성 야장의 계단, 서로 다른 폭과 결측을 도로 생성 단면에 대조한다."""
import csv
import json
from pathlib import Path

import ezdxf
from PIL import Image
import pytest

from designcore.fieldbook import COLUMNS
from kpg.design_overlay import draw_comparison
from kpg.design_road import run
from kpg.report import sha256, write_csv


def section(at=0, ground=((-2, 1), (2, 1)), design=((-2, 0), (2, 0)), face="single"):
    return dict(station_m=at, station_id=f"S{at}", face=face, ground=ground, design=design,
                stripped=[[-2, -15], [2, -15]], surface=[[-2, 50], [2, 50]])


def reference(path, sections, route="노선"):
    rows = []
    for s in sections:
        for key in ("ground", "design"):
            for i, (x, z) in enumerate(s[key], 1):
                rows.append(dict(alignment_id=route, station_m=s["station_m"], face=s["face"],
                                 station_id="="+s["station_id"], station_label="다른 표시",
                                 line_role=key, point_seq=i, offset_m=x, elevation_m=z))
    write_csv(path, COLUMNS, rows)
    return path


def compare(tmp_path, expected, road, route="노선"):
    path = reference(tmp_path / "기준 야장.csv", expected, route)
    draw_comparison(tmp_path, path, "노선", road)
    csv_path = tmp_path / "overlay.csv"
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_vertical_step_preserved_and_areas_on_four_line_overlap_only(tmp_path):
    # 생성 원지반은 왼쪽 -1, 오른쪽 +2다. 기준 지반은 +1이고 양쪽 토공고는 0이다.
    source = section(ground=[[-3, -1], [0, -1], [0, 2], [3, 2]])
    ref = section(design=[[-1, 0], [2, 0]])
    row, = compare(tmp_path, [ref], [source])
    assert row["status"] == "부분 대조"
    assert row["reference_station_id"] == "'=S0"
    for field, expected in {
        "ground_width_m": 4, "ground_mean_dz_m": -.5, "ground_max_abs_dz_m": 2,
        "ground_abs_area_m2": 6, "design_max_abs_dz_m": 0, "area_width_m": 3,
        "ref_cut_m2": 3, "ref_fill_m2": 0, "road_cut_m2": 4, "road_fill_m2": 1,
        "delta_cut_m2": 1, "delta_fill_m2": 1,
    }.items():
        assert float(row[field]) == pytest.approx(expected)
    doc = ezdxf.readfile(tmp_path / "overlay.dxf")
    assert not doc.audit().errors and doc.units == ezdxf.units.M
    polyline, = doc.modelspace().query('LWPOLYLINE[layer=="생성 지반"]')
    vertices = polyline.get_points("xy")
    assert [x for x, z in vertices] == [0, 2, 2, 4]
    assert vertices[2][1]-vertices[1][1] == pytest.approx(3)
    with Image.open(tmp_path / "overlay.png") as image:
        assert image.width == 1200
        image.verify()


def test_crossing_integrates_both_signs_and_includes_peak_at_step(tmp_path):
    # 0에서 부호를 바꾸므로 평균 차는 0이어도 절대 차 면적은 양수다.
    row, other = compare(tmp_path, [section(ground=[[-2, 0], [2, 0]]), section(10)],
                         [section(ground=[[-2, -2], [2, 2]]),
                          section(10, ground=[[-2, 1], [0, 1], [0, 6], [2, 1]])])
    assert float(row["ground_mean_dz_m"]) == 0.
    assert float(row["ground_abs_area_m2"]) == 4.
    assert float(row["delta_cut_m2"]) == float(row["delta_fill_m2"]) == 2.
    assert other["ground_peak_side"] == "우측"
    assert float(other["ground_peak_offset_m"]) == 0.
    assert float(other["ground_max_abs_dz_m"]) == 5.


def test_missing_roles_and_disjoint_lines_leave_blanks(tmp_path):
    first, second, third = compare(tmp_path, [section(design=[]), section(1), section(2)],
                                   [section(), section(1, ground=[]), section(2, ground=[(2, 2), (4, 2)])])
    assert first["design_status"] == "기준선 결측" and float(first["ground_mean_dz_m"]) == 0
    assert second["ground_status"] == "생성선 결측" and second["design_status"] == "일치"
    assert third["ground_status"] == "겹침 없음" and float(third["ground_width_m"]) == 0.
    for row in (first, second, third):
        assert row["status"] == "면적 미산정"
        assert row["delta_cut_m2"] == row["road_cut_m2"] == row["area_left_m"] == ""


def test_no_matching_by_nearest_station_or_reusing_before_for_single(tmp_path):
    rows = compare(tmp_path, [section(face="before"), section(face="after"), section(10)],
                   [section(), section(10.001)])
    assert [r["status"] for r in rows] == ["전후 구분 불일치"]*3+["생성 단면 없음", "기준 단면 없음"]
    assert not ezdxf.readfile(tmp_path / "overlay.dxf").modelspace().query("LWPOLYLINE")


def test_alignment_id_is_required_and_reference_never_overwritten(tmp_path):
    rows = compare(tmp_path, [section()], [section()], route="다른 노선")
    assert len(rows) == 2 and all(r["status"] == "노선 불일치" for r in rows)
    original = tmp_path / "overlay.csv"
    reference(original, [section()])
    saved = original.read_bytes()
    with pytest.raises(FileExistsError):
        draw_comparison(tmp_path, original, "노선", [section()])
    assert original.read_bytes() == saved


def test_duplicate_stations_rejected(tmp_path):
    with pytest.raises(ValueError, match="중복"):
        compare(tmp_path, [section()], [section(), section()])
    assert not list(tmp_path.glob("overlay.*"))


def test_incomplete_slope_keeps_ground_only_and_dxf_includes_non_sampled_rows(tmp_path):
    expected = [section(i) for i in range(7)]
    road = [section(i) for i in range(7)]
    road[-1].update(issue="사면 미산정", stripped=[])
    result = compare(tmp_path, expected, road)
    assert result[-1]["ground_status"] == "일치"
    assert result[-1]["design_status"] == "생성선 결측"
    assert result[-1]["delta_cut_m2"] == result[-1]["design_width_m"] == ""
    assert result[-1]["road_issue"] == "사면 미산정"
    model = ezdxf.readfile(tmp_path / "overlay.dxf").modelspace()
    assert len(model.query('LWPOLYLINE[layer=="생성 지반"]')) == 7
    assert len(model.query('LWPOLYLINE[layer=="생성 토공"]')) == 6


def test_boundary_step_drawn_without_using_exterior_value_for_interior_metrics(tmp_path):
    road = section(ground=[[-3, 9], [-2, 9], [-2, 1], [2, 1], [2, 5], [3, 5]])
    row, = compare(tmp_path, [section()], [road])
    assert float(row["ground_max_abs_dz_m"]) == 0
    model = ezdxf.readfile(tmp_path / "overlay.dxf").modelspace()
    points = model.query('LWPOLYLINE[layer=="생성 지반"]')[0].get_points("xy")
    assert [x for x, _ in points] == [0, 0, 4, 4]


def test_road_run_detects_removal_in_recalculation_fieldbook(tmp_path):
    sample = Path(__file__).resolve().parents[2] / "examples" / "design" / "road.json"
    first, original = run(sample, tmp_path)
    fieldbook = first / "fieldbook.csv"
    project = original["input"]
    for key in ("alignment", "terrain"):
        project[key]["path"] = str(sample.parent / project[key]["path"])
    project["reference"] = {"path": str(fieldbook), "sha256": sha256(fieldbook)}
    config = tmp_path / "비교.json"
    config.write_text(json.dumps(project), encoding="utf-8")
    folder, record = run(config, tmp_path)
    assert record["source_sha256"]["reference"] == sha256(fieldbook)
    assert record["summaries"] == original["summaries"]
    with (folder / "overlay.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 10 and (rows[4]["face"], rows[5]["face"]) == ("before", "after")
    assert [float(r["ground_max_abs_dz_m"]) for r in rows] == pytest.approx([.12]*5+[0.]*5)
    assert [float(r["ground_abs_area_m2"]) for r in rows] == pytest.approx([.48]*5+[0.]*5)
    assert all(float(r["design_max_abs_dz_m"]) == 0 for r in rows)
