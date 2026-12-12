"""합성 LAS/LAZ의 모든 원본 행을 공간 색인과 대조한다."""
from concurrent.futures import CancelledError
import json
import os
from threading import Event
from types import SimpleNamespace

import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg import cloud_index as ci
from kpg.config import InputError
from kpg.report import sha256


@pytest.fixture
def cache(tmp_path, monkeypatch):
    folder = tmp_path / "사용자 자료" / "공간 색인"
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(folder))
    return folder


def write_cloud(path, count=23, *, bits=16, epsg=5187):
    """행 순서와 공간 순서가 다른 점군. 같은 위치의 두 점도 번호로 구별한다."""
    rng = np.random.default_rng(817)
    header = laspy.LasHeader(point_format=7 if bits else 6, version="1.4")
    if epsg:
        header.add_crs(CRS.from_epsg(epsg))
    header.scales = np.array([.001, .002, .0001])
    header.offsets = np.array([200000.013, 600000.037, -12.3456])
    cloud = laspy.LasData(header)
    raw = rng.integers(-500000, 500000, (count, 3), dtype=np.int32)
    raw[1] = raw[0]
    cloud.X, cloud.Y, cloud.Z = raw.T
    classes = rng.integers(0, 256, count, dtype=np.uint8)
    classes[:3] = [2, 6, 255]
    cloud.classification = classes
    rgb = None
    if bits:
        values = rng.integers(0, 2**bits, (count, 3), dtype=np.uint16)
        values[0] = [0, 1, 2**bits - 1]
        cloud.red, cloud.green, cloud.blue = values.T
        rgb = (values // (2**(bits - 8))).astype(np.uint8)
    cloud.write(path)
    return raw * cloud.header.scales + cloud.header.offsets, rgb, classes


def assert_rows(batch, source):
    xyz, rgb, classes = source
    assert batch.ids.dtype == np.uint64
    assert batch.xyz.dtype == np.float64
    np.testing.assert_array_equal(batch.xyz, xyz[batch.ids])
    np.testing.assert_array_equal(batch.classification, classes[batch.ids])
    if rgb is None:
        assert batch.rgb is None
    else:
        assert batch.rgb.dtype == np.uint8
        np.testing.assert_array_equal(batch.rgb, rgb[batch.ids])


@pytest.mark.parametrize("suffix,bits", [("LAS", None), ("las", 8), ("laz", 16)])
def test_small_cloud_in_memory_and_on_disk(tmp_path, cache, suffix, bits):
    path = tmp_path / f"작은 점군.{suffix}"
    expected = write_cloud(path, bits=bits, epsg=None)
    memory = ci.open_index(path, memory_limit=23)
    assert memory.folder is None and not cache.exists()
    disk = ci.open_index(path, memory_limit=22)
    assert disk.folder.parent == cache and not disk.reused
    for index in (memory, disk):
        assert index.count == 23 and index.crs == "미지정"
        np.testing.assert_array_equal(index.sizes, [23])
        np.testing.assert_array_equal(index.overview.ids, np.arange(23))
        assert_rows(index.overview, expected)
        page = index.read(0, 100)
        np.testing.assert_array_equal(np.sort(page.ids), np.arange(23))
        assert_rows(page, expected)
        for limit in (0, 1, 22):
            partial = index.read(0, limit)
            np.testing.assert_array_equal(partial.ids, page.ids[:limit])
            assert_rows(partial, expected)
        with pytest.raises(ValueError):
            index.read(0, -1)


def test_legacy_flags_and_color_depth_outside_preview(tmp_path, cache, monkeypatch):
    # LAS 1.2 분류 바이트의 상위 3비트는 분류 번호가 아니다.
    path = tmp_path / "같은 위치.las"
    cloud = laspy.create(point_format=3, file_version="1.2")
    cloud.X = np.full(12, 123, dtype=np.int32)
    classes = np.arange(12, dtype=np.uint8)
    cloud.classification = classes
    cloud.synthetic = cloud.withheld = cloud.key_point = np.ones(12, dtype=np.uint8)
    monkeypatch.setattr(ci, "OVERVIEW", 1)
    omitted = 1 if ci.sample_indices(12, 1)[0] == 0 else 0
    values = np.full(12, 255, dtype=np.uint16)
    values[omitted] = 65535
    cloud.red = values
    cloud.write(path)
    index = ci.open_index(path)
    # 표본에 안 뽑힌 유일한 16비트 값도 표시 색상의 단위에 반영한다.
    np.testing.assert_array_equal(index.overview.rgb, [[0, 0, 0]])
    page = index.read(0)
    np.testing.assert_array_equal(page.classification, classes[page.ids])
    np.testing.assert_array_equal(page.rgb[:, 0], values[page.ids] // 256)
    np.testing.assert_array_equal(index.bounds[0, 0], index.bounds[0, 1])


@pytest.mark.parametrize("suffix", ["las", "laz"])
def test_large_cloud_preserves_every_row_across_pages(tmp_path, cache, suffix):
    # 실제 입력 조각(30만), 표본(45만), 공간 구획(50만) 경계를 모두 넘긴다.
    path = tmp_path / f"큰 합성 점군.{suffix}"
    count = 500_017
    expected = write_cloud(path, count)
    index = ci.open_index(path, memory_limit=count)
    assert index.count == count and index.crs == "EPSG:5187"
    assert index.folder is not None and len(index.sizes) > 1
    assert index.sizes.sum() == count and index.sizes.max() <= ci.PAGE
    assert len(index.overview) == ci.OVERVIEW
    edges = np.linspace(0, count, ci.OVERVIEW + 1, dtype=np.int64)
    ids = index.overview.ids
    assert np.all((edges[:-1] <= ids) & (ids < edges[1:]))
    assert_rows(index.overview, expected)

    all_ids = []
    for i, size in enumerate(index.sizes):
        page = index.read(i)
        assert len(page) == size
        assert_rows(page, expected)
        all_ids.append(page.ids)
        np.testing.assert_array_equal(index.bounds[i], [page.xyz.min(axis=0), page.xyz.max(axis=0)])
        for limit in (ci.BLOCK - 1, ci.BLOCK, ci.BLOCK + 1):
            part = index.read(i, limit)
            np.testing.assert_array_equal(part.ids, page.ids[:limit])
            assert_rows(part, expected)
    np.testing.assert_array_equal(np.sort(np.concatenate(all_ids)), np.arange(count))


def test_reuse_follows_file_content_even_with_same_size_and_time(tmp_path, cache, monkeypatch):
    path = tmp_path / "다시 열기.las"
    write_cloud(path)
    original = sha256(path)
    initial = ci.open_index(path)
    with monkeypatch.context() as patch:
        patch.setattr(ci, "_build", lambda *args: pytest.fail("완성한 색인을 다시 만들었습니다"))
        again = ci.open_index(path)
    assert again.reused and again.folder == initial.folder
    np.testing.assert_array_equal(again.read(0).ids, initial.read(0).ids)
    assert sha256(path) == original

    # 좌표 한 곳만 바꾸고 저장 시각까지 되돌려도 예전 색인을 사용하면 안 된다.
    before = path.stat()
    changed = laspy.read(path)
    changed.X[0] += 10
    changed.write(path)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size
    updated = ci.open_index(path)
    assert not updated.reused and updated.folder != initial.folder
    assert updated.overview.xyz[0, 0] - initial.overview.xyz[0, 0] == pytest.approx(.01)
    with path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(InputError, match="변경"):
        updated.check_source()


@pytest.mark.parametrize("file", ["pages", "checks", "overview", "points", "index.json"])
def test_reject_damaged_cache_at_open(tmp_path, cache, file):
    path = tmp_path / "원본.las"
    write_cloud(path)
    item = ci.open_index(path).folder / file
    data = bytearray(item.read_bytes())
    if file == "index.json":
        meta = json.loads(data)
        meta["source"] = "0" * 64
        item.write_text(json.dumps(meta), encoding="utf-8")
    elif file == "points":
        item.write_bytes(data[:-1])
    else:
        data[-1] ^= 1
        item.write_bytes(data)
    with pytest.raises(InputError, match="손상"):
        ci.open_index(path)


def test_reject_changed_color_depth_metadata(tmp_path, cache):
    path = tmp_path / "색상 정보.las"
    write_cloud(path, bits=8)
    item = ci.open_index(path).folder / "index.json"
    meta = json.loads(item.read_text(encoding="utf-8"))
    assert meta["color_max"] == 255
    # 값의 범위와 자릿수는 정상이지만 그대로 열면 모든 색이 검게 바뀐다.
    meta["color_max"] = 256
    item.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(InputError, match="손상"):
        ci.open_index(path)


def test_crc_for_partial_last_block_in_second_page(tmp_path, cache):
    path = tmp_path / "부분 읽기.las"
    write_cloud(path, ci.PAGE + 7)
    index = ci.open_index(path)
    last = len(index.sizes) - 1
    assert last > 0
    size = int(index.sizes[last])
    prefix = size - size % ci.BLOCK
    assert 0 < prefix < size
    points = index.folder / "points"
    with points.open("r+b") as stream:
        stream.seek(-1, os.SEEK_END)
        byte = stream.read(1)
        stream.seek(-1, os.SEEK_END)
        stream.write(bytes([byte[0] ^ 1]))
    assert len(index.read(last, prefix)) == prefix
    # 마지막 블록의 첫 점만 요청해도 해당 블록 전체의 손상을 발견해야 한다.
    with pytest.raises(InputError, match="손상"):
        index.read(last, prefix + 1)


@pytest.mark.parametrize("phase", ["원본 점군 읽기", "공간 색인 구성"])
def test_cancel_does_not_publish_unfinished_cache(tmp_path, cache, phase):
    path = tmp_path / "중단 시험.laz"
    write_cloud(path)
    original = path.read_bytes()
    cancel = Event()

    def stop(line):
        if phase in line:
            cancel.set()

    with pytest.raises(CancelledError):
        ci.open_index(path, log=stop, cancel=cancel)
    assert not list(cache.iterdir()) and path.read_bytes() == original
    assert not ci.open_index(path).reused


def test_second_window_publishes_same_index_first(tmp_path, cache):
    path = tmp_path / "두 창에서 열기.las"
    write_cloud(path)
    published = []

    def another_window(line):
        if "공간 색인 구성" in line and not published:
            published.append(ci.open_index(path))

    index = ci.open_index(path, log=another_window)
    assert list(cache.iterdir()) == [published[0].folder] == [index.folder]
    np.testing.assert_array_equal(index.read(0).ids, published[0].read(0).ids)


def test_modified_source_stops_publication(tmp_path, cache, monkeypatch):
    path = tmp_path / "변경 감지.las"
    write_cloud(path)
    stamp = ci._stamp(path)

    def changed(line):
        if "공간 색인 구성" in line:
            # Windows에서 읽는 도중인 파일을 실제로 수정하지 않고 크기 변화만 모의한다.
            monkeypatch.setattr(ci, "_stamp", lambda path: (stamp[0] + 1, *stamp[1:]))

    with pytest.raises(InputError, match="변경"):
        ci.open_index(path, log=changed)
    assert not list(cache.iterdir())


def test_disk_full_before_build(tmp_path, cache, monkeypatch):
    path = tmp_path / "용량 부족.las"
    write_cloud(path)
    monkeypatch.setattr(ci.shutil, "disk_usage", lambda root: SimpleNamespace(free=0))
    with pytest.raises(InputError, match="여유 공간"):
        ci.open_index(path)
    assert not list(cache.iterdir())


@pytest.mark.parametrize("epsg", [4326, 4978, 2263, 5773])  # 위경도, 지구중심 직교좌표, 미국 측량 피트, 높이 전용
def test_reject_non_metric_map_coordinates(tmp_path, cache, epsg):
    path = tmp_path / "좌표계 시험.las"
    write_cloud(path, epsg=epsg)
    with pytest.raises(InputError, match="미터"):
        ci.open_index(path)
    assert not cache.exists()


@pytest.mark.parametrize("memory_limit", [0, 100])
def test_empty_and_truncated_source(tmp_path, cache, memory_limit):
    path = tmp_path / "입력 오류.las"
    laspy.create().write(path)
    with pytest.raises(InputError, match="비어"):
        ci.open_index(path, memory_limit=memory_limit)
    write_cloud(path)
    with laspy.open(path) as reader:
        size = reader.header.point_format.size
    path.write_bytes(path.read_bytes()[:-size])
    with pytest.raises(InputError, match="잘렸"):
        ci.open_index(path, memory_limit=memory_limit)
    assert not list(cache.glob("*"))
