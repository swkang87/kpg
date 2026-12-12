"""검수 실행의 보조 입력과 외부로 나가는 파일을 확인한다."""
import json
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from test_coverage import demo
from kpg import batch, delivery


def test_batch_coverage_tracks_nested_files_and_excludes_logs(tmp_path):
    root = demo(tmp_path / "프로젝트")
    plan = [dict(name="검수", command="coverage", inputs=dict(source=str(root)),
                 options=dict(cell=1., min_views=2, min_density=1.))]
    run = batch.run_batch(plan, tmp_path / "작업")
    paths = batch.read_batch(run)
    assert paths["status"] == "completed"
    folder = paths["items"][0]["result"]
    assert set(delivery.plan([folder], include_data=True)) == {
        "01-coverage/" + f for f in ("coverage.png", "density.png", "review.png", "areas.csv", "coverage.tif")}
    copy = batch.run_batch(plan, tmp_path/"작업", resume=run)
    assert batch.read_batch(copy)["items"][0]["status"] == "reused"
    model = root / "opensfm/reconstruction.topocentric.json"
    data = json.loads(model.read_text(encoding="utf8"))
    data[0]["cameras"]["cam"]["focal"] = .9
    model.write_text(json.dumps(data), encoding="utf8")
    refreshed = batch.run_batch(plan, tmp_path/"작업", resume=copy)
    item = batch.read_batch(refreshed)["items"][0]
    assert item["status"] == "success" and item["result"] != folder
