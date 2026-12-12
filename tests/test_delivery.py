"""실제 현장 경로 대신 합성 작업 결과와 모의 납품 상대경로만 사용한다."""
from concurrent.futures import CancelledError
from hashlib import sha256
import json
from pathlib import Path
import stat
from threading import Event
from zipfile import ZipFile, ZipInfo

import pytest

from kpg import __version__, delivery, evidence
from kpg.config import InputError


def _task(folder, name, files, *, summary=None, legacy=False):
    folder.mkdir()
    for f in files:
        (folder / f).write_bytes(("합성 " + f).encode())
    (folder / "settings.json").write_text('{"private":true}')
    record = dict(format="KPG-result-1", command=name, version="0.10.0" if legacy else __version__,
                  inputs={"source": {"path": str(folder / "private.png")}}, options={}, summary=summary or {})
    if legacy:
        (folder / "task.json").write_text(json.dumps(record))
    else:
        evidence.seal(folder, record)
    return folder


@pytest.fixture
def terrain(tmp_path):
    return _task(tmp_path / "기밀 경로", "terrain", ["dsm.png", "dtm.png", "dsm.tif", "contours.dxf",
                                                   "diagnostics.csv", "run_log.txt", "field.jpg"])


def _cloud(folder):
    folder.mkdir()
    body = b"synthetic point cloud"
    (folder / "edited.laz").write_bytes(body)
    (folder / "point_numbers.bin").write_bytes(b"private")
    result = dict(name="edited.laz", sha256=sha256(body).hexdigest())
    (folder / "edits.json").write_text(json.dumps(dict(version=1, kpg=__version__, result=result)))
    return folder


def test_multiple_results_catalog_hashes_sizes_and_no_paths(tmp_path, terrain):
    edit = _cloud(tmp_path / "현장 점군")
    second = _task(tmp_path / "두번째 경로", "terrain", ["dsm.png", "dsm.tif"], legacy=True)
    original = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    things = [edit, terrain, second]
    limited = delivery.plan(things)
    assert limited == ["01-terrain/dsm.png", "01-terrain/dtm.png",
                       "01-terrain/contours.dxf", "02-terrain/dsm.png"]
    planned = delivery.plan(things, include_data=True)
    assert planned[0] == "01-cloud-edit/edited.laz" and len(planned) == 7
    reports = tmp_path / "교부"
    logs = []
    zip1 = delivery.create(things, reports, log=logs.append)
    assert "수신자" in logs[0]
    first_bytes = zip1.read_bytes()
    zip2 = delivery.create(things, reports, include_data=True)
    assert zip2 != zip1 and first_bytes == zip1.read_bytes()
    for out, names in ((zip1, limited), (zip2, planned)):
        with ZipFile(out) as z:
            assert set(z.namelist()) == {"납품목록.txt", "manifest.json", *names}
            manifest = json.loads(z.read("manifest.json"))
            txt = z.read("납품목록.txt").decode("utf-8")
            assert manifest["version"] == __version__
            assert [item["path"] for item in manifest["files"]] == names
            for item in manifest["files"]:
                data = z.read(item["path"])
                assert sha256(data).hexdigest() == item["sha256"]
                assert len(data) == item["size"] and item["title"] in txt
            for name in z.namelist():
                assert str(tmp_path).encode() not in z.read(name)
                assert "기밀 경로".encode() not in z.read(name)
                assert b"private" not in z.read(name)
        result = delivery.verify(out)
        assert result == {"count": len(names), "size": sum(f["size"] for f in manifest["files"])}
    assert all(p.read_bytes() == contents for p, contents in original.items())


