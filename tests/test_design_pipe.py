"""합성 관로 사업의 명령행, 원표 연결, 엑셀·JSON 발행을 함께 검증한다."""
from hashlib import sha256
import json
from math import pi
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from kpg.__main__ import main
from kpg.design_pipe import run

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1] / "examples/design/pipe.json"
NET = 30 - 10*pi*.25**2 - 2 - 2
FORMULA = "='[합성.xlsx]가상표'!A1"


@pytest.fixture
def project():
    return json.loads(EXAMPLE.read_bytes())


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return path


def cli(path, parent):
    return main(["design-pipe", "--project", str(path), "--output", str(parent)])


def _book(folder):
    path = folder / "pipe.xlsx"
    with ZipFile(path) as archive:
        assert not any(name.startswith("xl/externalLinks/") for name in archive.namelist())
    book = load_workbook(path)
    try:
        assert all(cell.data_type != "f" and cell.hyperlink is None
                   for sheet in book for row in sheet for cell in row)
        return {s.title: [v for row in s.values for v in row if v is not None] for s in book}
    finally:
        book.close()


def test_design_pipe_cli_and_example_workbook(tmp_path, capsys):
    source = EXAMPLE.read_bytes()
    output = tmp_path / "검산 결과"
    assert cli(EXAMPLE, output) == 0
    assert EXAMPLE.read_bytes() == source
    assert f"{NET:.6f}" in capsys.readouterr().out
    folder, = output.iterdir()
    data = json.loads((folder / "pipe.json").read_bytes())
    assert data["status"] == "calculated" and data["project_sha256"] == sha256(source).hexdigest()
    assert data["gross_m3"] == 30
    assert data["pipes"][0]["effective_length_m"] == 10
    for key in ("section_net_m3", "length_net_m3", "net_m3"):
        assert data[key] == pytest.approx(NET)
    totals = data["balance"]["totals"]
    assert totals["overlap_m3"] == 15 and totals["generated_bank_m3"] == 88
    assert totals["import_bank_m3"] == 0
    assert totals["reuse_bank_m3"] == pytest.approx((NET + 18) / .9)
    book = _book(folder)
    assert set(book) == {"검산 요약", "단면 검산", "점유 명세",
                         "실연장 공제", "발생토와 중첩", "재료별 수급"}
    assert pytest.approx(NET) in book["검산 요약"]
    assert 88 in book["발생토와 중첩"]
    assert pytest.approx((NET + 18) / .9) in book["재료별 수급"]


@pytest.mark.parametrize("update", [dict(method=None), dict(method="hold"), dict(evidence="")])
def test_unconfirmed_choice_keeps_alternatives_without_publishing_net(tmp_path, project, update):
    output = tmp_path / "미정"
    path = save(tmp_path / "관로 입력.json", project | update)
    assert cli(path, output) == 3
    folder, = output.iterdir()
    report = json.loads((folder / "pipe.json").read_bytes())
    assert report["status"] == "review" and report["issues"]
    assert report["method"] == update.get("method", project["method"])
    assert report["net_m3"] is None and report["deduction_m3"] is None
    assert report["section_net_m3"] == pytest.approx(NET)
    assert report["length_net_m3"] == pytest.approx(NET)
    assert report["balance"]["status"] == "미검토"
    assert report["balance"]["totals"]["required_bank_m3"] is None
    assert "보류" in _book(folder)["검산 요약"]
    book = load_workbook(folder / "pipe.xlsx", read_only=True)
    try:
        values = [r[3] for r in book["검산 요약"].values if r[1] == "선택 후 되메우기"]
        assert values == [None]
    finally:
        book.close()


@pytest.fixture
def linked(project, tmp_path):
    # 원표 첫 행 앞의 거리와 수량은 비교 구간에서 제외된다.
    project["sections"].insert(1, dict(project["sections"][0], station_m=4))
    source_sha = sha256(b"synthetic ledger").hexdigest()
    project.update(ledger_m3=24, ledger=dict(file="가상 원표.json", source_sha256=source_sha,
                                          block=1, first_row=5, last_row=7, material_class="soil"))
    rows = []
    for number, station, distance, amount in [(5, 0, 17, 777), (6, 4, 3.9, 10), (7, 10, 6.1, 14)]:
        rows.append(dict(block=1, row=number, work_item="backfill", material_class="soil", unit="m3",
                         sheet="합성", face="single", station_m=station, distance_m=distance, stored=amount,
                         area_cell=f"C{number}", volume_cell=f"D{number}", distance_cell=f"B{number}",
                         area_value=2.4, area_formula=None, formula=FORMULA, distance_formula="=1+2",
                         expected=amount, state="formula", diff=0))
    report = dict(format="KPG-preflight-result/1", source=dict(source_sha256=source_sha),
                  issue_count=1, project_sha256="c"*64, rows=rows)
    return project, report, tmp_path / project["ledger"]["file"]


