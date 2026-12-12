"""승인 전 원본 보호와 자동 분류 근거, 미산정, 수동 정정과 승인표 재대조."""
from concurrent.futures import CancelledError
import json
from threading import Event

import laspy
import numpy as np
from PIL import Image
from pyproj import CRS
import pytest

pytest.importorskip("scipy")
from conftest import csv_rows
from kpg import cloud_classify, cloud_index
from kpg.cloud_edit import Editor, Rules
from kpg.config import InputError
from kpg.report import sha256, write_csv


def scene(path, *, fmt=7, color=True, fixed=True):
    h = laspy.LasHeader(version="1.2" if fmt == 3 else "1.4", point_format=fmt)
    h.scales = np.full(3, .001)
    h.offsets = np.array([200000., 600000., 20.])
    h.add_crs(CRS.from_epsg(5187))
    cloud = laspy.LasData(h)
    y, x = np.indices((60, 80)).reshape(2, -1)
    roof = (x >= 10) & (x < 20) & (y >= 10) & (y < 20)
    trees = (x >= 35) & (x < 43) & (y >= 10) & (y < 18)
    car = (x >= 10) & (x < 18) & (y >= 35) & (y < 39)
    z = np.where(roof, 5, np.where(trees, 3+(x+y)%2, np.where(car, 1.5, 0.)))
    cloud.x, cloud.y, cloud.z = x*.5+200000, y*.5+600000, z+20
    cloud.classification = np.ones(len(x), np.uint8)
    if fixed:
        cloud.classification[100] = 11
        cloud.withheld[101] = True
    if color:
        cloud.red = np.full(len(x), 90*257)
        cloud.green = np.where(trees, 165*257, 90*257)
        cloud.blue = np.full(len(x), 90*257)
        cloud.green[102] = 220*257  # 0 m 녹색 바닥은 식생/지면으로 단정하지 않는다.
    cloud.write(path)
    return path


def make_editor(tmp_path, **options):
    path = scene(tmp_path / "한글 원본.laz", **options)
    return Editor(cloud_index.open_index(path, cache_dir=tmp_path / "색인"))


def test_distinct_groups_hold_color_withheld_and_no_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_index, "OVERVIEW", 12)
    monkeypatch.setattr(cloud_index, "PAGE", 300)
    e = make_editor(tmp_path)
    digest = sha256(e.index.path)
    r = e.propose()
    assert not e.can_undo and not len(e.selected)
    assert r.counts() == dict(ground=4800-100-64-32-7, building=100, tree=64, vehicle=32, wire=0)
    assert r.codes[100] == r.codes[101] == 255 and r.codes[102] == 0
    assert np.count_nonzero(r.codes == 0) == 5
    assert r.select("building") == 100
    assert e.reclassify(6) == 100
    assert r.select("building") == 0
    assert r.select("vehicle", region=("rectangle", [(200005, 600017.5), (200006, 600018)], .5)) == 6
    assert e.reclassify(11) == 6  # 수동 정정
    assert e.undo() == e.redo() == 6
    assert r.select("tree") == 64 and e.reclassify(5) == 64
    out = e.export(tmp_path)
    assert sha256(e.index.path) == digest
    data = laspy.read(out)
    assert np.count_nonzero(data.classification == 11) == 7
    assert np.count_nonzero(data.classification == 6) == 100
    assert list(data.classification[100:103]) == [11, 1, 1]
    operations = json.loads((out.parent / "edits.json").read_text(encoding="utf-8"))["operations"]
    assert operations[1]["condition"]["selection"]["candidate"] == "vehicle"
    assert operations[1]["condition"]["selection"]["region"]["kind"] == "rectangle"
    assert operations[1]["condition"]["selection"]["settings"]["green"] == .08


def test_user_work_region_hidden_delete_restore_and_stale_review(tmp_path):
    e = make_editor(tmp_path)
    center = (200005., 600005.)
    e.select("brush", [center], radius=.1)
    assert e.reclassify(0) == 1
    e.select("brush", [(200005.5, 600005.)], radius=.1)
    assert e.delete() == 1 and e.restore() == 1
    e.select("brush", [(200006., 600005.)], radius=.1)
    assert e.delete() == 1
    e.show_deleted = True
    assert e.select("rectangle", [center, (200007., 600007.)]) == 25
    before = e.selected.copy()
    review = e.propose()
    assert np.array_equal(before, e.selected)
    assert len(review.ids) == 24
    assert review.select("building") == 22
    assert e.reclassify(6) == 22
    assert e.undo() == 22 and e.undo() == 1
    with pytest.raises(InputError, match="이력"):
        review.select("ground")
    e.clear()
    review = e.propose()
    e.hidden = {1}
    with pytest.raises(InputError, match="표시"):
        review.select("ground")
    assert e.propose().counts()["ground"] == 0


