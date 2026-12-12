"""합성 현장으로 .kpg 문서의 연결, 이동, 재검증을 확인한다."""
import json

import laspy
import pytest

pytest.importorskip("PySide6")

from conftest import BASIC, jpeg
from kpg import engine
from kpg.config import InputError
from kpg.project import Entry, Options, Project
from kpg.workspace import Workspace
from test_engine import docker, pair, products


def round_trip(project, path):
    payload = json.loads(json.dumps(project.encode(path), ensure_ascii=False, allow_nan=False))
    restored = Project.decode(payload, path)
    assert restored == project
    return restored


def test_relative_links_survive_moving_entire_site(site):
    path = site.base / "작업 문서" / "시험 현장.kpg"
    project = round_trip(Project(), path)
    assert project.current is None
    entry = Entry.create(Workspace.open(site.photos))
    entry.options = Options(quality="medium", ground=False, resolution=2.5, concurrency=2)
    entry.view = {"tab": 0, "marks": True, "photo": "가.JPG", "image": {"zoom": 2, "x": 0.4, "y": 0.6}}
    project.attach(entry)
    project.attach(Entry.create(Workspace.open(site.photos)))
    assert project.entries == [entry] and project.current is entry
    assert entry.role == "photos" and entry.title == site.photos.name
    payload = round_trip(project, path).encode(path)
    assert payload["entries"][0]["path"] == "../원본 사진"
    moved = site.base.rename(site.base.with_name("옮긴 시험 현장"))
    restored = Project.decode(payload, moved / path.relative_to(site.base))
    assert restored.current.load().path == moved / site.photos.name
    assert restored.current.options == entry.options and restored.current.view == entry.view


def test_photo_relink_is_non_mutating_and_checks_content(site):
    entry = Entry.create(Workspace.open(site.photos))
    project = Project([entry], 0)
    moved = site.photos.rename(site.base / "이동한 원본")
    with pytest.raises(InputError):
        entry.load()
    assert entry.load(moved).path == moved
    assert entry.path == site.photos
    (moved / "process.json").write_text("{}", encoding="utf-8")
    with pytest.raises(InputError):
        entry.load(moved)
    (moved / "process.json").unlink()
    jpeg(moved / "가.JPG", {**BASIC, "RtkFlag": 34})
    with pytest.raises(InputError, match="가.JPG"):
        entry.load(moved)
    moved.rename(site.photos)
    with pytest.raises(InputError):
        project.attach(Entry.create(Workspace.open(site.photos)))
    assert project.entries == [entry] and project.current is entry


def test_verified_sides_share_manifest_but_keep_separate_views(site, pair):
    a, b, verified = pair
    manifest = verified / "ab_manifest.json"
    path = site.base / "비교시험.kpg"
    project = Project()
    for side in ("A", "B"):
        entry = Entry.create(Workspace.open(manifest, side))
        assert entry.role == "verified" and entry.path == manifest
        entry.view = {"marks": side == "A"}
        project.attach(entry)
    project.attach(Entry.create(Workspace.open(manifest, "A")))
    restored = round_trip(project, path)
    first, second = restored.entries
    assert restored.current is first and first.title != second.title
    assert first.view != second.view
    assert first.load().path == a / "images" and second.load().path == b / "images"
    payload = project.encode(path)
    payload["entries"][1]["options"]["quality"] = "medium"
    with pytest.raises(InputError, match="비교시험"):
        Project.decode(payload, path)
    moved = verified.rename(site.base / "옮긴 확인 기록") / manifest.name
    assert second.load(moved).mode == "B"
    jpeg(b / "images" / "가.JPG", {**BASIC, "RtkFlag": 34})
    with pytest.raises(InputError):
        second.load(moved)
    with moved.open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(InputError):
        first.load(moved)


