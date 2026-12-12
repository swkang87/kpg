"""현장 작업은 프로젝트에 원본과 편집한 사본을 나란히 남긴다."""
import shutil

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtWidgets import QFileDialog

from test_cloud_lod import wait_for
from test_project_session import gui
from tools.cloud_benchmark import generate


def test_cloud_copy_added_without_changing_original(gui, monkeypatch, tmp_path):
    from kpg import cloud_edit_dialog

    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "cache"))
    src = tmp_path / "원본.las"
    generate(src, 10)
    before = src.read_bytes()
    dest = tmp_path / "사본.las"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(src), ""))
    monkeypatch.setattr(cloud_edit_dialog, "launch", lambda parent, path: None)
    gui.a_edit_cloud.trigger()
    assert gui.data is None
    gui.open_path(src)
    wait_for(gui)
    assert gui.edit_cloud.isVisible()
    monkeypatch.setattr(cloud_edit_dialog, "launch", lambda parent, path: shutil.copyfile(path, dest))
    gui.edit_cloud.click()
    wait_for(gui)
    assert not gui.errors
    assert [e.path for e in gui.session.project.entries] == [src, dest]
    assert gui.data.cloud_file == dest
    assert src.read_bytes() == before


def test_terrain_dialog_integrated(gui, tmp_path, monkeypatch):
    pytest.importorskip("contourpy")
    from kpg.field_dialog import Settings, Results

    src = tmp_path / "점군.las"
    generate(src, 80)
    out = tmp_path / "결과"
    monkeypatch.setenv("KPG_CLOUD_CACHE", str(tmp_path / "캐시"))
    gui.open_path(src)
    wait_for(gui)

    def accept(dialog):
        assert dialog.paths["source"].text() == str(src)
        dialog.paths["output"].setText(str(out))
        dialog.values["resolution"].setText("nan")
        dialog.accept()
        assert not dialog.result()
        dialog.values["resolution"].setText("0.5")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(Settings, "exec", accept)
    gui.field_actions["terrain"].trigger()
    assert gui.field and not gui.field_menu.isEnabled() and gui.stop_prepare.isVisible()
    wait_for(gui)
    assert not gui.errors and gui.field_menu.isEnabled()
    result = gui.findChild(Results)
    assert result and not result.pixmap.isNull()
    assert (result.folder / "tin.dxf").exists()
    assert (result.folder / "dtm.tif").exists()
    result.accept()


def test_quality_report_from_gui_separates_controls(gui, tmp_path, monkeypatch):
    from examples.quality_demo import generate as quality_demo
    from kpg.field_dialog import Settings, Results
    import json

    root = quality_demo(tmp_path / "합성 검수")
    out = tmp_path / "출력"

    def accept(dialog):
        for key, path in dict(source=root / "report", project=root / "project",
                              reference=root / "reference.csv", output=out).items():
            dialog.paths[key].setText(str(path))
        assert not dialog.values["horizontal"].text() and not dialog.values["vertical"].text()
        dialog.values["horizontal"].setText("0.05")
        dialog.values["vertical"].setText("0.08")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(Settings, "exec", accept)
    gui.field_actions["quality-report"].trigger()
    wait_for(gui)
    assert not gui.errors
    result = gui.findChild(Results)
    summary = json.loads((result.folder / "task.json").read_text(encoding="utf8"))["summary"]
    assert summary["synthetic"] and summary["check"]["points"] == 4 and summary["gcp"]["points"] == 3
    assert summary["alignment"]["missing"] == 1 and summary["exceeded"] == 1
    assert (result.folder / "quality.pdf").read_bytes().startswith(b"%PDF")
    result.accept()


def test_ortho_output_opens_in_same_project(gui, tmp_path, monkeypatch):
    from test_ortho_model import FEATURES, fixture_raster
    from kpg import ortho_edit
    from kpg.ortho_model import Source, State, export

    src = fixture_raster(tmp_path / "시험 정사.tif", width=800, height=600)
    gui.open_path(src)
    wait_for(gui)
    assert gui.edit_ortho.isVisible() and not gui.edit_cloud.isVisible()
    before = src.read_bytes()

    def launch(parent, path):
        assert path == src
        return export(Source.open(path), State(contrast=110, features=FEATURES), tmp_path)

    monkeypatch.setattr(ortho_edit, "launch", launch)
    gui.edit_ortho.click()
    wait_for(gui)
    assert not gui.errors
    assert gui.data.ortho_file.name == "edited.tif"
    assert (gui.data.ortho_file.parent / "vectors.dxf").exists()
    assert gui.session.project.entries[0].path == src and src.read_bytes() == before
