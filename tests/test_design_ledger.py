"""통합 토적표 CLI, 실행별 출판 및 합성 두 판의 통합문서와 JSON 대조."""
from hashlib import sha256
import json
from math import pi
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from designcore.revisions import fingerprint
from kpg.__main__ import main
from kpg.design_ledger import run


pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).parents[1] / "examples/design"
SHEETS = {"총괄표", "토적표", "터파기 및 되메우기", "토공유동표", "철거 수량표", "검산표", "설계조건"}


def _save(path, data):
    path.write_bytes(json.dumps(data, ensure_ascii=False, allow_nan=False).encode())
    return path


def _read(path):
    return json.loads(path.read_bytes())


def _cli(project, output, previous=None):
    args = ["design-ledger", "--project", str(project), "--output", str(output)]
    if previous:
        args.extend(["--previous", str(previous)])
    return main(args)


def _sheets(folder, *, changed=False):
    path = folder / "ledger.xlsx"
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert not any(p.startswith("xl/externalLinks/") for p in archive.namelist())
    data = load_workbook(path, data_only=True)
    try:
        assert SHEETS <= set(data.sheetnames)
        assert ("변경 비교" in data.sheetnames) == changed
        return {tab.title: list(tab.values) for tab in data}
    finally:
        data.close()


@pytest.fixture
def inputs(tmp_path):
    files = [tmp_path / "원본 토적표.json", tmp_path / "수정 토적표.json"]
    for target, name in zip(files, ("ledger.json", "ledger_next.json")):
        target.write_bytes((EXAMPLES / name).read_bytes())
    return files


def test_example_cli_two_revisions_and_published_workbooks(tmp_path, inputs, capsys):
    first, second = inputs
    untouched = [f.read_bytes() for f in inputs]
    out = tmp_path / "계산 결과"
    assert _cli(first, out) == 0
    assert "절토" in capsys.readouterr().out
    base, = out.iterdir()
    before = {p: p.read_bytes() for p in base.iterdir()}
    previous = base / "ledger.json"
    old = _read(previous)
    assert old["format"] == "KPG-ledger-result/1" and old["status"] == "calculated"
    assert old["changes"] is old["previous_sha256"] is None
    assert old["project"] == _read(first) == _read(base / "project.json")
    assert old["input_sha256"] == sha256(untouched[0]).hexdigest()
    assert old["result_sha256"] == fingerprint({k: v for k, v in old.items() if k != "result_sha256"})
    totals = old["totals"]
    assert (totals["cut_m3"], totals["fill_m3"], totals["net_m3"]) == (248.5, 132, 116.5)
    assert (totals["excavation_m3"], totals["backfill_m3"], totals["sand_m3"]) == (140, 95, 5)
    assert (totals["clearing_m2"], totals["topsoil_m3"], totals["removal_m3"]) == (160, 18, 32)
    assert old["backfill_m3"] == pytest.approx(95 - 80 * pi * .2**2 - 5)
    assert old["balance"]["totals"]["generated_bank_m3"] == pytest.approx(248.5 + 140 - 16)
    sheets = _sheets(base)
    table = sheets["토적표"]
    assert table[3][3:5] == ("단면 (㎡)", "수량 (㎥)")
    assert table[3][11:13] == ("폭 (m)", "면적 (㎡)")
    assert table[4][3:7] == (2.9, None, .3, None)
    assert table[5][2:7] == (10, 3.2, 30.5, .6, 4.5)
    assert table[8][-1] == "직전" and table[9][-1] == "직후"
    assert table[9][2] == table[9][4] == table[9][6] == 0
    assert sheets["관로 공제"][3][1] == 95
    assert sheets["관로 공제"][3][5] == pytest.approx(old["backfill_m3"])
    assert sheets["토공유동표"][6][4] == pytest.approx(372.5)
    for i, r in enumerate(old["rows"], 4):
        assert table[i][2:7] == (r["distance_m"], r["cut_m2"], r["amounts"]["cut_m3"],
                                 r["fill_m2"], r["amounts"]["fill_m3"])
    assert _cli(second, out, previous) == 0
    revised, = set(out.iterdir()) - {base}
    assert {p: p.read_bytes() for p in base.iterdir()} == before
    assert [p.read_bytes() for p in inputs] == untouched
    new = _read(revised / "ledger.json")
    assert new["previous_sha256"] == sha256(before[previous]).hexdigest()
    assert new["project"] == _read(second)
    changes = new["changes"]
    assert changes["before_revision"] == "R01"
    assert changes["totals"]["cut_m3"] == -4 and changes["totals"]["fill_m3"] == 0
    assert [(r["station_id"], r["face"], r["status"]) for r in changes["rows"] if r["stale"]] == [
        ("No.2", "after", "changed"), ("No.2+10", "single", "affected")]
    assert new["totals"]["net_m3"] == 112.5
    delta = {r["key"]: r["delta"] for r in changes["settlement"]}
    assert delta["surplus_bank_m3"] == -4 and delta["surplus_loose_m3"] == pytest.approx(-4.8)
    revised_sheets = _sheets(revised, changed=True)
    assert revised_sheets["총괄표"][3][2:6] == (244.5, 244.5, 248.5, -4)
    compared = revised_sheets["변경 비교"]
    assert any(-4 in row for row in compared)


