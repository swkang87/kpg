"""공간 색인 재사용과 조작용 표본이 원본 검색·표시 결과에 영향을 주지 않는지 확인한다."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import numpy as np
import pytest

from kpg import cloud_index as ci
from kpg.cloud_query import Camera, nearest, pick, visible
from kpg.config import InputError
from tools.cloud_benchmark import generate


@pytest.fixture
def index(tmp_path):
    source = tmp_path / "시험 격자.las"
    generate(source, 320)
    return ci.open_index(source, cache_dir=tmp_path / "색인")


def camera(scale):
    return Camera([200016.013, 600016.037, 10], np.diag([1, -1, 1]), (100, 100), scale, 200, 200)


def test_expansion_never_reads_the_same_block_twice(index, monkeypatch):
    calls = []
    blocks = index._blocks

    def record(stream, page, start, end):
        calls.append((stream, page, start, end))
        return blocks(stream, page, start, end)

    monkeypatch.setattr(index, "_blocks", record)
    first = visible(index, camera(10), 8000)
    assert first.scanned == 24000
    assert len({s for s, *_ in calls}) == 1 and calls[0][0].closed
    requested = [(page, i) for _, page, begin, end in calls for i in range(begin, end)]
    assert len(requested) == len(set(requested))
    calls.clear()
    again = visible(index, camera(10), 8000)
    assert not calls
    np.testing.assert_array_equal(first.points.ids, again.points.ids)
    np.testing.assert_array_equal(first.points.xyz, index.overview.xyz[again.points.ids])


def test_cached_data_cannot_mask_damage_or_changes(index):
    visible(index, camera(3), 4000)
    with (index.folder / "points").open("r+b") as stream:
        value = stream.read(1)
        stream.seek(0)
        stream.write(bytes([value[0] ^ 1]))
    with pytest.raises(InputError, match="손상"):
        visible(index, camera(3), 4000)
    with index.path.open("ab") as stream:
        stream.write(b"change")
    with pytest.raises(InputError, match="변경"):
        nearest(index, 200016.013, 600016.037, 1)


def test_concurrent_range_cache_eviction_and_ownership(index, monkeypatch):
    monkeypatch.setattr(ci, "QUERY_CACHE_BYTES", ci.RECORD.itemsize * ci.BLOCK * 3)
    original = index.read(0)

    def work(start):
        with index.query_reader() as read:
            page = read(0, start, start + 300)
        assert np.array_equal(page.xyz, original.xyz[start:start+300])
        page.xyz[:] = 0
        page.ids[:] = 0

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(work, [0, 440, 0, 7000, 300, 7000] * 3))
    assert index._recent_bytes <= ci.QUERY_CACHE_BYTES
    assert index._recent_bytes == sum(len(value[2]) for value in index._recent.values())
    assert pick(index, camera(40), 100, 100).id == 160 * 321


def test_sparse_result_releases_the_large_backing_buffer(index):
    result = visible(index, camera(1000), 50000)
    assert 0 < len(result.points) < 20
    for field in (result.points.xyz, result.points.rgb, result.points.classification, result.points.ids):
        assert field.flags.owndata


def test_drag_sample_reused_until_idle_and_selection_uses_original(index, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from kpg import cloud_view as cv

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    view = cv.CloudView()
    view.resize(500, 400)
    view.set_cloud(cv.Cloud(index.count, index.overview.xyz, index.crs, index.overview.rgb, index))
    view.show()
    app.processEvents()
    full = view.rendered_count
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(150, 100))
    QTest.mouseMove(view, QPoint(162, 110))
    assert view.rendered_count == cv.MOTION_POINTS < full
    xyz = view._preview[2]
    QTest.mouseMove(view, QPoint(164, 115))
    assert view._preview[2] is xyz and view.display_mode == "이동 표본"
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(164, 115))
    included = set(ci.sample_indices(full, cv.MOTION_POINTS))
    omitted = next(i for i in range(full) if i not in included)
    screen = view.camera().project([index.overview.xyz[omitted]])[0]
    view.select_point(*screen[:2])
    end = monotonic() + 5
    while view.pending and monotonic() < end:
        app.processEvents()
        sleep(.005)
    assert view.rendered_count == full and view.hit.id == omitted
    view.close()
