"""합성 프로젝트로 저장, 복구 및 충돌 시 원본 보존을 검사한다."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest

from kpg import project_io
from kpg.config import InputError
from kpg.project_io import ProjectFile


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "측량 연습"
    folder.mkdir()
    file = ProjectFile(folder / "도로 1.KPG")
    file.save({"name": "첫 현장", "marks": []})
    return file


def test_recover_after_restart(project):
    main = project.path.read_bytes()
    assert json.loads(main.decode("utf-8"))["name"] == "첫 현장"
    assert "첫 현장".encode() in main
    assert project.backup.name == "도로 1.KPG.autosave"
    project.autosave({"marks": [{"x": 0.5}]})
    edited = {"marks": [{"x": 123.45678901, "name": "검사점"}]}
    project.autosave(edited)
    assert project.path.read_bytes() == main
    other = ProjectFile(project.path)
    assert other.read()["marks"] == []
    assert other.recovery() == edited
    other.save(edited)
    assert not project.backup.exists()
    assert ProjectFile(project.path).read() == edited
    other.autosave({"name": "삭제할 변경"})
    other.discard_recovery()
    assert other.recovery() is None
    assert other.read() == edited


def test_new_project_never_overwrites(project):
    new = ProjectFile(project.path)
    with pytest.raises(InputError):
        new.save({})
    with pytest.raises(InputError):
        new.autosave({})
    assert new.read()["name"] == "첫 현장"
    with pytest.raises(InputError):
        ProjectFile(project.path.with_suffix(".JPG"))


@pytest.mark.parametrize("raw", [b"[]", b"{", b'{"id":NaN}', b'{"id":-Infinity}',
                                 b'{"x":1e500}', b'{"x":1,"x":2}', b'{"x":"\xff"}'])
def test_invalid_main_file(project, raw):
    project.path.write_bytes(raw)
    with pytest.raises(InputError):
        project.read()
    assert project.path.read_bytes() == raw


@pytest.mark.parametrize("data", [[], {"level": float("inf")}, {"p": [float("nan")]}, {"bad": object()}])
def test_invalid_payload_preserves_files(project, data):
    before = project.path.read_bytes()
    project.autosave({"keep": True})
    for write in (project.save, project.autosave):
        with pytest.raises(InputError):
            write(data)
        assert project.path.read_bytes() == before
        assert project.recovery() == {"keep": True}


def test_limit_applies_to_both_files(project, monkeypatch):
    monkeypatch.setattr(project_io, "MAX_BYTES", 512)
    with pytest.raises(InputError):
        project.save({"big": "x" * 513})
    project.backup.write_bytes(b" " * 513)
    with pytest.raises(InputError):
        project.recovery()
    project.path.write_bytes(b" " * 513)
    with pytest.raises(InputError):
        project.read()


def test_stale_recovery_and_corruption(project):
    project.autosave({"recovered": 1})
    project.path.write_text('{"changed": 1}', encoding="utf-8")
    assert project.recovery() is None
    for action in (project.save, project.autosave):
        with pytest.raises(InputError):
            action({"late": True})
    with pytest.raises(InputError):
        project.discard_recovery()
    other = ProjectFile(project.path)
    assert other.read() == {"changed": 1} and other.recovery() is None
    other.autosave({"fresh": True})
    assert other.recovery() == {"fresh": True}
    for raw in (b"{", b"{}", b'{"base":"bad","payload":{}}'):
        other.backup.write_bytes(raw)
        with pytest.raises(InputError):
            other.recovery()
        assert other.backup.read_bytes() == raw
    other.discard_recovery()
    assert not other.backup.exists()


def test_foreign_autosave_cannot_be_silently_changed_or_deleted(project):
    other = ProjectFile(project.path)
    other.read()
    assert other.recovery() is None
    project.autosave({"x": 1})
    with pytest.raises(InputError):
        other.discard_recovery()
    with pytest.raises(InputError):
        other.save({"x": 2})
    with pytest.raises(InputError):
        other.autosave({"x": 2})
    assert other.recovery() == {"x": 1}
    project.autosave({"x": 1})  # 내용이 같아도 새 복구 시점이다.
    with pytest.raises(InputError):
        other.discard_recovery()
    assert project.recovery() == {"x": 1}


@pytest.mark.parametrize("method", ["save", "autosave"])
def test_interrupted_replace_preserves_originals(project, monkeypatch, method):
    project.autosave({"x": 2})
    before = {p: p.read_bytes() for p in project.path.parent.iterdir()}

    def fail(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(project_io.os, "replace", fail)
        with pytest.raises(KeyboardInterrupt):
            getattr(project, method)({"x": 3})
    assert before == {p: p.read_bytes() for p in project.path.parent.iterdir()}
    project.save({"x": 4})
    assert project.read() == {"x": 4}


def test_write_failure_before_publish(project, monkeypatch):
    before = project.path.read_bytes()

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(project_io.os, "fsync", full)
    with pytest.raises(OSError):
        project.save({"x": 2})
    assert project.path.read_bytes() == before
    assert list(project.path.parent.iterdir()) == [project.path]


@pytest.mark.parametrize("method", ["save", "autosave"])
def test_parallel_edit_has_one_winner(project, method):
    ready = Barrier(2, timeout=10)

    def update(index):
        editor = ProjectFile(project.path)
        editor.read()
        assert editor.recovery() is None
        ready.wait()
        try:
            getattr(editor, method)({"index": index})
        except InputError:
            return None
        return index

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, (1, 2)))
    assert results.count(None) == 1
    saved = project.read()
    if method == "autosave":
        saved = project.recovery()
    assert saved == {"index": next(i for i in results if i is not None)}


@pytest.mark.parametrize("target", ["path", "backup"])
def test_link_does_not_redirect_project_writes(project, target):
    other = project.path.parent / "사진.JPG"
    other.write_bytes(b"original")
    path = getattr(project, target)
    path.unlink(missing_ok=True)
    try:
        path.symlink_to(other)
    except (NotImplementedError, OSError):
        pytest.skip("링크 생성 권한이 필요합니다")
    with pytest.raises(InputError):
        project.save({})
    with pytest.raises(InputError):
        project.autosave({})
    assert other.read_bytes() == b"original" and path.is_symlink()
