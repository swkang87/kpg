"""서로 교차하는 합성 평면과 끊긴 구간으로 토공량 보고서의 범위와 부호를 검산한다."""
from concurrent.futures import CancelledError
import csv
from threading import Event

import numpy as np
from PIL import Image
import pytest

pytest.importorskip("scipy")
openpyxl = pytest.importorskip("openpyxl")

from kpg import delivery, volume_report as report
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from kpg.volume_report_plot import _number, _outline, _sample, TEAL


def test_roundoff_in_displayed_difference():
    assert _number(8.53e-14, signed=True) == _number(-1e-10, signed=True) == "약 0.000"
    assert _number(0, signed=True) == "0.000"
    assert _number(None, signed=True) == "미산정"
    assert _number(-.0006, signed=True) == "-0.001"


def table(path):
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def make_tin(root, name, xy, z):
    path = root/(name+".csv")
    lines = ["id,e_m,n_m,z_m"] + [f"P{i},{x},{y},{z(x, y)}" for i, (x, y) in enumerate(xy)]
    path.write_text("\n".join(lines)+"\n", encoding="utf-8")
    return execute("tin", root/"삼각망", inputs={"source": path}, options={"datum": "=합성"})


def compare(root, xy, z, **options):
    a = make_tin(root, "기존", xy, z)
    b = make_tin(root, "계획", xy, lambda x, y: 10.)
    return execute("volume-methods", root/"산출", inputs={"source": a, "reference": b}, options=options)


def test_totals_differences_cumulative_and_workbook(tmp_path):
    # 높이차가 서쪽 +1.25에서 동쪽 -2.75로 선형 변화한다. TIN은 영점에서 나눈 삼각기둥 두 개다.
    out = compare(tmp_path, [(0, 0), (4, 0), (4, 2), (0, 2)], lambda x, y: 11.25-x, spacing=2., cell=1.)
    assert verify_result(out)["summary"]["preview"] == "methods.png"
    methods = table(out/"methods.csv")
    assert [m["method"] for m in methods] == ["tin", "grid", "section"]
    for row, cut, fill in zip(methods, [1.5625, 1.5, 2.5], [7.5625, 7.5, 8.5], strict=True):
        assert float(row["cut_m3"]) == pytest.approx(cut)
        assert float(row["fill_m3"]) == pytest.approx(fill)
        assert float(row["net_m3"]) == pytest.approx(-6.)
        assert float(row["coverage"]) == 1.
    assert methods[0]["delta_cut_m3"] == ""
    assert float(methods[1]["delta_cut_m3"]) == pytest.approx(-.0625)
    assert float(methods[2]["delta_fill_m3"]) == pytest.approx(.9375)
    one, two = table(out/"intervals.csv")
    assert float(one["section_cumulative_fill_m3"]) == pytest.approx(1.5)
    assert float(two["section_cumulative_fill_m3"]) == pytest.approx(8.5)
    assert float(two["tin_cumulative_net_m3"]) == pytest.approx(-6.)
    assert float(one["check_cut_m3"]) == float(two["check_fill_m3"]) == 0.
    stations = table(out/"stations.csv")
    assert [float(row["distance_m"]) for row in stations] == [0., 2., 4.]
    assert [float(row["fill_m2"]) for row in stations] == [0., 1.5, 5.5]

    book = openpyxl.load_workbook(out/"volumes.xlsx")
    assert book["방법별 총괄"]["F2"].value == pytest.approx(1.5625)
    assert book["평균단면법"]["I3"].value == pytest.approx(8.5)
    assert book["평균단면법"]["X2"].value == "=(R2+S2)*C2/2-E2"
    assert book["평균단면법"]["Y3"].value == "=(T3+U3)*C3/2-F3"
    assert book["격자법"].freeze_panes == "D2"
    assert book["격자법"].auto_filter.ref.endswith("3")
    condition = dict((a.value, b) for a, b in list(book["산출 조건"].rows)[1:])
    assert condition["공통 표고 기준"].value == "=합성"
    assert condition["공통 표고 기준"].data_type == "s"
    assert condition["진행 방향"].value == "서쪽에서 동쪽으로 (E)"
    assert condition["기존 최대 변 길이 (m)"].value == 10.
    assert all(abs(row[4].value) < 1e-9 for row in list(book["구간 검산"].rows)[1:])
    assert book["구간 검산"]["F3"].value == "=SUM('삼각망법'!E2:E3)-C3"
    book.close()
    for name in ("volume_map.png", "methods.png"):
        with Image.open(out/name) as image:
            assert image.size == (1400, 1100)
            image.verify()
    expected = {"volume_map.png", "methods.png", "methods.csv", "intervals.csv", "stations.csv", "volumes.xlsx"}
    assert {p.split("/")[-1] for p in delivery.plan([out])} == expected


