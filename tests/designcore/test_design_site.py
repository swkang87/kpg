"""합성 단지에서 측선 생성부터 지형·토공·검토 도면까지 대조한다."""
import csv
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import ezdxf
from PIL import Image
import pytest

pytest.importorskip("scipy")
from designcore.model import Point
from kpg import design_site as site
from kpg.report import sha256


EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "design"


@pytest.fixture
def project(tmp_path):
    source = tmp_path / "합성 단지 설계"
    source.mkdir()
    for name in ("site.json", "site_points.csv"):
        shutil.copyfile(EXAMPLE/name, source/name)
    return source/"site.json"


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_example_plan_quantities_and_repeatable_output(project, tmp_path):
    source = project.with_name("site_points.csv")
    hashes = {"site": sha256(project), "terrain": sha256(source)}
    screen = site.preview(project, read(project))
    assert screen["source_sha256"] == {"terrain": hashes["terrain"]}
    assert set(project.parent.iterdir()) == {project, source}
    folder, result = site.run(project, tmp_path)
    assert result == read(folder/"site.json")
    assert result["format"] == "KPG-site-result/1"
    assert result == screen | {"source_sha256": hashes}
    assert result["stations_m"] == [0, 10, 15, 20, 30, 40, 50, 60, 65, 70, 80]
    assert [b["area_m2"] for b in result["summaries"]] == [55*12, 55*13]
    assert (result["cut_m3"], result["fill_m3"]) == pytest.approx((657.041728167, 836.302074219))
    assert len(rows(folder/"site_blocks.csv")) == 2
    table = rows(folder/"site_sections.csv")
    assert len(table) == 16
    assert [table[k]["face"] for k in (0, 7, 8, 15)] == ["after", "before"]*2
    assert [float(table[k]["left_m"]) for k in (0, 8)] == [-18, 5]
    assert all(not r["issue"] for r in table)
    doc = ezdxf.readfile(folder/"site.dxf")
    m = doc.modelspace()
    assert doc.units == ezdxf.units.M and not doc.audit().errors
    blocks = m.query('LWPOLYLINE[layer=="SITE_BLOCK"]')
    assert len(blocks) == 2 and all(b.closed for b in blocks)
    assert [tuple(p) for p in blocks[0].get_points("xy")] == [(10, 6), (65, 6), (65, 18), (10, 18)]
    assert len(m.query('LWPOLYLINE[layer=="SITE_DESIGN"]')) == 16
    assert len(m.query('LWPOLYLINE[layer=="SITE_GROUND"]')) == 16
    with Image.open(folder/"site.png") as image:
        assert image.width >= 1000 and image.height > image.width
        image.verify()
    second, _ = site.run(project, tmp_path)
    assert second != folder
    assert read(folder/"site.json") == read(second/"site.json")
    assert hashes == {"site": sha256(project), "terrain": sha256(source)}


class Flat:
    def section(self, position, left, right):
        return (Point(-left, 50), Point(0, 50), Point(right, 50))


@pytest.mark.parametrize("level,cut,fill", [(48, 960, 0), (52, 0, 1040)])
def test_rotated_axis_and_analytical_slope_volume(project, level, cut, fill):
    # 길이 40, 폭 10, 고저차 2. 양단 사면 두 삼각형 면적 합은 절토 4, 성토 6이다.
    data = read(project)
    data["axis"] = dict(start=[0, 0], end=[30, 40], left_m=12, right_m=13, interval_m=10)
    data["blocks"] = [dict(id="A", boundary=[[-1, 7], [23, 39], [31, 33], [7, 1]],
                           elevation_m=level, slope=dict(cut_hv=1, fill_hv=1.5, max_width_m=4))]
    result = site.preview(project, data, terrain=Flat())
    assert result["stations_m"] == [0, 5, 10, 20, 30, 40, 45, 50]
    assert result["quantity_complete"]
    assert (result["cut_m3"], result["fill_m3"]) == pytest.approx((cut, fill))
    assert result["rows"][0]["left_m"] == -5 and result["rows"][0]["right_m"] == 5
    assert result["summaries"][0]["area_m2"] == pytest.approx(400)
    data["blocks"].clear()
    assert result["input"]["blocks"]


