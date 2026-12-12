"""명령행과 화면에서 실습용 지형과 결과 사본을 다시 열어 검증한다."""
import json

import pytest

pytest.importorskip("rasterio")
pytest.importorskip("openpyxl")

from test_surface_model import raster, ROW, AREA
from kpg.__main__ import main
from kpg import delivery, evidence
from kpg.field_tasks import execute
from kpg.config import InputError


def test_plan_apply_resume_and_delivery(tmp_path):
    original = raster(tmp_path / "기존.tif")
    target = raster(tmp_path / "계획.tif")
    plan = tmp_path / "실습.json"
    plan.write_text(json.dumps(dict(edits=[dict(kind="offset", vertices=AREA, value=.5)],
                                    step=.5, section=ROW, datum="연습")), encoding="utf-8")
    assert main(["surface-edit", "--source", str(original), "--plan", str(plan),
                 "--reference", str(target), "--output", str(tmp_path)]) == 0
    result, = tmp_path.glob("surface-edit-*")
    stats = evidence.verify_result(result)["summary"]
    assert stats["changed_cells"] == 30 and stats["samples"] == 11
    assert len(delivery.plan([result])) == 7
    assert delivery.verify(delivery.create([result], tmp_path, include_data=True))["count"] == 9
    inputs = dict(source=original, reference=target, plan=result / "surface.json")
    other = execute("surface-edit", tmp_path, inputs=inputs, options={"step": .25})
    assert evidence.verify_result(other)["summary"]["samples"] == 21
    assert (result / "edited.tif").read_bytes() == (other / "edited.tif").read_bytes()
    with pytest.raises(InputError):
        execute("surface-edit", tmp_path, inputs=dict(inputs, reference=None), options={})
    assert len(list(tmp_path.glob("surface-edit-*"))) == 2
