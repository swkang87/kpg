"""현재 장 사본만 발행해도 전 구간 토적표와 선택 위치를 유지한다."""
import pytest
from kpg.road_check import check
from kpg.road_plot import Options
from kpg.road_plot_dialog import Drawing, OutputName
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("mode,number", [("수동출력","15"),("자동출력","9"),("출력안함","")])
def test_page_output(app, src, tmp_path, monkeypatch, mode, number):
    kind = "횡단면도"
    cfg = Options(columns=1,per_column=2,selection=[2,0,1],number_mode=mode,number_offset=7,
                  manual_numbers="50,8")
    w = Drawing(None,src,tmp_path,kind,1,cfg)
    def choose(d):
        d.only.setChecked(True)
        d.accept()
        return d.result()
    monkeypatch.setattr(OutputName,"exec",choose)
    w.save()
    result = check(w.folder,src)
    assert w.cfg == cfg and w.stations.currentData() == 1 and w.pages.currentIndex() == 1
    assert result.report["table"]["included"] == 1
    assert result.report["table"]["totals"]["cut_m3"] == 103
    assert result.rows[1]["도면번호"] == number and result.rows[1]["쪽"] == "1"
    assert result.rows[0]["도면 포함"] == "제외"
    w.plot.positions[-1]["foot"] += 1
    with pytest.raises(ValueError, match="위치"):
        src.single_sheet(cfg, w.plot, 2)
    w.deleteLater()
