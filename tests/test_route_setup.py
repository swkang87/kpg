"""현장 설정을 화면에서 만들고 실제 종횡단 입력기로 다시 읽는다."""
import laspy
import pytest
import yaml

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtWidgets import QFileDialog

from examples.make_demo import main as demo
from kpg import route_setup
from kpg.__main__ import main
from kpg.config import InputError
from kpg.field_dialog import Settings
from test_project_session import gui, destination


@pytest.fixture
def data(tmp_path, request):
    folder = tmp_path / "합성 자료"
    demo(folder, density=getattr(request, "param", 1))
    return folder


def fill(dialog, data):
    dialog.paths["centerline"].setText(str(data / "중심선.csv"))
    dialog._layers()
    for key, value in dict(epsg="5187", datum="합성 표고", left="9", right="10", interval="20", start="0").items():
        dialog.values[key].setText(value)
    dialog.confirm.setChecked(True)


@pytest.mark.parametrize("data", [300], indirect=True)
def test_setup_csv_to_cross_sections(gui, data, tmp_path, monkeypatch):
    destination(monkeypatch, tmp_path / "처음 설정")

    def save(dialog):
        assert "EPSG:32652" in dialog.cloud_info.text()
        assert not dialog.values["epsg"].text() and not dialog.confirm.isChecked()
        fill(dialog, data)
        assert not dialog.layer.isEnabled()
        dialog.paths["measured"].setText(str(data / "실측횡단.csv"))
        assert not dialog.confirm.isChecked()
        dialog.confirm.setChecked(True)
        dialog.save.click()
        assert dialog.result(), dialog.notice.text()
        return dialog.result()

    monkeypatch.setattr(route_setup.Setup, "exec", save)
    path = route_setup.launch(gui, data / "점군_나.laz")
    assert path == tmp_path / "처음 설정.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert settings["crs"]["horizontal"] == "EPSG:5187"
    assert settings["pointcloud"] == dict(file="합성 자료/점군_나.laz", crs="EPSG:32652", classes=[2],
                                           vertical_reference="합성 표고")
    assert settings["centerline"] == {"file": "합성 자료/중심선.csv"}
    assert settings["measured"] == dict(file="합성 자료/실측횡단.csv", vertical_reference="합성 표고")
    assert not (tmp_path / "종횡단 결과").exists()
    assert main(["cross-sections", "--config", str(path)]) == 0
    assert list((tmp_path / "종횡단 결과").rglob("section_summary.csv"))


def test_setup_dxf_from_cad_dialog(gui, data, tmp_path, monkeypatch):
    path = tmp_path / "새 도면.yml"
    destination(monkeypatch, path)

    def save(dialog):
        fill(dialog, data)
        dialog.paths["cloud"].setText(str(data / "점군_가.laz"))
        dialog.classes.setCurrentIndex(1)
        dialog.paths["centerline"].setText(str(data / "중심선.dxf"))
        dialog._layers()
        dialog.confirm.setChecked(True)
        assert dialog.layer.isEnabled() and dialog.layer.findText("centerline") > 0
        assert not dialog.layer.currentText() and not dialog.section_layer.currentText()
        dialog.accept()
        assert not path.exists() and "layer" in dialog.notice.text()
        dialog.layer.setCurrentText("centerline")
        dialog.section_layer.setCurrentText("centerline")
        dialog.accept()
        assert not path.exists() and "달라야" in dialog.notice.text()
        dialog.section_layer.setCurrentText("횡단선")
        dialog.reverse.setChecked(True)
        dialog.values["start"].setText("No.36+13.4")
        dialog.accept()
        assert dialog.result(), dialog.notice.text()
        return dialog.result()

    monkeypatch.setattr(route_setup.Setup, "exec", save)
    settings = Settings(gui, "cad-sheets")
    settings._setup_route()
    assert settings.paths["source"].text() == str(path)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert cfg["pointcloud"]["classes"] == "all"
    assert cfg["centerline"] == dict(file="합성 자료/중심선.dxf", layer="centerline", section_layer="횡단선", reverse=True)
    assert cfg["sections"]["start_station_m"] == "No.36+13.4" and "measured" not in cfg


def test_setup_rejects_uncertain_or_invalid_inputs(gui, data):
    dialog = route_setup.Setup(gui, data / "점군_가.laz")
    fill(dialog, data)
    dialog.confirm.setChecked(False)
    with pytest.raises(InputError, match="확인"):
        dialog._config()
    dialog.confirm.setChecked(True)
    for key, value in (("epsg", ""), ("epsg", "999999"), ("epsg", "4326"), ("epsg", "5186"), ("datum", "미확인"),
                       ("left", "0"), ("right", "nan"), ("interval", "0.0001"), ("start", "No.2+20")):
        edit = dialog.values[key]
        old = edit.text()
        edit.setText(value)
        dialog.confirm.setChecked(True)
        with pytest.raises(InputError):
            dialog._config()
        edit.setText(old)
    measured = data / "실측 오류.csv"
    measured.write_text("점명,X,Y,H\n가,293000,206800,50\n가,293001,206800,51\n", encoding="cp949")
    dialog.paths["measured"].setText(str(measured))
    dialog.confirm.setChecked(True)
    with pytest.raises(InputError, match="중복"):
        dialog._config()
    measured.write_text("점명,X,Y,H\n가,206800,293000,50\n", encoding="utf-8")
    with pytest.raises(InputError, match="실측점"):
        dialog._config()
    cloud = data / "미지정.las"
    las = laspy.LasData(laspy.LasHeader())
    las.x, las.y, las.z = [206800], [293000], [50]
    las.write(cloud)
    dialog.paths["cloud"].setText(str(cloud))
    dialog.confirm.setChecked(True)
    with pytest.raises(InputError, match="좌표계"):
        dialog._config()


def test_setup_no_overwrite_or_save_on_cancel(gui, data, monkeypatch):
    dialog = route_setup.Setup(gui, data / "점군_가.laz")
    fill(dialog, data)
    path = data / "설정_가.yaml"
    before = path.read_bytes()
    destination(monkeypatch, path)
    dialog.accept()
    assert not dialog.result() and "이미" in dialog.notice.text() and path.read_bytes() == before
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: ("", ""))
    dialog.accept()
    assert not dialog.result() and dialog.path is None
    monkeypatch.setattr(route_setup.Setup, "exec", lambda self: 0)
    assert route_setup.launch(gui) is None
