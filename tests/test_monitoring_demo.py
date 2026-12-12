"""17~24차 실습을 다른 한글 경로로 옮겨 실행·재개·납품까지 확인한다."""
import shutil

import pytest
pytest.importorskip("rasterio")
pytest.importorskip("scipy")
pytest.importorskip("openpyxl")

from examples.monitoring_demo import generate
from kpg import batch, delivery, evidence
from kpg.__main__ import main


def test_practice_and_reuse(tmp_path):
    scene = generate(tmp_path / "생성")
    moved = tmp_path / "이동 실습"
    scene.rename(moved)
    plan = batch.load_plan(moved/"시기별 점검.yaml")
    out = tmp_path/"결과"
    first = batch.run_batch(plan, out)
    data = batch.read_batch(first)
    assert data["status"] == "completed", [item["error"] for item in data["items"]]
    folders = [item["result"] for item in data["items"]]
    photos, cameras, points, tin, land, change = [evidence.verify_result(f)["summary"] for f in folders]
    assert photos["photos"] == 6 and photos["duplicates"] > 0
    assert cameras["observations"] == 52 and cameras["aligned"] == 8
    assert 0 < points["counts"]["wire"] < 449 and tin["nodes"] == 221
    assert land["max_depth_m"] > 0 and change["zones"] == 3
    assert change["periods"][-1]["net_m3"] == pytest.approx(-60.86928, abs=.001)
    products = delivery.plan(folders, include_data=True)
    assert "01-photo-quality/photo_quality.png" in products
    for key in products:
        assert not key.endswith(("photo_review.png", "photo_evidence.json", "nodes.csv", "camera_positions.csv"))
    second = batch.run_batch(plan, out, resume=first)
    assert all(r["status"] == "reused" for r in batch.read_batch(second)["items"])
    shutil.copyfile(moved/"화질 예제/02.jpg", moved/"화질 예제/07.jpg")
    third = batch.run_batch(plan, out, resume=second)
    items = batch.read_batch(third)["items"]
    assert items[0]["status"] == "success" and all(r["status"] == "reused" for r in items[1:])


@pytest.mark.parametrize("command", ["photo-quality", "camera-audit", "cloud-classify", "tin", "landform", "elevation-change"])
def test_help_all_new_options(command, capsys):
    with pytest.raises(SystemExit) as exc:
        main([command, "--help"])
    assert exc.value.code == 0
    assert "--output" in capsys.readouterr().out
