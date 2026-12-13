"""신규 두 사례의 합성 회귀 제어와 명시적으로 선택한 사내 회귀를 구분한다."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from PIL import Image
import pytest

from kpg import __version__, design_regression as reg
from kpg.config import InputError
from kpg.report import sha256, write_csv


@pytest.mark.regression
@pytest.mark.parametrize("name", ["pipe", "coverage"])
def test_private_design_check(name):
    location = os.environ.get("KPG_DESIGN_PRIVATE", "").strip()
    if not location:
        pytest.skip("KPG_DESIGN_PRIVATE에 등록한 두 검산 사례의 상위 폴더를 지정하세요.")
    try:
        with TemporaryDirectory(prefix="design-regression-") as temp:
            reg.check(Path(location).absolute(), Path(temp) / "실행", case=name,
                      from_version=os.environ.get("KPG_DESIGN_FROM_VERSION"))
    except Exception as exc:
        reason = type(exc).__name__
    else:
        return
    pytest.fail(f"{name} 추가 검산 실패 ({reason}). 비공개 check 명령으로 확인하세요.", pytrace=False)


def _synthetic(name, project, output):
    folder = output / "실행"
    folder.mkdir()
    result = dict(format=f"KPG-{name}-result/1", status="review", issues=["근거 부족"],
                  warnings=[], version=reg.__version__, project_sha256=sha256(project),
                  sections=[dict(station_m=10, area_m2=4.0)], pipes=[], extras=[],
                  gross_m3=100.0, section_deduction_m3=None, section_net_m3=None,
                  length_deduction_m3=None, length_net_m3=None, deduction_m3=None,
                  net_m3=None, ledger_m3=None, diff_m3=None, balance=None,
                  coverage_pct=80.0, missing=[20])
    if name == "pipe":
        Workbook().save(folder / "pipe.xlsx")
    else:
        result.update(rows=[dict(status="hold", reason="결측")], summary=[dict(covered=0)],
                      intervals=[], checks=[], survey=[], statistics=[], messages=["누락"],
                      points_sha256=sha256(project.parent / "근거.csv"), point_count=4)
        Image.new("RGB", (10, 10)).save(folder / "coverage.png")
        for key in reg._TABLES:
            csv_name = "coverage" if key == "rows" else key
            write_csv(folder / f"{csv_name}.csv", list(result[key][0]) if result[key] else ["a"], result[key])
    (folder / f"{name}.json").write_bytes(json.dumps(result).encode())
    return folder, result


@pytest.fixture
def registered(tmp_path, monkeypatch):
    # 합성 기준은 현재 판에서 등록한다. 사내 회귀용 과거 판본이 CLI 시험에 섞이지 않도록 한다.
    monkeypatch.delenv("KPG_DESIGN_FROM_VERSION", raising=False)
    private = tmp_path / "비공개 시험"
    for name in ("pipe", "coverage"):
        case = private / name
        case.mkdir(parents=True)
        (case / "project.json").write_bytes(json.dumps({"points": "근거.csv"}).encode())
        (case / "근거.csv").write_bytes(b"data")
    monkeypatch.setattr(reg, "_run", _synthetic)
    reg.freeze(private)
    reg.record(private)
    return private


@pytest.mark.unit
def test_distinguishes_four_executions_and_expected_holds(registered, tmp_path):
    files = list((registered / "baseline").iterdir())
    before = [p.read_bytes() for p in files]
    summary = reg.check(registered, tmp_path / "결과")
    assert summary["passed"] and summary["matched"] == 4
    assert {(r["case"], r["attempt"]) for r in summary["attempts"]} == {
        ("pipe", 1), ("coverage", 1), ("pipe", 2), ("coverage", 2)}
    assert all(r["state"] == "matched" and r["status"] == "review" for r in summary["attempts"])
    assert [p.read_bytes() for p in files] == before
    for func in (reg.freeze, reg.record):
        with pytest.raises(InputError):
            func(registered)
    with pytest.raises(FileExistsError):
        reg.check(registered, tmp_path / "결과")
    with pytest.raises(InputError):
        reg.check(registered, registered / "pipe/결과")


@pytest.mark.unit
def test_refuses_missing_or_changed_evidence(registered, tmp_path, monkeypatch):
    monkeypatch.delenv("KPG_DESIGN_PRIVATE", raising=False)
    args = ["check", "--output", str(tmp_path / "출력")]
    assert reg.main(args) == 1
    for path in (registered / "pipe/근거.csv", registered / "coverage/project.json",
                 *(registered / "baseline").iterdir()):
        data = path.read_bytes()
        path.chmod(0o600)
        path.write_bytes(data + b" ")
        assert reg.main([*args, "--private", str(registered)]) == 1
        path.write_bytes(data)
    (registered / "pipe/project.json").unlink()
    with pytest.raises(InputError):
        reg.check(registered, tmp_path / "미실시")
    assert not (tmp_path / "출력").exists()


@pytest.mark.unit
def test_failures_and_missing_outputs_are_not_holds(registered, tmp_path, monkeypatch):
    def broken(name, project, output):
        if name == "pipe":
            raise ValueError("판독 실패")
        folder, result = _synthetic(name, project, output)
        (folder / "checks.csv").unlink()
        return folder, result

    monkeypatch.setattr(reg, "_run", broken)
    output = tmp_path / "검사"
    assert reg.main(["check", "--private", str(registered), "--output", str(output)]) == 1
    summary = json.loads((output / "check.json").read_bytes())
    assert not summary["passed"] and len(summary["attempts"]) == 4
    assert all(r["state"] == "failed" for r in summary["attempts"])


@pytest.mark.unit
def test_checks_both_against_each_other_and_first_result(registered, tmp_path, monkeypatch):
    def shifted(name, project, output):
        folder, result = _synthetic(name, project, output)
        if name == "pipe":
            result["gross_m3"] += 0.000001 if output.name.endswith("1") else -0.000001
        else:
            result.update(coverage_pct=79.99999999, missing=[], issues=["근거 변경"])
        (folder / f"{name}.json").write_bytes(json.dumps(result).encode())
        return folder, result

    monkeypatch.setattr(reg, "_run", shifted)
    output = tmp_path / "결과"
    with pytest.raises(InputError):
        reg.check(registered, output)
    rows = json.loads((output / "check.json").read_bytes())["attempts"]
    assert rows[0]["state"] == "matched"
    assert rows[2]["state"] == "changed" and not rows[2]["differences"]
    assert rows[2]["repeat_differences"][0]["path"] == ["gross_m3"]
    assert {d["path"][0] for d in rows[1]["differences"]} == {"coverage_pct", "missing", "issues"}


@pytest.mark.unit
def test_tolerance_excludes_missing_values_status_and_reasons():
    assert not list(reg._changes(dict(q_m3=1), dict(q_m3=1.000001)))
    for key, a, b in [("q_m3", None, 0), ("q_m3", 0, False), ("q_m3", 1e9, 1e9 + .0001),
                      ("area_m2", 1, 1.0000001), ("status", "review", "calculated"),
                      ("issues", [dict(q_m3=1)], [dict(q_m3=1.0000001)])]:
        assert list(reg._changes({key: a}, {key: b}))


@pytest.mark.unit
def test_explicit_registration_version_only_for_check(registered, tmp_path, monkeypatch):
    before = {f: sha256(f) for f in (registered / "baseline").iterdir()}
    monkeypatch.setattr(reg, "__version__", "dev")
    monkeypatch.delenv("KPG_DESIGN_FROM_VERSION", raising=False)
    args = ["check", "--private", str(registered), "--output"]
    for bad in ([], ["--from-version", ""], ["--from-version", "dev"], ["--from-version", "other"]):
        assert reg.main([*args, str(tmp_path / "미실행"), *bad]) == 1
        assert not (tmp_path / "미실행").exists()
    monkeypatch.setenv("KPG_DESIGN_FROM_VERSION", __version__)
    assert reg.main([*args, str(tmp_path / "환경변수")]) == 0
    monkeypatch.setenv("KPG_DESIGN_FROM_VERSION", "other")
    assert reg.main([*args, str(tmp_path / "명시"), "--from-version", __version__]) == 0
    for output in ("환경변수", "명시"):
        report = json.loads((tmp_path / output / "check.json").read_bytes())
        assert report["passed"] and report["matched"] == 4
        assert report["from_version"] == __version__ and report["version"] == "dev"
        assert not any(row["differences"] for row in report["attempts"])
    assert {f: sha256(f) for f in (registered / "baseline").iterdir()} == before


@pytest.mark.unit
def test_cross_version_still_validates_live_version_and_contents(registered, tmp_path, monkeypatch):
    def modified(name, project, output):
        folder, result = _synthetic(name, project, output)
        if name == "pipe":
            result["version"] = __version__  # 현재 실행판이 아닌 등록판 번호를 재사용한 경우
        else:
            result["rows"][0]["reason"] = "다른 사유"
            result["coverage_pct"] -= .01
        (folder / f"{name}.json").write_bytes(json.dumps(result).encode())
        return folder, result

    monkeypatch.setattr(reg, "__version__", "dev")
    monkeypatch.setattr(reg, "_run", modified)
    output = tmp_path / "변경"
    with pytest.raises(InputError):
        reg.check(registered, output, from_version=__version__)
    report = json.loads((output / "check.json").read_bytes())
    assert [r["state"] for r in report["attempts"]] == ["failed", "changed"] * 2
    assert [d["path"] for d in report["attempts"][1]["differences"]] == [
        ["coverage_pct"], ["rows", 0, "reason"]]
    saved = dict(report=dict(version="old", inner=dict(version="old")), files={})
    actual = dict(report=dict(version="dev", inner=dict(version="dev")), files={})
    assert [d["path"] for d in reg._differences(saved, actual, cross_version=True)] == [("inner", "version")]


@pytest.mark.unit
def test_checks_version_in_both_baseline_reports(registered, tmp_path, monkeypatch):
    original = reg.base._read

    def mixed(private, name):
        digest, data = original(private, name)
        if name == reg._RESULTS:
            item = data["cases"]["coverage"]
            item["report"]["version"] = "dev"
            item["report_sha256"] = reg.base._digest(item["report"])
        return digest, data

    monkeypatch.setattr(reg, "__version__", "dev")
    monkeypatch.setattr(reg.base, "_read", mixed)
    with pytest.raises(InputError, match="판본"):
        reg.check(registered, tmp_path / "출력", case="pipe", from_version=__version__)
    assert not (tmp_path / "출력").exists()