@pytest.mark.parametrize("name,allowed,excluded", [
    ("earthwork", "earthwork.xlsx difference.png summary.csv", "edited.tif task.log"),
    ("quality-report", "quality.png quality_points.csv quality_reference.csv",
     "quality_marks.csv quality_photos.csv quality_candidates.csv quality.pdf"),
    ("field-compare", "compare.csv compare_points.csv compare_conditions.csv compare.xlsx compare.png",
     "task.log other.xlsx"),
    ("cad-sheets", "sections.png section_plan.dxf height_review.csv profile.dxf profile.png section_sheets.dxf",
     "cad_preview.txt measured.csv measured_compare.csv fielddata.csv diagnostics.csv"),
])
def test_command_specific_product_allow_lists(tmp_path, name, allowed, excluded):
    root = _task(tmp_path/"원본", name, allowed.split() + excluded.split(), summary={"alignment": {"missing": 1}})
    with ZipFile(delivery.create([root], tmp_path)) as z:
        assert set(z.namelist()) == {"manifest.json", "납품목록.txt", *(f"01-{name}/{f}" for f in allowed.split())}


def test_pdf_without_alignment_log_and_unregistered_file(tmp_path):
    root = _task(tmp_path/"선별", "quality-report", ["quality.pdf"], summary={"alignment": {"missing": 0}})
    (root / "quality_reference.csv").write_text("unregistered data")
    with ZipFile(delivery.create([root], tmp_path)) as z:
        assert z.namelist() == ["01-quality-report/quality.pdf", "manifest.json", "납품목록.txt"]


def test_ortho_does_not_export_edits_or_source_photo(tmp_path):
    folder = tmp_path / "출력"
    folder.mkdir()
    (folder / "edits.json").write_text('{"format":"KPG-ORTHO-1","source":{},"state":{}}')
    for name in ("edited.tif", "vectors.dxf", "vectors.geojson", "vertices.csv", "preview.png", "original.tif"):
        (folder / name).write_bytes(b"example")
    names = delivery.plan([folder])
    assert {Path(n).name for n in names} == {"vectors.dxf", "vectors.geojson", "vertices.csv", "preview.png"}
    assert "01-ortho-edit/edited.tif" in delivery.plan([folder], include_data=True)
    assert delivery.verify(delivery.create([folder], tmp_path, include_data=True))["count"] == 5


def test_invalid_inputs_and_edit_digest(tmp_path, terrain):
    with pytest.raises(InputError, match="점군"):
        delivery.plan([_cloud(tmp_path / "cloud")])
    (tmp_path / "cloud/edited.laz").write_bytes(b"changed")
    with pytest.raises(InputError, match="해시"):
        delivery.create([tmp_path / "cloud"], tmp_path, include_data=True)
    with pytest.raises(InputError):
        delivery.plan([])
    with pytest.raises(InputError):
        delivery.plan([terrain, terrain])
    with pytest.raises(InputError):
        delivery.create([terrain], terrain / "새 납품")
    assert not (terrain / "새 납품").exists()
    with pytest.raises(InputError):
        delivery.plan([tmp_path])
    (terrain / "dtm.png").write_bytes(b"tampered")
    assert delivery.plan([terrain])
    with pytest.raises(InputError):
        delivery.create([terrain], tmp_path)
    assert not list(tmp_path.rglob("*.zip"))


@pytest.mark.parametrize("where", ["source", "file", "manifest", "target", "hardlink"])
def test_links_rejected(tmp_path, terrain, where):
    root = terrain
    output = tmp_path / "output"
    outside = tmp_path / "원본"
    outside.write_bytes(b"KEEP")
    try:
        if where == "source":
            root = tmp_path / "link"
            root.symlink_to(terrain, target_is_directory=True)
        elif where == "target":
            output.symlink_to(terrain, target_is_directory=True)
        else:
            target = terrain / ("task.json" if where == "manifest" else "dtm.png")
            target.unlink()
            if where == "hardlink":
                target.hardlink_to(outside)
            else:
                target.symlink_to(outside)
    except OSError:
        pytest.skip("현재 계정에서 링크 생성 불가")
    with pytest.raises(InputError):
        delivery.create([root], output)
    assert outside.read_bytes() == b"KEEP" and not list(tmp_path.rglob("*.zip"))


def test_cancel_mid_pack_and_mid_verification(tmp_path, terrain):
    existing = tmp_path / "existing.zip"
    existing.write_bytes(b"KEEP")
    for message in ("납품 파일 추가", "납품 파일 검증"):
        cancel = Event()

        def stop(line):
            if message in line:
                cancel.set()

        with pytest.raises(CancelledError):
            delivery.create([terrain], tmp_path, cancel=cancel, log=stop)
        assert list(tmp_path.glob("*.zip")) == [existing]
        assert existing.read_bytes() == b"KEEP"


