"""횡단면도 도곽, 용지 mm 단위와 연속 배치 검증."""
import json
from itertools import combinations
from random import Random

import ezdxf
import pytest

from kpg.sheet_template import arrange, dimensions, load, validate

pytestmark = pytest.mark.unit


def test_default_sheet_and_dxf_layer_values():
    cfg = load()
    assert dimensions(cfg) == (420, 297)
    assert cfg["scale_x"] == cfg["scale_y"] == 100
    assert cfg["company"] == "관보" and cfg["decimals"] == 3
    dxf = ezdxf.new("R2010")
    for spec in cfg["layers"].values():
        layer = dxf.layers.add(**spec)
        assert layer.color == spec["color"] and layer.dxf.lineweight == spec["lineweight"]
    audit = dxf.audit()
    assert not audit.has_errors and not audit.has_fixes


def test_full_custom_sheet_is_reusable_and_does_not_change_default(tmp_path):
    cfg = dict(load(), paper="A1", scale_x=200, scale_y=50, decimals=0, company="가상 발주처",
               prefix="A", title="도로 횡단", text_mm=3, font="gulim.ttc", gap_mm=6, margin_mm=15)
    cfg["layers"]["ground"].update(name="계획 1_현황", lineweight=50, color=241)
    source = tmp_path / "도면 서식 변경.json"
    data = json.dumps(cfg, ensure_ascii=False).encode("utf-8-sig")
    source.write_bytes(data)
    assert load(source) == cfg
    assert dimensions(cfg) == (841, 594)
    assert arrange(cfg, [(811, 514)]) == [(1, 15, 43)]
    assert source.read_bytes() == data
    assert load()["layers"]["ground"] != cfg["layers"]["ground"]


@pytest.mark.parametrize(("key", "value"), [
    ("scale_x", 0), ("scale_y", 10001), ("scale_x", 20.5), ("scale_y", True),
    ("margin_mm", 4), ("gap_mm", 0), ("margin_mm", 126), ("gap_mm", float("nan")),
    ("text_mm", True), ("text_mm", 1), ("text_mm", 5), ("text_mm", float("inf")),
    ("company", ""), ("company", "ABC\nDEF"), ("company", "%%u"), ("title", "%<CAD>"),
    ("prefix", "길" * 13), ("font", "../../경로.ttf"), ("font", "C:\\test.shx"), ("font", "a.exe"),
    ("decimals", -1), ("decimals", 7), ("decimals", True), ("paper", "A2"), ("paper", []),
    ("format", "unknown"), ("layers", {}), ("layers", None), ("extra", 0),
])
def test_invalid_fields_fail_before_drawing(key, value):
    with pytest.raises(ValueError):
        validate(dict(load(), **{key: value}))


@pytest.mark.parametrize(("key", "value"), [
    ("name", "기준선"), ("name", "DefPoints"), ("name", "0"), ("name", "ref|text"),
    ("name", 7), ("color", 256), ("color", False), ("color", 0), ("lineweight", 31),
    ("lineweight", -1), ("lineweight", False), ("other", 1),
])
def test_layer_names_colors_and_weights(key, value):
    cfg = load()
    cfg["layers"]["design"][key] = value
    with pytest.raises(ValueError):
        validate(cfg)


def test_duplicate_or_omitted_config_never_uses_silent_fallback(tmp_path):
    source = tmp_path / "서식.json"
    data = json.dumps(load()).encode()
    for raw in (b'{"paper": "A1",' + data[1:], b" " * 65536 + data, b"{}", b"null", b"\xff"):
        source.write_bytes(raw)
        with pytest.raises(ValueError):
            load(source)
    with pytest.raises(ValueError):
        load(tmp_path)


def test_shelves_use_tallest_height_and_skip_no_pages():
    sizes = [(193, 110), (198, 100), (396, 110), (396, 225)]
    assert arrange(load(), iter(sizes)) == [(1, 12, 154), (1, 210, 164), (1, 12, 39), (2, 12, 39)]
    # 둘째 줄 오른쪽의 폭이 충분해도 아래 표제란을 침범하는 칸은 다음 장에서 시작한다.
    assert arrange(load(), [(396, 110), (150, 60), (150, 120)]) == [
        (1, 12, 154), (1, 12, 89), (2, 12, 144)]
    cfg = dict(load(), margin_mm=5, gap_mm=1.01)
    assert arrange(cfg, [(410, 246.98)]) == [(1, 5, 28.01)]
    cfg["gap_mm"] = 1.05
    assert arrange(cfg, [(410, 246.9)]) == [(1, 5, 28.05)]


@pytest.mark.parametrize("bad", [(396.0001, 1), (1, 225.0001), (0, 1), (False, 1), (-2, 7),
                                 (1, float("inf")), (float("nan"), 1), (2,), None])
def test_oversize_or_invalid_section_is_not_scaled_or_skipped(bad):
    with pytest.raises(ValueError, match="2번째"):
        arrange(load(), [(30, 30), bad])


def test_variable_sizes_respect_order_frame_and_intersheet_clearance():
    rng = Random(48)
    sizes = [(rng.uniform(25, 230), rng.uniform(20, 130)) for _ in range(200)]
    cfg = load()
    placements = arrange(cfg, sizes)
    order = []
    sheets = {}
    for (page, x, y), (w, h) in zip(placements, sizes, strict=True):
        order.append((page, -round(y + h, 8), x))
        assert 12 <= x < x + w <= 408 and 39 <= y < y + h <= 264
        sheets.setdefault(page, []).append((x, y, x + w, y + h))
    assert order == sorted(order)
    assert list(sheets) == list(range(1, len(sheets) + 1))
    for boxes in sheets.values():
        for (x1, y1, x2, y2), (a1, b1, a2, b2) in combinations(boxes, 2):
            assert max(a1 - x2, b1 - y2, x1 - a2, y1 - b2) >= cfg["gap_mm"] - 1e-10