def test_unavailable_not_zero(tmp_path):
    # 빗변에 도달하면 폭이 0이다. 칸 전체가 들어가지 않고 구간 전체를 지나는 유효 폭도 없다.
    out = compare(tmp_path, [(0, 0), (2, 0), (0, 2)], lambda x, y: 10., axis="y", spacing=2., cell=2.)
    tin, grid, section = table(out/"methods.csv")
    assert float(tin["cut_m3"]) == 0. and float(tin["net_m3"]) == 0.
    for row in (grid, section):
        assert float(row["area_m2"]) == 0. and float(row["missing_m2"]) == 2.
        assert not row["cut_m3"] and not row["net_m3"] and not row["delta_cut_m3"]
    interval, = table(out/"intervals.csv")
    assert not interval["check_cut_m3"] and not interval["section_cumulative_net_m3"]
    book = openpyxl.load_workbook(out/"volumes.xlsx")
    assert book["삼각망법"]["E2"].value == 0 and book["격자법"]["E2"].value is None
    assert book["구간 검산"]["F7"].value is None
    book.close()


def test_matched_area_and_gap(tmp_path):
    out = compare(tmp_path, [(0, 0), (3, 0), (0, 3)], lambda x, y: 11., spacing=1., cell=1.)
    tin, grid, section = table(out/"methods.csv")
    assert float(tin["cut_m3"]) == 4.5
    for row in (grid, section):
        assert float(row["area_m2"]) == float(row["cut_m3"]) == float(row["tin_cut_m3"]) == 3.
        assert float(row["delta_cut_m3"]) == 0.
        assert float(row["coverage"]) == pytest.approx(2/3)
    first, second, last = table(out/"intervals.csv")
    assert float(first["start_cut_m2"]) == 2.
    assert float(table(out/"stations.csv")[0]["cut_m2"]) == 3.
    assert float(second["grid_cumulative_cut_m3"]) == 3.
    assert not last["grid_cut_m3"] and not last["grid_cumulative_cut_m3"]
    assert float(last["tin_cumulative_cut_m3"]) == 4.5


def test_grid_north_and_east_short_cells_not_stretched():
    values = np.array([[4., 5., 6.], [1., 2., 3.]])
    expected = np.repeat(np.repeat(values, [2, 10], axis=0), [10, 10, 2], axis=1)
    np.testing.assert_equal(_sample(values, 2.2, 1.2, 1., 22, 12), expected)


@pytest.mark.parametrize("axis", ["x", "y"])
def test_domain_outline_preserves_holes_and_axis(axis):
    from PIL import ImageColor, ImageDraw
    from shapely.geometry import Polygon
    from types import SimpleNamespace

    image = Image.new("RGB", (110, 60), "white")
    points = [(0, 0), (10, 0), (10, 5), (0, 5)]
    hole = [(2, 1), (3, 1), (3, 2), (2, 2)]
    if axis == "y":
        points, hole = [p[::-1] for p in points], [p[::-1] for p in hole]
    _outline(SimpleNamespace(draw=ImageDraw.Draw(image)), Polygon(points, [hole]), axis, 0, 0, 100, 50, None)
    assert image.getpixel((20, 35)) == ImageColor.getrgb(TEAL)
    assert image.getpixel((20, 15)) == (255, 255, 255)


def test_cancel_before_writes(tmp_path):
    stopped = Event()
    stopped.set()
    with pytest.raises(CancelledError):
        report.publish(tmp_path, {}, [], [], None, stopped)
    assert not list(tmp_path.iterdir())
