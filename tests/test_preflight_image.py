"""가상 단면의 축척, 해치 공제, 미산정과 시산 표시를 검사한다."""
from copy import deepcopy

from PIL import Image, ImageDraw
import pytest

from kpg import preflight_image as preview
from kpg.config import InputError


pytestmark = pytest.mark.unit


def box(a, b, c, d):
    return [[a, b], [c, b], [c, d], [a, d], [a, b]]


def test_metric_aspect_and_holes_independent_of_order_and_direction():
    rings = [box(10, 10, 18, 11), box(12, 10.25, 16, 10.75), box(13, 10.375, 15, 10.625)]
    image, width, height = preview._plot(rings, .5, 2)
    assert (width, height) == (4, 2)
    reordered = [list(reversed(line)) for line in reversed(rings)]
    other, _, _ = preview._plot(reordered, .5, 2)
    x, y = image.width//2, image.height//2
    samples = [(x, y), (x+122, y), (x+270, y), (x+370, y), (x, y+186)]
    assert [image.getpixel(p) for p in samples] == [other.getpixel(p) for p in samples]
    assert [image.getpixel(p)[1] > 80 for p in samples] == [True, False, True, False, False]


def test_image_preserves_input_and_existing_output(tmp_path, monkeypatch):
    path = tmp_path / "합성 그림.png"
    cad = dict(outlines=[box(1, 2, 8, 3)], scale_x=1, scale_y=1, station_m=256, face="before",
               area_m2=7, label_m2=7, label_digits=2, ledger_m2=8, delta_m3=-3.5,
               work_item="cut", material_class="ripping", issues=["도면과 토적표의 단면적을 대조하세요."],
               impacts=[dict(start_m=249, end_m=256, before=56, after=52.5, delta=-3.5)])
    before = deepcopy(cad)
    strings = []
    original = ImageDraw.ImageDraw.text

    def record(self, position, value, **kwargs):
        strings.append(value)
        return original(self, position, value, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    preview.render(path, cad)
    assert cad == before
    assert {"7.00", "8", "249 ~ 256", "56", "52.5", "-3.5"} <= set(strings)
    with Image.open(path) as result:
        assert result.format == "PNG" and result.width >= 1000 and result.height > result.width
        result.verify()
    previous = path.read_bytes()
    with pytest.raises(FileExistsError):
        preview.render(path, cad)
    assert path.read_bytes() == previous


def test_no_font_or_unknown_values(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_korean_font", lambda: None)
    cad = dict(outlines=[box(0, 0, 1, 1)], area_m2=1, label_m2=None, ledger_m2=0,
               delta_m3=None, impacts=None, issues=["계산 근거 미확인"])
    assert preview._number(None) == "-" and preview._number(0) == "0"
    assert preview._number(.0000001) != "0" and preview._number(.5, signed=True) == "+0.5"
    path = tmp_path / "검토.png"
    preview.render(path, cad)
    with Image.open(path) as result:
        result.verify()


@pytest.mark.parametrize("rings", [[], [box(0, 1, 0, 2)]])
def test_bad_outline_does_not_create_image(tmp_path, rings):
    path = tmp_path / "invalid.png"
    with pytest.raises(InputError):
        preview.render(path, {"outlines": rings})
    assert not path.exists()
