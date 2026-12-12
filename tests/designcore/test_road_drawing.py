"""합성 단면으로 DXF의 원척 좌표와 검토 그림을 점검한다."""
import ezdxf
from PIL import Image
import pytest

from kpg import design_road_drawing as drawing
from kpg.config import InputError


def section(station, face="single", missing=False):
    fh = 102 + station/10
    gh = 103 + station/20
    return {
        "station_m": station, "face": face, "station_label": f"측점 {station}",
        "design_z_m": fh, "ground_z_m": None if missing else gh,
        "ground": [] if missing else [[-6, gh], [6, gh]],
        "stripped": [] if missing else [[-6, gh], [-2, gh], [-2, gh-.2],
                                         [3, gh-.2], [3, gh], [6, gh]],
        "surface": [[-4, fh-.1], [0, fh], [4, fh-.1]],
        "design": [[-5, fh-.5], [0, fh-.4], [5, fh-.5]],
        "cut_m2": None if missing else 1.25, "fill_m2": None if missing else 0,
        "issue": "지반선 결측" if missing else "",
    }


def test_profile_breaks_and_full_scale_cross_sections(tmp_path):
    rows = [section(0), section(10), section(20, missing=True), section(30, "before"),
            section(30, "after"), section(40)]
    drawing.draw(tmp_path, rows)
    doc = ezdxf.readfile(tmp_path / "road.dxf")
    assert not doc.audit().errors
    assert doc.units == ezdxf.units.M
    model = doc.modelspace()

    def paths(name):
        return [line.get_points("xy") for line in model.query(f'LWPOLYLINE[layer=="{name}"]')]

    assert paths("종단_지반") == [[(0, 103), (10, 103.5)], [(30, 104.5), (40, 105)]]
    assert paths("종단_계획") == [[(0, 102), (10, 103), (20, 104), (30, 105), (40, 106)]]
    assert len(paths("횡단_포장")) == len(paths("횡단_토공")) == 6
    assert len(paths("횡단_지반")) == len(paths("횡단_기존철거")) == 5
    origin_x, origin_y = paths("횡단_포장")[0][1]
    for (x, y), (offset, z) in zip(paths("횡단_기존철거")[0], rows[0]["stripped"], strict=True):
        assert (x-origin_x, y-origin_y) == pytest.approx((offset, z-102))
    notes = "\n".join(e.dxf.text for e in model.query("TEXT"))
    assert "측점 30 직전" in notes and "측점 30 직후" in notes
    assert "미산정  지반선 결측" in notes and "지반 결측    계획 104.000 m" in notes
    assert "절토 1.250 ㎡    성토 0.000 ㎡" in notes
    assert {2, 3, 4} <= set(drawing._samples(rows))
    with Image.open(tmp_path / "road.png") as image:
        assert image.width == 1200 and image.height > 2000
        assert "종단" in image.info["Title"]
        image.verify()


def test_single_station_without_terrain(tmp_path):
    drawing.draw(tmp_path, [section(10, missing=True)])
    model = ezdxf.readfile(tmp_path / "road.dxf").modelspace()
    assert not model.query('*[layer=="종단_지반"]')
    assert not model.query('*[layer=="횡단_지반"]')
    assert model.query('POINT[layer=="종단_계획"]')[0].dxf.location.xy == (10, 103)
    assert (tmp_path / "road.png").stat().st_size > 0


def test_preserve_existing_files_and_cleanup_partial_drawings(tmp_path, monkeypatch):
    with pytest.raises(InputError, match="단면"):
        drawing.draw(tmp_path, [])
    monkeypatch.setattr(drawing, "_korean_font", lambda: None)
    with pytest.raises(InputError, match="글꼴"):
        drawing.draw(tmp_path, [section(0)])
    assert not list(tmp_path.iterdir())
    existing = tmp_path / "road.png"
    existing.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        drawing.draw(tmp_path, [section(0)])
    assert existing.read_bytes() == b"existing" and not (tmp_path / "road.dxf").exists()
