"""판별 계산 자료를 재해석하지 않고 임시 양식에 옮기는지 확인한다."""
from copy import deepcopy
from dataclasses import asdict, replace

from openpyxl import load_workbook
import pytest

from designcore.comparison import compare
from designcore.factors import summarize
from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.transitions import apply_transitions
from kpg import design_comparison


def section(m, height, face="single"):
    ground = Point(-5, height), Point(5, height)
    design = Point(-5, 0), Point(5, 0)
    return Section("A", f"S{m}", m, face, f"{m} m", ground, design)


def change(sections, *, adopt=False):
    accepted = [{"alignment_id": "A", "start_id": "S0", "end_id": "S20"}] if adopt else []
    results = []
    for tag, kind, mode, profiles, policy in (
        ("R", "reproduction", "existing_only", sections, {"C": .8}),
        ("I", "improvement", "warn_and_suggest", apply_transitions(sections, accepted), {"C": 1., "L": 1.25}),
    ):
        result = calculate(profiles, mode)
        totals = summarize(result, policy)
        results.append(dict(project=dict(revision=tag, revision_kind=kind, quantity_policy={"transition_mode": mode}),
                            input_sha256="a"*64, revision_sha256=tag*64, summaries=totals,
                            quantity_complete=totals[0]["cut_m3"] is not None, **asdict(result)))
    return compare(*results)


def export(tmp_path, record):
    path = tmp_path / "설계 판 비교.xlsx"
    before = deepcopy(record)
    design_comparison.write_comparison(path, record)
    assert record == before
    return load_workbook(path)


def test_change_after_adding_a_transition(tmp_path):
    record = change((section(0, 1), section(20, -1)), adopt=True)
    book = export(tmp_path, record)
    assert book.sheetnames == ["노선 증감", "참고 환산", "공통 구간", "측점 대조", "구간과 누가", "판 정보"]
    assert all("임시 양식" in ws["A1"].value for ws in book)
    assert book["판 정보"]["C4"].value == record["input_sha256"]
    assert book["판 정보"]["C6"].value == "R" and book["판 정보"]["C11"].value == "I"
    sheet = book["노선 증감"]
    assert "순토량(환산계수 미적용) = 절토 - 성토" in sheet["A2"].value
    assert "증감 = 변경 후 - 변경 전" in sheet["A2"].value
    assert [cell.value for cell in sheet[3][8:]] == [
        f"순토량(환산계수 미적용) (㎥)\n{side}" for side in ("변경 전", "변경 후", "증감")]
    assert sheet.column_dimensions["I"].width >= 35
    assert list(book["노선 증감"].values)[3] == ("A", "공통", 100, 50, -50, 100, 50, -50, 0, 0, 0)
    assert list(book["공통 구간"].values)[3] == (
        "A", "S0", "일반", "S20", "일반", 0, 20, 20, 1, 2, "구간 합산", 100, 50, -50, 100, 50, -50)
    assert list(book["측점 대조"].values)[4][3] == "추가"
    assert list(book["측점 대조"].values)[4][8:11] == (None, 0, None)
    end = list(book["구간과 누가"].values)[5]
    assert end[3] == "구간 변경" and end[8:17] == (20, 10, None, 100, 0, None, 100, 50, None)
    assert end[-6:] == (100, 50, -50, 100, 50, -50)
    original, revised, delta = list(book["참고 환산"].values)[3:]
    assert original[2:] == ("변경 전", .8, "입력됨", None, "미검토", 80, None, 125)
    assert revised[2:] == ("변경 후", 1., "입력됨", 1.25, "입력됨", 50, 62.5, 50)
    assert delta[2] == "증감" and delta[3] == pytest.approx(.2) and delta[7:] == (-30, None, -75)


def test_signed_net_volume_change(tmp_path):
    record = change((section(0, 1), section(20, -2)))
    row, = record["summaries"]
    row.update(after_cut_m3=240, delta_cut_m3=140, after_simple_difference_m3=40, delta_simple_difference_m3=140)
    sheet = export(tmp_path, record)["노선 증감"]
    assert list(sheet.values)[3][8:] == (-100, 40, 140)


def test_optional_scenario_records_follow_existing_metadata(tmp_path):
    record = change((section(0, 1), section(20, -1)))
    record.update(before_base_revision="A", before_scenario_role="reproduction", before_change_note=None,
                  after_base_revision="A", after_scenario_role="alternative", after_change_note="=1+2")
    sheet = export(tmp_path, record)["판 정보"]
    assert sheet["C6"].value == "R" and sheet["C11"].value == "I"
    assert list(sheet.values)[15:] == [
        ("변경 전", "기준 판번호", "A"), ("변경 전", "시나리오 구분", "reproduction"),
        ("변경 후", "기준 판번호", "A"), ("변경 후", "시나리오 구분", "alternative"),
        ("변경 후", "변경 메모", "=1+2")]
    assert sheet["C20"].data_type == "s"


def test_boundary_and_invalid_intervals(tmp_path):
    sections = (section(0, 1), section(10, 1, "before"), section(10, 3, "after"),
                replace(section(20, 1), design=()))
    book = export(tmp_path, change(sections))
    _, step, missing = list(book["공통 구간"].values)[3:]
    assert step[1:5] == ("S10", "직전", "S10", "직후")
    assert step[7] == 0 and step[10:] == ("0 m 경계", 0, 0, 0, 0, 0, 0)
    assert missing[10:] == ("미산정", None, None, None, None, None, None)
    assert book["노선 증감"]["C4"].value is None
    assert "토공" in book["측점 대조"]["O7"].value


def test_no_formula_or_hyperlink_and_no_overwrite(tmp_path):
    row = replace(section(0, 1), station_id="=1+2", station_label="https://example.invalid")
    record = change((row,))
    record["before_revision"] = "{=1+1}"
    book = export(tmp_path, record)
    assert book["측점 대조"]["B4"].value == "=1+2"
    assert book["판 정보"]["C6"].value == "{=1+1}"
    assert "없습니다" in book["공통 구간"]["A4"].value
    assert all(c.data_type != "f" and c.hyperlink is None for ws in book for r in ws for c in r)
    with pytest.raises(FileExistsError):
        export(tmp_path, record)


def test_comparison_fails_before_output_if_factor_rows_exceed_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(design_comparison, "_MAX_ROWS", 2)
    with pytest.raises(ValueError, match="참고 환산"):
        export(tmp_path, change((section(0, 1), section(20, -1))))
    assert not list(tmp_path.glob("*.xlsx"))