def test_changed_after_packing_and_disk_error(tmp_path, terrain, monkeypatch):
    def mutate(line):
        if "납품 파일 검증" in line:
            (terrain/"dsm.png").write_bytes(b"changed")

    with pytest.raises(InputError, match="변경"):
        delivery.create([terrain], tmp_path, log=mutate)
    (terrain/"dsm.png").write_bytes("합성 dsm.png".encode())

    def fail(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(delivery, "_pack", fail)
    with pytest.raises(OSError):
        delivery.create([terrain], tmp_path)
    assert not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize("case", ["payload", "drop", "extra", "name", "index", "record", "symlink",
                                  "archive_comment", "duplicate", "version", "count", "garbage"])
def test_verify_rejects_tampering_even_with_recomputed_crc(tmp_path, terrain, case):
    original = delivery.create([terrain], tmp_path)
    bad = tmp_path / "손상.zip"
    with ZipFile(original) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    first = next(iter(entries))
    if case == "garbage":
        bad.write_bytes(b"broken")
    else:
        if case == "payload":
            entries[first] = b"x"*len(entries[first])
        if case == "drop":
            entries.pop(first)
        if case == "extra":
            entries["run_log.txt"] = b"private"
        if case == "index":
            entries["납품목록.txt"] += b"extra"
        if case == "record":
            entries["manifest.json"] = b"[]"
        if case in ("name", "version", "count"):
            data = json.loads(entries["manifest.json"])
            row = data["files"][0]
            if case == "version":
                row["source_version"] = "/home/private"
            elif case == "count":
                row["size"] += 1
            else:
                row["path"] = "../private.txt"
                entries[row["path"]] = entries.pop(first)
            entries["manifest.json"] = delivery._json(data)
            entries["납품목록.txt"] = delivery._index(data)
        with ZipFile(bad, "w") as z:
            for name, data in entries.items():
                info = ZipInfo(name)
                if case == "symlink" and name == first:
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(info, data)
            if case == "archive_comment":
                z.comment = b"private"
            if case == "duplicate":
                with pytest.warns(UserWarning):
                    z.writestr(first, entries[first])
    with pytest.raises(InputError):
        delivery.verify(bad)


def test_zip64_records_and_bytes_outside_archive(tmp_path, terrain, monkeypatch):
    # 작은 자료로도 큰 TIN과 격자가 사용하는 ZIP64 머리글을 거친다.
    monkeypatch.setattr(delivery.zipfile, "ZIP64_LIMIT", 64)
    path = delivery.create([terrain], tmp_path, include_data=True)
    assert delivery.verify(path)["count"] == 4
    body = path.read_bytes()
    for modified in (body+b"extra", b"extra"+body):
        path.write_bytes(modified)
        with pytest.raises(InputError):
            delivery.verify(path)


def test_archive_alternate_metadata_rejected(tmp_path, terrain):
    src = delivery.create([terrain], tmp_path)
    dest = tmp_path / "extra.zip"
    with ZipFile(src) as clean, ZipFile(dest, "w") as z:
        for info in clean.infolist():
            info.extra = b"\x01\x20\x04\x00test"
            z.writestr(info, clean.read(info))
    with pytest.raises(InputError, match="지원하지 않는 항목"):
        delivery.verify(dest)


def test_cli_delivers_selected_sources_and_detects_damage(terrain, tmp_path):
    from kpg.__main__ import main
    output = tmp_path / "납품 검사"
    cloud = _cloud(tmp_path / "편집본")
    assert main(["deliver", "--source", str(terrain), "--source", str(cloud),
                 "--include-data", "--output", str(output)]) == 0
    archive, = output.glob("*.zip")
    with ZipFile(archive) as z:
        assert "02-cloud-edit/edited.laz" in z.namelist()
    assert main(["verify-delivery", "--source", str(archive)]) == 0
    with archive.open("ab") as f:
        f.write(b"truncated transfer")
    assert main(["verify-delivery", "--source", str(archive)]) != 0