def test_line_terrain_complete_then_missing_has_no_total(project, tmp_path, capsys):
    doc = ezdxf.new("R2010")
    for n in (-28, 28):
        doc.modelspace().add_line((0, n, 52), (80, n, 52), dxfattribs={"layer": "지형"})
    path = project.with_name("지형선.dxf")
    doc.saveas(path)
    data = read(project)
    data["blocks"] = [dict(id="A", boundary=[[0, -5], [80, -5], [80, 5], [0, 5]], elevation_m=50)]
    data["terrain"] = dict(kind="lines", path=path.name, layer="지형", max_gap_m=56, sha256=sha256(path))
    assert site.preview(project, data)["cut_m3"] == pytest.approx(1600)
    data["terrain"]["max_gap_m"] = 55
    project.write_text(json.dumps(data), encoding="utf-8-sig")
    args = SimpleNamespace(project=project, output=tmp_path)
    assert site.command(args) == 3
    assert "보류" in capsys.readouterr().out
    folder, = tmp_path.glob("design-site-*")
    record = read(folder/"site.json")
    assert not record["quantity_complete"] and record["cut_m3"] is record["fill_m3"] is None
    assert all(r["issue"] and r["cut_m2"] == "" for r in rows(folder/"site_sections.csv"))
    assert rows(folder/"site_blocks.csv")[0]["cut_m3"] == ""
    assert not ezdxf.readfile(folder/"site.dxf").audit().errors


@pytest.mark.parametrize("point,reason", [
    ([-1, 6], "시종점"), ([81, 6], "시종점"), ([10, 29], "좌우 폭"), ([10, -29], "좌우 폭"),
    ([10], "좌표"), ([10, True], "숫자"),
])
def test_never_clip_or_ignore_outside_corners(project, point, reason):
    data = read(project)
    data["blocks"][0]["boundary"][0] = point
    with pytest.raises(ValueError, match=reason):
        site.preview(project, data)


@pytest.mark.parametrize("change", [
    dict(interval_m=0), dict(interval_m=1e-6), dict(left_m=-1), dict(right_m=True),
    dict(end=[0, 0]), dict(start=["0", 1]), dict(extra=2),
])
def test_axis_validation(project, change):
    data = read(project)
    data["axis"].update(change)
    with pytest.raises(ValueError):
        site.preview(project, data)


@pytest.mark.parametrize("change", [
    dict(schema_version="KPG-road/1"), dict(length_unit="mm"), dict(unknown=1),
    dict(name="=수식"), dict(blocks=[]), dict(revision=1), dict(vertical_datum=""),
])
def test_site_schema(project, change):
    with pytest.raises(ValueError):
        site.preview(project, read(project) | change)


def test_source_hash_and_input_change_abort_without_partial_output(project, tmp_path, monkeypatch):
    data = read(project)
    data["terrain"]["sha256"] = "0"*64
    with pytest.raises(ValueError, match="SHA-256"):
        site.preview(project, data)

    def change_input(folder, record):
        project.with_name("site_points.csv").write_bytes(b"")

    monkeypatch.setattr(site, "_draw", change_input)
    with pytest.raises(ValueError, match="실행 중 원본"):
        site.run(project, tmp_path)
    assert not list(tmp_path.glob("design-site-*"))
    assert not list(tmp_path.glob(".kpg-*"))


def test_no_hit_on_one_block_preserves_other_block_and_withholds_site_totals(project):
    data = read(project)
    data["blocks"][0]["slope"]["max_width_m"] = .1
    result = site.preview(project, data)
    first, second = result["summaries"]
    assert not first["quantity_complete"] and first["cut_m3"] is None
    assert second["quantity_complete"] and second["fill_m3"] > 0
    assert result["cut_m3"] is result["fill_m3"] is None
    assert all("사면" in row["issue"] for row in result["rows"] if row["block_id"] == "B1")


def test_projected_corners_and_decimal_interval_do_not_duplicate_terminal_station(project):
    data = read(project)
    data["axis"] = dict(start=[0, 0], end=[1.1, 0], interval_m=.3, left_m=2, right_m=2)
    data["blocks"] = [dict(id="A", elevation_m=49,
                           boundary=[[0, 1], [.3, 1], [1.1, .5], [1.1, -1], [0, -1]])]
    result = site.preview(project, data, terrain=Flat())
    assert result["stations_m"] == [0, .3, .6, .9, 1.1]
    assert result["rows"][-1]["length_m"] == .2
    assert result["cut_m3"] == pytest.approx(2.0)


def test_successful_cli_reports_and_saves(project, tmp_path, capsys):
    assert site.command(SimpleNamespace(project=project, output=tmp_path)) == 0
    output = capsys.readouterr().out
    assert "657.042" in output and "836.302" in output
    output.encode("cp949")
    saved, = tmp_path.glob("design-site-*/site.json")
    assert read(saved)["quantity_complete"]
