"""합성 원본 점과 단면 자료를 저장하고 DXF를 다시 읽어 검사한다."""
import ezdxf
from ezdxf import bbox
import numpy as np
import pytest

from conftest import csv_rows
from kpg import measure_export
from kpg.cloud_query import Hit
from kpg.config import InputError
from kpg.measure import Area, Volume, distance
from kpg.measure_export import export_measurement
from kpg.measure_sections import Profile


CRS = "EPSG:5187"
HITS = [
    Hit((200000.013, 600000.037, 11.25), 102, 2, 0.1),
    Hit((200003.013, 600004.037, 12.25), 0, 6, 0.2),
    Hit((200003.013, 600000.037, 11.0), 33, 2, 0.0),
]
PROFILE_SETTINGS = dict(step=1, band=0.5, spacing=2.5, width=2)


def profile(station, offsets, heights):
    return Profile(station, np.array(offsets), np.array(heights), np.where(np.isnan(heights), 0, 3))


def test_distance_preserves_order_and_xyz(tmp_path):
    result = distance([hit.xyz for hit in HITS[:2]])
    directory = tmp_path / "한글 측정 내보내기"
    args = dict(mode="distance", hits=HITS[:2], result=result, crs=CRS)
    folder = export_measurement(directory, **args)
    original = {file.name: file.read_bytes() for file in folder.iterdir()}
    assert all(original[name].startswith(b"\xef\xbb\xbf") for name in ("points.csv", "measurement.csv"))
    points = csv_rows(folder / "points.csv")
    assert [p["point_number"] for p in points] == ["103", "1"]
    assert [p["classification"] for p in points] == ["2", "6"]
    assert [float(points[1][key]) for key in ("easting", "northing", "z")] == list(HITS[1].xyz)
    row, = csv_rows(folder / "measurement.csv")
    assert row["mode"] == "distance" and row["crs"] == CRS and row["unit"] == "m"
    assert float(row["slope_length"]) == result.slope_length
    assert float(row["grade_percent"]) == 20 and float(row["azimuth_deg"]) == result.azimuth
    line, = ezdxf.readfile(folder / "measurement.dxf").modelspace().query("LINE")
    assert tuple(line.dxf.start) == HITS[0].xyz and tuple(line.dxf.end) == HITS[1].xyz
    assert export_measurement(directory, **args) != folder
    assert {file.name: file.read_bytes() for file in folder.iterdir()} == original


def test_vertical_undefined_values_are_blank(tmp_path):
    hits = [HITS[0], Hit((*HITS[0].xyz[:2], 12.25), 3, 2, 0.)]
    result = distance([hit.xyz for hit in hits])
    folder = export_measurement(tmp_path, mode="distance", hits=hits, result=result, crs=CRS)
    row, = csv_rows(folder / "measurement.csv")
    assert row["grade_percent"] == row["azimuth_deg"] == ""


@pytest.mark.parametrize("mode", ["area", "volume"])
def test_closed_3d_boundary_and_quantities(tmp_path, mode):
    result = Area(6., 12.) if mode == "area" else Volume(6., 12., 11., .5, 7.25, .5, 4.5, 78)
    folder = export_measurement(tmp_path, mode=mode, hits=HITS, result=result, crs=CRS, ground=mode == "volume")
    row, = csv_rows(folder / "measurement.csv")
    assert float(row["area"]) == 6 and float(row["perimeter"]) == 12
    if mode == "volume":
        assert row["ground_only"] == "yes" and row["setting_step"] == "0.5"
        assert [float(row[k]) for k in ("base_z", "cut", "fill", "net", "covered_area", "coverage", "points")] == [
            11., 7.25, 0.5, 6.75, 4.5, 0.75, 78,
        ]
    boundary, = ezdxf.readfile(folder / "measurement.dxf").modelspace().query("POLYLINE")
    assert boundary.is_closed and boundary.is_3d_polyline
    assert [tuple(v) for v in boundary.points()] == [h.xyz for h in HITS]


