"""합성 LAS·LAZ 원본 번호, 편집 사본과 기록을 서로 독립적으로 대조한다."""
from concurrent.futures import CancelledError
from hashlib import sha256
import json
from threading import Event

import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg import cloud_index
from kpg.config import InputError

pytest.importorskip("scipy")
from kpg import cloud_edit
from kpg.cloud_edit import Editor, Rules


XY = np.array([200000.013, 600000.037])
SMALL = [(0., 0., 0., 1), (1., 0., 0., 2), (0., 1., 0., 1), (1., 1., 0., 2),
         (0., 0., 10., 5), (2., 2., 10., 6)]
ALL = [XY - 1, XY + 3]


def _index(tmp_path, rows=SMALL, *, legacy=False, suffix="las", crs=True):
    header = laspy.LasHeader(point_format=3 if legacy else 7, version="1.2" if legacy else "1.4")
    if crs:
        header.add_crs(CRS.from_epsg(5187))
    header.scales = np.full(3, .001)
    header.offsets = np.r_[XY, 0.]
    header.add_extra_dim(laspy.ExtraBytesParams(name="row_number", type="uint32"))
    las = laspy.LasData(header)
    values = np.array(rows)
    las.x, las.y, las.z = (values[:, :3] + header.offsets).T
    las.classification = values[:, 3].astype(np.uint8)
    row = np.arange(len(rows), dtype=np.uint32)
    las.row_number = row
    las.red = row + 512
    las.green = row + 300
    las.blue = row
    las.intensity = row + 123
    las.gps_time = row * 1.25
    las.synthetic = row % 2
    las.key_point = row % 3 == 0
    las.withheld = row % 4 == 0
    path = tmp_path / f"시험 원본.{suffix}"
    las.write(path)
    return cloud_index.open_index(path, cache_dir=tmp_path / "색인")


def test_plane_selection_uses_original_ids_not_thumbnail(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_index, "OVERVIEW", 1)
    monkeypatch.setattr(cloud_index, "PAGE", 2)
    e = Editor(_index(tmp_path, suffix="laz"))
    assert len(e.index.overview) == 1 and len(e.index.sizes) > 1
    assert e.select("rectangle", [XY + 1, XY]) == 5
    assert list(e.selected) == [0, 1, 2, 3, 4]
    assert e.select("polygon", XY + [(0, 0), (1, 0), (0, 1)]) == 4
    assert list(e.selected) == [0, 1, 2, 4]
    assert e.select("brush", [XY], radius=1.) == 4
    assert e.select("brush", [XY, XY + 1], radius=.5) == 3
    assert list(e.selected) == [0, 3, 4]
    e.hidden = {2, 5}
    assert e.select("rectangle", ALL) == 3
    assert list(e.selected) == [0, 2, 5]
    e.clear()
    assert len(e.selected) == 0 and not e.can_undo


def test_selection_invalid_or_cancelled_is_atomic(tmp_path, monkeypatch):
    e = Editor(_index(tmp_path))
    e.select("brush", [XY + 2])
    for kind, points in [("rectangle", [XY, XY]), ("polygon", XY + [(0, 0), (1, 1), (1, 0), (0, 1)]),
                         ("brush", [(np.nan, 0)]), ("triangle", [XY]), ("rectangle", [])]:
        with pytest.raises(InputError):
            e.select(kind, points)
    with pytest.raises(InputError):
        e.select("brush", [XY], radius=-1)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        e.detect("noise", cancel=cancel)
    cancel.clear()
    original = e.index.read

    def after_read(page):
        cancel.set()
        return original(page)

    monkeypatch.setattr(e.index, "read", after_read)
    with pytest.raises(CancelledError):
        e.select("rectangle", ALL, cancel=cancel)
    assert list(e.selected) == [5]