@pytest.mark.parametrize("mode,unit,total,display", [
    ("round", 1.18, 2.36, 2.4), ("truncate", 1.17, 2.34, 2.3), ("none", 1.175, 2.35, 2.4)])
def test_interval_formula_and_total_rounding_are_distinct(tmp_path, inputs, mode, unit, total, display):
    project = _read(inputs[0])
    for key in ("materials", "pipe"):
        project.pop(key)
    project["policy"].update(rounding=mode, digits=2, total_digits=1)
    project["sections"] = [dict(alignment_id="A", station_id=str(i), station_m=i/2, source="합성 근거",
                                cut_m2=2.35, fill_m2=0) for i in range(3)]
    folder, report = run(_save(tmp_path / "산정 조건.json", project), tmp_path / "결과")
    assert report["totals"]["cut_m3"] == total
    assert report["display_totals"]["cut_m3"] == display
    table = _sheets(folder)["토적표"]
    assert table[5][4] == table[6][4] == unit
    assert table[7][3] == total and table[8][3] == display
    book = load_workbook(folder / "ledger.xlsx", data_only=False)
    try:
        sheet = book["토적표"]
        formula = sheet["E6"].value
        assert sheet["E6"].data_type == "f" and "COUNT(" in formula
        assert all(cell in formula for cell in ("D5", "D6", "C6"))
        assert ("ROUND(" in formula) == (mode == "round")
        assert ("TRUNC(" in formula) == (mode == "truncate")
        assert "SUM(" in sheet["D8"].value and "ROUND(" in sheet["D9"].value
    finally:
        book.close()


def test_rerun_never_replaces_files_or_prior_output(tmp_path, inputs):
    base = tmp_path / "새 결과"
    base.mkdir()
    sentinel = base / "ledger.xlsx"
    sentinel.write_bytes(b"existing")
    one, a = run(inputs[0], base)
    saved = {f: f.read_bytes() for f in one.iterdir()}
    two, b = run(inputs[0], base)
    assert one != two and a == b
    assert _read(two / "ledger.json") == b
    assert saved == {f: f.read_bytes() for f in one.iterdir()}
    assert sentinel.read_bytes() == b"existing"


def test_rejects_invalid_previous_or_changed_amount_even_if_rehashed(tmp_path, inputs):
    first, second = inputs
    base, old = run(first, tmp_path / "초판")
    previous = base / "ledger.json"
    original = previous.read_bytes()
    out = tmp_path / "결과"
    assert _cli(first, out, previous) == 1
    assert _cli(second, out, first) == 1
    assert _cli(second, out, tmp_path / "누락.json") == 1
    old["totals"]["cut_m3"] += 1
    wrong = _save(tmp_path / "변경된 결과.json", old)
    assert _cli(second, out, wrong) == 1
    del old["result_sha256"]
    old["result_sha256"] = fingerprint(old)
    assert _cli(second, out, _save(wrong, old)) == 1
    assert not out.exists() or not list(out.iterdir())
    assert previous.read_bytes() == original