@pytest.mark.parametrize("ground, layer, source", [
    (True, "KPG_GROUND", "GROUND CLASS 2"),
    (False, "KPG_SURFACE", "ALL POINTS"),
])
def test_independent_profiles_and_gaps(tmp_path, ground, layer, source):
    results = [
        profile(None, [.2, 1.7, 2.5, 3.2, 4.8], [11, 12, np.nan, 12, 13]),
        profile(2.5, [-1.7, -.5, .5, 1.4], [9, np.nan, np.nan, 10]),
        profile(5., [-1.5, -.5, .5, 1.5], [np.nan] * 4),
    ]
    folder = export_measurement(tmp_path, mode="profile", hits=HITS[:2], result=results,
                                crs=CRS, settings=PROFILE_SETTINGS, ground=ground)
    row, = csv_rows(folder / "measurement.csv")
    assert row["cross_sections"] == "2" and row["ground_only"] == ("yes" if ground else "no")
    assert all(float(row[f"setting_{key}"]) == value for key, value in PROFILE_SETTINGS.items())
    samples = csv_rows(folder / "profiles.csv")
    assert len(samples) == 13 and samples[2]["points"] == "0" and samples[2]["z"] == ""
    for i, e, n in [(0, .12, .16), (5, 1.5 - 1.7 * .8, 2 + 1.7 * .6), (8, 1.5 + 1.4 * .8, 2 - 1.4 * .6)]:
        assert float(samples[i]["easting"]) == pytest.approx(200000.013 + e, abs=1e-8)
        assert float(samples[i]["northing"]) == pytest.approx(600000.037 + n, abs=1e-8)
    assert samples[5]["station"] == "2.5" and samples[5]["offset"] == "-1.7"
    plan = ezdxf.readfile(folder / "measurement.dxf").modelspace()
    first, last = plan.query('LINE[layer=="KPG_SECTION_LINE"]')
    assert tuple(first.dxf.start) == pytest.approx((199999.913, 600003.237, 0), abs=1e-6)
    assert tuple(last.dxf.end) == pytest.approx((200004.613, 600002.837, 0), abs=1e-6)
    drawing = ezdxf.readfile(folder / "profiles.dxf")
    assert {name for name in ("KPG_GROUND", "KPG_SURFACE") if name in drawing.layers} == {layer}
    sections = drawing.modelspace()
    for space in (plan, sections):
        assert any(source in text.dxf.text for text in space.query("TEXT"))
    lines = sections.query(f'POLYLINE[layer=="{layer}"]')
    assert [[v.x for v in line.points()] for line in lines] == [[.2, 1.7], [3.2, 4.8]]
    assert len(sections.query(f'POINT[layer=="{layer}"]')) == 2
    assert any("NO DATA" in text.dxf.text for text in sections.query("TEXT"))


@pytest.mark.parametrize("delta, angle", [((5.1, 0), 270), ((0, 5.1), 0)])
def test_plan_station_labels_follow_cross_sections_without_overlap(tmp_path, delta, angle):
    east, north, z = HITS[0].xyz
    end = Hit((east + delta[0], north + delta[1], z), 1, 2, 0.)
    results = [profile(None, [1.], [z])] + [
        profile(station, [0.], [np.nan]) for station in (0., 5., 5.1)
    ]
    folder = export_measurement(tmp_path, mode="profile", hits=[HITS[0], end], result=results,
                                crs=CRS, settings=dict(PROFILE_SETTINGS, spacing=5.), ground=True)
    plan = ezdxf.readfile(folder / "measurement.dxf").modelspace()
    labels = list(plan.query("TEXT"))
    assert len(labels) == 3 and "GROUND CLASS 2" in labels[0].dxf.text
    assert all(label.dxf.rotation == angle for label in labels)
    boxes = [bbox.extents([label]) for label in labels]
    assert not boxes[0].has_overlap(boxes[1])
    assert not boxes[1].has_overlap(boxes[2])


def test_changed_or_undefined_conditions_are_rejected(tmp_path):
    result = Volume(6., 12., 11., .5, 7.25, .5, 4.5, 78)
    with pytest.raises(InputError, match="기준고"):
        export_measurement(tmp_path, mode="volume", hits=HITS, result=result, crs=CRS,
                           settings={"base_z": 11.1, "step": .5})
    with pytest.raises(InputError, match="좌표계"):
        export_measurement(tmp_path, mode="area", hits=HITS, result=Area(6., 12.), crs="미지정")
    assert not list(tmp_path.iterdir())


def test_partial_export_is_removed(tmp_path, monkeypatch):
    original = tmp_path / "measurement.csv"
    original.write_bytes(b"keep")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(measure_export, "_draw_measurement", fail)
    with pytest.raises(OSError, match="disk full"):
        export_measurement(tmp_path, mode="area", hits=HITS, crs=CRS, result=Area(6., 12.))
    assert list(tmp_path.iterdir()) == [original] and original.read_bytes() == b"keep"
