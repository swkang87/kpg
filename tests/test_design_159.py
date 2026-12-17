"""세 줄에서 선과 표의 기준점을 분리한다."""
import pytest

from kpg.road_plot import Options
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_common_level(src):
    cfg = Options(columns=3, per_column=1, rp_gap=True)
    row = src.rows[1]
    row["surface"] = row["design"] = [(x,99.2) for x,z in row["design"]]
    p = src.draw("횡단면도", cfg)
    assert [r["axis_x"] for r in p.positions] == [143,400,657]
    assert [r["ground_y"] for r in p.positions] == pytest.approx([322,320,322])
    labels = [e.get_placement()[1] for e in p.space.query("TEXT") if "+" in e.dxf.text]
    assert [v.x for v in labels] == pytest.approx([162.03333333,418.7,675.36666667])
    assert [v.y for v in labels] == pytest.approx([287.5]*3)
    legacy = src.draw("횡단면도", cfg, layout=5)
    assert legacy.positions[0]["center_x"] == 134.5
    assert legacy.positions[1]["ground_y"] == pytest.approx(321)
