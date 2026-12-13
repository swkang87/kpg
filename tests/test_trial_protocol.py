"""50-2~6. 합성 원표, 비공개 인계, 공종별 분모와 최초판 보존."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import ezdxf
from openpyxl import load_workbook
import pytest

from kpg import design_site, trial_compare as compare, trial_protocol as trial, trial_register as register
from kpg.report import sha256
from kpg.trial_handoff import handoff

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1]/"examples/design"


def _read(p):
    return json.loads(p.read_bytes())


def _write(p, value):
    p.write_text(json.dumps(value), encoding="utf-8")
    return p


@pytest.fixture
def office(tmp_path):
    root = tmp_path/"합성 대조"
    shutil.copytree(EXAMPLE, root)
    reg = tmp_path/"보관 전용.sqlite"
    register.initialize(reg, _read(root/"trial_registry.json"))
    plan = root/"trial_protocol.json"
    first = design_site.run(root/"trial_site.json", root)[0]/"site.json"
    return reg, plan, first


def test_first_open_adjustment_and_correction(office):
    reg, plan, first = office
    root = plan.parent
    key = trial.freeze(reg, plan)["stream"]
    with pytest.raises(ValueError, match="최초판"):
        trial.unseal(reg, key, root)
    original = trial.submit(reg, key, first, root/"trial_time.json")
    assert original["data"]["minutes"]["KPG"] == {"elapsed_min": 20, "active_min": 20}
    assert original["data"]["edition"] == "최초판"
    second = design_site.run(root/"trial_site.json", root)[0]/"site.json"
    duplicate = trial.submit(reg, key, second)
    assert duplicate["data"]["edition"] == "재제출"
    assert duplicate["data"]["content"] == original["data"]["content"]
    with pytest.raises(ValueError, match="최초판"):
        trial.unseal(reg, key, root, submission=2)
    folder, result = trial.unseal(reg, key, root)
    assert result["classification"] == "합성" and not result["field_approved"]
    assert "독립성 미확인" in result["holds"]
    assert any("원본 유효면 미확인" in m for m in result["holds"])
    assert [s["target_m3"] for s in result["summaries"]] == [870, 0, 0, 750]
    assert [s["compared"] for s in result["summaries"]] == [820, 820, 750, 750]
    assert [s["volume_rate"] for s in result["summaries"]] == [1, None, None, 1]
    assert not any(s["delta_m3"] for s in result["summaries"])
    book = load_workbook(folder/"comparison.xlsx")
    assert book.active["H4"].value == 870 and book.active["K5"].value is None
    book.close()
    exclude = _write(root/"exclude.json", dict(exclude=[dict(
        line="북측", item="cut", interval=1, reason="개봉 뒤 조정")]))
    changed = trial.unseal(reg, key, root, adjustments=exclude)[1]
    assert changed["classification"] == "조정용"
    assert changed["summaries"][0]["excluded_m3"] == 150
    assert changed["summaries"][0]["compared"] == 680
    data = _read(second)
    data["review_notice"] = "재검토 사유가 추가됨"
    correction = trial.submit(reg, key, _write(root/"revised.json", data))
    assert correction["data"]["edition"] == "정정판"
    assert trial.unseal(reg, key, root, submission=3)[1]["classification"] == "조정용"
    assert trial.unseal(reg, key, root)[1] == result
    with pytest.raises(ValueError, match="기존 단지"):
        trial.review_site(reg, key, "검토자", "합성 제외")


@pytest.mark.parametrize("what", ["input", "first", "reference"])
def test_locked_bytes(office, what):
    reg, plan, first = office
    key = trial.freeze(reg, plan)["stream"]
    trial.submit(reg, key, first)
    path = {"input": plan.parent/"trial_points.csv", "first": first,
            "reference": plan.parent/"trial_reference.csv"}[what]
    path.write_bytes(path.read_bytes()+b"\n")
    with pytest.raises(ValueError, match="바뀌"):
        trial.unseal(reg, key, plan.parent)
    with register.transaction(reg) as book:
        assert [e["action"] for e in book.records(key)] == ["freeze", "submit"]


def test_eligibility_prerequisite_and_prior_exposure(office):
    reg, plan, first = office
    clean = dict(_read(plan), mode="independent", adjusted=False, exposed=False)
    with pytest.raises(ValueError, match="단지 재현"):
        trial.freeze(reg, _write(plan, clean))
    key = trial.freeze(reg, _write(plan, dict(clean, mode="reproduction")))["stream"]
    trial.submit(reg, key, first)
    trial.unseal(reg, key, plan.parent)
    trial.review_site(reg, key, "검토 담당", "전 구간 해석해 대조")
    reused = trial.freeze(reg, _write(plan, dict(clean, field_id="개명")))
    assert reused["data"]["mode"] == "adjusted"
    with pytest.raises(ValueError, match="입력"):
        trial.submit(reg, key, _write(plan.parent/"bad.json", dict(_read(first), source_sha256={})))


def _score(lengths, reference, amounts, change=None):
    scope = [dict(station_m=0, face="single", extent=None)]
    rows = []
    for length, ref, value in zip(lengths, reference, amounts, strict=True):
        end = scope[-1]["station_m"] + length
        scope.append(dict(station_m=end, face="single", extent=length))
        for item in compare.ITEMS:
            rows.append(dict(alignment_id="R", item=item, station_m=end, face="single",
                             reference_volume_m3=ref, kpg_volume_m3=value,
                             delta_volume_m3=None if ref is None or value is None else value-ref))
    bound = dict(volume_rate=.95, max_abs_m3=6)
    plan = dict(kind="road", scope={"R": scope}, limits=dict(extent_rate=.95, cut=bound, fill=bound))
    frozen = deepcopy(plan)
    scored = compare.score(plan, rows, change)[0][0]
    assert plan == frozen
    return scored


def test_signed_differences_and_volume_denominator():
    result = _score([50]*2, [75]*2, [80, 70])
    assert result["delta_m3"] == 0 and result["absolute_m3"] == 10
    assert result["status"] == "수치 충족"
    result = _score([95, 5], [90, 60], [90, None])
    assert (result["extent_rate"], result["volume_rate"], result["excluded_m3"]) == (.95, .6, 60)
    assert result["reasons"] == "원표 수량 비교율 미달"
    result = _score([100], [0], [7])
    assert result["volume_rate"] is None and result["reasons"] == "구간 절대차 초과"
    result = _score([100], [None], [0])
    assert result["target_m3"] is None and "누락" in result["reasons"]


def test_adjustments_cannot_shrink_target():
    args = [10]*10, [15]*10, [15]*4+[None, 20]+[15]*4
    first = _score(*args)
    second = _score(*args, change={("R", 6, "cut"): "추가 제외"})
    assert (first["compared"], first["reference_m3"], first["kpg_m3"], first["absolute_m3"]) == (90, 135, 140, 5)
    assert (second["compared"], second["reference_m3"], second["kpg_m3"], second["absolute_m3"]) == (80, 120, 120, 0)
    assert first["target_m3"] == second["target_m3"] == 150
    assert first["status"] == second["status"] == "보류"


def test_handoff_no_answers(tmp_path):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.layers.new("P").freeze()
    m = doc.modelspace()
    line = m.add_line((0, 0), (10, 0))
    m.add_line((0, 2), (10, 2), dxfattribs={"layer": "P"})
    doc.layout().add_text("ANSWER")
    src = tmp_path/"원도.dxf"
    doc.saveas(src)
    rules = dict(source_sha256=sha256(src), operator="입력자", reviewer="보관자", existing=[line.dxf.handle], exclude={})
    path = tmp_path/"rules.json"
    out, result = handoff(src, _write(path, rules), tmp_path)
    assert result["ready"] and sum(r["count"] for r in result["removed"]) == 2
    copy = ezdxf.readfile(out/"input/existing.dxf")
    assert [e.dxftype() for e in copy.modelspace()] == ["LINE"]
    assert not list(copy.layout()) and "P" not in copy.layers
    assert "ANSWER" not in (out/"input/existing.dxf").read_text()
    doc.blocks.new("HIDDEN").add_text("ANOTHER")
    m.add_blockref("HIDDEN", (1, 1))
    doc.saveas(src)
    with pytest.raises(ValueError, match="원도 지문"):
        handoff(src, path, tmp_path)
    rules["source_sha256"] = sha256(src)
    out, result = handoff(src, _write(path, rules), tmp_path)
    assert not result["ready"] and result["unresolved"] and not (out/"input").exists()
    with pytest.raises(ValueError, match="검토자"):
        handoff(src, _write(path, dict(rules, reviewer="입력자")), tmp_path)
