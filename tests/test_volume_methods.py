"""서로 다른 삼각분할의 해석해, 독립 중점 적분 및 공통 적용 범위 검산."""
from concurrent.futures import CancelledError
import json
from math import fsum
from threading import Event

import numpy as np
import pytest

pytest.importorskip("openpyxl")
pytest.importorskip("scipy")
from scipy.interpolate import LinearNDInterpolator
from shapely.geometry import Polygon

from conftest import csv_rows
from kpg import evidence, field_tasks, volume_methods as vm
from kpg.config import InputError
from kpg.report import sha256, write_csv


def square(x1=0., y1=0., x2=2., y2=2.):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def tin(root, name, points, heights, *, lines=None, **options):
    nodes = root / (name + ".csv")
    if callable(heights):
        heights = [heights(x, y) for x, y in points]
    elif np.isscalar(heights):
        heights = [heights] * len(points)
    write_csv(nodes, ("id", "e_m", "n_m", "z_m"),
              (dict(id=f"P{i}", e_m=x, n_m=y, z_m=z)
               for i, ((x, y), z) in enumerate(zip(points, heights, strict=True))))
    inputs = dict(source=nodes)
    if lines:
        plan = root / (name+".json")
        plan.write_text(json.dumps(dict(breaklines=[[f"P{i}" for i in seq] for seq in lines])), encoding="utf-8")
        inputs["plan"] = plan
    return field_tasks.execute("tin", root, inputs=inputs,
                               options={"datum": "합성 기준", "max_edge": 100., "max_slope": 90., **options})


def run(root, a, b, **options):
    out = field_tasks.execute("volume-methods", root / "산출 결과", inputs=dict(source=a, reference=b),
                              options={"cell": 1., "spacing": 1., **options})
    return out, evidence.verify_result(out)["summary"]


def calculate(a, b, axis="x", spacing=1., cell=1.):
    first = vm.geom.Surface.read(a)
    second = vm.geom.Surface.read(b)
    return vm._calculate(first, second, axis, spacing, cell, cancel=None)


@pytest.fixture
def plane(tmp_path):
    # 높이차 x+y-1. 성토는 밑변과 높이가 1인 삼각형 위의 삼각뿔이다.
    return (tin(tmp_path, "기존", square(), lambda x, y: 10+x+y, lines=[[0, 2]]),
            tin(tmp_path, "계획", square(), 11., lines=[[1, 3]]))


def test_zero_contour_exact_mixed_diagonals_grid_and_sections(plane, tmp_path):
    a, b = plane
    # 배포된 TIN 결과만 있는 상황을 재현한다. 원래 절점 파일에 의존하지 않는다.
    for src in tmp_path.glob("*.csv"):
        src.unlink()
    out, s = run(tmp_path, a, b)
    assert s["source_sha256"] == sha256(a / "task.json")
    assert s["reference_sha256"] == sha256(b / "task.json")
    assert s["common_area"] == s["grid_area"] == s["section_area"] == 4
    assert (s["tin_cut"], s["tin_fill"], s["tin_net"]) == pytest.approx((25/6, 1/6, 4))
    assert (s["grid_cut"], s["grid_fill"], s["grid_net"]) == pytest.approx((4., 0., 4.))
    assert (s["section_cut"], s["section_fill"], s["section_net"]) == pytest.approx((4.25, .25, 4.))
    for key in ("grid", "section"):
        assert s[key+"_tin_cut"] == pytest.approx(25/6)
        assert s[key+"_tin_fill"] == pytest.approx(1/6)
    assert not s["warnings"]
    rows = csv_rows(out / "intervals.csv")
    assert len(rows) == 2
    assert float(rows[0]["tin_fill_m3"]) == pytest.approx(1/6)
    assert float(rows[0]["section_cut_m3"]) == pytest.approx(1.25)
    assert float(rows[1]["tin_fill_m3"]) == 0
    cross = csv_rows(out / "stations.csv")
    assert [float(r["cut_m2"]) for r in cross] == pytest.approx([.5, 2., 4.])
    assert [float(r["fill_m2"]) for r in cross] == pytest.approx([.5, 0, 0])


def test_opposite_crease_lines_in_nonplanar_surfaces(tmp_path):
    # AC에서는 기존 높이가 2, BD에서는 계획 높이가 2다.
    # 양 대각선의 교점에서 높이차 0. 각 사분면의 양·음 삼각뿔은 각각 1/3 m³.
    a = tin(tmp_path, "a", square(), [2, 0, 2, 0], lines=[[0, 2]])
    b = tin(tmp_path, "b", square(), [0, 2, 0, 2], lines=[[1, 3]])
    for axis in ("x", "y"):
        s, rows, _, grid, _ = calculate(a, b, axis, spacing=.75)
        assert (s["tin_cut"], s["tin_fill"], s["tin_net"]) == pytest.approx((4/3, 4/3, 0.))
        assert [i["length_m"] for i in rows] == [.75, .75, .5]
        np.testing.assert_allclose(grid, [[-1, 1], [1, -1]])
        for m in ("tin", "grid", "section"):
            assert fsum(row[m+"_net"] for row in rows) == pytest.approx(s[m+"_net"])


