"""ODX 자체를 내려받지 않고, 합성 사진과 실제 형식의 LAZ·GeoTIFF로 실행 경계를 확인한다."""
import io
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

import laspy
import numpy as np
from pyproj import CRS
import pytest

from conftest import BASIC, jpeg
from kpg import engine
from kpg.config import InputError
from kpg.report import sha256
from test_verify_ab import build


def products(project, raster_crs="EPSG:32652"):
    import rasterio
    count = len(list((project / "images").iterdir()))
    stats = project / "opensfm/stats/stats.json"
    stats.parent.mkdir(parents=True)
    stats.write_text(json.dumps({"reconstruction_statistics": {
        "components": 1, "initial_shots_count": count, "reconstructed_shots_count": count,
        "has_gcp": (project / "gcp_list.txt").exists(),
    }}), encoding="utf-8")
    cloud = laspy.create(point_format=7, file_version="1.4")
    cloud.header.add_crs(CRS.from_epsg(32652))
    cloud.x = np.array([12, 13, 14])
    (project / engine.CLOUD).parent.mkdir()
    cloud.write(project / engine.CLOUD)
    (project / engine.ORTHO).parent.mkdir()
    with rasterio.open(project / engine.ORTHO, "w", driver="GTiff", width=20, height=10, count=3,
                       dtype="uint8", crs=raster_crs, transform=rasterio.transform.from_origin(100, 200, 1, 1)) as ds:
        ds.write(np.ones((3, 10, 20), dtype="uint8"))


@pytest.fixture
def docker(monkeypatch):
    calls = []

    class FakeDocker:
        def __init__(self, command, **kwargs):
            assert command[:3] == ["docker", "run", "--rm"]
            assert not kwargs.get("shell")
            calls.append(command)
            mount = command[command.index("-v") + 1]
            project = Path(mount.removesuffix(":/datasets/kpg"))
            products(project)
            self.stdout = io.StringIO("\033[32m[INFO]\033[0m ODX test\n")
            self.returncode = 0

        def wait(self):
            return self.returncode

    monkeypatch.setattr(engine.subprocess, "Popen", FakeDocker)
    return calls


def status(project):
    return json.loads((project / "process.json").read_text(encoding="utf-8"))


def test_photo_only(site, docker):
    pytest.importorskip("rasterio")
    jpeg(site.photos / "마.jpg", tags=BASIC, mpo=True)
    (site.photos / "무시.txt").write_text("memo", encoding="utf-8")
    jpeg(site.photos / "하위" / "무시.jpg")
    original = {p.name: sha256(p) for p in engine.photo_files(site.photos)}
    root = site.base / "첫째, 둘째 결과"
    messages = []
    first = engine.process(site.photos, root, quality="medium", log=messages.append)
    second = engine.process(site.photos, root)
    assert second != first and first.parent == second.parent == root
    assert {p.name: sha256(p) for p in (first / "images").iterdir()} == original
    assert len(original) == 4 and original == {p.name: sha256(p) for p in engine.photo_files(site.photos)}
    assert not (first / "gcp_list.txt").exists()
    assert "[INFO] ODX test" in messages
    assert "[INFO] ODX test" in (first / "process.log").read_text(encoding="utf-8")
    assert any("예비" in line for line in messages)
    info = status(first)
    assert (info["mode"], info["photos"], info["quality"]) == ("raw", 4, "medium")
    assert (info["status"], info["points"], info["crs"], info["width"]) == ("success", 3, "EPSG:32652", 20)
    cmd = docker[0]
    assert cmd.count("-v") == 1 and cmd[cmd.index("-v") + 1] == f"{first}:/datasets/kpg"
    assert cmd[cmd.index("--pc-quality") + 1] == "medium"
    assert "--force-gps" not in cmd and engine.IMAGE in cmd


