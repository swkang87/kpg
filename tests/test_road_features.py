"""실제 cad-sheets 계산과 보관 해시를 거쳐 도로 형상·승인·선분 연결을 검사한다."""
from collections import Counter
from concurrent.futures import CancelledError
from pathlib import Path
import shutil
from threading import Event

import ezdxf
from PIL import Image
import pytest

from conftest import csv_rows
from examples.civil_demo import generate
from kpg import road_features as road
from kpg.config import InputError
from kpg.evidence import seal, verify_result
from kpg.field_tasks import execute
from kpg.report import sha256, write_csv


@pytest.fixture(scope="module")
def cad(tmp_path_factory):
    root = tmp_path_factory.mktemp("한글 도로")
    folder = generate(root/"가상 현장")
    return execute("cad-sheets", root/"도면", inputs=dict(source=folder/"도로.yaml"), options={})


@pytest.fixture(scope="module")
def project(cad):
    return execute("road-features", cad.parent/"추출", inputs=dict(source=cad), options={})


def _resave(folder, record):
    (folder/"task.json").unlink()
    record.pop("record_sha256")
    seal(folder, record)


def test_demo_candidates_and_missing_station(project, cad):
    stats = verify_result(project)["summary"]
    assert stats["preview"] == "feature_candidates.png"
    assert stats["candidates"] == stats["pending"] == 129
    assert stats["approved"] == 0 and not list(project.glob("feature_approved.*"))
    with pytest.raises(InputError, match="승인된"):
        road.approved(project, cad)
    session = road.open_result(project)
    assert session.edits == {} and session.source == cad and len(session.profiles) == 13
    assert session.gap == pytest.approx(.18)
    for p in session.rows:
        assert (p["side"] == "L") == (p["offset_m"] < 0)
        assert p["easting_m"] == pytest.approx(200000+p["offset_m"], abs=.001)
        assert p["northing_m"] == pytest.approx(300000+p["station_m"], abs=.001)
        assert p["reason"]
        target = dict(curb_top=3, curb_bottom=3, edge=3, ditch=4.5, **{"break": 6})[p["kind"]]
        assert abs(p["offset_m"]) == pytest.approx(target, abs=.16)
    assert Counter(p["kind"] for p in session.rows) == {k: 25 if k == "ditch" else 26 for k in road.LABELS}
    assert not [p for p in session.rows if p["side"] == "R" and p["kind"] == "ditch" and p["station_m"] == 30]
    doc = ezdxf.readfile(project/"feature_candidates.dxf")
    assert not doc.audit().errors and doc.units == ezdxf.units.M
    msp = doc.modelspace()
    assert len(msp.query("POINT")) == 129
    ditches = msp.query('POLYLINE[layer=="KPG_CANDIDATE_R_DITCH"]')
    assert len(ditches) == 2
    assert [len(list(poly.points())) for poly in ditches] == [6, 6]
    assert all(poly.is_3d_polyline for poly in ditches)
    with Image.open(project/"feature_candidates.png") as img:
        assert img.width >= 1000 and img.height >= 800


def test_correct_exclude_approve_and_resume(project, cad, tmp_path):
    original = sha256(project/"task.json")
    session = road.open_result(project)
    top = [p for p in session.rows if p["kind"] == "curb_top" and p["side"] == "R"]
    edits = {p["id"]: {"decision": "approve"} for p in top[:5]}
    edits[top[2]["id"]] = dict(decision="exclude")
    edits[top[4]["id"]] = dict(decision="correct", offset_m=3.08, elevation_m=50.37)
    revised = road.rebuild(session, tmp_path/"검토", edits)
    saved = verify_result(revised)
    assert saved["parent_record_sha256"] == verify_result(project)["record_sha256"]
    assert Path(saved["inputs"]["review"]["path"]) == revised/"feature_review.csv"
    assert saved["inputs"]["review"]["sha256"] == sha256(revised/"feature_review.csv")
    assert saved["summary"]["preview"] == "feature_approved.png"
    assert [saved["summary"][k] for k in ("approved", "excluded", "corrected", "pending")] == [4, 1, 1, 124]
    assert sha256(project/"task.json") == original
    assert sha256(project/"feature_candidates.csv") == sha256(revised/"feature_candidates.csv")
    selected = road.approved(revised, cad)
    assert [p["station_m"] for p in selected] == [0, 5, 15, 20]
    assert len(set(p["segment"] for p in selected)) == 2
    assert (selected[-1]["easting_m"], selected[-1]["northing_m"], selected[-1]["elevation_m"]) == (
        200003.08, 300020., 50.37)
    doc = ezdxf.readfile(revised/"feature_approved.dxf")
    assert len(doc.modelspace().query("POINT")) == 4
    assert len(doc.modelspace().query("POLYLINE")) == 2
    assert all("APPROVED" in p.dxf.layer for p in doc.modelspace())
    restored = road.open_result(revised)
    assert restored.edits == edits
    result = road.rebuild(restored, tmp_path/"보류", {})
    assert verify_result(result)["summary"]["approved"] == 0
    assert not list(result.glob("feature_approved.*"))


def test_no_connections_beyond_span_or_shift(cad, tmp_path):
    path = execute("road-features", tmp_path, inputs=dict(source=cad), options=dict(span=4.999))
    assert verify_result(path)["summary"]["candidates_links"] == 0
    assert not ezdxf.readfile(path/"feature_candidates.dxf").modelspace().query("POLYLINE")
    session = road.open_result(execute("road-features", tmp_path, inputs=dict(source=cad), options=dict(shift=.1)))
    a, b = [r for r in session.rows if r["kind"] == "edge" and r["side"] == "L"][:2]
    edits = {a["id"]: dict(decision="approve"),
             b["id"]: dict(decision="correct", offset_m=-3.5, elevation_m=b["elevation_m"])}
    path = road.rebuild(session, tmp_path, edits)
    rows = road.approved(path, cad)
    assert len(rows) == 2 and rows[0]["segment"] != rows[1]["segment"]