@pytest.mark.parametrize("mode", ["raw", "A", "B"])
def test_relocated_result_checks_all_files_and_options(site, pair, docker, mode):
    rasterio = pytest.importorskip("rasterio")
    a, b, verified = pair
    output = site.base / "처리 결과"
    if mode == "raw":
        folder = engine.process(site.photos, output, quality="medium", ground=False, resolution=2, concurrency=3)
        options = Options("medium", False, 2, 3)
    else:
        photos = (a if mode == "A" else b) / "images"
        folder = engine.process(photos, output, verified=verified, side=mode)
        options = Options()
    project = Project([Entry.create(Workspace.open(folder))], 0)
    path = site.base / "점군 및 정사사진.kpg"
    entry = round_trip(project, path).current
    assert entry.role == "result" and entry.mode == mode and entry.options == options
    assert entry.path == folder / "process.json" and not entry.identity
    moved = folder.rename(site.base / "옮긴 처리 결과")
    record = moved / "process.json"
    assert entry.load(record).cloud_file == moved / engine.CLOUD
    if mode == "raw":
        payload = project.encode(path)
        payload["entries"][0]["options"]["quality"] = "high"
        with pytest.raises(InputError, match="설정"):
            Project.decode(payload, path).current.load(record)
    # 사진 수, 점 수, 영상 크기와 좌표계를 그대로 두고 한 파일씩 바꾼다.
    names = ["process.json", engine.CLOUD, engine.ORTHO, "images/가.JPG"]
    if mode != "raw":
        names.extend(["gcp_list.txt", "geo.txt"])
    for name in names:
        target = moved / name
        original = target.read_bytes()
        if name == engine.CLOUD:
            cloud = laspy.read(target)
            cloud.x[0] += 1
            cloud.write(target)
        elif name == engine.ORTHO:
            with rasterio.open(target, "r+") as ds:
                ds.write(ds.read(1) + 1, 1)
        elif name == "images/가.JPG":
            jpeg(target, {**BASIC, "RtkFlag": 34})
        else:
            target.write_bytes(b" " + original)
        assert target.read_bytes() != original
        with pytest.raises(InputError):
            entry.load(record)
        target.write_bytes(original)
    assert entry.load(record).mode == mode


@pytest.mark.parametrize("name", [engine.CLOUD, engine.ORTHO])
def test_external_data_keeps_file_digest_on_relink(site, name):
    pytest.importorskip("rasterio")
    (site.base / "images").mkdir()
    products(site.base)
    source = site.base / name
    project = Project([Entry.create(Workspace.open(source))], 0)
    entry = round_trip(project, site.base / "외부 성과.kpg").current
    assert entry.role == entry.mode == "external" and entry.title == source.name
    moved = source.rename(site.base / source.name)
    assert entry.load(moved).path == moved
    with moved.open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(InputError):
        entry.load(moved)


@pytest.fixture
def document(tmp_path):
    # 연결 경로가 사라져도 문서는 먼저 열 수 있어야 재연결이 가능하다.
    path = tmp_path / "복구 대상.kpg"
    entry = Entry(tmp_path / "원본", "photos", "raw", "2026-01-01T12:00:00+09:00", {"가.JPG": "a" * 64})
    return path, round_trip(Project([entry], 0), path).encode(path)


@pytest.mark.parametrize("invalid", [
    {"format": "other"}, {"version": True}, {"version": 999}, {"entries": {}}, {"entries": []},
    {"entries": [{}]}, {"index": False}, {"index": -1}, {"index": 1},
])
def test_invalid_project_schema(document, invalid):
    path, payload = document
    with pytest.raises(InputError):
        Project.decode({**payload, **invalid}, path)


@pytest.mark.parametrize("invalid", [
    {"path": "  "}, {"path": "a\0b"}, {"role": "other"}, {"mode": "B"}, {"stamp": "어제"},
    {"identity": {}}, {"identity": {"../가.jpg": "f" * 64}}, {"digest": "0" * 64},
    {"options": []}, {"options": {"ground": 0}}, {"options": {"quality": "ultra"}},
    {"view": []}, {"view": {"tab": True}}, {"view": {"tab": 3}}, {"view": {"height": 1}},
    {"view": {"marks": "false"}},
    {"role": "external", "mode": "external", "path": "점군.laz", "digest": "0" * 64},
    {"role": "result", "path": "process.json", "identity": {}, "digest": "short"},
    {"role": "verified", "mode": "A", "path": "process.json", "digest": "0" * 64},
])
def test_invalid_entry_schema(document, invalid):
    path, payload = document
    payload["entries"][0].update(invalid)
    with pytest.raises(InputError):
        Project.decode(payload, path)


def test_duplicate_normalized_paths_rejected(document):
    path, payload = document
    payload["entries"].append(dict(payload["entries"][0], path="하위/../원본"))
    with pytest.raises(InputError, match="두 번"):
        Project.decode(payload, path)