def test_axis_orientation_at_utm_scale_and_fractional_final_cells(tmp_path):
    x0, y0 = 500000., 630000.
    xy = square(x0, y0, x0+2.25, y0+1.5)
    a = tin(tmp_path, "원본", xy, lambda x, y: 30 + 2*(x-x0)+(y-y0))
    b = tin(tmp_path, "이후", xy, 30.)
    for axis, distances in (("x", [0., 1.2, 2.25]), ("y", [0., 1.2, 1.5])):
        s, rows, sections, grid, _ = calculate(a, b, axis, spacing=1.2, cell=1)
        np.testing.assert_allclose(grid, [[2.25, 4.25, 5.5], [1.5, 3.5, 4.75]])
        assert (s["width"], s["height"]) == (3, 2)
        assert (s["west"], s["east"], s["south"], s["north"]) == (x0, x0+2.25, y0, y0+1.5)
        assert [row["distance_m"] for row in sections] == pytest.approx(distances)
        assert [row["coordinate_m"] for row in sections] == pytest.approx(
            [(x0 if axis == "x" else y0)+x for x in distances])
        for m in ("tin", "grid", "section"):
            assert s[m+"_cut"] == pytest.approx(2.25*1.5*3.)
            assert s[m+"_fill"] == 0
        if axis == "x":
            # 첫 구간에 둘째 격자의 면적 20%가 들어간다.
            assert rows[0]["grid_cut"] == pytest.approx(1.5*(1.75+.2*3.75))
            assert rows[0]["grid_tin_cut"] == pytest.approx(1.5*1.2*(1.2+.75))


def test_unequal_extent_triangular_coverage_and_like_for_like_volumes(tmp_path):
    a = tin(tmp_path, "기존", square(0, 0, 5, 4), lambda x, y: x+2)
    b = tin(tmp_path, "이후", [(0, 0), (4, 0), (0, 4)], 0.)
    out, s = run(tmp_path, a, b, spacing=2.)
    assert s["warnings"] and s["source_area"] == 20 and s["source_missing"] == 12
    assert (s["common_area"], s["grid_area"], s["section_area"]) == (8., 6., 4.)
    assert s["tin_cut"] == pytest.approx(80/3)
    assert s["grid_cut"] == s["grid_tin_cut"] == 19
    assert s["section_cut"] == s["section_tin_cut"] == 12
    assert s["grid_missing"] == 2 and s["section_missing"] == 4
    rows = csv_rows(out / "intervals.csv")
    assert float(rows[0]["valid_width_m"]) == 2
    assert rows[1]["section_cut_m3"] == "" and rows[1]["section_tin_cut_m3"] == ""
    assert rows[1]["section_fill_m3"] == ""
    assert float(rows[1]["tin_fill_m3"]) == 0.
    stations = csv_rows(out / "stations.csv")
    assert [float(r["width_m"]) for r in stations] == [4., 2., 0.]
    assert stations[-1]["cut_m2"] == ""
    # 간격이 영역보다 크면 삼각망만 물량이 있고 나머지는 미산정이다.
    _, sparse = run(tmp_path, a, b, spacing=8, cell=8)
    assert sparse["grid_cut"] is sparse["section_net"] is None
    assert sparse["grid_tin_net"] is sparse["section_tin_net"] is None


def test_disconnected_gap_is_not_bridged_by_end_sections(tmp_path):
    points = [(x, y) for x in (0, 1, 3, 4) for y in (0, 1)]
    a = tin(tmp_path, "기존", points, 4, max_edge=1.5)
    b = tin(tmp_path, "계획", square(0, 0, 4, 1), 5)
    s, _, sections, grid, _ = calculate(a, b, spacing=4., cell=1.)
    assert [r["width_m"] for r in sections] == [1., 1.]
    assert s["source_excluded"] > 0 and s["warnings"]
    assert s["tin_fill"] == s["grid_fill"] == 2. and s["tin_net"] == -2.
    assert s["section_area"] == 0 and s["section_fill"] is None
    np.testing.assert_equal(grid, [[-1, np.nan, np.nan, -1]])
    s, rows, _, _, _ = calculate(a, b, spacing=1.)
    assert [r["tin_cut"] for r in rows] == [0., None, None, 0.]
    assert [r["section_fill"] for r in rows] == [1., None, None, 1.]
    assert s["section_area"] == 2.


