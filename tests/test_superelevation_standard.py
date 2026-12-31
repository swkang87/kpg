"""완화곡선 전체의 편경사 접속, 설계속도별 접속설치율, 지반에 묻히는 성토 소단. 정답은 손계산이다."""
from copy import deepcopy

import pytest

from designcore.alignment import build_road_alignment
from designcore.road_materials import calculate_section
from designcore.superelevation import automatic, calculate, ratio_limit
from test_design_132 import app
from test_design_182 import doc

pytestmark = pytest.mark.unit


def curve(a=None, sign=1):
    ip = dict(e_m=300, n_m=0, radius_m=300)
    if a:
        ip["spiral_a_m"] = a
    return build_road_alignment([dict(e_m=0, n_m=0), ip, dict(e_m=500, n_m=200*sign)])


@pytest.mark.parametrize("sign", [1, -1])
def test_long_spiral_carries_whole_transition(sign):
    # 1/150, 3.5 m, 8%p의 필요 길이 42 m보다 완화곡선 75 m가 길다.
    line = curve(150, sign)
    c = line.curves[0]
    assert c.bc_m-c.ts_m == pytest.approx(75)
    stations = [c.ts_m-5, c.ts_m, c.ts_m+18.75, c.ts_m+37.5, c.bc_m, c.ec_m, c.ec_m+37.5, c.st_m]
    for rows in (automatic(line, stations, width=3.5, speed=80).rows,
                 calculate(line, stations, width=3.5, ratio=150.)):
        outer = [r[2 if sign > 0 else 1] for r in rows]
        inner = [r[1 if sign > 0 else 2] for r in rows]
        assert outer == pytest.approx([-2, -2, 0, 2, 6, 6, 2, -2])
        assert inner == pytest.approx([-2, -2, -2, -2, -6, -6, -2, -2])


def test_short_spiral_keeps_required_length():
    line = curve(100)
    c = line.curves[0]
    assert c.bc_m-c.ts_m == pytest.approx(100/3)
    rows = automatic(line, [c.bc_m-42, c.bc_m-21, c.bc_m], width=3.5, speed=80).rows
    assert [r[2] for r in rows] == pytest.approx([-2, 2, 6])


def test_speed_sets_ratio():
    assert [ratio_limit(v) for v in range(20, 121, 10)] == [85, 95, 105, 115, 125, 135, 150, 160, 175, 185, 200]
    for speed in (0, 25, 130, True, "80", float("nan")):
        with pytest.raises(ValueError, match="설계속도"):
            ratio_limit(speed)
    line = curve()
    at = [line.curves[0].bc_m-21]
    assert automatic(line, at, width=3.5, speed=80).rows[0][2] == pytest.approx(2)
    assert automatic(line, at, width=3.5, speed=80, ratio=300.).rows[0][2] == pytest.approx(4)


def test_reverse_long_spiral_stops():
    ips = [dict(e_m=0, n_m=0), dict(e_m=150, n_m=0, radius_m=100, spiral_a_m=70),
           dict(e_m=260, n_m=80, radius_m=100), dict(e_m=450, n_m=80)]
    line = build_road_alignment(ips)
    pivot = (line.curves[0].ec_m+line.curves[1].bc_m)/2
    with pytest.raises(ValueError, match="완화곡선"):
        automatic(line, [0], width=1, speed=40, pivot=pivot)
    # 직접 입력도 같은 이유로 멈춘다. 두 번째 원호 바로 뒤를 종점으로 둬 다른 조건은 만족시킨다.
    ips[-1] = dict(e_m=line.at(line.curves[1].ec_m).e_m+.01, n_m=80)
    line = build_road_alignment(ips)
    with pytest.raises(ValueError, match="완화곡선"):
        calculate(line, [0], width=1, ratio=1., pivot=line.curves[1].ec_m)


def template(fill_bench=((1, -.02),)):
    from kpg.road_mass_example import standard
    t = standard()
    for name in ("left", "right"):
        t[name]["bands"] = [dict(kind="lane", width_m=5, slope_pct=0)]
    t["slopes"]["fill_bench"] = [list(p) for p in fill_bench]
    return t


