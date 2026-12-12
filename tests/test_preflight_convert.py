"""합성 XLSX와 모의 변환기로 원본 보존, 링크 설정과 발행 실패를 확인한다."""
from hashlib import sha256
from pathlib import Path
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
import pytest

from kpg import preflight_convert as convert
from kpg.config import InputError

pytestmark = pytest.mark.unit


def _book(path):
    doc = Workbook()
    doc.active.title = "합성 원표"
    doc.active["A1"] = 36
    doc.active["B1"] = "=A1*4"
    doc.save(path)


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path / "한글 원표.XLS"
    source.write_bytes(b"synthetic input for mocked converter")
    folder = tmp_path / "출력 사본"
    folder.mkdir()
    return source, folder


def test_xlsx_bypasses_office_and_keeps_formula(inputs, monkeypatch):
    original, folder = inputs
    source = original.with_suffix(".XLSX")
    _book(source)
    monkeypatch.setattr(convert, "_office", lambda: pytest.fail("XLSX에 변환기가 호출됨"))
    raw = source.read_bytes()
    path, info = convert.prepare_xlsx(source, folder)
    assert path == source and source.read_bytes() == raw and not list(folder.iterdir())
    assert info["converted"] is False and info["converter_version"] is None
    assert info["source_sha256"] == info["xlsx_sha256"] == sha256(raw).hexdigest()
    assert load_workbook(path, keep_links=False).active["B1"].value == "=A1*4"


