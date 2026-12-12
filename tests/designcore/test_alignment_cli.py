"""평면선형 명령행의 자료 읽기, 경계 측점과 실행별 저장을 확인한다."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest

from kpg import design_alignment


DEMO = Path(__file__).resolve().parents[2] / "examples/design/alignment.json"


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "도로 선형.json"
    path.write_bytes(DEMO.read_bytes())
    return path


def update(project, **fields):
    data = json.loads(project.read_bytes()) | fields
    project.write_text(json.dumps(data), encoding="utf-8-sig")


def test_road_command_and_repeated_run(project, tmp_path):
    out = tmp_path / "측점 결과"
    original = project.read_bytes()
    p = subprocess.run([sys.executable, "-m", "kpg", "design-alignment", "--project", project, "--output", out],
                       env={**os.environ, "PYTHONIOENCODING": "cp949"}, capture_output=True)
    assert p.returncode == 0, p.stderr
    assert "원곡선 1개, 측점 33개" in p.stdout.decode("cp949")
    folder, = out.glob("design-alignment-*")
    record = json.loads((folder / "alignment_result.json").read_bytes())
    assert record["format"] == "KPG-alignment-result/1"
    assert record["project"] == json.loads(original)
    assert record["project_sha256"] == hashlib.sha256(original).hexdigest()
    assert record["length_m"] == pytest.approx(300+100*math.pi)
    curve, = record["curves"]
    rows = record["stations"]
    assert [r["station_m"] for r in rows] == sorted([*range(0, 601, 20), curve["ec_m"], record["end_sta_m"]])
    assert rows[0]["kind"] == "시점|정규" and rows[-1]["kind"] == "종점"
    assert rows[5]["station_m"] == curve["bc_m"] == 100 and rows[5]["kind"] == "정규|BC[1]"
    assert rows[21]["kind"] == "EC[1]"
    assert (rows[21]["e_m"], rows[21]["n_m"], rows[21]["right_e"]) == (300, 200, 1)
    csv_path = folder / "stations.csv"
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.DictReader(stream)) == [{k: str(v) for k, v in row.items()} for row in rows]
    later, again = design_alignment.run(project, out)
    assert later != folder and record == again
    assert project.read_bytes() == original


def test_exact_regular_decimal_and_shared_curve_stations(project, tmp_path):
    update(project, start_sta_m=.1, station_interval_m=.1, ips=[dict(e_m=0, n_m=0), dict(e_m=.2, n_m=0)])
    _, record = design_alignment.run(project, tmp_path)
    assert [row["station_m"] for row in record["stations"]] == [.1, .2, record["end_sta_m"]]
    assert record["stations"][-1]["kind"] == "종점|정규"
    update(project, start_sta_m=2.1, station_interval_m=.1, ips=[dict(e_m=0, n_m=0), dict(e_m=0, n_m=.3)])
    _, record = design_alignment.run(project, tmp_path)
    assert [row["station_m"] for row in record["stations"]] == [2.1, 2.2, 2.3, 2.4]
    assert record["stations"][-1]["kind"] == "종점|정규"
    update(project, station_interval_m=500, ips=[
        dict(e_m=0, n_m=0), dict(e_m=10, n_m=0, radius_m=10),
        dict(e_m=10, n_m=20, radius_m=10), dict(e_m=20, n_m=20)])
    _, record = design_alignment.run(project, tmp_path)
    assert [r["kind"] for r in record["stations"]] == ["시점|정규|BC[1]", "EC[1]|BC[2]", "종점|EC[2]"]


@pytest.mark.parametrize("change", [
    {"schema_version": "KPG-alignment/2"}, {"extra": None}, {"start_sta_m": "3"},
    {"ips": None}, {"ips": []}, {"ips": [dict(e_m=0, n_m=0), dict(e_m=1, n_m=0, r=5)]},
    *[{"station_interval_m": x} for x in (None, False, 0, -1, "10", 1e-250, math.inf, math.nan)],
])
def test_bad_contract_and_too_many_regular_stations(project, tmp_path, change):
    update(project, **change)
    with pytest.raises(ValueError):
        design_alignment.run(project, tmp_path)
    assert not list(tmp_path.glob("design-alignment-*"))


@pytest.mark.parametrize("invalid", ['"e_m":10,"e_m":0', '"e_m":1e-400', '"e_m":9007199254740992'])
def test_strict_ip_json(project, tmp_path, invalid):
    text = json.dumps(json.loads(project.read_bytes())).replace('"e_m": 0', invalid)
    project.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        design_alignment.run(project, tmp_path)


def test_curve_marks_included_in_limit(project, tmp_path, monkeypatch):
    monkeypatch.setattr(design_alignment, "_LIMIT", 32)
    with pytest.raises(ValueError, match="곡선 경계"):
        design_alignment.run(project, tmp_path)


def test_input_replaced_before_rename(project, tmp_path, monkeypatch):
    def replace_input(*args):
        project.write_bytes(b"{}")
    monkeypatch.setattr(design_alignment, "write_csv", replace_input)
    out = tmp_path / "성과표"
    with pytest.raises(ValueError, match="실행 중"):
        design_alignment.run(project, out)
    assert not list(out.iterdir())
