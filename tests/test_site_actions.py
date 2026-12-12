"""현장 작업 진입점과 결과를 열기 직전에 바뀐 파일 검사."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from test_cloud_lod import wait_for
from test_project_session import gui
from kpg.field_tasks import execute
from kpg.field_dialog import Results
from tools.cloud_benchmark import generate


def test_actions(gui, monkeypatch):
    from kpg import coverage_dialog, surface_dialog
    opened = []
    monkeypatch.setattr(coverage_dialog, "launch", lambda w, p: opened.append(("coverage", p)))
    monkeypatch.setattr(surface_dialog, "launch", lambda w: opened.append(("surface", None)))
    gui.a_coverage.trigger()
    gui.field_actions["surface-edit"].trigger()
    assert opened == [("coverage", None), ("surface", None)]


@pytest.mark.parametrize("changed", [False, True])
def test_tile_click(gui, tmp_path, monkeypatch, changed):
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    src = tmp_path / "시험.las"
    generate(src, 12)
    folder = execute("cloud-tiles", tmp_path, inputs={"source": src}, options={"encoding": "las"})
    d = Results(gui, "타일", folder)
    d.open()
    tile = folder / "T0001.las"
    refused = []
    if changed:
        monkeypatch.setattr(gui, "_error", refused.append)
        tile.unlink()
        generate(tile, 15)
    d._open(tile)
    wait_for(gui)
    if changed:
        assert gui.data is None and len(refused) == 1 and "변경" in refused[0]
    else:
        assert gui.data.cloud_file == tile and not gui.errors
