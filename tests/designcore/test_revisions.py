"""원본에서 재현·개선판을 나누고 다시 비교하는 명령행 시험."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from designcore.project import parse_project
from designcore.revisions import fingerprint, input_fingerprint, resolve, split
from kpg.__main__ import main
from kpg import design_task as task

DEMO = Path(__file__).resolve().parents[2] / "examples" / "design"


def load(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def job(tmp_path):
    return shutil.copytree(DEMO, tmp_path / "합성 원본") / "design-v2.json"


def test_pair_and_compare_cli(job, tmp_path):
    raw = {p: p.read_bytes() for p in job.parent.iterdir()}
    out = tmp_path / "시험 결과"
    assert main(["design-pair", "--project", str(job), "--output", str(out)]) == 0
    parent, = out.glob("design-pair-*")
    a, b = [parent / label / "result.json" for label in ("reproduction", "improvement")]
    left, right = load(a), load(b)
    change = load(parent / "comparison.json")
    assert change["quantity_complete"]
    assert left["input_sha256"] == right["input_sha256"] == change["input_sha256"]
    assert left["revision_sha256"] != right["revision_sha256"]
    assert left["project_sha256"] == right["project_sha256"] == task.sha256(job)
    assert left["project"]["revision"] == "R02-R"
    assert right["project"]["revision"] == "R02-I"
    assert left["project"]["quantity_policy"]["transition_mode"] == "existing_only"
    assert "accepted_transitions" not in left["project"]
    assert not left["suggestions"]
    assert len(left["rows"]) == 8 and len(right["rows"]) == 9
    assert right["rows"][1]["section"]["station_m"] == 10
    assert right["rows"][1]["section"]["station_id"].startswith("TR_")
    assert (parent / "comparison.xlsx").is_file()
    for path in (a, b):
        doc = load(path)
        digest = doc.pop("revision_sha256")
        assert digest == fingerprint(doc)
        table = load(path.with_name("table.json"))
        assert table["totals"] == doc["summaries"]
        assert table["rows"][1]["is_transition"] == (path == b)
        assert path.with_name("earthwork.xlsx").is_file()
    first = change["summaries"][0]
    assert first["delta_cut_m3"] == first["delta_fill_m3"] == -50
    assert first["delta_simple_difference_m3"] == 0
    assert first["after_compact_cut_m3"] == 45
    assert first["after_loose_cut_m3"] == 60
    assert first["after_bank_for_fill_m3"] == pytest.approx(50 / .9)
    assert change["intervals"][0]["after_count"] == 2
    assert change["intervals"][0]["delta_cut_m3"] == -50
    assert change["intervals"][2]["length_m"] == change["intervals"][2]["delta_cut_m3"] == 0
    assert {p: p.read_bytes() for p in job.parent.iterdir()} == raw
    # 결과만 옮겨도 변경 전후 비교의 형식과 값은 동일하다.
    original = job.parent.rename(tmp_path / "옮긴 원본")
    assert original.is_dir()
    assert main(["design-compare", "--before", str(a), "--after", str(b), "--output", str(out)]) == 0
    again, = out.glob("design-compare-*")
    assert (again / "comparison.json").read_bytes() == (parent / "comparison.json").read_bytes()
    assert (again / "comparison.xlsx").is_file()


def test_v1_same_input_without_accepted_points(job, tmp_path):
    legacy = job.with_name("design.json")
    old, value = task.run(legacy, tmp_path)
    first, change = task.pair(legacy, tmp_path)
    _, updated = task.run(job, tmp_path)
    assert value["input_sha256"] == change["input_sha256"] == updated["input_sha256"]
    assert value["project_sha256"] != updated["project_sha256"]
    assert not load(first / "reproduction/result.json")["suggestions"]
    assert len(load(first / "improvement/result.json")["suggestions"]) == 1
    assert all(item["delta_fill_m3"] == item["delta_cut_m3"] == 0 for item in change["summaries"])
    assert all(item["delta_bank_for_fill_m3"] is None for item in change["summaries"])
    assert all(item["before_C_status"] == item["after_L_status"] == "미검토" for item in change["summaries"])
    assert "순토량(환산계수 미적용)" in value["difference_basis"]
    assert load(old / "table.json")["totals"][0]["C"] is None


def test_compare_changes_in_policy_only(job, tmp_path):
    a, _ = task.run(job, tmp_path)
    data = load(job)
    data["quantity_policy"]["C"] = .8
    data["revision"] = "R03"
    save(job, data)
    b, _ = task.run(job, tmp_path)
    _, changes = task.compare_files(a / "result.json", b / "result.json", tmp_path)
    assert changes["summaries"][0]["delta_compact_cut_m3"] == -5
    assert changes["summaries"][0]["delta_cut_m3"] == 0
    assert changes["summaries"][0]["delta_loose_cut_m3"] == 0


def test_cannot_overwrite_reproduction_or_add_transition(job):
    initial = load(job)
    initial["revision"] = "가"*128
    snapshot = deepcopy(initial)
    before, after = split(initial)
    assert initial == snapshot
    assert before["revision"] != after["revision"]
    for p in (before, after):
        assert parse_project(json.dumps(p)) == p
    with pytest.raises(ValueError, match="재현판"):
        resolve(before, "warn_and_suggest")
    with pytest.raises(ValueError, match="전환점"):
        resolve(initial, "existing_only")
    initial["quantity_policy"]["transition_mode"] = "existing_only"
    with pytest.raises(ValueError, match="existing_only"):
        parse_project(json.dumps(initial))


def test_inputs_digest(job):
    data = load(job)
    data["sources"].append(dict(source_id="다른 입력", role="checkpoint", path="file.csv", sha256="c"*64))
    key = input_fingerprint(data)
    data["sources"].reverse()
    data["sources"][0]["path"] = "renamed.csv"
    data["quantity_policy"]["L"] = 1.4
    assert input_fingerprint(data) == key
    data["sources"][1]["vertical_datum"] = "변경한 기준면"
    assert input_fingerprint(data) != key
    del data["sources"][1]["sha256"]
    with pytest.raises(ValueError, match="지문"):
        input_fingerprint(data)


@pytest.mark.parametrize("change", ["same", "different", "tamper", "duplicate", "legacy"])
def test_compare_refuses_unrelated_results(job, tmp_path, change):
    folder, _ = task.pair(job, tmp_path)
    a, b = [folder / label / "result.json" for label in ("reproduction", "improvement")]
    if change == "same":
        b = a
    if change == "different":
        data = load(job)
        data["sources"][0].pop("sha256")
        file = job.with_name("fieldbook.csv")
        file.write_bytes(file.read_bytes().replace(b"101", b"102"))
        save(job, data)
        updated, _ = task.run(job, tmp_path)
        b = updated / "result.json"
    if change == "tamper":
        data = load(b)
        data["summaries"][0]["cut_m3"] = 111
        save(b, data)
    if change == "duplicate":
        b.write_bytes(b'{"rows":[],' + b.read_bytes()[1:])
    if change == "legacy":
        save(b, {"format": "KPG-design-result/1"})
    assert main(["design-compare", "--before", str(a), "--after", str(b), "--output", str(tmp_path)]) == 1
    assert not list(tmp_path.glob("design-compare-*"))


def test_invalid_selection_does_not_publish_first_revision(job, tmp_path):
    data = load(job)
    data["accepted_transitions"][0]["end_id"] = "S1"
    save(job, data)
    out = tmp_path / "결과"
    with pytest.raises(ValueError, match="후보"):
        task.pair(job, out)
    assert not list(out.iterdir())


def test_v1_scenario_roundtrip_and_cli(job, tmp_path, capsys):
    legacy = job.with_name("design.json")
    data = load(legacy)
    data.update(base_revision="기준-01", scenario_role="reproduction", change_note="원본 수량 확인",
                quantity_policy={"C": None, "L": None})
    save(legacy, data)
    before = legacy.read_bytes()
    assert main(["design-run", "--project", str(legacy), "--output", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "C 미검토 / L 미검토" in output
    assert "순토량(환산계수 미적용)" in output and "잔토량" not in output
    first, = tmp_path.glob("design-run-*/result.json")
    saved = load(first)
    assert saved["base_revision"] == "기준-01"
    assert saved["project"]["revision_kind"] == "reproduction"
    assert saved["project"]["quantity_policy"]["transition_mode"] == "existing_only"
    assert not saved["suggestions"]
    assert ["설계", "변경 메모", "원본 수량 확인"] in load(first.with_name("table.json"))["records"]
    with pytest.raises(ValueError, match="재현판"):
        task.run(legacy, tmp_path, "warn_and_suggest")
    assert legacy.read_bytes() == before

    data.update(scenario_role="alternative", revision="대안-02", change_note="환산계수 검토",
                quantity_policy={"C": .9, "L": 1.2})
    save(legacy, data)
    other, after = task.run(legacy, tmp_path)
    assert after["project"]["revision_kind"] == "improvement"
    assert after["summaries"][1]["compact_cut_m3"] == 72
    assert after["summaries"][1]["loose_cut_m3"] == 96
    assert after["summaries"][1]["simple_difference_m3"] == 80
    assert main(["design-compare", "--before", str(first), "--after", str(other / "result.json"),
                 "--output", str(tmp_path)]) == 0
    assert "순토량(환산계수 미적용)" in capsys.readouterr().out
    result = load(next(tmp_path.glob("design-compare-*/comparison.json")))
    assert result["before_base_revision"] == result["after_base_revision"] == "기준-01"
    assert result["before_change_note"] == "원본 수량 확인"
    assert result["after_change_note"] == "환산계수 검토"
    assert result["summaries"][1]["delta_simple_difference_m3"] == 0
    assert main(["design-pair", "--project", str(legacy), "--output", str(tmp_path)]) == 0
    assert "순토량(환산계수 미적용)" in capsys.readouterr().out
    pair = load(next(tmp_path.glob("design-pair-*/comparison.json")))
    assert pair["before_scenario_role"] == "reproduction" and pair["after_scenario_role"] == "alternative"
    assert pair["before_change_note"] is None and pair["after_change_note"] == "환산계수 검토"
