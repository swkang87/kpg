"""원본 사진 픽셀 중심, 지역 ENU와 OpenSfM 연결점 잔차를 수치가 알려진 합성 자료로 시험한다."""
from concurrent.futures import CancelledError
import json
from math import sqrt
import shutil
import struct
from threading import Event

from PIL import Image
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("scipy")

from conftest import csv_rows, jpeg
from kpg.camera_audit import CameraSet, build
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from kpg.report import sha256
from test_coverage import demo, TOP


def _save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def observation(image, track, x, y):
    a, b = image.encode("utf-8"), track.encode("utf-8")
    return struct.pack("<HH", len(a), len(b)) + a + b + struct.pack("<ifffBBBB", 8, x, y, .002, 8, 9, 10, 0)


def synthetic(folder):
    project = demo(folder)
    reconstruction = _read(project / TOP)
    part = reconstruction[0]
    part["shots"]["가.JPG"]["gps_position"] = [-2.3, 6.4, 8.8]
    part["shots"]["나.jpg"]["gps_position"] = [2, 6, 10]
    part["points"] = {"21": dict(coordinates=[0., 6., 0.])}
    _save(project / TOP, reconstruction)
    _save(project / "opensfm/camera_models.json", {"cam": dict(part["cameras"]["cam"], focal=.9)})
    (project / "opensfm/tracks.csv").write_bytes(
        b"OPENSFM_TRACKS_VERSION_v102\n" + observation("가.JPG", "21", .17, .04)
        + observation("나.jpg", "21", -.21, .0) + observation("가.JPG", "99", .01, -.01))
    return project


@pytest.fixture
def project(tmp_path):
    return synthetic(tmp_path / "합성 자료")


def test_positions_and_pixel_origin(project):
    index = CameraSet(project)
    assert index.crs == "EPSG:32652" and not index.warnings
    candidates = index.candidates((500000, 6*.9996, 0))
    assert {c.image for c in candidates} == {"가.JPG", "나.jpg"}
    for c in candidates:
        assert c.verified and c.path == project / "images" / c.image
        assert c.x == pytest.approx(69.5 if c.image == "가.JPG" else 29.5, abs=.0001)
        assert c.y == pytest.approx(49.5, abs=.0001) and c.margin == pytest.approx(30., abs=.0001)
        assert c.distance == pytest.approx(sqrt(104), abs=.0001)
        c.check()
    assert not index.candidates((500000, 6, 11))
    assert not index.candidates((500100, 6, 0))
    assert [c.image for c in index.candidates((500004, 6, 0))] == ["나.jpg"]
    with pytest.raises(InputError):
        index.candidates((500004, 6, float("nan")))


def test_brown_distortion_matches_independent_formula(project):
    raw = _read(project / TOP)
    raw[0]["cameras"]["cam"].update(projection_type="brown", focal_x=.8, focal_y=.85, c_x=.01, c_y=-.01,
                                     k1=-.1, k2=.02, p1=.002, p2=-.003, k3=.001)
    _save(project / TOP, raw)
    values = {c.image: c for c in CameraSet(project).candidates((500000, 6*.9996, 0))}
    r = .2**2
    x = .8*(.2*(1 - .1*r + .02*r**2 + .001*r**3) - .003*3*r) + .01
    y = .85*(.002*r) - .01
    assert values["가.JPG"].x == pytest.approx(x*100+49.5, abs=.0001)
    assert values["가.JPG"].y == pytest.approx(y*100+49.5, abs=.0001)


def test_manual_originals_mpo_and_revalidation(project, tmp_path):
    alternate = shutil.copytree(project / "images", tmp_path / "원본")
    jpeg(alternate / "나.jpg", size=(100, 100))
    index = CameraSet(project, photos=alternate)
    candidate, = index.candidates((500000, 6, 0))
    assert candidate.verified and candidate.image == "가.JPG" and "SHA-256" in index.warnings[0]
    candidate.path.write_bytes(b"changed")
    with pytest.raises(InputError, match="변경"):
        candidate.check()
    with pytest.raises(InputError, match="변경"):
        index.check()
    shutil.rmtree(project / "images")
    jpeg(alternate / "가.JPG", size=(100, 100), mpo=True)
    jpeg(alternate / "나.jpg", size=(100, 100), orientation=8)
    index = CameraSet(project, photos=alternate)
    candidate, = index.candidates((500000, 6, 0))
    assert not candidate.verified and candidate.image == "가.JPG" and "방향" in index.warnings[0]
    with (project / TOP).open("ab") as fp:
        fp.write(b" ")
    with pytest.raises(InputError, match="변경"):
        candidate.check()


def test_image_symlink_or_escape(project, tmp_path):
    jpg = project / "images/가.JPG"
    other = jpg.rename(tmp_path / "사진.jpg")
    try:
        jpg.symlink_to(other)
    except OSError:
        pytest.skip("심볼릭 링크를 만들 수 없는 환경")
    index = CameraSet(project)
    candidate, = index.candidates((500000, 6, 0))
    assert candidate.image == "나.jpg" and "링크" in index.warnings[0]
    raw = _read(project / TOP)
    raw[0]["shots"]["../사진.jpg"] = raw[0]["shots"].pop("가.JPG")
    _save(project / TOP, raw)
    with pytest.raises(InputError):
        CameraSet(project)


