"""ZWCAD 동작은 실기로 확인하고, 여기서는 합성 도면과 연결 정보만 검사한다."""
import ezdxf
from PIL import Image, ImageColor
import pytest

from kpg import design_hatch
from kpg.config import InputError


def test_reopen_associative_cut_fill_and_preview(tmp_path):
    folder = tmp_path / "합성 시험"
    design_hatch.build_sample(folder)
    path = folder / "hatch_sample.dxf"
    doc = ezdxf.readfile(path)
    assert doc.dxfversion == "AC1024" and doc.units == ezdxf.units.M
    audit = doc.audit()
    assert not audit.has_errors and not audit.has_fixes
    model = doc.modelspace()
    assert len(model.query("LWPOLYLINE")) == len(model.query("HATCH")) == 2
    notes = " ".join(t.dxf.text for t in model.query("TEXT"))
    assert "합성" in notes and "현장 사용 금지" in notes and "편집 전" in notes
    assert "절토  1.00 ㎡" in notes and "성토  1.00 ㎡" in notes

    # 폭 4 m, 좌우 +1 m와 -1 m. 양쪽의 삼각형 면적은 각각 2 x 1 / 2.
    for name, angle, tip in (("절토", 45, (-2, 101)), ("성토", 135, (2, 99))):
        edge = model.query(f'LWPOLYLINE[layer=="{name}_경계"]').first
        hatch = model.query(f'HATCH[layer=="{name}_해칭"]').first
        assert edge.closed and not edge.has_arc and len(edge) == 3
        assert not doc.layers.get(edge.dxf.layer).is_locked()
        assert set(edge.get_points("xy")) == {(0, 100), (tip[0], 100), tip}
        assert hatch.dxf.associative == 1 and hatch.dxf.solid_fill == 0
        assert hatch.dxf.pattern_name == "ANSI31" and hatch.pattern.lines[0].angle == angle
        assert len(hatch.paths) == 1
        loop = hatch.paths[0]
        assert loop.is_closed and loop.vertices == edge.get_points("xyb")
        assert loop.source_boundary_objects == [edge.dxf.handle]
        assert edge.get_reactors() == [hatch.dxf.handle]
        assert hatch.dxf.owner == edge.dxf.owner

    with Image.open(path.with_suffix(".png")) as png:
        assert png.info["Source"] == path.name and "합성" in png.info["Title"]
        assert png.width >= 1080
        # 두 삼각형 안쪽에 모두 빗금이 있어야 한다. 윤곽선과 글자는 제외한다.
        for rect, color in (((140, 440, 290, 540), "#bb481d"),
                            ((905, 590, 1060, 698), "#1468af")):
            pixels = png.crop(rect).getcolors(20_000)
            target = ImageColor.getrgb(color)
            assert sum(count for count, rgb in pixels
                       if max(abs(a-b) for a, b in zip(target, rgb)) < 20) > 1000


@pytest.mark.parametrize("fault", [
    "audit_fix", "open", "open_loop", "unlinked", "wrong_source", "reactor", "moved",
])
def test_broken_references_or_stale_geometry_fail_after_reopening(tmp_path, monkeypatch, fault):
    readfile = ezdxf.readfile

    def damaged(path):
        doc = readfile(path)
        hatch = doc.modelspace().query("HATCH").first
        loop = hatch.paths[0]
        edge = doc.entitydb[loop.source_boundary_objects[0]]
        if fault == "audit_fix":
            doc.modelspace().query("TEXT").first.dxf.style = "missing"
        elif fault == "open":
            edge.closed = False
        elif fault == "open_loop":
            loop.is_closed = False
        elif fault == "unlinked":
            hatch.dxf.associative = 0
        elif fault == "wrong_source":
            loop.source_boundary_objects[:] = [doc.modelspace().query("LWPOLYLINE")[-1].dxf.handle]
        elif fault == "reactor":
            edge.discard_reactor_handle(hatch.dxf.handle)
        elif fault == "moved":
            edge[0] = (-2.2, 100)
        return doc

    monkeypatch.setattr(ezdxf, "readfile", damaged)
    with pytest.raises(InputError):
        design_hatch.build_sample(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("suffix", ["dxf", "png"])
def test_existing_sample_never_overwritten(tmp_path, suffix):
    original = tmp_path / ("hatch_sample." + suffix)
    original.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        design_hatch.build_sample(tmp_path)
    assert list(tmp_path.iterdir()) == [original]
    assert original.read_bytes() == b"original"
