"""원곡선 합성 도로를 편집하고 홈 재개 후 발행한 네 도면과 표를 연계한다."""
import csv
from copy import deepcopy
from math import pi

import pytest
from PySide6.QtCore import QSettings

from kpg import design_history, design_start, road_navigation
from kpg.road_check_dialog import Review
from kpg.road_plot import KINDS, defaults
from kpg.road_plot_dialog import Drawing
from test_design_132 import app
from test_design_139 import saved

pytestmark = pytest.mark.unit


def test_curve_edition(tmp_path, app, monkeypatch):
    p = tmp_path / "시험.ini"
    monkeypatch.setattr(road_navigation, "_settings", lambda: QSettings(str(p), QSettings.IniFormat))
    _, terrain = design_start.example(tmp_path)
    ips = [dict(e_m=0, n_m=0), dict(e_m=40, n_m=0, radius_m=10), dict(e_m=40, n_m=40)]
    cfg = dict(name="원곡선", crs="합성", datum="합성", site=False, layer="", interval=10,
               left=3, right=3, cross=0, pavement=0, start_z=29, end_z=29, reverse=False,
               terrain=dict(kind="tin", max_edge_m=30, max_slope_deg=70), plan=dict(start_sta_m=0, ips=ips))
    doc = design_start.create(tmp_path, None, design_start.read_surface(terrain), cfg)
    state = deepcopy(doc.initial)
    state.project["templates"]["기본"]["left"]["width_m"] = 3.5
    folder, _ = doc.save(state, tmp_path)
    restored = design_history.open_folder(folder)[1]
    assert restored.alignment == state.alignment
    assert restored.project["templates"] == state.project["templates"]
    src = saved(folder / "history.json")
    out, report = src.publish(tmp_path, {k: defaults(k) for k in KINDS})
    total = (60 + 5*pi)*6.5
    assert report["table"]["totals"]["cut_m3"] == pytest.approx(total)
    rows = list(csv.reader((out / "도면측점표.csv").read_text(encoding="utf-8-sig").splitlines()))[1:]
    assert len(rows) == 10 and float(rows[5][1]) == pytest.approx(30+5*pi)
    assert sum(float(r[6]) for r in rows[1:]) == pytest.approx(total)
    road_navigation.remember_publication(src, out)
    kind = "횡단면도"
    view = Drawing(None, saved(folder / "history.json"), tmp_path, kind, 5, defaults(kind))
    review = Review(view)
    assert review.result.same and review.files.rowCount() == 4 and review.combo.currentData() == 5
    assert review.status.text().startswith("직전 발행") and not view.folder
    (out / "도면측점표.csv").write_bytes(b"changed")
    blocked = Review(view)
    assert blocked.result is None and not blocked.go.isEnabled()
    road_navigation.remember_publication(src, tmp_path / "다른 위치" / out.name)
    assert road_navigation.last_publication(src) is None
    for entry in (["다른 지문", out.name], [src.tracked[src.path], "../" + out.name], [], [3]):
        road_navigation._settings().setValue("road/lastPublication", entry)
        assert road_navigation.last_publication(src) is None
