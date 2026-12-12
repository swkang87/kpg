"""합성 단면 네 개의 공종별 물량을 손계산, CSV, 엑셀 수식 초기값과 대조한다."""
import csv
from copy import deepcopy

import pytest

pytest.importorskip("xlsxwriter")
from openpyxl import load_workbook

from designcore.road_items import build_items
from kpg import design_item_table as items


@pytest.fixture
def sections():
    rows = []
    for station, face, length, cut, fill, grade, removal, cut_vol, fill_vol in (
        (0, "single", None, 1, 6, 2, 0, None, None),
        (10, "before", 10, 3, 4, 1, .2, 20, 50),
        (10, "after", 0, 7, 2, .5, .4, 0, 0),
        (16, "single", 6, 5, 4, 1.5, .6, 36, 18),
    ):
        areas = dict(cut_m2=cut, fill_m2=fill, subgrade_m2=grade, embankment_m2=fill-grade,
                     removal_m2=removal, pavement_m2=3, topsoil_m2=.5)
        rows.append(dict(station_label=f"측점 {station}", station_m=station, face=face, length_m=length,
                         work_items=areas, cut_m2=cut, fill_m2=fill, cut_m3=cut_vol, fill_m3=fill_vol))
    return rows


def test_reconcile_csv_and_cached_excel_values(tmp_path, sections):
    folder = tmp_path / "한글 경로"
    folder.mkdir()
    original = deepcopy(sections)
    totals = items.write_items(folder, sections, ())
    assert sections == original
    assert totals == pytest.approx(dict(cut_m3=56, fill_m3=68, subgrade_m3=21, embankment_m3=47,
                                       removal_m3=4, pavement_m3=48, topsoil_m3=8))
    assert {p.name for p in folder.iterdir()} == {"work_items.csv", "work_items.xlsx"}
    path = folder / "work_items.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        head, *rows = csv.reader(stream)
    assert [r[1] for r in rows] == ["일반", "직전", "직후", "일반"]
    assert all("절토·성토 합계에 더하지" in r[-1] for r in rows)
    assert rows[0][3] == "" and all(x == "" for x in rows[0][5:-1:2])
    assert float(rows[2][3]) == 0 and all(float(x) == 0 for x in rows[2][5:-1:2])

    book = load_workbook(folder / "work_items.xlsx", data_only=True)
    summary, detail = book.worksheets
    assert "임시 양식" in summary["A1"].value
    assert [summary[f"B{i}"].value for i in range(4, 11)] == pytest.approx(list(totals.values()))
    assert list(next(detail.iter_rows(min_row=3, values_only=True))) == head[:-1]
    for line, values in zip(rows, detail.iter_rows(min_row=4, values_only=True), strict=True):
        assert line[:2] == list(values[:2])
        for raw, cell in zip(line[2:-1], values[2:], strict=True):
            if raw == "":
                assert cell is None
            else:
                assert cell == pytest.approx(float(raw))
    book.close()
    book = load_workbook(folder / "work_items.xlsx")
    assert "SUM('단면별 수량'!F5:F7)" in book["공종별 집계"]["B4"].value
    assert "C7-C6" in book["단면별 수량"]["D7"].value
    assert "AVERAGE(I6:I7)*D7" in book["단면별 수량"]["J7"].value
    book.close()


def test_unsplit_is_blank_and_zero_remains_zero(tmp_path, sections):
    for row in sections:
        row["work_items"].update(subgrade_m2=None, embankment_m2=None, topsoil_m2=0)
    notes = build_items({}).review_notes
    sections[0]["station_label"] = "=1+1"
    totals = items.write_items(tmp_path, sections, notes)
    assert totals["subgrade_m3"] is totals["embankment_m3"] is None
    assert totals["topsoil_m3"] == 0 and totals["fill_m3"] == 68
    with (tmp_path / "work_items.csv").open(encoding="utf-8-sig") as stream:
        lines = list(csv.DictReader(stream))
    assert lines[0]["측점명"] == "'=1+1"
    assert all(note in lines[1]["검토 사항"] for note in notes)
    assert lines[1]["노상 면적(㎡)"] == lines[1]["노체 구간량(㎥)"] == ""
    assert float(lines[1]["표토 제거 구간량(㎥)"]) == 0
    book = load_workbook(tmp_path / "work_items.xlsx")
    assert book["단면별 수량"]["A4"].data_type == "s"
    assert book["단면별 수량"]["J5"].value is book["공종별 집계"]["B6"].value is None
    assert book["공종별 집계"]["A13"].value == notes[0]
    book.close()


@pytest.mark.parametrize(("field", "value"), [
    ("cut_m2", 5), ("fill_m2", .1), ("fill_m3", 9), ("cut_m3", None), ("length_m", 11),
    ("face", "single"), ("issue", "지반 미산정"), ("station_m", 0),
])
def test_reject_inconsistent_reference(tmp_path, sections, field, value):
    sections[1][field] = value
    with pytest.raises(ValueError):
        items.write_items(tmp_path, sections, ())
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("field", "value"), [
    ("subgrade_m2", None), ("embankment_m2", .5), ("topsoil_m2", -1),
    ("pavement_m2", float("nan")), ("removal_m2", float("inf")), ("fill_m2", None),
])
def test_reject_inconsistent_item_areas(tmp_path, sections, field, value):
    sections[-1]["work_items"][field] = value
    with pytest.raises(ValueError):
        items.write_items(tmp_path, sections, ())
    assert not list(tmp_path.iterdir())


def test_small_noise_and_zero_distance_boundary(tmp_path, sections):
    sections[1]["cut_m2"] += 1e-12
    sections[1]["fill_m3"] -= 1e-12
    assert items.write_items(tmp_path, sections, ())["fill_m3"] == 68


def test_missing_key_rejected_without_publishing(tmp_path, sections):
    del sections[2]["work_items"]["pavement_m2"]
    with pytest.raises(ValueError, match="pavement_m2"):
        items.write_items(tmp_path, sections, ())
    assert not list(tmp_path.iterdir())


def test_volume_check_detects_error_too_small_for_area_check(tmp_path, sections):
    # 단면적 9e-10 차이는 허용되더라도 10 m 구간에서 증폭된 차이는 따로 검사한다.
    for row in sections[:2]:
        row["work_items"]["embankment_m2"] += 9e-10
    with pytest.raises(ValueError, match="구간량 합"):
        items.write_items(tmp_path, sections, ())


@pytest.mark.parametrize("name", ["work_items.csv", "work_items.xlsx"])
def test_protect_original_on_failure(tmp_path, sections, name):
    target = tmp_path / name
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        items.write_items(tmp_path, sections, ())
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"existing"


def test_partial_outputs_removed(tmp_path, sections, monkeypatch):
    def fail(path, *args):
        path.write_bytes(b"partial")
        raise OSError("시험 오류")

    monkeypatch.setattr(items, "write_csv", fail)
    with pytest.raises(OSError):
        items.write_items(tmp_path, sections, ())
    assert not list(tmp_path.iterdir())
