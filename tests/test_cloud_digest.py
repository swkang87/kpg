"""점군 색인과 .kpg 확인은 한 번 열 때에만 같은 원본의 SHA-256을 공유한다."""
from concurrent.futures import CancelledError
import hashlib
import os
from pathlib import Path
from threading import Event

import pytest

pytest.importorskip("PySide6")

from kpg import cloud_index, cloud_view, engine
from kpg.config import InputError
from kpg.project import Entry
from kpg.workspace import Workspace
from test_cloud_index import write_cloud
from test_engine import docker


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "점군 캐시"))
    # 소량의 합성점으로도 대용량 경로를 실행한다.
    monkeypatch.setattr(cloud_view, "MAX_POINTS", 2)
    path = tmp_path / "외부 점군.LAS"
    write_cloud(path)
    return path


def count_hash_reads(monkeypatch, source):
    original = Path.open
    reads = []

    def track(path, mode="r", *args, **kwargs):
        # laspy의 점 레코드 읽기는 별도 파일 핸들이다.
        if path == source and mode == "rb":
            reads.append(path)
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    return reads


@pytest.mark.parametrize("memory", [False, True])
def test_one_hash_per_open_even_for_existing_cache(source, monkeypatch, memory):
    if memory:
        monkeypatch.setattr(cloud_view, "MAX_POINTS", 100)
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    reads = count_hash_reads(monkeypatch, source)
    data = Workspace.open(source)
    assert (data.cloud.index.folder is None) == memory
    entry = Entry.create(data)
    assert entry.digest == expected and reads == [source]
    assert entry.load().cloud.index.reused == (not memory)
    assert reads == [source, source]

    # 다음 열기에서는 파일 크기와 수정 시각이 같아도 새로 읽어 검증한 뒤에만 색인을 연다.
    before = source.stat()
    with source.open("r+b") as stream:
        stream.seek(-1, os.SEEK_END)
        byte = stream.read(1)[0]
        stream.seek(-1, os.SEEK_END)
        stream.write(bytes([byte ^ 1]))
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    monkeypatch.setattr(Workspace, "open", lambda *a, **kw: pytest.fail("검증 실패 후 자료 열기"))
    with pytest.raises(InputError):
        entry.load()
    assert reads == [source] * 3


def test_result_digest_compatible_and_cloud_hashed_once(site, source, docker, monkeypatch):
    pytest.importorskip("rasterio")
    folder = engine.process(site.photos, site.base / "결과")
    cloud = folder / engine.CLOUD
    # 이전 버전과 같은 파일 순서, 상대 경로, 바이너리 해시를 유지해야 한다.
    expected = hashlib.sha256()
    files = [folder / "process.json", cloud, folder / engine.ORTHO, *sorted((folder / "images").iterdir())]
    for item in files:
        expected.update(item.relative_to(folder).as_posix().encode() + b"\0")
        expected.update(hashlib.sha256(item.read_bytes()).digest())
    reads = count_hash_reads(monkeypatch, cloud)
    data = Workspace.open(folder)
    entry = Entry.create(data)
    assert entry.digest == expected.hexdigest() and reads == [cloud]
    assert entry.load().cloud.index.reused
    assert reads == [cloud] * 2

    original = cloud_index.hash_file

    def change_while_reading_ortho(path, cancel):
        if path == folder / engine.ORTHO:
            with cloud.open("ab") as stream:
                stream.write(b"changed")
        return original(path, cancel)

    monkeypatch.setattr(cloud_index, "hash_file", change_while_reading_ortho)
    with pytest.raises(InputError, match="변경"):
        Entry.create(data)


def test_different_path_cannot_borrow_hash_even_for_same_inode(source):
    other = source.with_name("다른 경로.las")
    try:
        other.hardlink_to(source)
    except OSError:
        pytest.skip("하드 링크를 지원하는 파일 시스템이 필요합니다")
    known = Workspace.open(source).cloud.index.source_hash
    with pytest.raises(InputError, match="변경"):
        cloud_index.open_index(other, source_hash=known)


@pytest.mark.parametrize("when", ["hash", "create", "before_open", "after_open"])
def test_change_between_hash_and_display_is_rejected(source, monkeypatch, when):
    def change():
        with source.open("ab") as stream:
            stream.write(b"changed")

    data = Workspace.open(source)
    if when == "create":
        change()
        with pytest.raises(InputError, match="변경"):
            Entry.create(data)
        return
    entry = Entry.create(data)
    original_hash = cloud_index.hash_file
    original_open = Workspace.open

    def read(path, cancel):
        value = original_hash(path, cancel)
        if when == "hash":
            change()
        return value

    def load(*args, **kwargs):
        if when == "before_open":
            change()
        result = original_open(*args, **kwargs)
        if when == "after_open":
            change()
        return result

    monkeypatch.setattr(cloud_index, "hash_file", read)
    monkeypatch.setattr(Workspace, "open", load)
    with pytest.raises(InputError, match="변경"):
        entry.load()


def test_cancel_while_hashing_or_using_existing_hash(source, monkeypatch):
    data = Workspace.open(source)
    entry = Entry.create(data)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        Entry.create(data, cancel=cancel)
    cancel.clear()
    original = cloud_index.sha256

    class StopAfterBlock:
        def update(self, block):
            assert block
            cancel.set()

    monkeypatch.setattr(cloud_index, "sha256", StopAfterBlock)
    with pytest.raises(CancelledError):
        entry.load(cancel=cancel)
    monkeypatch.setattr(cloud_index, "sha256", original)
    cancel.clear()
    assert entry.load(cancel=cancel).cloud.index.reused
