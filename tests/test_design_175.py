"""벡터수정의 다중복사와 삭제 선택, 취소, 사본 보존."""
import ezdxf
import pytest

from kpg.cad_drawing import Drawing
from kpg.cad_edit import modified
from test_design_132 import app

pytestmark = pytest.mark.unit


def test_multi_and_erase(app):
    from kpg.cad_window import CadWindow
    w = CadWindow()
    v = w.view

    def cmd(*items):
        for text in items:
            w.entry.setText(text)
            w.submit()

    cmd("L", "0,0", "10,0", "", "CO", "ALL", "", "M", "0,0", "0,1", "0,2")
    assert len(v.copies) == 2 and len(v.model.objects) == 1
    v.cancel()
    assert not v.copies and len(v.model.objects) == 1
    v.selected = {0}
    cmd("CO", "M", "0,0", "@0,1", "@0,2", "")
    assert [o.points[0] for o in v.model.objects] == [(0, 0), (0, 1), (0, 2)]
    cmd("U")
    assert len(v.model.objects) == 1
    cmd("REDO")
    v.selected = {1}
    cmd("E")
    assert v.pending == "erase" and len(v.model.objects) == 3
    v.cancel()
    cmd("ERASE", "ALL", "")
    assert not v.model.objects
    cmd("U")
    v.selected = {1}
    cmd("E", "")
    assert [o.points[0] for o in v.model.objects] == [(0, 0), (0, 2)]
    cmd("U", "REDO")
    assert len(v.model.objects) == 2


def test_erase_protection_and_template(tmp_path):
    src = tmp_path / "원도.dxf"
    d = ezdxf.new()
    d.layers.add("locked").lock()
    m = d.modelspace()
    m.add_line((1, 2), (3, 4), dxfattribs=dict(lineweight=35))
    m.add_circle((1, 1), 3, dxfattribs=dict(layer="locked"))
    m.add_text("A")
    d.saveas(src)
    orig = src.read_bytes()
    a = Drawing(src)
    for picked in ({0, 1}, {0, 2}, {-1}, {9}, set()):
        with pytest.raises(ValueError):
            modified(a, picked, "erase")
    assert not a.dirty
    a.change(modified(a, {0}, "copy", (0, 0), (0, 1)))
    a.change(modified(a, {0}, "erase"))
    out = a.save_copy(tmp_path / "복사.dxf")
    assert src.read_bytes() == orig
    lines = list(ezdxf.readfile(out).modelspace().query("LINE"))
    assert len(lines) == 1 and lines[0].dxf.lineweight == 35 and lines[0].dxf.start.y == 3
    a.issues.append("미지원")
    with pytest.raises(ValueError, match="읽기 전용"):
        modified(a, {2}, "erase")
