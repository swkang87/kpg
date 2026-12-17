"""제목 기준선과 토적표 오른쪽 정렬점의 저장·재개."""
from dataclasses import replace

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment as Align

from kpg.road_plot import defaults
from kpg.road_check import check
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_anchors_and_previous(src, tmp_path):
    cfg = replace(defaults("횡단면도"), first=1, columns=2, per_column=1, horizontal=200,
                  number_mode="자동출력", number_offset=30, rp_gap=True)
    path, info = src.publish(tmp_path, {"횡단면도":cfg})
    check(path, src)
    drawing = info["drawings"]["횡단면도"]
    assert drawing["layout"] == 4
    doc = ezdxf.readfile(path/"횡단면도.dxf")
    texts = doc.modelspace().query("TEXT")

    def point(label, align, x, y, height, occurrence=0):
        e = [e for e in texts if e.dxf.text == label][occurrence]
        a, pos, _ = e.get_placement()
        assert a == align
        assert (pos.x, pos.y, e.dxf.height) == pytest.approx((x, y, height))

    point("횡단면도", Align.LEFT, 350, 545, 10)
    point("(30)", Align.LEFT, 450, 545, 10)
    point("H:200", Align.LEFT, 730, 555, 4)
    point("V:100", Align.LEFT, 730, 545, 4)
    r = drawing["positions"][0]
    top = r["foot"]+66
    point("0+10.0000", Align.RIGHT, 226.2, top-4.5, 1.9)
    # 공종판은 절토 합계와 토사 채택이 모두 4.3이다. 두 행을 따로 검사한다.
    point("4.3", Align.RIGHT, 189.8, top-34.5, 1.9)
    point("4.3", Align.RIGHT, 189.8, top-40.5, 1.9, occurrence=1)
    old = src.draw("횡단면도", cfg, layout=3)
    title = next(e for e in old.space.query("TEXT") if e.dxf.text == "(30)")
    assert title.get_placement()[:2] == (Align.MIDDLE_CENTER, (450,550,0))


def test_equal_scale(src):
    p = src.draw("횡단면도", defaults("횡단면도"))
    assert "SCALE : 100" in [e.dxf.text for e in p.space.query("TEXT")]
