"""모든 기하 검사는 원본 GeoTIFF의 실제 픽셀 경계와 대조한다."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from threading import Event

import ezdxf
import numpy as np
from PIL import Image
from pyproj import Transformer
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio import Affine
from rasterio.enums import ColorInterp

from conftest import csv_rows
from kpg.config import InputError
from kpg.ortho_model import Feature, Source, State, export, load, preview

AFFINE = Affine(.25, 0., 200000., 0., -.5, 600000.)
FEATURES = (
    Feature("point", "측점", ((10.5, 10.5),)),
    Feature("line", "경계석", ((20, 30), (32, 38))),
    Feature("polygon", "건물", ((24, 15), (40, 15), (40, 27), (24, 27))),
)


def fixture_raster(path, *, width=80, height=60, dtype="uint8", alpha=False, mask=False,
                   transform=AFFINE, crs=5187, nodata=None):
    peak = np.iinfo(dtype).max
    grid = np.arange(height*width, dtype=np.int32).reshape(height, width)
    rgb = [((grid + 11*i) % 203 + 11) * (peak//255) for i in range(3)]
    if alpha:
        rgb.append(np.full_like(grid, peak))
        rgb[-1][:18, :23] = 0
        rgb[-1][19:22, 22:32] = peak//2
    data = np.array(rgb, dtype=dtype)
    if nodata is not None:
        data[:, :12, :15] = nodata
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height, crs=f"EPSG:{crs}",
                       count=len(data), dtype=dtype, photometric="RGB", transform=transform, nodata=nodata) as f:
        if alpha:
            f.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
        f.write(data)
        if mask:
            m = np.full_like(grid, 255, dtype="uint8")
            m[:20, :30] = 0
            f.write_mask(m)
    return path


@pytest.mark.parametrize("dtype", ("uint8", "uint16"))
@pytest.mark.parametrize("flags", ({}, {"alpha": True}, {"mask": True}, {"nodata": 0}))
def test_preserve_original_bit_depth_transform_and_validity(tmp_path, dtype, flags):
    tr = Affine(.23, -.02, 200000., -.15, -.48, 600000.)
    path = fixture_raster(tmp_path / "원본 정사사진.tif", dtype=dtype, transform=tr, **flags)
    before = path.read_bytes()
    source = Source.open(path)
    state = State((3, 5, 75, 48), features=FEATURES)
    out = export(source, state, tmp_path / "새 결과")
    assert before == path.read_bytes()
    assert load(Source.open(path), out / "edits.json") == state
    assert not (out / "edits.json").read_bytes().startswith(b"\xef\xbb\xbf")
    with rasterio.open(path) as raw, rasterio.open(out / "edited.tif") as result:
        assert result.crs == raw.crs and result.dtypes == raw.dtypes and raw.colorinterp == result.colorinterp
        assert result.transform == Affine(.23, -.02, 200000.59, -.15, -.48, 599997.15)
        np.testing.assert_array_equal(result.read(), raw.read()[:, 5:48, 3:75])
        np.testing.assert_array_equal(result.dataset_mask(), raw.dataset_mask()[5:48, 3:75])
    with Image.open(out / "preview.png") as image:
        assert image.size == (72, 43)
        image.verify()


@pytest.mark.parametrize("dtype", ("uint8", "uint16"))
def test_brighter_darker_and_no_nodata_collision_at_tile_boundary(tmp_path, dtype):
    path = fixture_raster(tmp_path / "원본.tif", width=620, height=536, dtype=dtype, nodata=0)
    source = Source.open(path)
    for brightness, expected in ((100, np.iinfo(dtype).max), (-100, 0)):
        out = export(source, State(brightness=brightness), tmp_path)
        with rasterio.open(path) as raw, rasterio.open(out / "edited.tif") as result:
            original_mask = raw.dataset_mask()
            np.testing.assert_array_equal(result.dataset_mask(), original_mask)
            img = result.read()
            assert np.all(img[:, original_mask != 0] == expected)
            assert np.all(img[:, original_mask == 0] == 0)
    assert preview(source, State(contrast=150), source.bounds, 120).shape == (104, 120, 4)


def test_exact_vector_units_layers_and_rfc7946(tmp_path):
    path = fixture_raster(tmp_path / "test.tif")
    source = Source.open(path)
    state = State((8, 6, 76, 44), features=FEATURES)
    out = export(source, state, tmp_path)
    raw = (out / "vertices.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = csv_rows(out / "vertices.csv")
    assert len(rows) == 7
    assert float(rows[0]["easting"]) == 200002.625 and float(rows[0]["northing"]) == 599994.75
    assert rows[0]["length_m"] == rows[0]["area_m2"] == ""
    assert float(rows[2]["length_m"]) == 5.
    assert float(rows[-1]["area_m2"]) == 24. and float(rows[-1]["length_m"]) == 20.
    doc = ezdxf.readfile(out / "vectors.dxf")
    assert not doc.audit().errors
    point, line, polygon = doc.modelspace()
    assert point.dxf.layer == "측점" and line.dxf.layer == "경계석" and polygon.dxf.layer == "건물"
    assert tuple(point.dxf.location) == (200002.625, 599994.75, 0)
    assert [tuple(x) for x in line.vertices()] == [(200005., 599985.), (200008., 599981.)]
    assert not line.closed and polygon.closed
    geo = json.loads((out / "vectors.geojson").read_text(encoding="utf-8"))
    assert len(geo["features"]) == 3 and geo["type"] == "FeatureCollection"
    g0, g1, g2 = [f["geometry"] for f in geo["features"]]
    assert [g["type"] for g in (g0, g1, g2)] == ["Point", "LineString", "Polygon"]
    inverse = Transformer.from_crs(4326, 5187, always_xy=True)
    assert inverse.transform(*g0["coordinates"]) == pytest.approx((200002.625, 599994.75), abs=1e-4)
    ring, = g2["coordinates"]
    assert ring[0] == ring[-1]
    assert sum(a[0]*b[1] - a[1]*b[0] for a, b in zip(ring, ring[1:])) > 0


@pytest.mark.parametrize("kind,layer,pts", [
    ("point", "하나", ((1, 5), (2, 1))), ("line", "현황", ((0, 0),)),
    ("line", "현황", ((1, 6), (1, 6))), ("line", "현황", ((1, 2), (True, 3))),
    ("polygon", "층", ((1, 2), (3, 4), (1, 4), (3, 2))), ("polygon", "층", ((1, 2), (3, 4), (5, 6))),
    ("point", "나쁜/이름", ((1, 2),)), ("point", "+1", ((1, 2),)), ("point", "defpoints", ((1, 2),)),
    ("point", "층", ((float("nan"), 2),)), ("arc", "층", ((1, 2),)),
])
def test_invalid_features_are_rejected(kind, layer, pts):
    with pytest.raises(InputError):
        Feature(kind, layer, pts)


@pytest.mark.parametrize("changes", [
    dict(crop=(0, 0, 25, 25)), dict(crop=(1, 1, 0, 0)), dict(crop=(0, 0, 81, 60)),
    dict(crop=(True, 1, 80, 60)), dict(contrast=0), dict(brightness=101),
    dict(features=(replace(FEATURES[0], layer="ABC"), replace(FEATURES[1], layer="abc"))),
])
def test_invalid_state_cannot_be_exported(tmp_path, changes):
    source = Source.open(fixture_raster(tmp_path / "원본.tif"))
    state = replace(State(features=FEATURES), **changes)
    with pytest.raises(InputError):
        export(source, state, tmp_path)
    assert not list(tmp_path.glob("KPG-*"))


def test_reopen_changed_source_and_invalid_record(tmp_path):
    path = fixture_raster(tmp_path / "원본.tif")
    source = Source.open(path)
    record = export(source, State(features=FEATURES), tmp_path) / "edits.json"
    with rasterio.open(path, "r+") as f:
        f.write(np.zeros((60, 80), dtype=np.uint8), 1)
    with pytest.raises(InputError, match="변경"):
        export(source, State(), tmp_path)
    new = Source.open(path)
    with pytest.raises(InputError, match="다릅니다"):
        load(new, record)
    record.write_text('{"source":{},"format":"KPG-ORTHO-2","state":{}}')
    with pytest.raises(InputError):
        load(new, record)
    record.write_text('[]')
    with pytest.raises(InputError):
        load(new, record)
    assert len(list(tmp_path.glob("KPG-*"))) == 1


def test_non_metre_crs_and_cleanup(tmp_path, monkeypatch):
    for crs in (4326, 2263):
        with pytest.raises(InputError, match="투영"):
            Source.open(fixture_raster(tmp_path / "bad.tif", crs=crs))
    source = Source.open(fixture_raster(tmp_path / "source.tif"))
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        export(source, State(), tmp_path, cancel=cancel)

    def fail(path, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("kpg.ortho_model._write_vectors", fail)
    with pytest.raises(OSError):
        export(source, State(), tmp_path)
    assert not list(tmp_path.glob("KPG-*"))


def test_record_cannot_replace_crop_with_duplicate_keys(tmp_path):
    source = Source.open(fixture_raster(tmp_path / "영역.tif"))
    record = export(source, State(), tmp_path) / "edits.json"
    text = record.read_text(encoding="utf-8")
    record.write_text(text.replace('"crop": null', '"crop": [1,2,3,4], "crop": null'), encoding="utf-8")
    with pytest.raises(InputError, match="중복"):
        load(source, record)


def test_mid_write_cancellation_keeps_existing_output(tmp_path, monkeypatch):
    from kpg import ortho_model

    path = fixture_raster(tmp_path / "타일.tif", width=805)
    source = Source.open(path)
    first = export(source, State(), tmp_path)
    saved = (first / "edited.tif").read_bytes()
    cancel = Event()
    adjust = ortho_model._tone

    def cancel_after_first_tile(rgb, valid, state):
        assert rgb.shape[-1] == 512
        adjust(rgb, valid, state)
        cancel.set()

    monkeypatch.setattr(ortho_model, "_tone", cancel_after_first_tile)
    with pytest.raises(CancelledError):
        export(source, State(brightness=7), tmp_path, cancel=cancel)
    assert (first / "edited.tif").read_bytes() == saved
    assert list(tmp_path.glob("KPG-ortho-*")) == [first]


def test_tone_bypasses_mask_and_keeps_partial_alpha(tmp_path):
    path = fixture_raster(tmp_path / "알파.tif", dtype="uint16", alpha=True)
    source = Source.open(path)
    out = export(source, State(brightness=10, contrast=106), tmp_path)
    with rasterio.open(path) as src, rasterio.open(out / "edited.tif") as dst:
        before, after = src.read(), dst.read()
        np.testing.assert_array_equal(before[3], after[3])
        np.testing.assert_array_equal(before[:, :18, :23], after[:, :18, :23])
        assert np.all(after[:3, 19:22, 22:32] > before[:3, 19:22, 22:32])