def test_review_blank_is_not_zero_or_a_released_total(tmp_path, inputs, capsys):
    first, second = inputs
    assert _cli(second, tmp_path / "이전판 없음") == 3
    missing = _read(first)
    missing["sections"][1]["cut_m2"] = None
    path = _save(tmp_path / "미산정.json", missing)
    output = tmp_path / "검토"
    assert _cli(path, output) == 3
    assert "미산정" in capsys.readouterr().out
    folder, = output.iterdir()
    report = _read(folder / "ledger.json")
    assert report["status"] == "review" and report["issues"]
    assert report["totals"]["cut_m3"] is report["display_totals"]["net_m3"] is None
    assert report["totals"]["fill_m3"] == 132
    rows = _sheets(folder)["토적표"]
    assert rows[5][3] is rows[5][4] is rows[6][4] is None
    assert rows[5][6] == 4.5


def test_missing_column_keeps_layout_and_cannot_hide_review_after_rehash(tmp_path, inputs):
    project = _read(inputs[0])
    for row in project["sections"]:
        row["cut_m2"] = None
    folder, report = run(_save(tmp_path / "절토 미확인.json", project), tmp_path / "검토")
    assert report["status"] == "review" and report["issues"]
    table = _sheets(folder)["토적표"]
    assert table[2][3] == "흙깎기" and table[2][5] == "흙쌓기"
    assert table[5][3:7] == (None, None, 0.6, 4.5)
    report.update(issues=[], status="calculated")
    del report["result_sha256"]
    report["result_sha256"] = fingerprint(report)
    fake = _save(tmp_path / "사유 삭제.json", report)
    assert _cli(inputs[1], tmp_path / "비교", fake) == 1


def test_formula_and_url_shaped_input_stays_text(tmp_path, inputs):
    project = _read(inputs[0])
    note = "='[가상.xlsx]원표'!A1"
    project["policy"].update(note=note, reviewer="https://example.invalid/reviewer")
    project["sections"][1].update(station_id="=1+2", source="https://example.invalid/section")
    folder, data = run(_save(tmp_path / "메모.json", project), tmp_path / "검사")
    assert data["project"] == project
    _sheets(folder)
    book = load_workbook(folder / "ledger.xlsx", data_only=False)
    try:
        text = []
        for sheet in book:
            for row in sheet:
                for cell in row:
                    assert cell.hyperlink is None
                    if cell.data_type == "f":
                        assert cell.value not in (note, "=1+2") and "가상.xlsx" not in cell.value
                    elif isinstance(cell.value, str):
                        text.append(cell.value)
        assert any(note in s for s in text)
        assert any("=1+2" in s for s in text)
    finally:
        book.close()


@pytest.mark.parametrize("invalid", ["duplicates", "unknown", "negative", "foreign_field"])
def test_errors_leave_no_partially_published_results(tmp_path, inputs, invalid):
    project = _read(inputs[0])
    if invalid == "duplicates":
        project["sections"][1]["station_id"] = project["sections"][0]["station_id"]
    elif invalid == "unknown":
        project["policy"]["rounding"] = "unsupported"
    elif invalid == "negative":
        project["sections"][0]["fill_m2"] = -1
    else:
        project["undocumented"] = True
    path = _save(tmp_path / "입력 오류.json", project)
    data = path.read_bytes()
    output = tmp_path / "결과"
    assert _cli(path, output) == 1
    assert path.read_bytes() == data
    assert not output.exists() or not list(output.iterdir())


def test_interrupted_workbook_cannot_publish_or_replace_previous(tmp_path, inputs, monkeypatch):
    from kpg import ledger_workbook
    folder, _ = run(inputs[0], tmp_path / "결과")
    files = {p: p.read_bytes() for p in folder.iterdir()}

    def interrupt(path, report):
        path.write_bytes(b"partial")
        raise OSError("합성 쓰기 중단")

    monkeypatch.setattr(ledger_workbook, "write", interrupt)
    assert _cli(inputs[1], folder.parent, folder / "ledger.json") == 1
    assert list(folder.parent.iterdir()) == [folder]
    assert {p: p.read_bytes() for p in folder.iterdir()} == files


def test_if_project_changes_mid_run_no_result_is_published(tmp_path, inputs, monkeypatch):
    from kpg import ledger_workbook
    source = inputs[0]
    write = ledger_workbook.write

    def change(path, report):
        write(path, report)
        source.write_bytes(source.read_bytes() + b" ")

    monkeypatch.setattr(ledger_workbook, "write", change)
    destination = tmp_path / "도중 변경"
    assert _cli(source, destination) == 1
    assert not list(destination.iterdir())
