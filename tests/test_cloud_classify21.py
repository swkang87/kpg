"""21차 합성 점군. 공중선, 보류, 기존 승인표 및 외부 예측과 학습표의 안전성 검증."""
import laspy
import numpy as np
import pytest
from pyproj import CRS

pytest.importorskip("scipy")
from conftest import csv_rows
from test_cloud_classify import approve, make_editor, run, scene
from kpg import cloud_classify as classify
from kpg import cloud_classify_model as model
from kpg.cloud_edit import Editor
from kpg.cloud_index import open_index
from kpg.config import InputError
from kpg.report import sha256, write_csv


def line_scene(path, mode="line"):
    y, x = np.indices((61, 65)).reshape(2, -1)*.5
    if mode == "hole":
        x, y = x[y != 10], y[y != 10]
    u = np.arange(4., 24.01, .25)
    v = u if mode == "diagonal" else np.full(len(u), 10.)
    w = 5+.008*(u-14)**2
    if mode == "rough":
        w += np.arange(len(u)) % 2
    z = np.zeros(len(x))
    if mode == "wall":
        x, y, z = np.r_[x, u], np.r_[y, v], np.r_[z, w-1]
    n = len(u)
    h = laspy.LasHeader(point_format=7, version="1.4")
    h.scales = np.full(3, .001)
    h.offsets = np.array([200000., 600000., 20.])
    h.add_crs(CRS.from_epsg(5187))
    cloud = laspy.LasData(h)
    cloud.x, cloud.y, cloud.z = np.r_[x, u]+200000, np.r_[y, v]+600000, np.r_[z, w]+20
    cloud.classification = np.ones(len(cloud.points), np.uint8)
    if mode == "green":
        cloud.green[-n:] = 190*257
    cloud.write(path)
    return path, n


@pytest.mark.parametrize("mode", ["line", "diagonal", "hole", "wall", "rough", "green"])
def test_wires_require_suspension_and_thin_continuous_geometry(tmp_path, mode):
    path, n = line_scene(tmp_path / "공중선.laz", mode)
    editor = Editor(open_index(path))
    review = editor.propose()
    assert not review.counts()["tree"] and not review.counts()["building"]
    if mode in ("line", "diagonal"):
        assert review.select("wire") == n
        assert set(review.codes[-n:]) == {14}
        assert review.codes[20*65+20] == 2
        assert editor.reclassify(14) == editor.undo() == n
    else:
        assert not review.counts()["wire"]


def test_approval_of_wire_and_legacy_safety(tmp_path):
    source, n = line_scene(tmp_path / "선.laz")
    original = sha256(source)
    run(source, tmp_path / "후보")
    review = approve(tmp_path / "후보", tmp_path / "선 승인.csv", wire=14)
    summary = run(source, tmp_path / "승인", review=review)
    assert summary["applied"] == n and original == sha256(source)
    edited = laspy.read(tmp_path / "승인" / "edited.laz")
    assert sum(edited.classification == 14) == n

    editor = make_editor(tmp_path)
    source = editor.index.path
    rows = classify._rows(editor.propose(), sha256(source), legacy=True)
    assert len(rows) == 6
    rows[0]["apply_code"] = 2
    write_csv(review, classify.FIELDS, rows)
    assert run(source, tmp_path / "구표", review=review)["applied"] == rows[0]["points"]
    rows[0]["proposal_sha256"] = "a"*64
    write_csv(review, classify.FIELDS, rows)
    with pytest.raises(InputError, match="승인표"):
        run(source, tmp_path / "구표 변경", review=review)


def test_vehicle_rotated_and_narrow_wall_excluded(tmp_path):
    path = scene(tmp_path / "회전.las", fixed=False)
    cloud = laspy.read(path)
    x = np.asarray(cloud.x) - 200000 - 24.
    y = np.asarray(cloud.y) - 600000 - 15.
    vehicle = (abs(x-y) <= 1.4) & (abs(x+y) <= 3.3)
    wall = (abs(y-9) < .5) & (abs(x) < 13)
    cloud.z = np.where(vehicle, 21.5, np.where(wall, 24., 20.))
    cloud.write(path)
    review = Editor(open_index(path)).propose()
    assert not review.counts()["building"]
    assert review.counts()["vehicle"] >= 18
    assert (review.codes[vehicle] == 64).any()


def table(path, source, rows, *, training=False):
    header = model.LABELS if training else model.SCORES
    digest = sha256(source)
    write_csv(path, header, [dict(zip(header, (digest, *row))) for row in rows])
    return path


