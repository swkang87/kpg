"""합성 경사면과 절점에서 구역 편집 순서, 단면 및 재개 조건을 검산한다."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from threading import Event

import ezdxf
import numpy as np
from PIL import Image
import pytest

rasterio = pytest.importorskip("rasterio")
pytest.importorskip("openpyxl")
from rasterio.transform import Affine, from_origin

from conftest import csv_rows
from kpg import evidence, surface_model as sm
from kpg.config import InputError
from kpg.report import sha256
from kpg.surface_model import Edit, Source, State

AREA = ((0, 0), (6, 0), (6, 5), (0, 5))
ROW = ((.5, 4.5), (5.5, 4.5))
LINE = ((.5, 4.5, 10), (2.5, 4.5, 12), (2.5, .5, 20))


def raster(path, grid=None, *, transform=from_origin(0, 5, 1, 1), crs=5187, unit="m",
           scale=1, offset=0, mask=None, datum=None, count=1):
    z = np.asarray(grid if grid is not None else np.arange(30).reshape(5, 6), dtype=float)
    with rasterio.open(path, "w", driver="GTiff", count=count, crs=crs, width=z.shape[1],
                       height=z.shape[0], transform=transform, dtype="float64", nodata=-9999) as ds:
        ds.write(z, 1)
        ds.scales, ds.offsets = [scale]*count, [offset]*count
        ds.set_band_unit(1, unit)
        if mask is not None:
            ds.write_mask(np.asarray(mask, dtype=bool))
        if datum:
            ds.update_tags(vertical_datum=datum)
    return path


@pytest.fixture
def src(tmp_path):
    return Source.open(raster(tmp_path / "합성 경사면.tif"))


def test_scaled_masked_rectangular_grid(tmp_path):
    path = raster(tmp_path / "dem.tif", [[0, 4, -9999], [6, 8, 10]], scale=.5, offset=10,
                  transform=from_origin(1, 10, .2, 1.5), mask=[[1, 1, 1], [0, 1, 1]])
    s = Source.open(path)
    assert (s.dx, s.dy, s.crs) == (.2, 1.5, "EPSG:5187")
    assert s.xy((1.5, .5)) == pytest.approx((1.3, 9.25))
    assert s.pixel((1.3, 9.25)) == pytest.approx((1.5, .5))
    np.testing.assert_equal(s.z, [[10, 12, np.nan], [np.nan, 14, 15]])
    assert not s.z.flags.writeable


def test_polygon_order_boundaries_and_original_nodata(tmp_path):
    a = np.arange(30, dtype=float).reshape(5, 6)
    a[0, 0] = -9999
    s = Source.open(raster(tmp_path / "dem.tif", a))
    mask = Edit("mask", [(1, 4), (2, 4), (2, 5), (1, 5)])
    flat = Edit("flat", [(0, 5), (2.5, 5), (2.5, 3.5), (0, 3.5), (0, 5)], 45)
    move = Edit("offset", AREA, -1.5)
    z = sm.apply(s, State((mask, flat, move)))
    expected = a-1.5
    expected[:2, :3] = 43.5
    expected[0, :2] = np.nan
    np.testing.assert_equal(z, expected)
    assert sm.apply(s, State((move, flat)))[1, 1] == 45
    assert s.z[0, 1] == 1 and np.isnan(s.z[0, 0])


def test_breakline_projection_round_caps_nearest_segment_and_tie(src):
    z = sm.apply(src, State((Edit("breakline", LINE, width=1),)))
    # 동거리인 (1.5, 3.5)에서 첫 선분 우선. 선의 양 끝 반폭까지 유효하다.
    np.testing.assert_equal(z[0], [10, 11, 12, 12, 4, 5])
    np.testing.assert_equal(z[1], [10, 11, 14, 14, 10, 11])
    np.testing.assert_equal(z[:, 2], [12, 14, 16, 18, 20])
    diagonal = Edit("breakline", ((.5, .5, 0.), (4.5, 4.5, 8.)), width=.8)
    z = sm.apply(src, State((diagonal,)))
    assert z[3, 1] == pytest.approx(2.) and z[2, 1] == pytest.approx(3.)
    assert z[1, 1] == src.z[1, 1]


def test_bilinear_section_signed_slopes_reverse_and_design(src, tmp_path):
    ref = Source.open(raster(tmp_path / "계획.tif", src.z - 10., datum="합성"))
    # 3 대 4 사선. 높이차 3 + 6*4 = 27 m, 평면 거리 5 m.
    state = State((Edit("offset", AREA, 3),), ((.5, 4.5), (3.5, .5)), step=1.5, datum="합성")
    z = sm.apply(src, state)
    p = sm.profile(src, state, z, ref)
    np.testing.assert_allclose(p.distance, [0, 1.5, 3, 4.5, 5])
    np.testing.assert_allclose(p.before, p.distance*27/5)
    np.testing.assert_allclose(p.after-p.before, 3)
    np.testing.assert_allclose(p.after-p.design, 13)
    for grades in (p.before_grade, p.after_grade, p.design_grade):
        np.testing.assert_allclose(grades, [np.nan, 540, 540, 540, 540])
    reverse = sm.profile(src, replace(state, section=state.section[::-1]), z)
    np.testing.assert_allclose(reverse.after_grade[1:], -540)
    assert np.isnan(reverse.design).all() and np.isnan(reverse.design_grade).all()
    outer = sm.profile(src, State(section=((0, 5), (6, 5)), step=6), src.z)
    np.testing.assert_allclose(outer.before, [0, 5])


def test_missing_inside_long_interval_breaks_line_and_slope(src, tmp_path):
    hole = Edit("mask", ((2, 4), (3, 4), (3, 5), (2, 5)))
    state = State((hole,), section=ROW, step=5)
    z = sm.apply(src, state)
    p = sm.profile(src, state, z)
    np.testing.assert_allclose(p.after, [0, 5])
    assert np.isnan(p.after_grade).all()
    assert p.before_grade[1] == 100
    np.testing.assert_equal(sm.runs(p.after, p.after_grade), [[0, 1], [1, 2]])
    out = sm.export(src, state, tmp_path)
    entities = ezdxf.readfile(out / "section.dxf").modelspace()
    assert len(entities.query('POINT[layer=="AFTER"]')) == 2
    assert len(entities.query('LWPOLYLINE[layer=="BEFORE"]')) == 1
    assert csv_rows(out / "section.csv")[1]["after_grade_pct"] == ""
    fine = sm.profile(src, replace(state, step=.5), z)
    np.testing.assert_allclose(fine.after[:7], [0, .5, 1, np.nan, np.nan, np.nan, 3])


def test_export_reload_geotiff_dxf_csv_artifacts_and_hashes(src, tmp_path):
    ref = Source.open(raster(tmp_path / "계획.tif", src.z+2.))
    state = State((Edit("breakline", LINE, width=.1), Edit("offset", AREA, 1)), ROW, 1., "합성")
    hashes = sha256(src.path), sha256(ref.path)
    out = sm.export(src, state, tmp_path, reference=ref)
    assert (sha256(src.path), sha256(ref.path)) == hashes
    assert sm.load(src, out / "surface.json", ref) == state
    z = sm.apply(src, state)
    for name, expected in (("edited", z), ("difference", z-src.z)):
        with rasterio.open(out / (name+".tif")) as ds:
            assert ds.transform == src.transform and ds.crs.to_epsg() == 5187
            assert ds.units[0] == "m" and ds.tags()["vertical_datum"] == "합성"
            assert np.isnan(ds.nodata) and ds.dtypes[0] == "float64"
            np.testing.assert_equal(ds.read(1), expected)
    for name in ("preview.png", "difference.png", "section.png"):
        with Image.open(out / name) as img:
            assert img.format == "PNG" and img.width >= 1000
            img.verify()
    section = csv_rows(out / "section.csv")
    edits = csv_rows(out / "edits.csv")
    assert float(edits[1]["z_m"]) == 12 and float(edits[1]["half_width_m"]) == .1
    assert float(section[1]["after_minus_design_m"]) == 9
    assert float(section[1]["after_grade_pct"]) == 100
    assert (out / "section.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    drawing = ezdxf.readfile(out / "edits.dxf")
    assert not drawing.audit().errors and drawing.units == ezdxf.units.M
    line = drawing.modelspace().query('POLYLINE[layer=="BREAKLINE"]').first
    assert line.is_3d_polyline
    np.testing.assert_allclose([tuple(v) for v in line.points()], LINE)
    record = json.loads((out / "task.json").read_text(encoding="utf-8"))
    assert record["command"] == "surface-edit" and record["summary"]["samples"] == 6
    assert all(sha256(out / k) == digest for k, digest in record["artifacts"].items())
    assert record.pop("record_sha256") == evidence.fingerprint(record)
    old = sha256(out / "edited.tif")
    other = sm.export(src, State(section=ROW), tmp_path)
    assert out != other and sha256(out / "edited.tif") == old
    assert not (other / "edits.dxf").exists()


def test_session_source_and_reference_tamper_checks(src, tmp_path):
    ref = Source.open(raster(tmp_path / "설계.tif", src.z+7))
    state = State((Edit("offset", AREA, 1),), datum="합성")
    out = sm.export(src, state, tmp_path, reference=ref)
    session = out / "surface.json"
    assert sm.load(src, session, ref) == state
    assert not (out / "section.csv").exists()
    with pytest.raises(InputError, match="일치"):
        sm.load(src, session)
    with pytest.raises(InputError, match="일치"):
        sm.load(ref, session, src)
    with pytest.raises(InputError, match="일치"):
        sm.load(src, session, src)
    data = json.loads(session.read_text(encoding="utf-8"))
    data["state"]["edits"][0]["value"] = 2
    session.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InputError, match="손상"):
        sm.load(src, session, ref)
    raster(src.path, grid=src.z+1)
    with pytest.raises(InputError, match="변경"):
        sm.export(src, state, tmp_path)


def test_cancel_and_abort_before_publish(src, tmp_path, monkeypatch):
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        Source.open(src.path, cancel)
    cancel.clear()
    output = tmp_path / "결과"
    real = evidence.seal

    def stop(folder, record, signal):
        real(folder, record, signal)
        signal.set()

    monkeypatch.setattr(evidence, "seal", stop)
    with pytest.raises(CancelledError):
        sm.export(src, State(section=ROW), output, cancel=cancel)
    assert not list(output.iterdir())

    def replace_source(folder, record, signal):
        raster(src.path, grid=src.z+100)

    monkeypatch.setattr(evidence, "seal", replace_source)
    with pytest.raises(InputError, match="변경"):
        sm.export(src, State(section=ROW), output)
    assert not list(output.iterdir())


@pytest.mark.parametrize("kwargs", [
    dict(crs=4326), dict(crs=2263), dict(crs=None), dict(unit="ft"), dict(scale=0), dict(count=2),
    dict(transform=Affine(1, .1, 0, 0, -1, 5)), dict(grid=[[-9999]]), dict(grid=[[1e8]]),
])
def test_reject_invalid_source(tmp_path, kwargs):
    with pytest.raises(InputError):
        Source.open(raster(tmp_path / "잘못된.tif", **kwargs))


@pytest.mark.parametrize("kwargs", [
    dict(crs=5186), dict(grid=[[1]]), dict(transform=from_origin(.1, 5, 1, 1)), dict(datum="다른 기준"),
])
def test_reference_grid_and_datum(src, tmp_path, kwargs):
    ref = Source.open(raster(tmp_path / "계획.tif", **kwargs))
    for datum in ("합성 기준", "", "미확인"):
        with pytest.raises(InputError):
            sm.validate_reference(src, ref, datum)


@pytest.mark.parametrize("data", [
    {"edits": [{}]}, {"step": False}, {"edits": None}, {"step": .0001}, {"datum": 10},
    {"edits": [{"kind": "mask", "vertices": AREA, "value": 1}]},
    {"edits": [{"kind": "offset", "vertices": AREA, "value": float("nan")}]},
    {"edits": [{"kind": "flat", "vertices": [[0, 0], [1, 1], [0, 1], [1, 0]]}]},
    {"edits": [{"kind": "breakline", "vertices": [[0, 0, 1], [0, 0, 2]]}]},
    {"edits": [{"kind": "breakline", "vertices": LINE, "width": 0}]},
    {"edits": [{"kind": "breakline", "vertices": ROW}]},
    {"edits": [{"kind": "breakline", "vertices": LINE, "other": 1}]},
    {"section": [[0, 0], [0, 0]]}, {"sample": 3},
])
def test_invalid_plans(tmp_path, data):
    path = tmp_path / "편집.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InputError):
        sm.read_plan(path)


def test_read_plan_and_reject_outside_no_hits_empty_or_too_long(src, tmp_path):
    path = tmp_path / "평탄화.json"
    path.write_text(json.dumps(dict(edits=[dict(kind="flat", vertices=AREA, value=12)],
                                    section=ROW, step=.2)), encoding="utf-8")
    assert sm.read_plan(path) == State((Edit("flat", AREA, 12),), ROW, .2)
    path.write_text('{"step":1,"step":2}', encoding="utf-8")
    with pytest.raises(InputError):
        sm.read_plan(path)
    for edit in (Edit("mask", AREA), Edit("offset", AREA, 1e6),
                 Edit("offset", [(0, 0), (0, .1), (.1, .1)]),
                 Edit("flat", [(-1, 0), (0, 1), (2, 0)])):
        with pytest.raises(InputError):
            sm.apply(src, State((edit,)))
    with pytest.raises(InputError):
        sm.export(src, State(), tmp_path)
    with pytest.raises(InputError):
        sm.profile(src, State(section=((0, 0), (10, 0))), src.z)
    large = Source.open(raster(tmp_path / "긴 격자.tif", transform=from_origin(0, 5, 100, 1)))
    with pytest.raises(InputError, match="간격"):
        sm.profile(large, State(section=((0, 0), (500, 0)), step=.001), large.z)


def test_document_plan_replay_delivery_and_different_original(src, tmp_path):
    from pathlib import Path
    from kpg import delivery, field_tasks

    text = (Path(__file__).parents[1] / "docs" / "surface.md").read_text(encoding="utf-8")
    plan = tmp_path / "지시.json"
    plan.write_text(text.split("```json")[1].split("```")[0], encoding="utf-8")
    out = field_tasks.execute("surface-edit", tmp_path, inputs=dict(source=src.path, plan=plan), options={})
    assert evidence.verify_result(out)["summary"]["samples"] == 11
    replay = field_tasks.execute("surface-edit", tmp_path,
                                 inputs=dict(source=src.path, plan=out / "surface.json"), options={"step": .25})
    assert evidence.verify_result(replay)["summary"]["samples"] == 21
    assert sha256(out / "edited.tif") == sha256(replay / "edited.tif")
    assert len(delivery.plan([out])) == 7
    archive = delivery.create([out], tmp_path, include_data=True)
    assert delivery.verify(archive)["count"] == 9
    restored = sm.load(src, out / "surface.json")
    other = Source.open(raster(tmp_path / "다른 지형.tif", src.z + 1.))
    with pytest.raises(InputError, match="일치"):
        sm.export(other, replace(restored, step=1.), tmp_path)
    with pytest.raises(InputError, match="높이차"):
        Source.open(out / "difference.tif")
    with pytest.raises(InputError, match="빈 결과"):
        sm.write_result(out, src, restored)


def test_external_mask_and_change_detected(tmp_path):
    path = tmp_path / "dem.tif"
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
        raster(path, [[1, 2]], mask=[[1, 0]])
    original = Source.open(path)
    assert len(original.identity()["sidecars"]) == 1
    np.testing.assert_equal(original.z, [[1, np.nan]])
    (tmp_path / "dem.tif.msk").unlink()
    with pytest.raises(InputError, match="변경"):
        original.check()
