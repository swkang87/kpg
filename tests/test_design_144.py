"""도형의 기준점, 특징점, 도면층, 사본 속성과 실행 취소."""
import ezdxf
import pytest

from kpg.cad_drawing import Drawing, Shape, arc3
from kpg.cad_edit import closest, modified, snaps, transform
from test_design_132 import app

pytestmark = pytest.mark.unit


def test_snap_and_transform():
    arc = arc3((0, 0), (3, 3), (6, 0))
    assert snaps(arc, "중간점")[0] == pytest.approx((3, 3))
    assert snaps(arc, "중심점")[0] == pytest.approx((3, 0))
    assert closest([(1, arc)], "끝점", (0, .03), .01) is None
    assert closest([(1, arc)], "사분점", (3, 3.01), .02) == pytest.approx((3, 3))
    turned = transform(arc, "rotate", (0, 0), 90)
    assert turned.points[0] == pytest.approx((0, 3))
    assert turned.start == pytest.approx(90)
    assert transform(arc, "scale", (0, 0), 2).radius == pytest.approx(6)
    with pytest.raises(ValueError):
        transform(arc, "scale", (0, 0), -2)


def test_layers_and_copy(tmp_path):
    src = tmp_path/"원도.dxf"
    d = ezdxf.new()
    d.layers.add("학습", color=3).lock()
    m = d.modelspace()
    m.add_line((1, 2), (3, 4), dxfattribs=dict(lineweight=35, color=2))
    m.add_circle((1, 1), 3, dxfattribs=dict(layer="학습"))
    d.saveas(src)
    a = Drawing(src)
    with pytest.raises(ValueError, match="잠겼"):
        modified(a, {0, 1}, "move", (0, 0), (1, 1))
    a.add_layer("Test", 5)
    with pytest.raises(ValueError):
        a.add_layer("test", 1)
    assert a.dirty
    a.undo()
    assert "Test" not in a.layers and not a.dirty
    a.undo(True)
    a.change(modified(a, {0}, "copy", (1, 2), (5, 6)))
    a.change(modified(a, {0}, "move", (0, 0), (-1, -1)))
    a.change(a.objects+(Shape("LINE", ((0, 0), (2, 0)), "Test"),))
    out = a.save_copy(tmp_path/"후.dxf")
    assert not a.dirty and Drawing(out).layers["Test"] == 5
    space = ezdxf.readfile(out).modelspace()
    assert tuple(space[2].dxf.start) == (5, 6, 0)
    assert space[2].dxf.lineweight == 35 and space[2].dxf.color == 2
    assert Drawing(src).objects[0].points[0] == (1, 2)


def test_command_flow(app):
    from kpg.cad_window import CadWindow
    w = CadWindow()
    v = w.view
    def cmd(*inputs):
        for text in inputs:
            w.entry.setText(text)
            w.submit()
    cmd("L", "0,0", "2,0", "", "CO", "ALL", "", "0,0", "@0,2")
    assert v.model.objects[1].points == ((0, 2), (2, 2))
    v.selected = {1}
    cmd("RO", "0,2", "90")
    assert v.model.objects[1].points[1] == pytest.approx((0, 4))
    cmd("M", "ALL", "", "2,0")
    v.cancel()
    assert not v.pending and len(v.model.objects) == 2
    w.ortho.click()
    cmd("L", "0,0")
    assert v.cursor_point(v.project((2, .2)))[0] == pytest.approx((2, 0))
    w.snaps.setCurrentText("중간점")
    p, hit = v.cursor_point(v.project((1, 0)))
    assert hit and p == (1, 0)
    w.deleteLater()