def test_external_predictions_hold_and_private_delivery(tmp_path):
    from kpg.__main__ import main
    from kpg.delivery import plan
    from kpg.evidence import verify_result

    source = scene(tmp_path / "원본.laz")
    before = sha256(source)
    data = [(300, 6, .85), (301, 6, .84), (811, 6, .92), (101, 5, 1), (102, 2, 1), (103, 2, 1)]
    csv = table(tmp_path / "외부 예측.csv", source, data)
    base = ["cloud-classify", "--source", str(source), "--predictions", str(csv)]
    assert main([*base, "--output", str(tmp_path / "결과")]) == 0
    folder, = (tmp_path / "결과").iterdir()
    summary = verify_result(folder)["summary"]
    assert summary["model"]["conflicts"] == summary["model"]["agreements"] == 1
    rows = {int(v["point_number"]): v["review"] for v in csv_rows(folder / "model_review.csv")}
    assert rows == {300: "불일치 보류", 301: "근거 부족", 811: "일치", 101: "보호", 102: "보호", 103: "기하 보류"}
    assert not any("model_review" in p for p in plan([folder], include_data=True))
    approval = approve(folder, tmp_path / "결정.csv", ground=2)
    dest = tmp_path / "수정본"
    run(source, dest, predictions=csv, review=approval)
    edited = laspy.read(dest / "edited.laz")
    assert list(edited.classification[299:301]) == [1, 2]
    assert list(edited.classification[100:103]) == [11, 1, 1]
    assert before == sha256(source)
    data[0] = (300, 6, .99)
    table(csv, source, data)
    with pytest.raises(InputError, match="승인표"):
        run(source, tmp_path / "예측 변경", predictions=csv, review=approval)
    with pytest.raises(InputError, match="승인표"):
        run(source, tmp_path / "예측 누락", review=approval)


@pytest.mark.parametrize("rows", [[(300, 6, .9)]*2, [(300, 6, "nan")], [(300, 6, 1.01)],
                                  [(0, 2, .9)], [(4801, 2, 1)], [(300, 255, .9)], []])
def test_model_refuses_bad_tables(tmp_path, rows):
    editor = make_editor(tmp_path)
    csv = table(tmp_path / "점.csv", editor.index.path, rows)
    with pytest.raises(InputError):
        classify.propose(editor, predictions=csv)
    assert not editor.can_undo


def test_training_protects_labels_requires_visible_observations_and_holds_conflict(tmp_path):
    editor = make_editor(tmp_path)
    source = editor.index.path
    ground = [30*80+x+1 for x in range(45, 53)]
    roof = [80*y+x+1 for y in range(12, 14) for x in range(12, 16)]
    samples = [(x, 2) for x in ground] + [(x, 6) for x in roof]
    csv = table(tmp_path / "학습.csv", source, samples, training=True)
    r = classify.propose(editor, predictions=csv)
    assert r.model.summary["method"] == "knn"
    assert r.model.summary["agreements"] > 1000
    assert np.all(r.codes[np.array(ground+roof)-1] == 255)
    assert not editor.can_undo
    table(csv, source, [(x, 8-k) for x, k in samples], training=True)
    r = classify.propose(editor, predictions=csv)
    assert r.model.summary["conflicts"] > 1000
    assert r.conflicts(np.array([300, 101])).tolist() == [True, False]
    assert r.codes[300] == 0
    editor.select("rectangle", [(200005, 600005), (200009, 600009)])
    with pytest.raises(InputError, match="범위"):
        classify.propose(editor, predictions=csv)
    editor.clear()
    table(csv, source, samples[:-1], training=True)
    with pytest.raises(InputError, match="8점"):
        classify.propose(editor, predictions=csv)
    table(csv, scene(tmp_path / "다른.laz", fixed=False), samples, training=True)
    with pytest.raises(InputError, match="SHA-256"):
        classify.propose(editor, predictions=csv)



def test_learning_with_tied_labels_and_missing_categories(tmp_path):
    identical = np.zeros((16, 7))
    classes = np.repeat([2, 6], 8).astype("u1")
    values, scores = model._vote(identical, classes, identical[:1], None)
    assert values[0] == scores[0] == 0
    e = make_editor(tmp_path)
    examples = [(30*80+x+1, 2) for x in range(45, 53)]
    examples += [(80*y+x+1, 6) for y in range(12, 14) for x in range(12, 16)]
    csv = table(tmp_path / "학습.csv", e.index.path, examples, training=True)
    r = e.propose(predictions=csv)
    assert r.counts()["vehicle"] == 32 and r.counts()["tree"] == 64
    assert not r.model.outcome.flags.writeable


def test_road_exercise_reveals_incomplete_recovery_of_synthetic_line(tmp_path):
    pytest.importorskip("rasterio")
    from examples.advanced_demo import CLOUD, generate
    plain = generate(tmp_path / "기본")
    enhanced = generate(tmp_path / "추가", wire=True)
    a = Editor(open_index(plain / "모의 ODX" / CLOUD)).propose()
    b = Editor(open_index(enhanced / "모의 ODX" / CLOUD)).propose()
    np.testing.assert_array_equal(a.xyz, b.xyz[:-449])
    np.testing.assert_array_equal(a.codes, b.codes[:-449])
    assert a.counts()["wire"] == 0
    assert b.counts()["wire"] == 285
    assert (b.codes[-449:-164] == 14).all() and (b.codes[-164:] == 0).all()
    model_csv = table(tmp_path / "실습 예측.csv", b.editor.index.path, [(191653, 5, .96), (191654, 14, .94)])
    c = b.editor.propose(predictions=model_csv)
    assert c.counts()["wire"] == 284
    assert c.model.summary["agreements"] == c.model.summary["conflicts"] == 1


def test_model_drops_outside_scope_and_disallows_hidden_training(tmp_path):
    e = make_editor(tmp_path)
    csv = table(tmp_path / "예측.csv", e.index.path, [(300, 6, 1.), (811, 5, .95)])
    e.select("rectangle", [(200005, 600005), (200009, 600009)])
    r = e.propose(predictions=csv)
    assert r.model.summary["outside"] == 1
    assert r.model.summary["conflicts"] == 1
    e.clear()
    e.hidden = {1}
    with pytest.raises(InputError, match="범위"):
        e.propose(predictions=csv)
