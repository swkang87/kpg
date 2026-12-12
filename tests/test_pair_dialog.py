"""검증된 사본 두 벌에서 데스크톱 결과 창까지 검사한다."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from test_cloud_lod import wait_for
from test_project_session import gui
from test_pair_run import pair, odx
from kpg.field_dialog import Settings, Results, _review_folder
from kpg.config import InputError


def test_pair_dialog_opens_comparison(gui, pair, odx, tmp_path, monkeypatch):
    _, _, source = pair
    output = tmp_path / "시험 결과"

    def accept(d):
        assert d.command == "pair-run"
        d.paths["source"].setText(str(source / "ab_manifest.json"))
        d.paths["output"].setText(str(output))
        d.accept()
        return d.result()

    monkeypatch.setattr(Settings, "exec", accept)
    gui.a_pair.trigger()
    assert gui.job and not gui.a_pair.isEnabled() and not gui.a_batch.isEnabled()
    wait_for(gui)
    assert not gui.errors
    result = gui.findChild(Results)
    assert result and (result.folder / "compare.xlsx").exists()
    assert gui.a_pair.isEnabled() and not result.pixmap.isNull()
    root, = output.iterdir()
    assert _review_folder(root, None)[0] == result.folder
    result.accept()


def test_dont_follow_external_folder_from_pair_record(tmp_path):
    (tmp_path / "task.json").write_text(
        '{"command":"pair-run","status":"success","summary":{"comparison":"field-compare-x/../some"}}',
        encoding="utf-8")
    with pytest.raises(InputError):
        _review_folder(tmp_path, None)