@pytest.mark.parametrize("fault", ["other", "changed", "duplicate", "missing", "decision", "fields", "nan", "same", "side"])
def test_bad_review_fails_before_output(fault, project, cad, tmp_path):
    rows = csv_rows(project/"feature_review.csv")
    r = rows[0]
    if fault == "other":
        r["source_sha256"] = "0"*64
    elif fault == "changed":
        r["offset_m"] = "-3.04"
    elif fault == "duplicate":
        rows.append(dict(r))
    elif fault == "missing":
        rows.pop()
    elif fault == "decision":
        r["decision"] = "yes"
    elif fault == "fields":
        r.update(decision="approve", new_offset_m="3")
    else:
        r.update(decision="correct", new_offset_m="3" if fault == "side" else r["offset_m"],
                 new_elevation_m="nan" if fault == "nan" else r["elevation_m"])
    path = tmp_path/"승인.csv"
    write_csv(path, tuple(r), rows)
    with pytest.raises(InputError):
        execute("road-features", tmp_path/"작업", inputs=dict(source=cad, review=path), options={})
    assert not list((tmp_path/"작업").iterdir())


def test_other_conditions_and_no_points(project, cad, tmp_path):
    empty = execute("road-features", tmp_path, inputs=dict(source=cad), options=dict(gap=.01))
    assert not road.open_result(empty).rows
    assert verify_result(empty)["summary"]["candidates"] == 0
    with pytest.raises(InputError, match="조건"):
        execute("road-features", tmp_path, inputs=dict(source=cad, review=project/"feature_review.csv"),
                options=dict(span=15))


def test_cannot_invert_curb_or_cross_missing_run(project, tmp_path):
    session = road.open_result(project)
    a, b = session.rows[:2]
    with pytest.raises(InputError, match="상단"):
        road.rebuild(session, tmp_path, {a["id"]: dict(decision="approve"),
                     b["id"]: dict(decision="correct", offset_m=b["offset_m"], elevation_m=a["elevation_m"])})
    p = next(p for p in session.rows if p["station_m"] == 30 and p["side"] == "R" and p["kind"] == "break")
    with pytest.raises(InputError, match="연속"):
        road.validate_edit(session, p, dict(decision="correct", offset_m=p["offset_m"]-.995, elevation_m=p["elevation_m"]))


def test_reject_changed_inputs_or_parent(project, cad, tmp_path):
    other = shutil.copytree(cad, tmp_path/"다른 도면")
    changed = verify_result(other)
    changed["utc"] += "2"
    _resave(other, changed)
    with pytest.raises(InputError, match="다른 자료"):
        road.open_result(project, source=other)
    (other/"section_profile.csv").write_text("바뀜", encoding="utf-8")
    with pytest.raises(InputError, match="바뀌"):
        road.read_sections(other)
    folder = shutil.copytree(project, tmp_path/"이전 검토")
    record = verify_result(folder)
    record["inputs"]["source"]["path"] = str(tmp_path/"없음")
    _resave(folder, record)
    with pytest.raises(road.MissingSource):
        road.open_result(folder)
    session = road.open_result(folder, source=cad)
    (folder/"feature_review.csv").write_text("바뀜", encoding="utf-8")
    with pytest.raises(InputError, match="바뀌"):
        road.rebuild(session, tmp_path, {})
    with pytest.raises(InputError, match="cad-sheets"):
        road.read_sections(project)


def test_invalid_profile_geometry_even_with_updated_digest(cad, tmp_path):
    other = shutil.copytree(cad, tmp_path/"횡단")
    record = verify_result(other)
    path = other/"section_profile.csv"
    rows = csv_rows(path)
    rows[1]["northing_m"] = "300002.0"
    write_csv(path, tuple(rows[0]), rows)
    _resave(other, record)
    with pytest.raises(InputError, match="좌표"):
        road.read_sections(other)


def test_recomputed_approval_must_match_export(project, cad, tmp_path):
    session = road.open_result(project)
    folder = road.rebuild(session, tmp_path, {session.rows[0]["id"]: {"decision": "approve"}})
    data = verify_result(folder)
    table = folder/"feature_approved.csv"
    rows = csv_rows(table)
    rows[0]["elevation_m"] = "450"
    write_csv(table, tuple(rows[0]), rows)
    _resave(folder, data)
    with pytest.raises(InputError, match="다시 계산"):
        road.approved(folder, cad)


def test_flat_or_disconnected_step_is_not_a_curb():
    from kpg.road_features_model import _detect
    settings = dict(start=1., angle=12., depth=.08, curb=.08)
    half = [(i/10, 50.) for i in range(1, 30)]
    assert not _detect(half, settings, .18)
    gap = half+[(i/10, 50.2) for i in range(31, 40)]
    assert "curb_top" not in _detect(gap, settings, .18)
    terrain = half+[(3., 50.2)]+gap[len(half):]
    assert _detect(terrain, settings, .18)["curb_top"][:2] == (3., 50.2)
    assert "curb_top" not in _detect(terrain, dict(settings, curb=.25), .18)
    assert "curb_top" not in _detect(terrain, dict(settings, start=3.1), .18)


def test_cancel_and_protected_output(project):
    stop = Event()
    stop.set()
    with pytest.raises(CancelledError):
        road.open_result(project, stop)
    with pytest.raises(InputError, match="밖의"):
        road.rebuild(road.open_result(project), project, {})
