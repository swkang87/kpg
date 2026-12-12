"""회귀 종료 판정용 합성 시험. 실제 Windows 배포판 실기는 별도로 수행한다."""
import hashlib
import json
import shutil

import pytest

from kpg import __version__, preflight, preflight_baseline as base, preflight_gate as gate
from kpg.config import InputError
from test_preflight_baseline import setup_inputs


pytestmark = pytest.mark.unit


def register(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    base.freeze(private, originals, [reference])
    base.register(private)
    base.rerun(private, record=True)
    return private


def replace(path, data):
    raw = json.dumps(data, ensure_ascii=False).encode()
    path.chmod(0o600)
    path.write_bytes(raw)
    checksum = path.with_suffix(".sha256")
    checksum.chmod(0o600)
    checksum.write_bytes((hashlib.sha256(raw).hexdigest() + "\n").encode())


def test_only_known_cubic_metres_use_absolute_tolerance():
    def value(x):
        return dict(rows=[dict(unit="m3", expected=x, distance_replay_expected=x)],
                    totals=[dict(unit="m3", stored=x, diff=x)],
                    cad=[dict(delta_m3=x, impacts=[dict(before=x, after=x, delta=x)])])

    gate._same(value(1), value(1.000001), "경계")
    gate._same(value(1), value(0.999999), "경계")
    for start, end in [(1, 1.0000011), (1e9, 1e9 + 0.00001), (0, None), (0, False)]:
        with pytest.raises(InputError):
            gate._same(value(start), value(end), "차이")
    for key in ("area_value", "station_m", "distance_m"):
        def row(x):
            return {"rows": [{"unit": "m3", key: x}]}

        with pytest.raises(InputError):
            gate._same(row(0), row(1e-9), "기타 항목")
    with pytest.raises(InputError):
        gate._same({"rows": [dict(unit="m2", stored=1)]},
                   {"rows": [dict(unit="m2", stored=1.0000001)]}, "면적")
    for change in (["가"], ["나", "가"], ["가", "다"], ["가", "나 "]):
        with pytest.raises(InputError, match="보류 사유"):
            gate._same({"issues": ["가", "나"]}, {"issues": change}, "사유")


def test_gate_refuses_missing_private_and_wrong_runtime(tmp_path, monkeypatch):
    monkeypatch.delenv("KPG_PREFLIGHT_PRIVATE", raising=False)
    assert gate.main(["finish", "--development", "a", "--windows", "b"]) == 1
    out = tmp_path / "out"
    assert gate.main(["collect", "--output", str(out)]) == 1
    assert gate.main(["collect", "--private", str(tmp_path), "--output", str(out)]) == 1
    assert not out.exists()
    assert gate._runtime()["kind"] == "development"
    with pytest.raises(InputError, match="실행 환경"):
        gate.collect(tmp_path, out, target="windows")


def test_synthetic_execution_records_and_missing_results(tmp_path, monkeypatch):
    private = register(tmp_path)
    dev, win = tmp_path / "개발", tmp_path / "모의실행"
    run = gate.collect(private, dev, target="development")
    assert run["runtime"]["kind"] == "development"
    assert len(run["attempts"]) == 20 and run["skipped"] == run["failed"] == 0
    with pytest.raises(InputError, match="새 출력"):
        gate.collect(private, dev)
    with pytest.raises(InputError, match="별도"):
        gate.finish(private, dev, dev)
    with pytest.raises(InputError, match="기록"):
        gate.finish(private, dev, win)
    shutil.copytree(dev, win)
    with pytest.raises(InputError, match="실행 환경"):
        gate.finish(private, dev, win)
    shutil.rmtree(win)

    # 별도 임시 폴더에서 운영체제 판별만 대체해 결과 대조 성공 경로를 검증한다.
    runtime = dict(gate._runtime(), kind="windows", os="nt", platform="win32",
                   launcher_sha256="f" * 64, executable_sha256="a" * 64)
    with monkeypatch.context() as context:
        context.setattr(gate, "_runtime", lambda: runtime)
        gate.collect(private, win, target="windows")
    assert gate.finish(private, dev, win) == base._read(private, "results")[0]

    record = dev / "run.json"
    for edit in ({"skipped": 1}, {"completed": 19}, {"failed": 1},
                 {"attempts": run["attempts"][:-1]}, {"baseline_sha256": "e" * 64}):
        replace(record, dict(run, **edit))
        with pytest.raises(InputError):
            gate.finish(private, dev, win)
    replace(record, run)
    record.write_bytes(record.read_bytes() + b" ")
    with pytest.raises(InputError, match="지문"):
        gate.finish(private, dev, win)
    replace(record, run)
    folder = next((dev / "2/10").iterdir())
    workbook = folder / "report.xlsx"
    workbook.write_bytes(workbook.read_bytes() + b"invalid")
    with pytest.raises(InputError, match="지문"):
        gate.finish(private, dev, win)
    workbook.unlink()
    with pytest.raises(InputError, match="누락"):
        gate.finish(private, dev, win)
    shutil.rmtree(dev / "2/10")
    with pytest.raises(InputError, match="열 건"):
        gate.finish(private, dev, win)


def test_explicit_old_version_only_and_private_baseline_immutable(tmp_path, monkeypatch):
    old = "0.0.1"
    with monkeypatch.context() as previous:
        previous.setattr(preflight, "__version__", old)
        previous.setattr(base, "__version__", old)
        private = register(tmp_path)
    latest = tmp_path / "개발"
    baseline_id = base._read(private, "results")[0]
    with pytest.raises(InputError, match="결과"):
        base.rerun(private, number=1)
    with pytest.raises(InputError, match="버전"):
        base.rerun(private, number=1, from_version="0.0.2")
    with pytest.raises(InputError, match="등록"):
        base.rerun(private, record=True, from_version=old)
    with pytest.raises(InputError, match="버전"):
        gate.collect(private, latest)
    assert not latest.exists()
    assert base.main(["check", "--private", str(private), "--from-version", old]) == 0
    run = gate.collect(private, latest, from_version=old)
    assert run["from_version"] == old and run["runtime"]["version"] == __version__
    assert run["baseline_sha256"] == base._read(private, "results")[0] == baseline_id
    monkeypatch.setattr(preflight, "_summary", lambda report: "다른 산출 결과")
    with pytest.raises(InputError, match="검수 결과"):
        base.rerun(private, number=1, from_version=old)
    failed = tmp_path / "중단"
    with pytest.raises(InputError, match="검수 결과"):
        gate.collect(private, failed, from_version=old)
    assert not failed.exists()


def test_transfer_revision_and_damaged_fingerprints(tmp_path):
    private = register(tmp_path)
    old = base._read(private, "results")[0]
    folder = tmp_path / "이동용"
    assert gate.transfer(private, folder) == old
    target = folder / "private"
    with pytest.raises(InputError, match="새 출력"):
        gate.transfer(private, folder)
    with pytest.raises(InputError, match="새 출력"):
        gate.transfer(private, private / "결과")
    with pytest.raises(InputError, match="사유"):
        gate.revise(private, tmp_path / "새판", " ", "검토자")
    with pytest.raises(InputError, match="검토자"):
        gate.revise(private, tmp_path / "새판", "변경", "")
    revised = tmp_path / "새 기준"
    digest = gate.revise(private, revised, "합성 검증", "시험자")
    assert digest != old and base._read(private, "results")[0] == old
    assert base._read(revised / "private", "results")[1]["revision"] == dict(
        previous=old, reason="합성 검증", reviewer="시험자")
    with pytest.raises(InputError, match="새 출력"):
        gate.revise(private, revised, "다시 등록", "시험자")

    # 원본 경로를 물리적으로 옮겨도 별도 이동 사본만으로 실행할 수 있어야 한다.
    private.rename(tmp_path / "자리 이동")
    assert gate.collect(target, tmp_path / "개발")["baseline_sha256"] == old
    file = next((folder / "payload").iterdir())
    file.write_bytes(file.read_bytes() + b" ")
    with pytest.raises(InputError, match="지문"):
        gate.collect(target, tmp_path / "손상")
    file.write_bytes(file.read_bytes()[:-1])
    criterion = folder / "baseline/results.json"
    criterion.chmod(0o600)
    criterion.write_bytes(criterion.read_bytes() + b" ")
    with pytest.raises(InputError, match="지문"):
        gate.collect(target, tmp_path / "손상")
