"""독립 캐드 입력과 DXF 사본 보존."""
import math

import ezdxf
import pytest

from kpg.cad_drawing import Drawing, Shape, arc3
from test_design_132 import app

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("y", [-2, -1, -.5, .5, 1, 2])
def test_arc_direction(y):
    obj = arc3((0, 0), (1, y), (2, 0))
    assert obj.polar(obj.start+obj.sweep/2) == pytest.approx((1, y))


def test_roundtrip_and_no_overwrite(tmp_path):
    src = tmp_path/"원도.dxf"
    copy = tmp_path/"사본.dxf"
    d = Drawing()
    d.change((Shape("LINE", ((0, 0), (1, 1))), Shape("CIRCLE", ((0, 1),), radius=3),
              arc3((0, 0), (1, 1), (2, 0)), Shape("LWPOLYLINE", ((1, 0), (2, 1), (1, 2)), closed=True)))
    d.save_copy(src)
    a = Drawing(src)
    a.save_copy(copy)
    assert Drawing(copy).objects == a.objects
    with pytest.raises(ValueError, match="기존 파일"):
        a.save_copy(src)
    src.write_bytes(src.read_bytes()+b"\n")
    with pytest.raises(ValueError, match="변경"):
        a.save_copy(tmp_path/"변경.dxf")


def test_unsupported(tmp_path):
    path = tmp_path/"원본.dxf"
    d = ezdxf.new()
    d.modelspace().add_ellipse((0, 0))
    d.modelspace().add_line((0, 0), (1, 1, 2))
    d.saveas(path)
    doc = Drawing(path)
    assert len(doc.issues) == 2
    with pytest.raises(ValueError, match="ELLIPSE"):
        doc.save_copy(tmp_path/"금지.dxf")


def test_commands(app):
    from kpg.cad_window import CadWindow
    w = CadWindow()
    w.show()
    app.processEvents()
    v = w.view
    for text in ("L", "0,0", "@10,0", "", "PL", "10,0", "5,5", "2,6", "U", "3,5", "C",
                 "C", "2,2", "D", "2", "A", "0,0", "1,1", "2,0"):
        w.entry.setText(text)
        w.submit()
    assert [o.kind for o in v.model.objects] == ["LINE", "LWPOLYLINE", "CIRCLE", "ARC"]
    assert v.model.objects[2].radius == 1
    assert v.model.objects[1].closed
    v.fit()
    for how, indices in (("W", set()), ("C", {0})):
        v.start("select")
        v.submit(how)
        v.select_at(v.project((4, -1)))
        v.select_at(v.project((6, 1)))
        assert v.selected == indices
    v.cancel()
    v.select_at(v.project((2, 3)))
    assert v.selected == {2}
    w.undo()
    assert len(v.model.objects) == 3
    w.undo(True)
    assert len(v.model.objects) == 4
    v.start("line")
    v.submit("0,0")
    with pytest.raises(ValueError):
        v.submit("inf,0")
    w.reject()
    assert not v.command and w.isVisible()
    assert math.dist(v.world(v.project((1, 2))), (1, 2)) < 1e-9
    w.deleteLater()