def test_edits_merge_restore_and_undo_branch(tmp_path):
    e = Editor(_index(tmp_path))
    page = e.index.overview
    assert not e.can_redo and not e.can_undo
    assert e.undo() == e.redo() == e.delete() == 0
    assert e.select("brush", [XY]) == 2
    assert e.reclassify(255) == 2
    assert e.reclassify(255) == 0
    assert e.delete() == 2
    assert e.delete() == e.reclassify(6) == 0
    assert e.deleted_count == 2
    classes, deleted, selected, visible = e.view(page)
    assert list(classes) == [255, 2, 1, 2, 255, 6]
    assert list(np.flatnonzero(deleted)) == [0, 4]
    assert np.array_equal(deleted, selected) and np.array_equal(~visible, deleted)
    assert e.select("rectangle", ALL) == 4
    e.show_deleted = True
    assert e.select("brush", [XY]) == 2
    assert e.restore() == 2 and e.deleted_count == 0
    assert e.undo() == 2 and e.deleted_count == 2
    assert e.undo() == 2 and e.deleted_count == 0
    assert e.undo() == 2 and np.array_equal(e.view(page)[0], page.classification)
    assert e.redo() == 2 and e.redo() == 2
    assert e.deleted_count == 2 and e.can_redo
    assert e.undo() == 2 and e.reclassify(0) == 2
    assert not e.can_redo
    assert list(e.view(page)[0]) == [0, 2, 1, 2, 0, 6]
    assert list(page.classification) == [1, 2, 1, 2, 5, 6]


def _objects(tmp_path):
    y, x = np.mgrid[0:60, 0:80]
    building = (10 <= y) & (y < 20) & (10 <= x) & (x < 20)
    tree = (10 <= y) & (y < 19) & (35 <= x) & (x < 43)
    vehicle = (35 <= y) & (y < 39) & (10 <= x) & (x < 18)
    z = np.where(building, 5, np.where(tree, (y+x) % 2 + 3, np.where(vehicle, 1.5, 0)))
    ground = z == 0
    ground[[0, 0, -1, -1], [0, -1, 0, -1]] = False  # 모서리에는 이웃이 부족하다.
    rows = np.stack((x * .5, y * .5, z, np.ones_like(z)), axis=2).reshape(-1, 4)
    return _index(tmp_path, rows), dict(ground=ground, tree=tree, vehicle=vehicle, building=building)


def test_candidates_require_user_application_and_obey_area_height_and_roughness(tmp_path):
    index, expected = _objects(tmp_path)
    e = Editor(index)
    for kind, mask in expected.items():
        e.clear()
        assert e.detect(kind) == int(mask.sum())
        assert np.array_equal(e.selected, np.flatnonzero(mask))
        assert not e.can_undo and (e.view(index.overview)[0] == 1).all()
    for kind, rules in [("building", Rules(building_area=26)), ("tree", Rules(roughness=1.5)),
                        ("vehicle", Rules(vehicle_low=1.6)), ("vehicle", Rules(vehicle_area_max=7.5))]:
        e.clear()
        assert e.detect(kind, rules) == 0
    # 원래 선택에 포함되지 않은 지면도 높이 추정에 쓰지만 편집 후보는 제한한다.
    assert e.select("rectangle", XY + [(5, 5), (7, 7)]) == 25
    assert e.detect("building") == 25
    assert e.reclassify(6) == 25
    e.hidden = {6}
    e.clear()
    assert e.detect("building") < expected["building"].sum()


def test_noise_uses_3d_neighbors_and_selection_context(tmp_path):
    e = Editor(_index(tmp_path))
    rules = Rules(noise_radius=1.1, min_neighbors=2)
    assert e.select("brush", [XY], radius=.1) == 2
    assert e.detect("noise", rules) == 1 and list(e.selected) == [4]
    e.clear()
    assert e.detect("noise", rules) == 2 and list(e.selected) == [4, 5]
    assert e.delete() == 2
    e.show_deleted = True
    e.clear()
    assert not e.detect("noise", rules)


def test_noise_counts_exact_radius_on_projected_coordinates(tmp_path):
    e = Editor(_index(tmp_path, [(0, 0, 0, 1), (.4, 0, 0, 1), (0, .4, 0, 1)]))
    assert e.select("brush", [XY], radius=.01) == 1
    assert not e.detect("noise", Rules(noise_radius=.4, min_neighbors=2))


def test_single_row_fence_is_not_a_vehicle(tmp_path):
    rows = [(x * .5, y * .5, 1.5 if y == 8 and 4 <= x < 18 else 0., 1)
            for y in range(16) for x in range(24)]
    e = Editor(_index(tmp_path, rows))
    assert not e.detect("vehicle")


@pytest.mark.parametrize("options", [
    {"min_neighbors": 0}, {"min_neighbors": True}, {"min_neighbors": 65}, {"cell": np.nan},
    {"ground_tol": -1}, {"roughness": np.inf}, {"vehicle_high": .5}, {"vehicle_area_max": 2.5},
])
def test_invalid_rules(options):
    with pytest.raises(InputError):
        Rules(**options)


