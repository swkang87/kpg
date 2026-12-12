"""합성 설계 원본과 명령행에서 납품 예비 계산까지 확인한다."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator
from openpyxl import load_workbook

from designcore.checks import evaluate
from designcore.project import parse_project, resource
from kpg.__main__ import main
from kpg.design_task import _inputs, run

DEMO = Path(__file__).resolve().parents[2] / "examples" / "design"


@pytest.fixture
def job(tmp_path):
    return shutil.copytree(DEMO, tmp_path / "현장 준비") / "design.json"


def raw(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_cli(tmp_path, job):
    out = tmp_path / "결과"
    before = {p.name: p.read_bytes() for p in job.parent.iterdir()}
    process = subprocess.run([sys.executable, "-m", "kpg", "design-run", "--project", job, "--output", out],
                             env={**os.environ, "PYTHONIOENCODING": "cp949"}, capture_output=True)
    assert process.returncode == 0, process.stderr
    assert "야장 단면 8개" in process.stdout.decode("cp949")
    first, = out.glob("design-run-*")
    result = raw(first / "result.json")
    assert result["quantity_complete"]
    assert [c["status"] for c in result["checks"]] == ["하한 충족", "하한 충족", "끝점 교차", "끝점 교차"]
    rows = result["rows"]
    assert [r["cut_m3"] for r in rows] == [None, 100, None, 20, 0, 60, None, 20]
    assert [r["cumulative_fill_m3"] for r in rows] == [0, 100, 0, 0, 0, 0, 0, 20]
    assert [r["cumulative_cut_m3"] for r in rows] == [0, 100, 0, 20, 20, 80, 0, 20]
    assert rows[0]["section"]["ground"][0]["source_row"] == 2
    assert result["suggestions"][0]["station_m"] == 10
    assert result["suggestions"][0]["alternative_cut_m3"] == 50
    book = load_workbook(first / "earthwork.xlsx", data_only=True)
    assert book["본표"]["M9"].value == 80
    assert book["전환점 검산"]["J4"].value == -50
    book.close()
    next_folder, _ = run(job, out, "existing_only")
    other = raw(next_folder / "result.json")
    assert next_folder != first and other["rows"] == rows
    assert other["original_transition_mode"] == "warn_and_suggest"
    assert not other["suggestions"]
    assert other["project"]["quantity_policy"]["transition_mode"] == "existing_only"
    assert {p.name: p.read_bytes() for p in job.parent.iterdir()} == before


def test_schema_and_reproducibility(job, tmp_path):
    Draft202012Validator.check_schema(resource("schema/design-v1.schema.json"))
    value = raw(job)
    for key in ("standards", "quantity_policy", "geometry_checks", "slope_ends"):
        del value[key]
    value["sources"][0].pop("sha256")
    save(job, value)
    first, result = run(job, tmp_path)
    assert all(x["status"] == "미검토" for x in result["checks"])
    assert len(result["project"]["sources"][0]["sha256"]) == 64
    assert len(result["suggestions"]) == 1
    copy = shutil.copytree(job.parent, tmp_path / "이동한 프로젝트")
    second, _ = run(copy / job.name, tmp_path)
    assert (first / "result.json").read_bytes() == (second / "result.json").read_bytes()


@pytest.mark.parametrize("change", [
    {"schema_version": "designcore/999"}, {"extra": 1}, {"revision": ""},
    {"sources": []}, {"standards": [None]}, {"quantity_policy": {"transition_mode": "automatic"}},
    {"quantity_policy": {"rounding": "truncate"}}, {"quantity_policy": {"area_basis": "finished"}},
    {"name": "\x00"}, {"name": "\ud800"}, {"name": " "},
])
def test_invalid_contract(job, change):
    with pytest.raises(ValueError):
        parse_project(json.dumps(raw(job) | change))


@pytest.mark.parametrize("bad", ['{"name":"A","name":"B"}', '{"x":NaN}', '{"x":1e500}',
                                  '{"x":1e-1000}', '{"x":-Infinity}', '{"x":9007199254740992}', '{'])
def test_invalid_json(bad):
    with pytest.raises(ValueError):
        parse_project(bad)


def test_independent_checkpoint_by_digest(job, tmp_path):
    data = raw(job)
    second = shutil.copy(job.with_name("fieldbook.csv"), job.with_name("대조용.csv"))
    data["sources"].append({"role": "checkpoint", "path": Path(second).name, "source_id": "CH"})
    save(job, data)
    with pytest.raises(ValueError, match="같은 파일"):
        run(job, tmp_path)
    Path(second).write_text("check only", encoding="utf-8")
    _, result = run(job, tmp_path)
    assert len(result["rows"]) == 8
    assert not any(p["source_id"] == "CH" for r in result["rows"] for p in r["section"]["ground"])
    data["sources"][0]["role"] = "checkpoint"
    save(job, data)
    with pytest.raises(ValueError, match="fieldbook"):
        run(job, tmp_path)


def test_check_inputs(job):
    data = raw(job)
    entry = data["sources"][0]
    for name, invalid in [("length_unit", "cm"), ("positive_offset", "left"), ("vertical_datum", ""),
                          ("sha256", "-"), ("encoding", "latin1")]:
        with pytest.raises(ValueError):
            parse_project(json.dumps(data | {"sources": [entry | {name: invalid}]}))
    for key in ("standards", "sources"):
        with pytest.raises(ValueError):
            parse_project(json.dumps(data | {key: [*data[key], data[key][0]]}))


def test_hash_before_and_after(job, tmp_path, monkeypatch):
    from kpg import design_workbook

    csv = job.with_name("fieldbook.csv")

    def change(*args):
        csv.write_bytes(csv.read_bytes() + b"\n")
    monkeypatch.setattr(design_workbook, "write_table", change)
    parent = tmp_path / "검사"
    with pytest.raises(ValueError, match="실행 중"):
        run(job, parent)
    assert not list(parent.iterdir())
    with pytest.raises(ValueError, match="SHA-256"):
        run(job, parent)
    assert not list(parent.iterdir())


def test_partial_result(job, tmp_path):
    csv = job.with_name("fieldbook.csv")
    data = raw(job)
    data["sources"][0].pop("sha256")
    data["sources"][0]["encoding"] = "cp949"
    save(job, data)
    lines = csv.read_text(encoding="utf-8-sig").splitlines()
    lines = [s for s in lines if not (s.startswith("단차,S10,10,before,") and ",design," in s)]
    csv.write_bytes("\r\n".join(lines).encode("cp949"))
    assert main(["design-run", "--project", str(job), "--output", str(tmp_path)]) == 3
    record = raw(next(tmp_path.glob("design-run-*/result.json")))
    assert not record["quantity_complete"]
    assert record["rows"][3]["issue"] and record["rows"][4]["cut_m3"] is None
    assert record["rows"][5]["cumulative_cut_m3"] is None
    assert record["rows"][-1]["cumulative_cut_m3"] == 20


def test_scope_and_thresholds(job):
    project, sections, _ = _inputs(job)
    radius, vcl = project["geometry_checks"]
    radius["radius_m"] = 140
    vcl.update(vcl_m=70, grade_in_pct=-1.5, grade_out_pct=2)
    assert [c["status"] for c in evaluate(project, sections)][:2] == ["하한 충족"]*2
    radius["radius_m"] = 139.99999
    vcl["vcl_m"] = 69.99999
    assert [c["status"] for c in evaluate(project, sections)][:2] == ["하한 미달"]*2
    vcl.update(grade_out_pct=-1.4, vcl_m=49.9)
    assert "최소 50 m" in evaluate(project, sections)[1]["message"]
    radius["max_superelevation_pct"] = 7
    vcl["design_speed_kmh"] = 80
    assert [c["status"] for c in evaluate(project, sections)][:2] == ["미검토"]*2
    radius["max_superelevation_pct"] = 6
    project["standards"][0]["exception_reason"] = "별도 검토 중"
    assert evaluate(project, sections)[0]["status"] == "예외 검토"
    project["standards"][0]["edition"] = "2024-01-02"
    assert evaluate(project, sections)[0]["status"] == "미검토"
    project["slope_ends"][0]["alignment_id"] = "전환"
    assert evaluate(project, sections)[2]["status"] == "미교차"


def test_no_desktop_or_app_imported():
    code = ("import designcore, importlib, pkgutil, sys; "
            "[importlib.import_module(m.name) for m in pkgutil.walk_packages(designcore.__path__, 'designcore.')]; "
            "assert not {'PySide6','kpg','openpyxl','xlsxwriter'}.intersection(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)


def test_hatch_command(tmp_path):
    assert main(["design-hatch", "--output", str(tmp_path)]) == 0
    folder, = tmp_path.glob("design-hatch-*")
    assert {p.name for p in folder.iterdir()} == {"hatch_sample.dxf", "hatch_sample.png"}