def test_binary_observations_and_camera_shift(project, tmp_path):
    before = {p: sha256(p) for p in project.rglob("*") if p.is_file()}
    out = execute("camera-audit", tmp_path / "검사 결과", inputs={"source": project},
                  options=dict(position=1., residual=2.))
    stats = verify_result(out)["summary"]
    assert (stats["photos"], stats["aligned"], stats["gps_pairs"]) == (3, 2, 2)
    assert stats["max_position_m"] == pytest.approx(1.3) and stats["position_exceeded"] == 1
    assert stats["observations"] == 2 and stats["missing_point"] == 1 and stats["over_limit"] == 1
    assert stats["rmse_px"] == pytest.approx(sqrt(13), abs=.00001)
    assert stats["mean_under_4_px"] == pytest.approx(1., abs=.00001) and stats["under_4"] == 1
    rows = csv_rows(out / "camera_positions.csv")
    assert rows[-1]["status"] == "미정렬" and rows[-1]["rmse_px"] == ""
    assert [float(rows[0][k]) for k in ("delta_e_m", "delta_n_m", "delta_up_m")] == pytest.approx([.3, -.4, 1.2])
    track = csv_rows(out / "camera_residuals.csv")[0]
    assert track["track"] == "21" and track["image"] == "가.JPG"
    assert float(track["dx_px"]) == pytest.approx(3) and float(track["dy_px"]) == pytest.approx(-4)
    assert float(track["observed_y_px"]) == pytest.approx(53.5)
    assert float(csv_rows(out / "camera_models.csv")[0]["delta"]) == pytest.approx(.1)
    assert (out / "camera_positions.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    with Image.open(out / stats["preview"]) as image:
        assert image.size == (1280, 1410)
    assert {p: sha256(p) for p in project.rglob("*") if p.is_file()} == before


def test_missing_optional_evidence(tmp_path):
    src = demo(tmp_path / "자료 부족")
    out = tmp_path / "결과"
    out.mkdir()
    stats = build(src, out)
    assert not stats["observations"] and stats["rmse_px"] is None
    assert not stats["gps_pairs"] and stats["max_position_m"] is None
    messages = str(csv_rows(out / "camera_diagnostics.csv"))
    assert "GPS" in messages and "tracks.csv" in messages and "카메라 초기값" in messages
    assert not csv_rows(out / "camera_residuals.csv")


def test_unsupported_lens_keeps_positions(project, tmp_path):
    raw = _read(project / TOP)
    raw[0]["cameras"]["cam"]["projection_type"] = "fisheye"
    _save(project / TOP, raw)
    out = tmp_path / "위치만"
    out.mkdir()
    stats = build(project, out)
    assert stats["gps_pairs"] == 2 and stats["rmse_px"] is None
    with pytest.raises(InputError, match="투영"):
        CameraSet(project)


def test_practice_project(tmp_path):
    from examples.advanced_demo import generate
    from examples.demo_cameras import enrich

    project = enrich(generate(tmp_path / "실습 자료") / "모의 ODX")
    with pytest.raises(ValueError):
        enrich(project)
    out = tmp_path / "검수"
    out.mkdir()
    stats = build(project, out, position=.1)
    assert stats["gps_pairs"] == 8 and stats["missing"] == 1
    assert stats["position_exceeded"] == stats["over_limit"] == 1
    assert stats["observations"] == stats["reported_observations"]
    assert stats["mean_under_4_px"] == pytest.approx(.5)
    rows = csv_rows(out / "camera_positions.csv")
    assert rows[4]["image"] == "연습_05.jpg" and float(rows[4]["max_px"]) == pytest.approx(5.)
    assert len(CameraSet(project).candidates((500000, 24, 11))) == 8


@pytest.mark.parametrize("fault", ["duplicate", "truncated", "nan", "unknown", "text"])
def test_track_validation(project, tmp_path, fault):
    path = project / "opensfm/tracks.csv"
    raw = path.read_bytes()
    path.write_bytes(dict(
        duplicate=raw+observation("가.JPG", "21", .17, .04),
        truncated=raw[:-3], nan=raw+observation("나.jpg", "55", float("nan"), 0),
        unknown=b"OPENSFM_TRACKS_VERSION_v900\n",
        text="OPENSFM_TRACKS_VERSION_v1\n가.JPG\t21\t7\t0.17\t0.04\t.1\t8\t9\t10\n".encode())[fault])
    out = tmp_path / "검사"
    if fault in ("unknown", "text"):
        out.mkdir()
        stats = build(project, out)
        if fault == "unknown":
            assert stats["rmse_px"] is None and "지원하지 않는" in str(stats["warnings"])
        else:
            assert stats["rmse_px"] == pytest.approx(5.)
    else:
        with pytest.raises(InputError):
            execute("camera-audit", out, inputs=dict(source=project), options={})
        assert not list(out.iterdir())


def test_cancel_and_guard_inputs(project, tmp_path):
    stop = Event()
    stop.set()
    with pytest.raises(CancelledError):
        CameraSet(project, cancel=stop)
    with pytest.raises(CancelledError):
        CameraSet(project).candidates((500000, 6, 0), cancel=stop)
    with pytest.raises(CancelledError):
        build(project, tmp_path, cancel=stop)
    with pytest.raises(InputError):
        build(project, project)
    with pytest.raises(InputError):
        build(project, tmp_path, residual=0.)
