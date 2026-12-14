"""기존 합성 도로와 단지에서 편집기 저장, 이력 복원 및 토적표를 함께 검산한다."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

from openpyxl import load_workbook
import pytest

from kpg import design_ledger, design_road_drawing, design_site, editor_ledger, ledger_workbook
from kpg.design_document import Document
from kpg.design_history import restore_history
from kpg.design_task import _save
from kpg.report import sha256


pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "design"


@pytest.fixture(autouse=True)
def no_images(monkeypatch):
    monkeypatch.setattr(design_road_drawing, "draw", lambda *args: None)
    monkeypatch.setattr(design_site, "_draw", lambda *args: None)


def read(path):
    return json.loads(path.read_bytes())


def _edited(doc):
    state = deepcopy(doc.initial)
    if doc.site:
        state.project["blocks"][0]["elevation_m"] += .2
    else:
        state.project["profile"][1]["elevation_m"] += .1
    return state


@pytest.mark.parametrize("name", ["road_edit", "site"])
def test_saved_edit_has_review_evidence_and_replayable_ledger(tmp_path, name):
    doc = Document(EXAMPLE / (name + ".json"))
    original = deepcopy(doc.initial)
    state = _edited(doc)
    note = "=1+2"
    folder, report = doc.save(state, tmp_path / "설계 판", note=note, limits={"max_gap_m": 3})
    output = folder / "output"
    info = report["ledger"]
    assert info["path"] == "output/ledger.xlsx"
    assert info == read(folder / "changes.json")["ledger"]
    assert doc.initial == original and all(sha256(p) == digest for p, digest in doc.tracked.items())
    assert info["source_sha256"] == info["baseline_input_sha256"] == sha256(doc.source)
    assert info["design_sha256"] == sha256(output / ("site.json" if doc.site else "road.json"))
    baseline = folder / info["previous_path"]
    before = read(baseline)
    target = folder / info["project_path"]
    latest = read(folder / info["json_path"])
    assert latest["project"] == read(target)
    assert latest["project"]["change_note"] == note
    assert latest["project"]["base_revision"] == before["project"]["revision"] == report["original_revision"]
    assert latest["project"]["revision"] == report["revision"]
    assert latest["previous_sha256"] == sha256(baseline)
    assert latest["input_sha256"] == sha256(target)
    assert info["issue_count"] == len(latest["issues"]) and info["status"] == latest["status"] == "review"
    assert info["changed_rows"] > 0
    warnings = read(output / "quantity_warnings.json")["warnings"]
    assert warnings and len(warnings) == report["warning_count"]
    for warning in warnings:
        assert any(warning["message"] in r and warning["code"] in r for r in latest["issues"])
    assert all(sha256(output / p) == digest for p, digest in info["files"].items())
    for item in ("cut_m3", "fill_m3"):
        assert before["totals"][item] == pytest.approx(report[item]["before"], rel=1e-11)
        assert latest["totals"][item] == pytest.approx(report[item]["after"], rel=1e-11)
        assert latest["changes"]["totals"][item] == pytest.approx(report[item]["delta"], abs=1e-9)
    wb = load_workbook(folder / info["path"], data_only=False)
    try:
        assert "변경 비교" in wb.sheetnames
        assert any(c.value == note and c.data_type == "s" for row in wb["설계조건"] for c in row)
        assert any("[max_gap_m]" in str(c.value) for row in wb["검산표"] for c in row)
    finally:
        wb.close()
    _, replay = design_ledger.run(target, tmp_path / "재계산", baseline)
    assert replay == latest


def test_unchanged_revision_has_no_self_comparison(tmp_path):
    doc = Document(EXAMPLE / "site.json")
    root, report = doc.save(doc.initial, tmp_path)
    info = report["ledger"]
    ledger = read(root / info["json_path"])
    assert info["previous_path"] is ledger["previous_sha256"] is ledger["changes"] is None
    assert not (root / "output/ledger_previous.json").exists()
    wb = load_workbook(root / info["path"], read_only=True)
    try:
        assert "변경 비교" not in wb.sheetnames
    finally:
        wb.close()


def test_restore_without_original_recomputes_from_relocated_baseline(tmp_path):
    source = tmp_path / "합성 입력"
    source.mkdir()
    for name in ("site.json", "site_points.csv"):
        shutil.copyfile(EXAMPLE / name, source / name)
    doc = Document(source / "site.json")
    original = sha256(doc.source)
    folder, _ = doc.save(_edited(doc), tmp_path / "저장")
    moved = folder.rename(tmp_path / "이동한 설계")
    source.rename(tmp_path / "분리한 입력")
    doc, state, *_ = restore_history(moved / "history.json")
    state.project["blocks"][1]["elevation_m"] += .1
    root, report = doc.save(state, tmp_path / "재저장")
    info = report["ledger"]
    assert info["source_sha256"] == report["source_sha256"] == original
    assert info["baseline_input_sha256"] == sha256(moved / "input/initial.json") != original
    previous = read(root / info["previous_path"])
    assert previous["input_sha256"] == info["baseline_input_sha256"]
    assert previous["totals"] == read(moved / "output/ledger_previous.json")["totals"]


def test_missing_terrain_preserves_review_and_blank_totals(tmp_path):
    doc = Document(EXAMPLE / "road_edit.json")
    state = deepcopy(doc.initial)
    state.project["templates"]["확폭"]["edges"]["right"]["slope"]["max_width_m"] = .01
    folder, report = doc.save(state, tmp_path)
    info = report["ledger"]
    ledger = read(folder / info["json_path"])
    assert info["status"] == "review"
    assert any("사면 미교차" in issue for issue in ledger["issues"])
    assert ledger["totals"]["cut_m3"] is ledger["changes"]["totals"]["cut_m3"] is None
    assert any(r["amounts"]["cut_m3"] is not None for r in ledger["rows"])
    wb = load_workbook(folder / info["path"], data_only=True)
    try:
        assert wb["총괄표"]["C4"].value == "미산정"
    finally:
        wb.close()


def _stage(tmp_path):
    doc = Document(EXAMPLE / "site.json")
    folder = tmp_path / "판"
    folder.mkdir()
    state = _edited(doc)
    path, _ = doc._write_sources(folder / "input", state, doc.preview(state))
    output, result = design_site.run(path, folder)
    output.rename(folder / "output")
    return folder, doc, result


def test_no_positive_interval_omits_ledger_without_blocking_project(tmp_path):
    folder, doc, result = _stage(tmp_path)
    result["rows"] = result["rows"][:1]
    _save(folder / "output/site.json", result)
    info = editor_ledger.export(folder, doc, result, "", [])
    assert info["path"] is None and info["status"] == "review" and "양의 길이" in info["reason"]
    assert not list((folder / "output").glob("ledger*"))
    assert read(folder / "output/site.json") == result


def test_missing_baseline_range_only_holds_comparison(tmp_path):
    folder, doc, result = _stage(tmp_path)
    doc.baseline["rows"] = doc.baseline["rows"][:1]
    info = editor_ledger.export(folder, doc, result, "", [])
    saved = read(folder / info["json_path"])
    assert saved["changes"] is None and info["previous_path"] is None
    assert any("비교 보류" in s for s in saved["issues"])
    book = load_workbook(folder/info["path"], read_only=True)
    try:
        assert book["블록별 토량"]["K3"].value is None
        assert book["단면별 본체와 사면"]["O3"].value == "원판 비교 보류"
    finally:
        book.close()
    assert saved["totals"]["cut_m3"] == pytest.approx(result["cut_m3"])


@pytest.mark.parametrize("name", ["input/site.json", "input/terrain.csv", "output/site.json"])
def test_changed_inputs_or_saved_result_cannot_be_used(tmp_path, name):
    folder, doc, result = _stage(tmp_path)
    target = folder / name
    if name == "output/site.json":
        data = read(target)
        data["cut_m3"] += 1
        _save(target, data)
    else:
        target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ValueError):
        editor_ledger.export(folder, doc, result, "", [])
    assert not list((folder / "output").glob("ledger*"))


def test_cannot_overwrite_and_broken_workbook_does_not_commit(tmp_path, monkeypatch):
    folder, doc, result = _stage(tmp_path)
    existing = folder / "output/ledger.xlsx"
    existing.write_bytes(b"untouched")
    with pytest.raises(ValueError, match="덮어"):
        editor_ledger.export(folder, doc, result, "", [])
    assert existing.read_bytes() == b"untouched"
    monkeypatch.setattr(ledger_workbook, "write", lambda p, record: p.write_bytes(b"broken"))
    with pytest.raises(ValueError, match="토적표"):
        doc.save(doc.initial, tmp_path / "저장")
    assert not list((tmp_path / "저장").iterdir())
