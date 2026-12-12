"""실제 편집기와 한글 경로의 합성 입력으로 복구·보관 한도·원본 보존을 확인한다."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time

import pytest

pytest.importorskip("rasterio")
from kpg import design_backup
from kpg.design_backup import Backups
from kpg.design_document import Document


@pytest.fixture
def source(tmp_path, monkeypatch):
    folder = tmp_path / "현장 사본"
    folder.mkdir()
    for name in ("road_edit.json", "road_edit_alignment.json", "road_edit_points.csv", "site.json", "site_points.csv"):
        shutil.copyfile(Path(__file__).resolve().parents[2] / "examples/design" / name, folder / name)
    monkeypatch.setattr(design_backup, "location", lambda: tmp_path / "복구 보관함")
    return folder / "road_edit.json"


def _edit(doc, shift=1):
    state = deepcopy(doc.initial)
    if doc.site:
        state.project["blocks"][0]["elevation_m"] += shift / 10
    else:
        state.alignment["ips"][1]["radius_m"] += shift
        state.project["profile"][1]["elevation_m"] += shift / 100
    return state


@pytest.mark.parametrize("name", ["road_edit.json", "site.json"])
def test_round_trip_only_settings(source, name):
    source = source.with_name(name)
    photos = source.parent / "photos"
    photos.mkdir()
    (photos / "private.jpg").write_bytes(b"not for copying")
    originals = {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
    source.chmod(0o444)
    try:
        doc = Document(source)
        copies = Backups(doc)
        assert not copies.entries() and not copies.folder.exists()
        state = _edit(doc)
        expected = doc.preview(state)
        path = copies.store(state)
        assert copies.store(deepcopy(state)) == path
        assert list(copies.folder.iterdir()) == [path]
        assert path.stem.split("-")[-1] == sha256(path.read_bytes()).hexdigest()
        payload = json.loads(path.read_bytes())
        assert "terrain" not in payload["project"] and "path" not in payload["project"]
        assert b"private.jpg" not in path.read_bytes() and str(source) not in path.read_text(encoding="utf-8")
        reopened = Backups(Document(source))
        assert reopened.entries() == [path] and reopened.label(path)
        restored, record = reopened.restore(path)
        assert restored == state and record == expected
        assert restored != reopened.doc.initial
        assert originals == {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
    finally:
        source.chmod(0o644)


def test_bound_and_append_only_across_windows(source):
    a, b = Backups(Document(source)), Backups(Document(source))
    files = []
    other = None
    for i in range(design_backup.KEEP + 3):
        copies = a if i % 2 else b
        files.append(copies.store(_edit(copies.doc, i+1)))
        if not i:
            other = copies.folder / "다른 기록.json"
            other.write_text("untouched", encoding="utf-8")
    assert a.entries() == b.entries() == files[::-1][:design_backup.KEEP]
    assert not files[0].exists() and other.read_text(encoding="utf-8") == "untouched"
    with pytest.raises(ValueError, match="없습니다"):
        b.restore(files[0])
    assert a.restore(files[-1])[0] == _edit(a.doc, len(files))


def test_road_review_survives_restart(source):
    doc = Document(source)
    uid = next(row["uid"] for row in doc.baseline["reviews"] if row["kind"] == "radius")
    state = doc.review(doc.initial, uid, confirmed=True, reviewer="시험 담당", scope="합성 자료",
                       road_type="시험 도로", design_speed_kmh=60, max_superelevation_pct=6)
    path = Backups(doc).store(state)
    restored, record = Backups(Document(source)).restore(path)
    assert restored == state and record == doc.preview(state)
    assert restored.project["geometry_reviews"] and restored.project["standards"]


def test_same_clock_does_not_overwrite(source, monkeypatch):
    clock = design_backup.datetime

    class Fixed(clock):
        @classmethod
        def now(cls, tz):
            return cls(2026, 1, 1, tzinfo=tz)

    monkeypatch.setattr(design_backup, "datetime", Fixed)
    copies = Backups(Document(source))
    a = copies.store(_edit(copies.doc))
    original = a.read_bytes()
    b = copies.store(_edit(copies.doc, 2))
    assert copies.entries() == [b, a]
    assert a.read_bytes() == original


def test_damage_and_unrelated_copy(source):
    backups = Backups(Document(source))
    first = backups.store(_edit(backups.doc))
    broken = backups.store(_edit(backups.doc, 2))
    broken.write_bytes(b"{}")
    with pytest.raises(ValueError, match="손상"):
        backups.restore(broken)
    assert backups.restore(first)[0] == _edit(backups.doc)
    another = source.with_name("이름 변경.json")
    shutil.copyfile(source, another)
    new = Backups(Document(another))
    assert new.entries() == []
    with pytest.raises(ValueError, match="이 설계"):
        new.restore(first)
    new.folder.mkdir()
    with pytest.raises(ValueError, match="대상 설계"):
        new.restore(Path(shutil.copyfile(first, new.folder / first.name)))
    backups.store(_edit(backups.doc, 3))
    assert broken.read_bytes() == b"{}"


@pytest.mark.parametrize("name", ["road_edit.json", "road_edit_alignment.json", "road_edit_points.csv"])
def test_reject_changed_or_lost_input(source, name):
    copies = Backups(Document(source))
    chosen = copies.store(_edit(copies.doc))
    target = source.with_name(name)
    saved = target.read_bytes()
    target.unlink()
    with pytest.raises((ValueError, OSError)):
        copies.restore(chosen)
    target.write_bytes(saved + b"\n")
    with pytest.raises(ValueError, match="원본"):
        copies.store(_edit(copies.doc, 3))
    with pytest.raises(ValueError, match="원본"):
        copies.restore(chosen)
    with pytest.raises(ValueError, match="원본"):
        Backups(Document(source)).restore(chosen)
    assert copies.entries() == [chosen]


def test_limits_and_failed_writes_leave_older_copy(source, monkeypatch):
    copies = Backups(Document(source))
    chosen = copies.store(_edit(copies.doc))
    with monkeypatch.context() as limited:
        limited.setattr(design_backup, "MAX_BYTES", 1)
        with pytest.raises(ValueError, match="MiB"):
            copies.store(_edit(copies.doc, 2))
    monkeypatch.setattr(design_backup, "_install", _deny)
    with pytest.raises(PermissionError):
        copies.store(_edit(copies.doc, 3))
    assert list(copies.folder.iterdir()) == [chosen]
    assert copies.restore(chosen)[0] == _edit(copies.doc)
    changed = _edit(copies.doc)
    changed.project["terrain"]["path"] = "wrong.csv"
    with pytest.raises(ValueError, match="지원하지 않는"):
        copies.store(changed)


def _deny(*args, **kwargs):
    raise PermissionError("읽기 전용")


def test_linked_copy_rejected(source):
    copies = Backups(Document(source))
    path = copies.store(_edit(copies.doc))
    try:
        os.link(path, source.parent / "복제.json")
    except OSError:
        pytest.skip("하드링크를 지원하지 않는 파일 시스템")
    with pytest.raises(ValueError, match="링크"):
        copies.restore(path)


def test_disallow_altered_references_even_with_new_digest(source):
    copies = Backups(Document(source))
    path = copies.store(_edit(copies.doc))
    data = json.loads(path.read_bytes())
    data["project"]["terrain"] = {"path": "wrong.csv"}
    raw = json.dumps(data).encode()
    forged = copies.folder / (data["created"] + "-" + sha256(raw).hexdigest() + ".json")
    forged.write_bytes(raw)
    with pytest.raises(ValueError, match="형식"):
        copies.restore(forged)


def _wait(view):
    from PySide6.QtWidgets import QApplication

    limit = time.monotonic() + 45
    while view.job or view.timer.isActive() or view.pending:
        assert time.monotonic() < limit
        QApplication.processEvents()
        time.sleep(.005)
    QApplication.processEvents()


@pytest.fixture
def editor(source, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    from kpg.design_editor import DesignEditor

    app = QApplication.instance() or QApplication([])
    view = DesignEditor()
    view.show()
    view.load(source.with_name("site.json"))
    _wait(view)
    assert view.doc is not None and not view.copies.entries()
    yield view
    _wait(view)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    view.close()
    view.deleteLater()
    app.sendPostedEvents(view, QEvent.Type.DeferredDelete)


def test_explicit_restore_and_undo(editor, monkeypatch, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    v = editor
    v._change(_edit(v.doc))
    _wait(v)
    state, record = v.state, v.record
    chosen, = v.copies.entries()
    assert "1" in v.recover.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    v.load(v.doc.source)
    _wait(v)
    assert v.state == v.doc.initial and v.record == v.doc.baseline
    for apply in (False, True):
        def respond():
            dialog = v.findChildren(QInputDialog)[-1]
            dialog.accept() if apply else dialog.reject()

        QTimer.singleShot(0, respond)
        v.recover.click()
        _wait(v)
        assert v.state == (state if apply else v.doc.initial)
    assert v.record == record and v.saved == v.doc.initial
    v.back.click()
    _wait(v)
    assert v.state == v.doc.initial
    v.forward.click()
    _wait(v)
    assert v.state == state
    chosen.unlink()
    v.save_to(tmp_path / "출력")
    _wait(v)
    assert v.saved_folder and len(v.copies.entries()) == 1
    assert v.copies.restore(v.copies.entries()[0])[0] == state


def test_backup_error_does_not_hide_result(editor, monkeypatch, tmp_path):
    v = editor
    monkeypatch.setattr(design_backup, "NamedTemporaryFile", _deny)
    v._change(_edit(v.doc))
    _wait(v)
    assert "오류" in v.recover.text() and "읽기 전용" in v.recover.toolTip()
    assert v.record and v.save.isEnabled() and not v.copies.entries()
    v.recover.click()
    assert "읽기 전용" in v.notice.text()
    v.save_to(tmp_path / "다른 위치")
    _wait(v)
    assert (v.saved_folder / "output/site.json").is_file()


def test_failed_recovery_leaves_editor_intact(editor, monkeypatch):
    v = editor
    chosen = v.copies.store(_edit(v.doc))
    chosen.write_bytes(b"{}")
    monkeypatch.setattr(v, "_pick_copy", lambda: chosen)
    v.recover.click()
    _wait(v)
    assert "손상" in v.notice.text()
    assert v.state == v.doc.initial and v.record == v.doc.baseline
    assert v.cursor == 0 and v.save.isEnabled()


def test_failed_manual_save_keeps_recovery(editor, tmp_path):
    v = editor
    v._change(_edit(v.doc))
    _wait(v)
    path, = v.copies.entries()
    destination = tmp_path / "기존 파일"
    destination.write_bytes(b"existing")
    v.save_to(destination)
    _wait(v)
    assert destination.read_bytes() == b"existing"
    assert v.saved_folder is None and v.saved == v.doc.initial != v.state
    assert v.copies.restore(path)[0] == v.state
