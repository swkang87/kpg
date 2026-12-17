"""횡단 배치 점검과 두 발행판의 표 대조."""
from copy import deepcopy
import pytest

from kpg import road_plot as plot
from kpg.road_check import check, changes
from kpg.road_layout import check_section
from test_design_132 import app
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_multiple_and_notes(src):
    p = src.draw("횡단면도", plot.Options(columns=1, per_column=1))
    assert [r["page"] for r in p.layout_checks] == [1, 2, 3]
    assert not any(r["notes"] for r in p.layout_checks)
    pos = dict(p.positions[0], label="가"*50)
    p = plot.Plot("횡단면도")
    p.text("표내용문자", (2, 100), pos["label"])
    for x in (90, 92):
        p.text("인출문자", (x, 150), "3.00/100.00", 2, 17, 13)
    p.text("표내용문자", (42, 88), "12345678.12345678", 2, width=4)
    notes = check_section(pos, p.space, (0, 0, 160, 240), True)["notes"]
    for term in ("겹침", "표가", "측점명", "압축", "벗어날"):
        assert any(term in note for note in notes)


def emit(src, folder, **kwargs):
    out, _ = src.publish(folder, {"횡단면도": plot.Options(**kwargs)})
    return check(out, src)


def test_delta(src, tmp_path):
    a = emit(src, tmp_path)
    b = emit(src, tmp_path, first=1, last=1)
    diff = changes(a, b)
    assert [row[1] for row in diff] == ["출력 범위"]*2
    before = deepcopy(a)
    before.rows[1]["계획고(m)"] = "99.2"
    before.rows[1]["토사 채택(㎡)"] = ""
    before.rows[2]["앞 구간 절토(㎥)"] = "54"
    before.report["table"]["review"] = ["선택 확인"]
    diff = changes(before, b)
    assert ("0+10.0000", "단면", "토사 채택(㎡)", "공란", "4.3") in diff
    assert any(r[0] == "0+20.0000" and r[1] == "앞 구간" for r in diff)
    assert any(r[1] == "검토 이전만" for r in diff)
    with pytest.raises(ValueError, match="다른 발행"):
        changes(a, a)
    before.report.pop("project_key")
    with pytest.raises(ValueError, match="노선"):
        changes(before, b)
    b.rows = []
    with pytest.raises(ValueError, match="측점표"):
        changes(a, b)


def test_navigation(src, tmp_path, app, monkeypatch):
    from kpg.road_check_dialog import Review, Difference, LayoutReview
    from kpg.road_plot_dialog import Drawing
    old = emit(src, tmp_path, first=1, last=1)
    now = emit(src, tmp_path)
    v = Drawing(None, src, tmp_path, "횡단면도", 1, plot.Options())
    v.folder = now.folder
    r = Review(v)
    d = Difference(r)
    d.path.setText(str(old.folder))
    d.load()
    assert d.table.rowCount() == 2 and d.go.isEnabled()
    d.path.setText(str(tmp_path))
    assert not d.go.isEnabled() and d.table.rowCount() == 0
    def move(dialog):
        dialog.table.selectRow(2)
        return 2
    monkeypatch.setattr(LayoutReview, "exec", move)
    assert not v.layout_review() and v.stations.currentData() == 2
    v.deleteLater()


def test_warning_cancel(src, tmp_path, app, monkeypatch):
    from kpg.road_check_dialog import LayoutReview
    from kpg.road_plot_dialog import Drawing, OutputName, OutputForm
    src.rows[1]["entered_ground"] = [(-3, 100), (-2.55, 100), (0, 100), (3, 100)]
    view = Drawing(None, src, tmp_path, "횡단면도", 1, plot.Options())
    assert view.plot.layout_checks[1]["notes"]
    monkeypatch.setattr(OutputName, "exec", lambda d: (d.accept(), True)[1])
    monkeypatch.setattr(OutputForm, "exec", lambda d: True)
    monkeypatch.setattr(LayoutReview, "exec", lambda d: 0)
    view.save()
    assert not list(tmp_path.glob("road-cad-*"))
    view.deleteLater()