@pytest.fixture
def pair(site):
    site.cfg["rtk"]["non_fixed_policy"] = "downweight"
    selected = site.run("make-geo")
    a, gcp = build(site, selected, "A")
    b, _ = build(site, selected, "B")
    verified = site.run("verify-ab", "--a", a, "--b", b, "--selection", selected, "--gcp-run", gcp)
    return a, b, verified


def test_pair_uses_copies_and_same_options(site, pair, docker):
    pytest.importorskip("rasterio")
    a, b, verified = pair
    for side, original in (("A", a), ("B", b)):
        images = engine.verified_photos(verified, side)
        assert images == original / "images"
        project = engine.process(images, site.base / "실행", verified=verified, side=side)
        assert status(project)["mode"] == side
        for name in ("gcp_list.txt", "geo.txt"):
            assert sha256(project / name) == sha256(original / name)
            assert not (project / name).samefile(original / name)
        assert not (original / "process.json").exists()
    cmd_a, cmd_b = (cmd[cmd.index(engine.IMAGE):] for cmd in docker)
    assert cmd_a + ["--force-gps"] == cmd_b
    assert "--pc-classify" in cmd_a and cmd_a[cmd_a.index("--pc-quality") + 1] == "high"
    assert "--skip-3dmodel" in cmd_a and "--fast-orthophoto" not in cmd_a
    assert not {"--use-exif", "--gps-accuracy", "--force-gps"}.intersection(cmd_a)


@pytest.mark.parametrize("changed", ["image", "geo", "gcp", "extra", "counts", "selection", "gcp_run",
                                    "wrong_side", "medium", "no_provenance"])
def test_reject_uncertain_run_before_docker(site, pair, docker, changed):
    pytest.importorskip("rasterio")
    a, b, verified = pair
    manifest = verified / "ab_manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    photos = a / "images"
    if changed == "image":
        jpeg(photos / "가.JPG")
    elif changed == "extra":
        (photos / "Thumbs.db").touch()
    elif changed in ("geo", "gcp"):
        (a / ("geo.txt" if changed == "geo" else "gcp_list.txt")).write_bytes(b"test")
    elif changed == "counts":
        data["counts"]["photos"] += 1
    elif changed == "selection":
        with (Path(data["selection"]) / "selection.json").open("ab") as stream:
            stream.write(b" ")
    elif changed == "gcp_run":
        (Path(data["gcp_run"]) / "gcp_list.txt").write_bytes(b"changed")
    elif changed == "wrong_side":
        photos = b / "images"
    elif changed == "no_provenance":
        data["selection"] = None
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InputError):
        engine.process(photos, site.base / "출력", verified=verified, quality="medium" if changed == "medium" else "high")
    assert not docker


def test_short_or_overlapping_input(site, docker):
    with pytest.raises(InputError, match="겹칩니다"):
        engine.process(site.photos, site.photos / "출력")
    assert not (site.photos / "출력").exists()
    (site.photos / "다.jpg").unlink()
    assert len(engine.photo_files(site.photos)) == 2
    with pytest.raises(InputError, match="3장"):
        engine.process(site.photos, site.base / "출력")
    assert not docker


def test_protect_b_when_processing_a(site, pair, docker):
    a, b, verified = pair
    with pytest.raises(InputError, match="겹칩니다"):
        engine.process(a / "images", b / "images", verified=verified)
    assert not docker


def test_changed_preview(site, docker):
    original = engine.photo_files(site.photos)
    jpeg(site.photos / "추가.jpg", BASIC)
    with pytest.raises(InputError, match="목록"):
        engine.process(site.photos, site.base / "출력", expected_photos=original)
    assert not docker


@pytest.mark.parametrize("tags", [None, {**BASIC, "GpsLongitude": None}, {**BASIC, "GpsLatitude": "100"}])
def test_raw_needs_usable_photo_positions(site, docker, tags):
    pytest.importorskip("rasterio")
    jpeg(site.photos / "가.JPG", tags)
    with pytest.raises(InputError, match="가.JPG"):
        engine.process(site.photos, site.base / "출력")
    assert not docker


