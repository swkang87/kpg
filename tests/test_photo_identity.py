"""저장한 프로젝트의 원본 재연결과 ODX 사본 확인."""
import hashlib
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from conftest import BASIC, jpeg
from kpg import engine
from kpg.config import InputError
from kpg.photo_identity import check_identity, make_identity, validate_identity
from test_engine import products
from test_verify_ab import build


def photos_in(folder):
    return [SimpleNamespace(path=path) for path in engine.photo_files(folder)]


def test_reconnect_moved_photos_by_exact_name_and_content(site, monkeypatch):
    pytest.importorskip("PySide6")
    from kpg.imagery import inspect_photo

    photos = [inspect_photo(path) for path in engine.photo_files(site.photos)]
    expected = {p.path.name: hashlib.sha256(p.path.read_bytes()).hexdigest() for p in photos}
    # 해시를 구할 때 통째로 읽는 회귀를 잡는다.
    monkeypatch.setattr(Path, "read_bytes", lambda path: pytest.fail(f"사진 전체 읽기 {path}"))
    assert make_identity(photos) == expected
    folder = site.photos.rename(site.base / "이동한 원본 사진")
    moved = [inspect_photo(path) for path in reversed(engine.photo_files(folder))]
    assert check_identity(moved, expected) is None
    assert check_identity(moved, {k: v.upper() for k, v in expected.items()}) is None
    assert make_identity(moved) == expected


def test_validate_without_accessing_files(monkeypatch):
    monkeypatch.setattr(Path, "open", lambda path: pytest.fail("저장 기록 검증 중 사진 열기"))
    assert validate_identity({"한글.JPEG": "a" * 64}) is None


@pytest.mark.parametrize("bad", [
    None, [], {}, {1: "1" * 64}, {"a.jpg": None}, {"a.jpg": "f" * 63},
    {"a.jpg": "z" * 64}, {"a.jpg": "a" * 64 + "\n"}, {"../a.jpg": "a" * 64},
    {r"C:\폴더\a.jpg": "a" * 64}, {"오류.png": "a" * 64},
    {"IMG.JPG": "a" * 64, "img.jpg": "b" * 64},
])
def test_invalid_record_rejected(bad):
    with pytest.raises(InputError):
        validate_identity(bad)


def test_duplicate_paths_not_collapsed(site):
    photos = photos_in(site.photos)
    identity = make_identity(photos)
    with pytest.raises(InputError):
        make_identity(photos + photos[:1])
    with pytest.raises(InputError):
        check_identity(photos + photos[:1], identity)


def test_missing_or_changed_bytes(site):
    photos = photos_in(site.photos)
    expected = make_identity(photos)
    path = photos[0].path
    before = path.read_bytes()
    path.write_bytes(before[:-1] + b"x")
    with pytest.raises(InputError, match="내용"):
        check_identity(photos, expected)
    path.unlink()
    with pytest.raises(InputError, match="사진 파일"):
        check_identity(photos, expected)


@pytest.mark.parametrize("change", ["missing", "extra", "rename"])
def test_changed_list_before_staging(site, change):
    expected = make_identity(photos_in(site.photos))
    if change == "missing":
        (site.photos / "가.JPG").unlink()
    elif change == "extra":
        jpeg(site.photos / "추가.JPG", BASIC)
    else:
        (site.photos / "가.JPG").rename(site.photos / "다른.JPG")
    with pytest.raises(InputError, match="목록"):
        check_identity(photos_in(site.photos), expected)
    out = site.base / "출력"
    with pytest.raises(InputError, match="목록"):
        engine.process(site.photos, out, expected_identity=expected)
    assert not out.exists()


@pytest.mark.parametrize("change", ["content", "extra", "source_added"])
def test_engine_checks_actual_copies_before_docker(site, change, monkeypatch):
    pytest.importorskip("rasterio")
    expected = make_identity(photos_in(site.photos))
    copyfile = shutil.copyfile

    def altered(source, target):
        copyfile(source, target)
        if change == "content":
            with target.open("ab") as stream:
                stream.write(b"extra")
        elif change == "extra":
            copyfile(source, target.parent / "추가.JPG")
        else:
            copyfile(source, site.photos / "추가.JPG")

    monkeypatch.setattr(shutil, "copyfile", altered)
    monkeypatch.setattr(engine, "_docker", lambda *args: pytest.fail("원본 대조 실패 후 엔진 실행"))
    with pytest.raises(InputError, match="내용|목록"):
        engine.process(site.photos, site.base / "새 결과", expected_identity=expected)
    if change != "source_added":
        check_identity(photos_in(site.photos), expected)


def test_raw_and_verified_recheck_before_processing(site, monkeypatch):
    pytest.importorskip("rasterio")
    monkeypatch.setattr(engine, "_docker", lambda folder, *args, **kwargs: products(folder))
    expected = make_identity(photos_in(site.photos))
    root = site.base / "실행"
    project = engine.process(site.photos, root, expected_identity=expected)
    check_identity(photos_in(project / "images"), expected)
    site.cfg["rtk"]["non_fixed_policy"] = "downweight"
    selection = site.run("make-geo")
    a, gcp = build(site, selection, "A")
    b, _ = build(site, selection, "B")
    record = site.run("verify-ab", "--a", a, "--b", b, "--selection", selection, "--gcp-run", gcp)
    project = engine.process(a / "images", root, verified=record, expected_identity=expected)
    check_identity(photos_in(project / "images"), expected)
    expected["가.JPG"] = "0" * 64
    with pytest.raises(InputError, match="검증한 사진"):
        engine.process(a / "images", root, verified=record, expected_identity=expected)
