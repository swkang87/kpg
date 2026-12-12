"""가상 측선과 해석 가능한 삼각면만 사용한다."""
import csv
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from kpg import design_coverage as coverage


pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1] / "examples/design/coverage.json"


@pytest.fixture
def project(tmp_path):
    data = json.loads(EXAMPLE.read_bytes())
    name = "한글 지형.csv"
    (tmp_path / name).write_bytes((EXAMPLE.parent / data["points"]).read_bytes())
    data["points"] = name
    return data


def run(tmp_path, project):
    path = tmp_path / "시험용 자료.json"
    path.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
    return coverage.run(path, tmp_path / "성과")


def test_outputs_direct_coverage_and_missing_sides(tmp_path, project):
    before = (tmp_path / project["points"]).read_bytes()
    folder, result = run(tmp_path, project)
    assert result == json.loads((folder / "coverage.json").read_bytes())
    assert before == (tmp_path / project["points"]).read_bytes()
    assert result["status"] == "review" and result["point_count"] == 16
    assert [(r["covered"], r["total"]) for r in result["summary"]] == [
        (3, 3), (0, 3), (0, 2), (3, 3), (3, 3), (0, 2)]
    # B에 배수로가 없어도 A와 C를 직접 연결하지 않는다.
    assert not any(x["work_item"] == "배수로" for x in result["intervals"])
    assert result["summary"][2]["excluded"] == ["B"]
    assert result["summary"][4]["connected"] == 2 and result["summary"][4]["blocked"] == 2
    rows = result["rows"]
    a = rows[1]
    assert a["right_missing_m"] == 2 and a["left_missing_m"] == 0
    assert a["continuous_rate_pct"] == 50 and a["valid_m"] == 2
    assert rows[2]["left_missing_m"] == 1 and rows[2]["gaps"] == [[-6, -5], [0, 3]]
    assert rows[-1]["gaps"] == [[4, 5]]
    assert result["survey"][0]["start_n_m"] == 0 and result["survey"][0]["end_n_m"] == -2
    assert result["checks"][0]["delta_m"] == pytest.approx(.02)
    with Image.open(folder / "coverage.png") as image:
        assert image.width >= 1000
        image.verify()
    for key in ("summary", "coverage", "intervals", "checks", "survey", "statistics"):
        assert (folder / f"{key}.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    with (folder / "coverage.csv").open(encoding="utf-8-sig") as stream:
        assert len(list(csv.DictReader(stream))) == len(rows)
    assert run(tmp_path, project)[1] == result


def test_actual_hole_with_both_ends_and_center_on_faces(tmp_path, project):
    # 평면상 횡거리 1~4 사이의 모든 삼각형을 최대변 조건으로 없앤다.
    points = ["id,e_m,n_m,z_m"]
    for x in range(7):
        for i, y in enumerate((3, 2, 1, 0, -1, -4, -5)):
            points.append(f"p{x}_{i},{x},{y},20")
    (tmp_path / project["points"]).write_text("\n".join(points), encoding="ascii")
    project["max_edges_m"] = [2, 4]
    for row in project["stations"]:
        row["widths"] = {"전폭": [-2, 5]}
        row.pop("checks")
    _, result = run(tmp_path, project)
    short = result["rows"][1]
    assert short["internal_missing_m"] == 3 and short["gaps"] == [[1, 4]]
    assert short["valid_m"] == 4 and short["continuous_m"] == 3
    assert short["center_z_m"] == 20 and short["status"] == "hold"
    assert result["summary"][1]["connected"] == 0
    assert result["summary"][3]["connected"] == 2
    assert all(leg["blocked"] for leg in result["intervals"])


def test_point_only_centre_and_green_separated_from_coverage(tmp_path, project):
    project["max_edges_m"] = [5]
    for station in project["stations"]:
        station["widths"] = {}
        station["checks"][0]["role"] = "independent"
    folder, record = run(tmp_path, project)
    assert record["status"] == "calculated" and not record["survey"]
    assert not any(x["blocked"] for x in record["intervals"])
    assert coverage.command(SimpleNamespace(project=tmp_path / "시험용 자료.json", output=tmp_path)) == 0
    project["stations"][1]["step_suspected"] = True
    _, record = run(tmp_path, project)
    assert [row["status"] for row in record["rows"]] == ["covered", "review", "covered"]
    assert all(x["blocked"] for x in record["intervals"])
    assert coverage.command(SimpleNamespace(project=tmp_path / "시험용 자료.json", output=tmp_path)) == 3


def test_threshold_datum_and_no_faces_do_not_generate_false_zero(tmp_path, project):
    project["max_edges_m"] = [.5, 5]
    project["stations"][0]["checks"][0]["z_m"] = 15
    _, record = run(tmp_path, project)
    assert record["summary"][0]["covered"] == 0
    assert record["checks"][0]["delta_m"] is None
    assert record["summary"][3]["covered"] == 3 and record["summary"][3]["hold"] == 3
    assert any(s["blocked"] and s["median_m"] == 5 for s in record["statistics"])
    project["vertical_datum"] = "unknown"
    _, record = run(tmp_path, project)
    assert all(row["status"] == "hold" for row in record["rows"])
    assert all(row["delta_m"] is None for row in record["checks"])


def test_unconfirmed_and_absent_bounds_differ(tmp_path, project):
    project["stations"][1]["widths"]["배수로"] = None
    project["center_half_m"] = .01
    _, record = run(tmp_path, project)
    assert record["summary"][0]["covered"] == 0
    assert record["summary"][2]["total"] == 3
    assert record["rows"][5]["required_m"] is None and record["rows"][5]["rate_pct"] is None


@pytest.mark.parametrize("patch", [{"station_id": "B"}, {"station_m": 2}, {"e_m": 0},
                                   {"right_n": 0}, {"widths": {"폭": [4, 1]}},
                                   {"checks": [{"offset_m": 0, "z_m": 5, "role": "patch"}]}])
def test_bad_geometry_or_nonindependent_samples_rejected(tmp_path, project, patch):
    project["stations"][0].update(patch)
    with pytest.raises(ValueError):
        run(tmp_path, project)
    assert not (tmp_path / "성과").exists()
