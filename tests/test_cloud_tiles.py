"""합성 LAS의 경계, 보조 속성, 점 수와 파일 검증."""
from concurrent.futures import CancelledError
import csv

import laspy
import numpy as np
import pytest
from pyproj import CRS

pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from kpg import cloud_tiles, delivery
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute


def _source(path, *, crs=5187):
    h = laspy.LasHeader(point_format=7, version="1.4")
    h.scales[:] = .001
    h.offsets[:] = [2.07, -1.03, .123]
    if crs:
        h.add_crs(CRS.from_epsg(crs))
    h.add_extra_dim(laspy.ExtraBytesParams(name="rank", type="u4"))
    a = laspy.LasData(h)
    a.x = np.tile([-10.001, -10., -0.001, 0., 0.001, 10.], 502)
    a.y = np.repeat([-10., 0.], len(a.x)//2)
    a.z = np.arange(len(a.x)) / 1000
    a.rank = np.arange(len(a.x))
    a.classification = a.rank % 7
    a.red = a.rank * 7
    a.withheld = a.rank % 2
    a.write(path)
    return path


def run(src, **options):
    return execute("cloud-tiles", src.parent/"작업 결과", inputs={"source": src},
                   options=dict(size=10., chunk=1000, **options))


@pytest.mark.parametrize("encoding", ["las", "laz"])
def test_split_unique_boundaries_and_raw_bytes(tmp_path, encoding):
    src = _source(tmp_path / "테스트 원본.laz")
    before = src.read_bytes()
    original = laspy.read(src)
    folder = run(src, encoding=encoding)
    summary = verify_result(folder)["summary"]
    assert summary["tiles"] == 8 and summary["points"] == len(original.points)
    assert (folder / "tiles.png").stat().st_size > 1000
    ids = []
    with (folder/"tiles.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            part = laspy.read(folder/row["file"])
            assert row["file"].endswith("."+encoding)
            assert part.header.parse_crs().to_epsg() == 5187
            assert int(row["points"]) == len(part.points)
            assert part.points.array.tobytes() == original.points.array[part.rank].tobytes()
            e = np.round(part.x, 3)
            n = np.round(part.y, 3)
            assert (float(row["west"]) <= e).all() and (e < float(row["east"])).all()
            assert (float(row["south"]) <= n).all() and (n < float(row["north"])).all()
            assert (np.diff(part.rank.astype(int)) > 0).all()
            ids.extend(part.rank)
    assert sorted(ids) == list(range(len(original.points)))
    assert before == src.read_bytes()
    (folder/"T9999.laz").write_bytes(b"unregistered")
    assert len(delivery.plan([folder])) == 2
    full = delivery.create([folder], tmp_path, include_data=True)
    assert delivery.verify(full)["count"] == 10
    (folder / ("T0001."+encoding)).write_bytes(b"changed")
    with pytest.raises(InputError, match="성과품"):
        verify_result(folder)


@pytest.mark.parametrize("crs", [None, 4326, 2263])
def test_invalid_crs(tmp_path, crs):
    with pytest.raises(InputError, match="미터"):
        run(_source(tmp_path / "잘못된 좌표계.las", crs=crs))
    assert not list((tmp_path / "작업 결과").iterdir())


def test_cancel_without_partial_files(tmp_path, monkeypatch):
    src = _source(tmp_path / "원본.las")
    class Stop:
        def is_set(self):
            return any((tmp_path / "작업 결과").rglob("T0001.laz"))
    with pytest.raises(CancelledError):
        execute("cloud-tiles", tmp_path/"작업 결과", inputs={"source": src}, options={"size": 10}, cancel=Stop())
    assert not list((tmp_path / "작업 결과").iterdir())
    monkeypatch.setattr(cloud_tiles, "MAX_TILES", 3)
    with pytest.raises(InputError, match="타일 폭"):
        run(src)


def test_reject_truncated_source(tmp_path):
    src = _source(tmp_path/"원본.las")
    with laspy.open(src) as reader:
        length = reader.header.point_format.size
    src.write_bytes(src.read_bytes()[:-length])
    with pytest.raises(InputError):
        run(src)
    assert not list((tmp_path / "작업 결과").iterdir())


def test_not_a_las(tmp_path):
    src = tmp_path/"원본.las"
    src.write_bytes(b"not a LAS")
    with pytest.raises(InputError):
        run(src)
    assert not list((tmp_path / "작업 결과").iterdir())


def test_extra_las_point(tmp_path):
    src = _source(tmp_path / "헤더.las")
    with laspy.open(src) as f:
        count = f.header.point_count
    with src.open("r+b") as stream:
        stream.seek(247)  # LAS 1.4 확장 레코드 수
        stream.write((count-1).to_bytes(8, "little"))
    with pytest.raises(InputError, match="길이"):
        run(src)


def test_decimal_boundaries(tmp_path):
    src = tmp_path / "경계.las"
    a = laspy.create(point_format=7)
    a.header.add_crs(CRS.from_epsg(5187))
    a.x, a.y, a.z = np.array([.3]), np.array([.6]), np.array([1.])
    a.write(src)
    out = execute("cloud-tiles", tmp_path, inputs={"source": src}, options={"size": .1})
    with (out / "tiles.csv").open(encoding="utf-8-sig") as f:
        row = next(csv.DictReader(f))
    assert float(row["west"]) == .3 and float(row["south"]) == .6


def test_underreported_laz_count(tmp_path):
    src = _source(tmp_path / "누락.laz")
    with laspy.open(src) as f:
        count = f.header.point_count
    with src.open("r+b") as stream:
        stream.seek(247)
        stream.write((count-1).to_bytes(8, "little"))
    with pytest.raises(InputError):
        run(src)
