"""표제란 입력부터 다음 작업 실행과 검토 전 납품 차단까지 검사한다."""
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtWidgets import QFileDialog, QPushButton

from test_cloud_lod import wait_for
from test_project_session import gui
from kpg import civil_template_dialog as editor, evidence, feature_dialog, field_dialog
from kpg.civil_sheets import DEFAULT_TEMPLATE
from kpg.config import InputError
from kpg.field_tasks import TASKS


def test_template(gui, tmp_path, monkeypatch):
    settings = field_dialog.Settings(gui, "civil-sheets")
    target = tmp_path/"새 도면"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    dialog = editor.TemplateDialog(settings, {"project": "도로 실습"})
    assert dialog.values() == {**DEFAULT_TEMPLATE, "project": "도로 실습"}
    dialog.fields["number"].clear()
    dialog.accept()
    assert not dialog.result() and not target.with_suffix(".json").exists()
    dialog.fields["number"].setText("ROAD")
    dialog.fields["profile_scale"].setValue(200)
    dialog.fields["vertical_scale"].setValue(20)
    dialog.fields["profile_paper"].setCurrentText("A2")
    assert "10배" in dialog.reading.text() and "ROAD-001" in dialog.reading.text()
    dialog.accept()
    path = target.with_suffix(".json")
    assert dialog.path == path and evidence.read_record(path) == dialog.values()
    with pytest.raises(InputError, match="이미"):
        editor.save_template(path, DEFAULT_TEMPLATE)
    assert evidence.read_record(path)["project"] == "도로 실습"
    with pytest.raises(InputError, match="json"):
        editor.save_template(tmp_path/"서식.yaml", {})
    settings.paths["template"].setText(str(path))
    monkeypatch.setattr(editor.TemplateDialog, "exec", lambda self: (self.accept(), self.result())[1])
    target = tmp_path/"도면 복사.json"
    settings._template()
    assert Path(settings.paths["template"].text()) == target
    assert evidence.read_record(target) == dialog.values()
    target.write_text('{"unknown": 3}', encoding="utf-8")
    settings._template()
    assert "확인" in settings.notice.text()


def _record(folder, command, stats):
    folder.mkdir()
    (folder/"settings.json").write_text("{}", encoding="utf-8")
    evidence.seal(folder, dict(format="KPG-result-1", command=command, options={}, inputs={}, summary=stats))
    return folder


def test_result_actions(gui, monkeypatch, tmp_path):
    for name in ("road-features", "civil-sheets", "volume-methods"):
        assert TASKS[name].title in gui.field_actions[name].text()
    cad = _record(tmp_path/"횡단", "cad-sheets",
                  dict(stations=3, drawn=3, measured=0, compared=0, warnings=0, assessment="합성"))
    result = field_dialog.Results(gui, "연습", cad)
    result.show()
    next_folder = _record(tmp_path/"검토", "road-features", dict(assessment="보류 1점"))
    def accept(settings):
        assert settings.paths["source"].text() == str(cad)
        settings.accept()
        return settings.result()

    def execute(command, *, inputs, output, **kwargs):
        assert inputs["source"] == cad and command == "road-features" and output == tmp_path
        return next_folder

    monkeypatch.setattr(field_dialog.Settings, "exec", accept)
    monkeypatch.setattr(field_dialog, "execute", execute)
    result._next("road-features")
    wait_for(gui, lambda: result.job is None)
    child = result.findChild(field_dialog.Results)
    assert child is not None, result.message.text()
    buttons = {b.text(): b for b in child.findChildren(QPushButton)}
    assert "납품 ZIP" not in buttons and "도면 세트" not in buttons
    opened = []
    monkeypatch.setattr(feature_dialog, "launch", lambda parent, folder: opened.append(folder))
    buttons["지형지물 검토"].click()
    assert opened == [next_folder]
    child.close()
    result.close()
