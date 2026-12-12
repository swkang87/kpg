"""모두 임시 폴더 안에서 새로 만든 합성 자료만 사용한다."""
import json

import pytest
from openpyxl import Workbook

from kpg import preflight_baseline as base
from kpg.config import InputError

pytestmark = pytest.mark.unit


def setup_inputs(tmp_path):
    private = tmp_path / "검수 설정"
    private.mkdir()
    originals = []
    for i in range(1, 11):
        source = private / f"합성 원표 {i}.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "검산"
        sheet.append(["거리", "면적", "수량"])
        sheet.append([0, i, 0])
        sheet.append([2, i + 1, 2 * i + 1])
        sheet.append([None, None, 2 * i + 1])
        book.save(source)
        originals.append(source)
        item = dict(work_item="cut", material_class="soil", area="B", volume="C",
                    digits=2, unit="m3", total="C4", total_digits=2)
        block = dict(sheet="검산", first=2, last=3, distance="A", stations=[0, 2],
                     faces=["single", "single"], items=[item], blank_input_zero=False)
        config = dict(format="KPG-preflight/1", source=source.name, blocks=[block])
        (private / f"{i:02d}.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    reference = tmp_path / "기존 검산표"
    reference.write_text("과거 기준", encoding="utf-8")
    return private, originals, reference


def test_registration_exclusive_and_relocated_bytes(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    base.freeze(private, originals, [reference])
    with pytest.raises(InputError, match="이미"):
        base.freeze(private, originals, [reference])
    copy = private / "이동 사본.xlsx"
    copy.write_bytes(originals[0].read_bytes())
    config = private / "01.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["source"] = copy.name
    config.write_text(json.dumps(dict(data, source_sha256="a" * 64)), encoding="utf-8")
    with pytest.raises(InputError, match="입력 지문"):
        base.register(private)
    config.write_text(json.dumps(data), encoding="utf-8")
    expected = base.register(private)
    with pytest.raises(InputError, match="이미"):
        base.register(private)
    assert base.verify(private) == expected
    copy.write_bytes(b"wrong")
    with pytest.raises(InputError, match="원표"):
        base.verify(private)


def test_does_not_register_incomplete_project_set(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    base.freeze(private, originals, [reference])
    last = private / "10.json"
    last.unlink()
    with pytest.raises(InputError):
        base.register(private)
    last.write_bytes((private / "01.json").read_bytes())
    with pytest.raises(InputError, match="중복"):
        base.register(private)
    assert not (tmp_path / "baseline/projects.json").exists()


def test_source_settings_cad_and_baseline_changes(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    config = private / "05.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    sketch = tmp_path / "선.dxf"
    sketch.write_bytes(b"synthetic")
    data["cad"] = [{"source": str(sketch)}]
    data["frozen"] = "../변환 기준"
    folder = tmp_path / "변환 기준"
    folder.mkdir()
    xlsx = folder / "converted.xlsx"
    meta = folder / "meta.json"
    xlsx.write_bytes(b"synthetic")
    config.write_text(json.dumps(data), encoding="utf-8")
    base.freeze(private, originals, [reference])
    with pytest.raises(InputError):
        base.register(private)
    meta.write_bytes(b"{}")
    expected = base.register(private)
    for path in (originals[1], reference, config, sketch, xlsx, meta):
        raw = path.read_bytes()
        path.write_bytes(raw + b" ")
        with pytest.raises(InputError):
            base.verify(private)
        path.write_bytes(raw)
        assert base.verify(private) == expected
    baseline = tmp_path / "baseline"
    for path in baseline.iterdir():
        raw = path.read_bytes()
        path.chmod(0o600)
        path.write_bytes(raw + b" ")
        with pytest.raises(InputError):
            base.verify(private)
        path.write_bytes(raw)
        assert base.verify(private) == expected
    reference.unlink()
    with pytest.raises(InputError):
        base.verify(private)


def test_only_conversion_binary_fingerprint_may_change():
    project = dict(source=dict(sha256="original"))
    source = dict(source_sha256="original", xlsx_sha256="a", converter_version="1")
    report = dict(source=source, issues=[dict(code="Q", detail="자료 필요")], rows=[None, 0])
    fixed = base._fingerprint(report, project)[0]
    source2 = dict(source, xlsx_sha256="b")
    assert base._fingerprint(dict(report, source=source2), project)[0] == fixed
    assert source["xlsx_sha256"] == "a"
    for edit, why in [({"issues": []}, "보류 사유"), ({"rows": [0, 0]}, "결과"),
                      ({"source": dict(source, converter_version="2")}, "결과")]:
        updated = base._fingerprint(dict(report, **edit), project)[0]
        with pytest.raises(InputError, match=why):
            base._compare([fixed], [updated], "대조", [1])
    with pytest.raises(InputError, match="지문"):
        base._fingerprint(dict(report, source=dict(source, source_sha256="other")), project)


def test_real_synthetic_runs(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    base.freeze(private, originals, [reference])
    base.register(private)
    with pytest.raises(InputError, match="results"):
        base.rerun(private)
    digest = base.rerun(private, record=True)
    stored, results = base._read(private, "results")
    assert stored == digest
    assert len(results["reports"]) == 10
    assert all(len(item["report"]["rows"]) == 2 for item in results["reports"])
    assert all(item["report"]["issues"] for item in results["reports"])
    assert [len(replay) for replay in results["converted_sha256"]] == [10, 10]
    assert not list(tmp_path.glob("check-*"))
    with pytest.raises(InputError, match="이미"):
        base.rerun(private, record=True)
    base.rerun(private, number=8)
    path = tmp_path / "baseline/results.json"
    path.chmod(0o600)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(InputError, match="지문"):
        base.rerun(private, number=8)


def test_cli_refuses_replacement_and_checks_before_registration(tmp_path):
    private, originals, reference = setup_inputs(tmp_path)
    location = ["--private", str(private)]
    freeze = ["freeze", *location, "--original", *map(str, originals), "--reference", str(reference)]
    assert base.main(freeze) == 0
    assert base.main(freeze) == 1
    previous = reference.read_bytes()
    reference.write_bytes(b"changed")
    assert base.main(["register", *location]) == 1
    reference.write_bytes(previous)
    assert base.main(["register", *location]) == 0
    assert base.main(["verify", *location]) == 0
    assert base.main(["check", *location]) == 1
