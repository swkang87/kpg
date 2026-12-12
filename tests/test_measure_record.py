"""기록에는 원본 점 번호와 조건만 남고, 재조회 때 파일과 선택점을 다시 검사한다."""
from concurrent.futures import CancelledError
from threading import Event

import laspy
import numpy as np
import pytest
from pyproj import CRS

from kpg.cloud_index import open_index
from kpg.config import InputError
from kpg.measure_record import Record
from kpg.measure_source import batches


@pytest.fixture(params=["las", "laz"])
def index(tmp_path, request):
    cloud = laspy.create(point_format=7)
    cloud.header.add_crs(CRS.from_epsg(5187))
    cloud.x, cloud.y, cloud.z = [0, 10, 10, 0, 5], [0, 0, 10, 10, 5], [9, 10, 11, 12, 13]
    cloud.classification = [2, 2, 2, 2, 6]
    path = tmp_path / f"기록 검사.{request.param}"
    cloud.write(path)
    return open_index(path, cache_dir=tmp_path / "cache")


def test_exact_number_order_and_auto_base(index):
    m = Record("volume", (3, 0, 1, 2), False, {"base_z": 9, "step": 5}, True)
    raw = m.encode()
    assert raw["numbers"] == [4, 1, 2, 3] and "xyz" not in raw
    m = Record.decode(raw)
    hits = m.read_hits(index)
    assert [p.xyz[2] for p in hits] == [12, 9, 10, 11]
    vol = m.calculate(index, hits)
    assert vol.area == vol.covered_area == 100 and vol.points == 5
    with pytest.raises(InputError, match="번호"):
        m.calculate(index, hits[::-1])
    raw["settings"]["base_z"] = 10
    with pytest.raises(InputError, match="기준고"):
        Record.decode(raw).calculate(index, hits)
    with pytest.raises(InputError, match="범위"):
        Record("distance", (0, 5), False, {}).read_hits(index)


def test_bounds_class_and_invalidation(index):
    values = np.concatenate(list(batches(index, [0, 0], [5, 5])))
    assert set(values[:, 2]) == {9, 13}
    points = list(batches(index, [0, 0], [5, 5], ground=True))
    np.testing.assert_array_equal(points[0], [[0, 0, 9]])
    record = Record("distance", (4, 1), False, {})
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        record.read_hits(index, cancel)
    with pytest.raises(CancelledError):
        list(batches(index, [0, 0], [10, 10], cancel=cancel))
    active = batches(index, [0, 0], [10, 10])
    next(active)
    with index.path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(InputError, match="변경"):
        next(active)
    with pytest.raises(InputError, match="변경"):
        record.read_hits(index)


@pytest.mark.parametrize("change", [
    {"mode": "unknown"}, {"numbers": [0, 3]}, {"numbers": [1, 2, 3]}, {"numbers": [True, 2]},
    {"numbers": [1, 1]}, {"mode": "area"}, {"ground": True}, {"auto_base": True},
    {"settings": {"step": 0.2}}, {"extra": "unexpected"}, {"mode": "profile", "settings": {}},
    {"mode": "volume", "numbers": [1, 2, 3], "settings": {"step": 1, "base_z": float("nan")}},
    {"mode": "volume", "numbers": [1, 2, 3], "settings": {"step": 0, "base_z": 2}},
])
def test_invalid_record(change):
    raw = Record("distance", (0, 1), False, {}).encode()
    with pytest.raises(InputError):
        Record.decode({**raw, **change})


@pytest.mark.parametrize("low, high", [(None, (2, 3)), ((1, 2), (0, 3)), ((1, 1), (np.nan, 3))])
def test_bad_box(index, low, high):
    with pytest.raises(InputError):
        list(batches(index, low, high))