def test_independent_integral_and_dense_sampling_of_random_terrains(tmp_path):
    rng = np.random.default_rng(27)
    folders, surfaces, integrals = [], [], []
    for k in ("before", "after"):
        points = np.r_[np.asarray(square()), rng.uniform(.02, 1.98, (14, 2))]
        z = rng.uniform(-2, 2, len(points))
        path = tin(tmp_path, k, points, z)
        folders.append(path)
        interp = LinearNDInterpolator(points, z)
        surfaces.append(interp)
        integrals.append(fsum(Polygon(points[f]).area * z[f].mean() for f in interp.tri.simplices))
    s, _, _, _, _ = calculate(*folders, spacing=.35, cell=.29)
    assert s["tin_net"] == pytest.approx(integrals[0]-integrals[1], abs=1e-11)
    # 별도 SciPy 보간기로 촘촘한 중점 구적을 수행해 절·성토를 독립 대조한다.
    x = (np.arange(500)+.5)*2/500
    a, b = np.meshgrid(x, x)
    diff = surfaces[0](a, b)-surfaces[1](a, b)
    assert s["tin_cut"] == pytest.approx(np.maximum(diff, 0).mean()*4, abs=.0005)
    assert s["tin_fill"] == pytest.approx(np.maximum(-diff, 0).mean()*4, abs=.0005)
    rev = calculate(*reversed(folders), axis="y", spacing=.66)[0]
    assert rev["tin_cut"] == pytest.approx(s["tin_fill"])
    assert rev["tin_fill"] == pytest.approx(s["tin_cut"])


def test_identical_surfaces_and_decimal_utm_interval(tmp_path):
    points = square(500000., 600000., 500000.3, 600000.4)
    a, b = (tin(tmp_path, name, points, 5.) for name in ("동일1", "동일2"))
    s, rows, _, grid, _ = calculate(a, b, spacing=.1, cell=.1)
    assert len(rows) == 3 and grid.shape == (4, 3)
    assert s["tin_area"] == pytest.approx(.12)
    assert all(s[key+"_net"] == 0 for key in ("tin", "grid", "section"))


@pytest.mark.parametrize("options", [
    dict(axis="n"), dict(cell=0), dict(cell=False), dict(spacing=float("nan")),
    dict(spacing=.0001), dict(cell=float("inf")),
])
def test_bad_options_before_loading(tmp_path, options):
    with pytest.raises(InputError):
        vm.build(tmp_path / "a", tmp_path, reference=tmp_path / "b", **options)


def test_limits_and_non_overlap_or_mismatched_crs_and_datum(tmp_path):
    a = tin(tmp_path, "a", square(0, 0, 15, 2), 0)
    for i, (points, options, msg) in enumerate((
        (square(), {"epsg": 5186}, "좌표계"), (square(), {"datum": "다른 기준"}, "표고 기준"),
        (square(15, 0, 16, 2), {}, "겹치지"), (square(16, 3, 17, 4), {}, "겹치지"),
    )):
        b = tin(tmp_path, f"b{i}", points, 1., **options)
        with pytest.raises(InputError, match=msg):
            calculate(a, b)
    b = tin(tmp_path, "c", square(0, 0, 15, 2), 0)
    with pytest.raises(InputError, match="단면"):
        calculate(a, b, spacing=.001)
    with pytest.raises(InputError, match="100만"):
        calculate(a, b, cell=.002)
    with pytest.raises(InputError, match="서로 다른"):
        run(tmp_path, a, a)


def test_tampered_inputs_and_cancellation_leave_no_results(plane, tmp_path, monkeypatch):
    from kpg import volume_report
    a, b = plane
    cancel = Event()
    output = tmp_path / "시험"

    def invoke():
        return field_tasks.execute("volume-methods", output, inputs=dict(source=a, reference=b),
                                   options={}, cancel=cancel)

    monkeypatch.setattr(volume_report, "publish", lambda *args, **kwargs: cancel.set())
    with pytest.raises(CancelledError):
        invoke()
    assert not list(output.iterdir())
    cancel.clear()

    def change(*args, **kwargs):
        (a / "faces.csv").write_text("바뀐 표", encoding="utf-8")

    monkeypatch.setattr(volume_report, "publish", change)
    with pytest.raises(InputError, match="성과품"):
        invoke()
    assert not list(output.iterdir())
    with pytest.raises(InputError, match="성과품"):
        invoke()


def test_resealed_false_area_still_fails_numeric_validation(plane):
    a, _ = plane
    record = evidence.verify_result(a)
    record.pop("record_sha256")
    record["summary"]["area_m2"] = 10.
    record["record_sha256"] = evidence.fingerprint(record)
    (a / "task.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(InputError, match="수평 면적"):
        vm.geom.Surface.read(a)