def test_private_profile_copy_and_hash(inputs, monkeypatch):
    source, folder = inputs
    raw = source.read_bytes()
    calls = []

    def execute(cmd, work, timeout):
        calls.append(cmd)
        assert "--headless" in cmd and str(source) not in cmd
        if "--version" in cmd:
            return b"LibreOfficeDev 26.0.1.2 build\n"
        assert timeout >= 150 and "--convert-to" in cmd
        assert "-env:UserInstallation=" + (work / "profile").as_uri() in cmd
        tree = ElementTree.parse(work / "profile" / "user" / "registrymodifications.xcu")
        ns = "{http://openoffice.org/2001/registry}"
        values = {(item.get(ns+"path"), prop.get(ns+"name")): prop.findtext("value")
                  for item in tree.getroot() for prop in item}
        common = "/org.openoffice.Office.Common/Security/Scripting"
        for name in ("DisableMacrosExecution", "DisableActiveContent", "BlockUntrustedRefererLinks"):
            assert values[common, name] == "true"
        assert values["/org.openoffice.Office.Calc/Content/Update", "Link"] == "2"
        assert values["/org.openoffice.Office.Calc/Filter/Import/VBA", "Executable"] == "false"
        copy = Path(cmd[-1])
        assert not copy.samefile(source) and copy.read_bytes() == raw
        copy.write_bytes(b"mutated temporary copy")
        _book(work / "book.xlsx")

    monkeypatch.setattr(convert, "_office", lambda: "soffice")
    monkeypatch.setattr(convert, "_run", execute)
    path, info = convert.prepare_xlsx(source, folder)
    assert len(calls) == 2 and source.read_bytes() == raw
    assert list(folder.iterdir()) == [path] and path.name == info["converted_file"] == "converted.xlsx"
    assert info["converted"] and info["converter_version"] == "LibreOfficeDev 26.0.1.2"
    assert info["source_sha256"] == sha256(raw).hexdigest()
    assert info["xlsx_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert "저장값" in info["warnings"][0]


@pytest.mark.parametrize("failure", ["version", "missing", "invalid", "source_changed", "timeout"])
def test_no_artifact_after_failure(inputs, failure, monkeypatch):
    source, folder = inputs

    def execute(cmd, work, timeout):
        if "--version" in cmd:
            return b"" if failure == "version" else b"LibreOffice 25.8"
        if failure == "invalid":
            (work / "book.xlsx").write_bytes(b"not a workbook")
        if failure == "source_changed":
            _book(work / "book.xlsx")
            source.write_bytes(b"distinct source")
        if failure == "timeout":
            raise InputError("실행 제한 시간")

    monkeypatch.setattr(convert, "_office", lambda: "soffice")
    monkeypatch.setattr(convert, "_run", execute)
    with pytest.raises(InputError):
        convert.prepare_xlsx(source, folder)
    assert not list(folder.iterdir())


def test_existing_path_unchanged(inputs):
    source, folder = inputs
    path = folder / "converted.xlsx"
    path.write_bytes(b"existing")
    with pytest.raises(InputError, match="덮어"):
        convert.prepare_xlsx(source, folder)
    assert path.read_bytes() == b"existing"


def test_missing_installation(inputs, monkeypatch):
    for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(convert.shutil, "which", lambda name: None)
    with pytest.raises(InputError, match="LibreOffice"):
        convert.prepare_xlsx(*inputs)


@pytest.mark.parametrize("extra", ["xl/vbaProject.bin", "xl/macrosheets/sheet1.xml"])
def test_active_workbook_rejected(inputs, extra):
    source, folder = inputs
    source = source.with_suffix(".xlsx")
    _book(source)
    with ZipFile(source, "a") as book:
        book.writestr(extra, b"mock")
    with pytest.raises(InputError, match="매크로"):
        convert.prepare_xlsx(source, folder)


def test_external_link_notice_without_office(inputs):
    source, folder = inputs
    source = source.with_suffix(".xlsx")
    _book(source)
    with ZipFile(source, "a") as book:
        book.writestr("xl/externalLinks/externalLink1.xml", b"<synthetic/>")
    _, info = convert.prepare_xlsx(source, folder)
    assert any("외부 연결" in msg for msg in info["warnings"])


@pytest.mark.parametrize("code,timeout,reason", [
    ("import time;time.sleep(20)", .15, "제한 시간"), ("raise SystemExit(4)", 10, "정상 종료")])
def test_process_failure(tmp_path, code, timeout, reason):
    with pytest.raises(InputError, match=reason):
        convert._run([sys.executable, "-c", code], tmp_path, timeout)


@pytest.fixture
def frozen_book(inputs, monkeypatch):
    source, folder = inputs
    frozen = folder.parent / "등록 원표"

    def run(cmd, work, timeout):
        if "--version" in cmd:
            return b"LibreOffice 25.8.1"
        _book(work / "book.xlsx")

    monkeypatch.setattr(convert, "_office", lambda: "soffice")
    monkeypatch.setattr(convert, "_run", run)
    record = convert.freeze_conversion(source, frozen)
    monkeypatch.setattr(convert, "_office", lambda: pytest.fail("재사용 중 재변환을 시도함"))
    return source, folder, frozen, record


def test_frozen_copy_has_same_bytes_and_cannot_overwrite(frozen_book):
    source, folder, frozen, record = frozen_book
    original = frozen / "converted.xlsx"
    path, reused = convert.reuse_xlsx(source, folder, frozen)
    assert reused == record and not path.samefile(original)
    assert path.read_bytes() == original.read_bytes()
    with pytest.raises(InputError):
        convert.freeze_conversion(source, frozen)
    with pytest.raises(InputError):
        convert.reuse_xlsx(source, folder, frozen)
    assert sha256(path.read_bytes()).hexdigest() == record["xlsx_sha256"]


@pytest.mark.parametrize("change", ["source", "xlsx", "version", "converter", "file", "warnings",
                                    "sha", "duplicate", "invalid", "missing"])
def test_frozen_tamper_fails_without_office(frozen_book, change):
    import json
    source, folder, frozen, record = frozen_book
    meta = frozen / "meta.json"
    if change == "source":
        source.write_bytes(b"changed")
    elif change == "xlsx":
        with ZipFile(frozen / "converted.xlsx", "a") as archive:
            archive.writestr("changed", b"...")
    elif change == "missing":
        meta.unlink()
    elif change == "invalid":
        meta.write_text("{", encoding="utf-8")
    elif change == "duplicate":
        meta.write_text('{"converted":true,' + meta.read_text(encoding="utf-8")[1:], encoding="utf-8")
    else:
        field = {"version": "converter_version", "converter": "converter", "file": "converted_file",
                 "warnings": "warnings", "sha": "xlsx_sha256"}[change]
        record[field] = "unexpected"
        meta.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(InputError):
        convert.reuse_xlsx(source, folder, frozen)
    assert not list(folder.iterdir())


def test_xlsx_needs_no_frozen_copy(inputs):
    source, folder = inputs
    source = source.with_suffix(".xlsx")
    _book(source)
    path, record = convert.reuse_xlsx(source, folder, folder / "없는 사본")
    assert path == source and not record["converted"] and not list(folder.iterdir())


def test_symlinked_source_not_allowed(inputs):
    source, folder = inputs
    link = source.parent / "바로가기.xls"
    try:
        link.symlink_to(source)
    except OSError:
        pytest.skip("이 환경에서는 심볼릭 링크를 만들 수 없습니다")
    with pytest.raises(InputError, match="일반"):
        convert.prepare_xlsx(link, folder)
