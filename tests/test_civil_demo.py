"""합성 예제의 이전 결과 참조, 검토 후 도면 작성, 일괄 재개와 납품까지 검사한다."""
from pathlib import Path
from zipfile import ZipFile

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("scipy")
pytest.importorskip("openpyxl")

from conftest import csv_rows
from examples.civil_demo import DATUM, generate
from kpg import batch, delivery
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from kpg.road_features import open_result, rebuild


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    base = tmp_path_factory.mktemp("도로 검토")
    data = generate(base/"자료")
    plan = batch.load_plan(data/"도로 대기열.yaml")
    output = batch.run_batch(plan, base/"결과")
    record = batch.read_batch(output)
    assert record["status"] == "completed", record["items"]
    return data, output, [Path(item["result"]) for item in record["items"]]


def test_civil_reuse_and_missing_data(demo):
    data, output, folders = demo
    cad, features, sheets, existing, design, quantity = folders
    with pytest.raises(ValueError, match="빈 폴더"):
        generate(data)
    rows = csv_rows(cad/"section_summary.csv")
    assert len(rows) == 13
    assert all(int(row["filled_bins"]) <= int(row["total_bins"]) == 200 for row in rows)
    assert sum(float(row["coverage"]) < 1 for row in rows) == 1
    assert verify_result(cad)["summary"]["vertical_reference"] == DATUM
    assert verify_result(sheets)["summary"]["features"] == 0
    # 메모가 추가돼도 봉인한 입력과 산출물이 같으면 계산 결과를 재사용한다.
    (existing/"현장 메모.txt").write_text("참고", encoding="utf-8")
    plan = batch.load_plan(data/"도로 대기열.yaml")
    resumed = batch.run_batch(plan, output.parent, resume=output)
    assert all(v["status"] == "reused" for v in batch.read_batch(resumed)["items"])
    stats = verify_result(quantity)["summary"]
    assert stats["axis"] == "y" and stats["common_area"] == pytest.approx(1200)
    assert stats["tin_net"] == pytest.approx(197.7, abs=.001)
    assert stats["grid_net"] == pytest.approx(196.8, abs=.001)
    assert stats["section_net"] == pytest.approx(197.7, abs=.001)
    with pytest.raises(InputError, match="승인"):
        delivery.plan([features], include_data=True)


def test_civil_approval_and_delivery(demo, tmp_path):
    data, _, (cad, features, _, _, _, quantity) = demo
    session = open_result(features)
    chosen = {p["id"]: {"decision": "approve"} for p in session.rows if p["kind"] == "ditch"}
    reviewed = rebuild(session, tmp_path, chosen)
    form = execute("civil-sheets", tmp_path, inputs=dict(source=cad, features=reviewed,
                   template=data/"서식.json", design=data/"계획고.csv"), options={})
    result = verify_result(form)["summary"]
    assert result["features"] == 25 and result["datum"] == DATUM
    assert (result["plan_pages"], result["profile_pages"], result["section_pages"]) == (1, 1, 5)
    archive = delivery.create([reviewed, form, quantity], tmp_path)
    with ZipFile(archive) as packed:
        names = {name.split("/")[-1] for name in packed.namelist()}
        assert {"civil_sheets.dxf", "plan_world.dxf", "civil_sheets.pdf", "origins.csv", "features.csv", "plan_001.png",
                "sections_005.png", "volumes.xlsx", "feature_approved.csv"} <= names
        assert not names.intersection({"task.json", "feature_review.csv", "feature_candidates.dxf",
                                       "template.json", "settings.json", "feature_summary.csv"})
    assert delivery.verify(archive)["count"] == 24
