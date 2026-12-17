"""RP 원본을 잘못 지정해도 현재 편집과 기존 저장판 검사를 보호한다."""
import pytest

from kpg.design_history import open_folder
from test_design_132 import app

pytestmark = pytest.mark.unit


def test_wrong_rp_folder(tmp_path):
    p = tmp_path/"예제.NrP"
    p.write_bytes(b"not a project")
    with pytest.raises(ValueError, match="RP5 원본"):
        open_folder(tmp_path)
    assert list(tmp_path.iterdir()) == [p] and p.read_bytes() == b"not a project"
    p.unlink()
    p.mkdir()
    with pytest.raises(ValueError, match="design-edit"):
        open_folder(tmp_path)


def test_editor_does_not_discard(app, tmp_path, monkeypatch):
    from kpg.design_editor import DesignEditor
    editor = DesignEditor()
    editor.note.setText("저장 전")
    monkeypatch.setattr(editor, "_discard", lambda: pytest.fail("폐기 절차 진입"))
    editor.load(tmp_path/"합성.NRP")
    assert "RP5 원본" in editor.notice.text()
    assert editor.note.text() == "저장 전" and editor.job is None
    editor.deleteLater()