def test_no_rgb_and_conflicting_rules_hold(tmp_path):
    e = make_editor(tmp_path, fmt=6, color=False)
    r = e.propose()
    assert np.isnan(r.dominance).all() and r.counts()["tree"] == 64
    assert r.counts()["vehicle"] == 32
    r = e.propose(Rules(building_height=1.2, building_area=6))
    assert r.counts()["vehicle"] == 0 and r.counts()["building"] == 100
    with pytest.raises(InputError):
        e.propose(green=np.nan)
    with pytest.raises(InputError):
        e.propose(Rules(ground_tol=.7, vehicle_low=.6))
    e.select("rectangle", [(0., 0.), (1., 1.)])
    with pytest.raises(InputError, match="선택"):
        e.propose()


def test_stopped_or_changed_source_keeps_earlier_selection(tmp_path):
    e = make_editor(tmp_path)
    e.select("brush", [(200005., 600005.)])
    old = e.selected.copy()
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        e.propose(cancel=cancel)
    review = e.propose()
    with e.index.path.open("ab") as stream:
        stream.write(b"bad")
    with pytest.raises(InputError, match="변경"):
        review.select("ground")
    assert np.array_equal(e.selected, old) and not e.can_undo


def run(source, dest, **options):
    dest.mkdir()
    return cloud_classify.build(source, dest, **options)


def approve(folder, path, **values):
    rows = csv_rows(folder / "candidate_counts.csv")
    for row in rows:
        row["apply_code"] = values.get(row["kind"], "")
    write_csv(path, tuple(rows[0]), rows)
    return path


def test_review_roundtrip_and_invalidated_options(tmp_path):
    source = scene(tmp_path / "측량 원본.las")
    before = sha256(source)
    folder = tmp_path / "판독"
    stats = run(source, folder)
    rows = csv_rows(folder / "candidates.csv")
    assert len(rows) == stats["candidates"] and not (folder / "edited.laz").exists()
    assert stats["points"] == stats["held"] + stats["protected"] + stats["candidates"]
    assert stats["protected"] == 2 and stats["held"] == 5
    assert stats["applied"] == 0
    assert not {101, 102, 103} & {int(row["point_number"]) for row in rows}
    with Image.open(folder / stats["preview"]) as image:
        assert image.width > 1000 and image.height > 700
    review = approve(folder, tmp_path / "재검토.csv", ground=2, building=6, vehicle=11)
    dest = tmp_path / "사본"
    applied = run(source, dest, review=review)
    assert sha256(source) == before
    assert applied["applied"] == stats["candidates"] - 64
    assert applied["proposal_sha256"] == stats["proposal_sha256"]
    assert (dest / "point_numbers.bin").exists() and (dest / "approved.csv").exists()
    edited = laspy.read(dest / "edited.laz")
    np.testing.assert_array_equal(edited.xyz, laspy.read(source).xyz)
    assert np.count_nonzero(edited.classification == 6) == 100
    assert np.count_nonzero(edited.classification == 11) == 33
    assert np.count_nonzero(edited.classification == 5) == 0
    with pytest.raises(InputError, match="승인표"):
        run(source, tmp_path / "다른 설정", green=.15, review=review)
    with pytest.raises(InputError, match="승인표"):
        run(scene(tmp_path / "변경.las", fixed=False), tmp_path / "다른 원본", review=review)


@pytest.mark.parametrize("options", [{}, {"protected": 64}, {"held": 2}, {"ground": "=4"}, {"vehicle": 64}])
def test_invalid_approval_never_changes_original(tmp_path, options):
    path = scene(tmp_path / "구형.las", fmt=3)
    before = sha256(path)
    run(path, tmp_path / "분석")
    review = approve(tmp_path / "분석", tmp_path / "승인표.csv", **options)
    out = tmp_path / "결과"
    with pytest.raises(InputError):
        run(path, out, review=review)
    assert sha256(path) == before and not list(out.iterdir())


def test_command_approval_settings_and_verified_delivery(tmp_path):
    from kpg.__main__ import main
    from kpg import delivery
    from kpg.evidence import verify_result
    source = scene(tmp_path / "원본.laz")
    base = ["cloud-classify", "--source", str(source)]
    assert main([*base, "--output", str(tmp_path / "분석"), "--green", ".25"]) == 0
    folder, = (tmp_path / "분석").iterdir()
    assert verify_result(folder)["summary"]["candidates"] == 4793
    review = approve(folder, tmp_path / "표.csv", ground=2, vehicle=64)
    assert main([*base, "--output", str(tmp_path / "사본"), "--review", str(review),
                 "--preset", str(folder / "settings.json")]) == 0
    out, = (tmp_path / "사본").iterdir()
    s = verify_result(out)["summary"]
    assert s["applied"] == 4597+32
    assert s["settings"]["green"] == .25
    assert set(delivery.plan([out])) == {"01-cloud-classify/candidates.png", "01-cloud-classify/candidate_counts.csv"}
    package = delivery.create([out], tmp_path / "납품", include_data=True)
    assert delivery.verify(package)["count"] == 3
    assert "01-cloud-classify/edited.laz" in delivery.plan([out], include_data=True)
    assert all("edits.json" not in name for name in delivery.plan([out], include_data=True))
    assert main([*base, "--output", str(tmp_path / "거부"), "--review", str(review)]) == 1
    assert not list((tmp_path / "거부").iterdir())