def test_ledger_keeps_different_distances_sum_and_external_formula_as_text(tmp_path, linked):
    project, report, ledger = linked
    report["rows"].append(dict(report["rows"][1], work_item="cut", stored=700))
    project["note"] = "https://example.invalid/synthetic"
    save(ledger, report)
    path = save(tmp_path / "원표 연결.json", project)
    before = {p: p.read_bytes() for p in (ledger, path)}
    folder, result = run(path, tmp_path)
    assert {p: p.read_bytes() for p in before} == before
    assert result["status"] == "review"
    assert result["ledger"]["report_sha256"] == sha256(before[ledger]).hexdigest()
    assert result["ledger_m3"] == 24
    assert result["diff_m3"] == pytest.approx(NET - 24)
    assert result["ledger"]["rows"][1]["distance_m"] == 3.9
    assert result["sections"][1]["distance_m"] == 4
    assert result["sections"][1]["ledger_delta_m3"] == pytest.approx(NET * .4 - 10)
    assert any("B6" in warning and "거리" in warning for warning in result["warnings"])
    assert any("지적" in warning for warning in result["warnings"])
    sheet = _book(folder)["원표 근거"]
    assert FORMULA in sheet and "=1+2" in sheet and "D6" in sheet


def test_ledger_blank_volume_cannot_turn_into_zero(tmp_path, linked):
    project, report, ledger = linked
    del project["ledger_m3"]
    report["rows"][-1].update(stored=None, state="external")
    save(ledger, report)
    _, result = run(save(tmp_path / "입력.json", project), tmp_path)
    assert result["ledger_m3"] is None and result["diff_m3"] is None
    assert result["sections"][-1]["ledger_delta_m3"] is None
    assert any("누락" in item for item in result["warnings"])


@pytest.mark.parametrize("problem", ["digest", "sum", "gap", "duplicate", "unit", "face", "station", "material"])
def test_conflicting_link_never_publishes(tmp_path, linked, problem):
    project, report, ledger = linked
    if problem == "digest":
        project["ledger"]["source_sha256"] = "e"*64
    elif problem == "sum":
        project["ledger_m3"] = 24.01
    elif problem == "gap":
        report["rows"].pop(1)
    elif problem == "duplicate":
        report["rows"][1] = report["rows"][0]
    else:
        changes = {"unit": dict(unit="m2"), "face": dict(face="before"),
                   "station": dict(station_m=4.5), "material": dict(material_class="ripping")}
        report["rows"][1].update(changes[problem])
    save(ledger, report)
    path = save(tmp_path / "연결 오류.json", project)
    output = tmp_path / "결과"
    assert cli(path, output) == 1
    assert not output.exists() or not list(output.iterdir())


@pytest.mark.parametrize("case", ["nonhex", "block", "station", "row", "distance", "quantity"])
def test_ledger_cannot_disguise_types_as_valid_numbers(tmp_path, linked, case):
    project, report, ledger = linked
    if case == "nonhex":
        project["ledger"]["source_sha256"] = report["source"]["source_sha256"] = "z"*64
    else:
        malformed = {"block": dict(block=True), "station": dict(station_m=False), "row": dict(row=5.0),
                     "distance": dict(distance_m=True), "quantity": dict(stored=False)}
        report["rows"][0].update(malformed[case])
    save(ledger, report)
    path = save(tmp_path / "검수표 연동.json", project)
    with pytest.raises(ValueError):
        run(path, tmp_path)


def test_ledger_changed_during_publication_preserves_previous_run(tmp_path, linked, monkeypatch):
    from kpg import pipe_workbook

    project, report, ledger = linked
    save(ledger, report)
    path = save(tmp_path / "검산 입력.json", project)
    parent = tmp_path / "반복 검사"
    folder, _ = run(path, parent)
    previous = {p: p.read_bytes() for p in folder.iterdir()}
    writer = pipe_workbook.write

    def outside_change(target, result):
        writer(target, result)
        save(ledger, report | dict(issue_count=0))

    monkeypatch.setattr(pipe_workbook, "write", outside_change)
    with pytest.raises(ValueError, match="원본"):
        run(path, parent)
    assert list(parent.iterdir()) == [folder]
    assert previous == {p: p.read_bytes() for p in folder.iterdir()}


def test_changed_length_only_affects_selected_length_result(tmp_path, project):
    del project["balance"]
    project["pipes"][0]["excluded_length_m"] = 5
    for method, expected in (("length", NET + 3*pi*.25**2), ("section", NET)):
        path = save(tmp_path / "방식 선택.json", project | dict(method=method))
        folder, result = run(path, tmp_path)
        assert result["status"] == "calculated" and result["balance"] is None
        assert result["net_m3"] == pytest.approx(expected)
        assert result["section_net_m3"] != result["length_net_m3"]
        assert "재료별 수급" not in _book(folder)