def fill(ground, fh, **kw):
    return calculate_section(ground, fh, template(**kw), {}, "pre_demo")


def test_buried_fill_bench_ends_on_ground():
    # 5 m 내려간 (12.5, 0.01)에서 1 m에 0.02 m 내려가는 소단은 중간인 13.0 m에서 평지에 닿는다.
    r = fill([[-40, 0], [40, 0]], 5.01)
    assert r["design"][-2:] == [pytest.approx((12.5, .01)), pytest.approx((13, 0))]
    assert r["design"][0] == pytest.approx((-13, 0))
    # 노면 끝까지의 본체와 사면에서 포장 0.4 m를 뺀 값에 소단 삼각형을 더한다.
    pavement = (10+10+2*.6)/2*.4
    total = 10*5.01 + 2*7.5*(5.01+.01)/2 + 2*.5*.01/2 - pavement
    assert r["raw_m2"]["subgrade"]+r["raw_m2"]["embankment"] == pytest.approx(total)
    assert r["raw_m2"]["soil"] == 0


@pytest.mark.parametrize("ground,end", [
    ([[-40, 0], [12.7, 0], [12.7, .5], [40, .5]], 12.7),   # 소단 도중의 수직 단차
    ([[-40, 0], [13.5, 0], [13.5, 1], [40, 1]], 13.5),     # 소단 끝과 같은 거리의 단차
    ([[-40, 0], [12.6, 0], [12.9, .6], [13.2, 0], [40, 0]], None),  # 소단을 뚫는 좁은 둔덕
])
def test_bench_first_contact(ground, end):
    r = fill(ground, 5.2)
    x, z = r["design"][-1]
    if end is None:
        # 0.2 - 0.02t = 2(t-0.1)
        end = 12.5+.4/2.02
    assert (x, z) == pytest.approx((end, .2-.02*(end-12.5)))


def test_bench_end_and_ditch():
    # 소단 끝점이 지반과 같으면 같은 점을 두 번 넣지 않는다.
    r = fill([[-40, 0], [40, 0]], 5.02)
    assert r["design"][-1] == pytest.approx((13.5, 0))
    # 배수로의 수직면이 지반에 닿는다.
    r = fill([[-40, 0], [40, 0]], 5.1, fill_bench=((.5, 0), (.5, -.3), (1, -.3)))
    assert r["design"][-1] == pytest.approx((13, 0))
    # 지반에 닿지 않는 소단은 전과 같이 아래 사면으로 이어진다.
    assert fill([[-40, 0], [40, 0]], 6)["design"][-1] == pytest.approx((13.5+.98*2, 0))


def test_dialog_ratio_follows_speed(doc, app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit
    from kpg.design_editor import DesignEditor
    from kpg.road_detail_dialog import DetailDialog
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"복구")
    editor = DesignEditor()
    editor._mount(doc)
    d = DetailDialog(editor)
    d.state = deepcopy(d.state)
    d.state.alignment["ips"] = [dict(e_m=0, n_m=0), dict(e_m=300, n_m=0, radius_m=300), dict(e_m=500, n_m=200)]
    for side in ("left", "right"):
        d.state.project["templates"]["기본"][side]["width_m"] = 10.25

    def edit(dlg):
        fields = {w.accessibleName(): w for w in dlg.findChildren(QLineEdit)}
        speed, ratio = fields["설계속도 (km/h)"], fields["접속설치율 1 /"]

        def warned():
            return any("제21조와" in w.text() for w in dlg.findChildren(QLabel))
        assert ratio.text() == "85"
        for text in ("8", "80"):
            speed.setText(text)
        assert ratio.text() == "150" and not warned()
        ratio.setText("100")
        assert warned()
        speed.setText("60")
        assert ratio.text() == "100" and warned()
        speed.setText("40")
        ratio.setText("105")
        assert not warned()
        speed.setText("80")
        assert ratio.text() == "150"
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    monkeypatch.setattr(QDialog, "exec", edit)
    d.calc.click()
    assert not d.error.text() and d.plan_inputs["ratio"] == "150"
    d.reject()
    editor.close()
