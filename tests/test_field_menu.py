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