def test_cli_paths_and_side(site, docker, monkeypatch):
    monkeypatch.chdir(site.photos)
    assert len(engine.photo_files(Path("..") / site.photos.name)) == 3
    with pytest.raises(InputError, match="verify-ab"):
        engine.process(site.photos, site.base / "출력", side="B")
    with pytest.raises(InputError, match="폴더"):
        engine.photo_files(site.base / "없음")
    assert not docker


def test_symlink_not_copied(site, docker):
    try:
        (site.photos / "링크.jpg").symlink_to(site.photos / "다.jpg")
    except (OSError, NotImplementedError):
        pytest.skip("심볼릭 링크 권한이 필요합니다")
    with pytest.raises(InputError, match="일반 파일"):
        engine.process(site.photos, site.base / "출력")
    assert not docker


@pytest.mark.parametrize("fault", ["empty", "bad_crs", "cut_cloud", "cut_raster", "engine"])
def test_failed_run_not_promoted(site, monkeypatch, fault):
    pytest.importorskip("rasterio")

    def broken(project, *args):
        if fault == "engine":
            raise InputError("엔진 실패")
        if fault == "empty":
            return
        products(project, "EPSG:5187" if fault == "bad_crs" else "EPSG:32652")
        if fault in ("cut_cloud", "cut_raster"):
            path = project / (engine.CLOUD if fault == "cut_cloud" else engine.ORTHO)
            with path.open("r+b") as stream:
                stream.truncate(path.stat().st_size // 2)

    monkeypatch.setattr(engine, "_docker", broken)
    root = site.base / "출력"
    with pytest.raises(InputError):
        engine.process(site.photos, root)
    project, = root.iterdir()
    assert status(project)["status"] == "failed"
    assert (project / "process.log").is_file()


def test_missing_rasterio_does_not_start_docker(site, docker, monkeypatch):
    monkeypatch.setitem(sys.modules, "rasterio", None)
    with pytest.raises(InputError, match="requirements-desktop"):
        engine.process(site.photos, site.base / "출력")
    assert not docker
    assert not (site.base / "출력").exists()


@pytest.mark.parametrize("invalid", [{"components": 2}, {"initial_shots_count": 2},
                                    {"reconstructed_shots_count": 2}, {"has_gcp": False}])
def test_reject_partial_alignment(site, invalid):
    path = site.base / "opensfm/stats/stats.json"
    path.parent.mkdir(parents=True)
    stats = dict(components=1, initial_shots_count=3, reconstructed_shots_count=3, has_gcp=True)
    stats.update(invalid)
    path.write_text(json.dumps({"reconstruction_statistics": stats}), encoding="utf-8")
    with pytest.raises(InputError):
        engine._check_alignment(site.base, 3, "B")


@pytest.mark.parametrize("timeout", [False, True])
def test_cancel_stops_own_container(site, monkeypatch, timeout):
    pytest.importorskip("rasterio")
    stopped = []
    cancel = Event()

    class Pending:
        def __init__(self, command, **kwargs):
            self.stdout = io.StringIO()
            self.name = command[command.index("--name") + 1]
            self.returncode = None
            stopped.append(self.name)
            cancel.set()

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = 1

        def wait(self):
            assert self.returncode == 1
            return self.returncode

    def stop(command, **kwargs):
        assert command[:2] == ["docker", "stop"]
        stopped.append(command[-1])
        if timeout:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(engine.subprocess, "Popen", Pending)
    monkeypatch.setattr(engine.subprocess, "run", stop)
    root = site.base / "출력"
    with pytest.raises(engine.Cancelled):
        engine.process(site.photos, root, cancel=cancel)
    assert stopped[0] == stopped[1] and stopped[0].startswith("kpg-")
    project, = root.iterdir()
    assert status(project)["status"] == "cancelled"
    assert ("docker stop " in (project / "process.log").read_text(encoding="utf-8")) == timeout