@pytest.mark.parametrize("legacy,source,target", [(True, "las", "laz"), (False, "laz", "las")])
def test_export_preserves_records_and_reproducible_numbers(tmp_path, legacy, source, target, monkeypatch):
    monkeypatch.setattr(cloud_edit, "CHUNK", 2)
    e = Editor(_index(tmp_path, legacy=legacy, suffix=source))
    digest = sha256(e.index.path.read_bytes()).hexdigest()
    assert e.max_class == (31 if legacy else 255)
    e.select("rectangle", ALL)
    for bad in (-1, True, e.max_class + 1):
        with pytest.raises(InputError):
            e.reclassify(bad)
    e.detect("noise", Rules(noise_radius=1.1, min_neighbors=2))
    assert e.reclassify(e.max_class) == 2
    assert e.delete() == 2
    e.show_deleted = True
    e.select("brush", [XY + 2])
    assert e.restore() == 1
    e.reclassify(3)
    e.undo()
    e.hidden = {1, 2}
    path = e.export(tmp_path / "작업 폴더", extension=target)
    assert path.suffix == f".{target}" and path != e.index.path
    assert sha256(e.index.path.read_bytes()).hexdigest() == digest
    raw, result = laspy.read(e.index.path), laspy.read(path)
    assert result.header.parse_crs() == raw.header.parse_crs()
    assert np.array_equal(result.header.offsets, raw.header.offsets)
    assert np.array_equal(result.header.scales, raw.header.scales)
    assert list(result.row_number) == [0, 1, 2, 3, 5]
    raw.classification[5] = e.max_class
    assert np.array_equal(raw.points.array[[0, 1, 2, 3, 5]], result.points.array)
    record = json.loads((path.parent / "edits.json").read_text(encoding="utf-8"))
    assert record["source"]["sha256"] == digest and record["source"]["count"] == 6
    assert record["result"]["sha256"] == sha256(path.read_bytes()).hexdigest()
    assert record["result"]["count"] == 5
    numbers = path.parent / record["numbers"]["name"]
    assert sha256(numbers.read_bytes()).hexdigest() == record["numbers"]["sha256"]
    ops = record["operations"]
    assert [op["operation"] for op in ops] == ["reclassify", "delete", "restore"]
    assert ops[0]["condition"]["selection"]["rules"]["noise_radius"] == 1.1
    assert ops[0]["code"] == e.max_class
    assert [list(np.fromfile(numbers, dtype="<u8", count=op["count"], offset=op["offset_bytes"]))
            for op in ops] == [[5, 6], [5, 6], [6]]
    assert e.export(path.parent.parent, extension=target).parent != path.parent


def test_refuse_unknown_units_stale_source_and_over_limit(tmp_path, monkeypatch):
    with pytest.raises(InputError):
        Editor(_index(tmp_path, crs=False))
    e = Editor(_index(tmp_path))
    e.select("brush", [XY + 2])
    monkeypatch.setattr(cloud_edit, "MAX_POINTS", 3)
    with pytest.raises(InputError):
        e.select("rectangle", ALL)
    assert list(e.selected) == [5]
    e.clear()
    monkeypatch.setattr(cloud_edit, "MAX_POINTS", 10)
    monkeypatch.setattr(cloud_edit, "MAX_CELLS", 4)
    with pytest.raises(InputError):
        e.detect("ground")
    e.select("rectangle", ALL)
    monkeypatch.setattr(cloud_edit, "MAX_HISTORY", 5)
    with pytest.raises(InputError):
        e.delete()
    assert not e.can_undo and not e.deleted_count
    with e.index.path.open("ab") as f:
        f.write(b"changed")
    with pytest.raises(InputError, match="변경"):
        e.reclassify(0)
    with pytest.raises(InputError, match="변경"):
        e.export(tmp_path)


def test_export_failure_cleans_its_run_only(tmp_path, monkeypatch):
    e = Editor(_index(tmp_path))
    root = tmp_path / "사본"
    old = e.export(root)
    e.select("rectangle", ALL)
    e.delete()
    with pytest.raises(InputError):
        e.export(root)
    e.undo()
    cancel = Event()
    write = e._write_record

    def stop(*args):
        cancel.set()
        write(*args)

    monkeypatch.setattr(e, "_write_record", stop)
    with pytest.raises(CancelledError):
        e.export(root, cancel=cancel)
    assert list(root.iterdir()) == [old.parent] and old.is_file()
