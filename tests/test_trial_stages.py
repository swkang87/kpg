"""52-4. 사전 조건과 설계 선정의 시간 순서, 재계산, 변경 이력."""
from pathlib import Path

import pytest

from kpg import trial_stages as stage, trial_protocol as protocol, trial_register as register
from kpg.design_task import _save
from kpg.evidence import read_record
from kpg.trial_road_example import make, rehearse

pytestmark = pytest.mark.unit


def test_full_road(tmp_path):
    folder, data = rehearse(tmp_path)
    summary = read_record(folder.parents[1]/"summary.json")
    assert summary["width"]["plan_m2"] == 600 and summary["width"]["added_m2"] == 300
    assert [r["action"] for r in summary["events"]] == [
        "prepare", "candidate", "candidate", "freeze", "recalculated", "submit", "open"]
    options = data["choice"]["options"]
    assert [o["selected"] for o in options] == [False, True] and options[0]["inputs"] != options[1]["inputs"]
    removal = data["summaries"][-1]
    assert removal["reference_m3"] == 6 and removal["kpg_m3"] == 6.3
    assert removal["status"] == "보류" and removal["reasons"] == "총량 차율 초과"
    assert not data["field_approved"] and data["minutes"]


@pytest.fixture
def locked(tmp_path):
    db, project, worker = make(tmp_path)
    key = stage.prepare(db, project)["stream"]
    c = stage.candidate(db, key, worker/"A.json", worker)
    f = stage.lock(db, key, c["number"], "검토판", worker)
    return db, key, project, worker, c, f["data"]["files"]["result"]["path"]


@pytest.mark.parametrize("change", ["terrain", "templates_file", "standards_file", "settings", "existing", "delivery"])
def test_upstream_change_blocks_submission(locked, change):
    db, key, project, worker, candidate, result = locked
    with register.transaction(db) as book:
        s = stage.initial(book, key, sealed=True)
    file = Path(s["delivery"])/"existing.dxf" if change == "delivery" else Path(s["files"][change]["path"])
    file.write_bytes(file.read_bytes()+b" ")
    with pytest.raises(ValueError, match="바뀌|지문"):
        protocol.submit(db, key, result)
    assert stage.describe(db, key)[-1]["action"] == "recalculated"


def test_no_replacement_and_new_adjustment(locked):
    db, key, project, worker, c, result = locked
    with pytest.raises(ValueError, match="2단계"):
        protocol.submit(db, key, c["data"]["files"]["result"]["path"])
    protocol.submit(db, key, result)
    cfg = read_record(project)
    cfg["plan"]["limits"]["removal"]["max_total_rate"] = .5
    _save(project, cfg)
    with pytest.raises(ValueError, match="이미"):
        stage.prepare(db, project)
    with pytest.raises(ValueError, match="2단계"):
        stage.candidate(db, key, worker/"B.json", worker)
    opened = protocol.unseal(db, key, db.parent)[1]
    assert opened["limits"]["removal"]["max_total_rate"] == .02
    amended = stage.prepare(db, project, key, "담당자 기준 변경")["stream"]
    b = stage.candidate(db, amended, worker/"B.json", worker)
    again = stage.lock(db, amended, b["number"], "두께", worker)
    protocol.submit(db, amended, again["data"]["files"]["result"]["path"])
    other = protocol.unseal(db, amended, db.parent)[1]
    assert other["classification"] == "조정용" and other["limits"]["removal"]["max_total_rate"] == .5
    assert protocol.unseal(db, key, db.parent)[1] == opened


def test_order_by_number_and_cross_trial_choice(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from itertools import count
    day = count(23, -1)

    class Clock:
        @staticmethod
        def now(zone):
            return datetime(2026, 1, next(day), tzinfo=timezone.utc)

    monkeypatch.setattr(register, "datetime", Clock)
    db, project, worker = make(tmp_path)
    key = stage.prepare(db, project)["stream"]
    c = stage.candidate(db, key, worker/"A.json", worker)
    second = stage.prepare(db, project, key, "조정")["stream"]
    with pytest.raises(ValueError, match="전체 순번"):
        stage.lock(db, second, c["number"], "다른 판", worker)
    new = stage.lock(db, key, c["number"], "선정", worker)
    event = protocol.submit(db, key, new["data"]["files"]["result"]["path"])
    assert c["number"] < new["number"] < event["number"]
    assert c["received"] > new["received"] > event["received"]


def test_extra_reference_blocks_even_before_calculation(tmp_path):
    db, project, worker = make(tmp_path)
    path = next(worker.glob("delivery-*"))
    (path/"answer.csv").write_text("extra")
    with pytest.raises(ValueError, match="현황"):
        stage.prepare(db, project)
    (path/"answer.csv").unlink()
    key = stage.prepare(db, project)["stream"]
    design = read_record(worker/"B.json")
    design["templates"]["B"]["pavement_m"] += .1
    _save(worker/"B.json", design)
    with pytest.raises(ValueError, match="포장"):
        stage.candidate(db, key, worker/"B.json", worker)
