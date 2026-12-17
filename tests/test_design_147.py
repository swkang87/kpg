"""발행 자료와 외부 CAD 사본의 읽기 전용 대조."""
import json
import ezdxf
import pytest

from kpg import road_plot as plot
from kpg.road_check import check, compare_pair
from kpg.report import sha256
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


@pytest.fixture
def batch(src, tmp_path):
    return src.publish(tmp_path, {k: plot.defaults(k) for k in plot.KINDS})


def test_check(src, batch):
    folder, report = batch
    before = {p: sha256(p) for p in folder.iterdir()}
    result = check(folder, src)
    assert result.same and result.report == report and len(result.rows) == 3
    assert {d[2] for d in result.details} == {"mm", "m"}
    assert before == {p: sha256(p) for p in folder.iterdir()}
    src.revision += "-2"
    assert not check(folder, src).same


@pytest.mark.parametrize("case", ("file", "path", "copy", "duplicate", "units", "point", "changed", "csv"))
def test_guard(src, batch, case):
    folder, report = batch
    info = report["drawings"]["횡단면도"]
    if case == "file":
        (folder/info["file"]).unlink()
    elif case == "path":
        info["file"] = "../사본.dxf"
    elif case == "copy":
        (folder/"복제.dxf").write_bytes(b"other")
    elif case == "duplicate":
        report["drawings"]["종단면도"]["file"] = info["file"]
    elif case == "units":
        info["units"] = 0
    elif case == "point":
        info["positions"][0]["center_x"] += 1
    elif case == "changed":
        path = folder/info["file"]
        d = ezdxf.readfile(path)
        d.modelspace().query("LINE")[0].dxf.start = (1, 1)
        d.saveas(path)
        info["sha256"] = sha256(path)
    elif case == "csv":
        path = folder/"도면측점표.csv"
        path.write_bytes(path.read_bytes().replace(b"4.3", b"4.4"))
        report["table"]["files"][path.name] = sha256(path)
    (folder/"cad.json").write_text(json.dumps(report), encoding="utf8")
    with pytest.raises(ValueError):
        check(folder, src)


def test_units(tmp_path):
    a, b = tmp_path/"원.dxf", tmp_path/"재개.dxf"
    d = ezdxf.new(units=0)
    d.modelspace().add_line((0, 0), (3, 4))
    d.saveas(a)
    d.units = 6
    d.modelspace().add_line((0, 0), (0, 1))
    d.saveas(b)
    result = compare_pair(a, b)
    assert "미지정 → m (확인 필요)" in result and "5 → 5" in result
    assert "불일치 0개" in result and "추가 또는 변경 1개" in result


def test_review(app, src, batch, tmp_path, monkeypatch):
    from kpg.road_plot_dialog import Drawing, Review
    view = Drawing(None, src, tmp_path, "횡단면도", 1, plot.Options())
    view.folder = batch[0]
    d = Review(view)
    assert d.combo.currentData() == 1
    d.path.setText(str(tmp_path))
    d.load()
    assert not d.go.isEnabled() and not d.result
    d.deleteLater()
    def choose(dialog):
        dialog.files.selectRow(1)
        dialog.combo.setCurrentIndex(2)
        return True
    monkeypatch.setattr(Review, "exec", choose)
    view.review()
    assert view.kind == "종단면도" and view.stations.currentData() == 2
    assert view.folder == batch[0]
    view.deleteLater()
