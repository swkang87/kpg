"""합성 종횡단 결과의 수치가 원위치와 종이 도면에 어떻게 옮겨졌는지 대조한다."""
from concurrent.futures import CancelledError
import json
from shutil import copytree
from threading import Event

import ezdxf
import numpy as np
import pytest
import yaml

from conftest import csv_rows
from kpg.civil_sheets import DEFAULT_TEMPLATE, _design, _levels, build, validate_template
from kpg.civil_sheets_views import _window, draw_plans, draw_profiles
from kpg.config import InputError
from kpg.evidence import verify_result
from kpg.field_tasks import execute
from test_sections import E0, N0, Job, road_height


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    folder = tmp_path_factory.mktemp("civil")
    job = Job(folder)
    job.cfg["sections"].update(interval_m=10, step_m=.1, dxf_points=False)
    job.cfg["pointcloud"]["vertical_reference"] = "연습 기준면"
    off, sta = np.meshgrid(np.arange(-10, 10.01, .025), np.arange(0, 50.01, .1))
    z = road_height(off, sta)
    np.savetxt(folder/"점군.txt", np.column_stack(((E0+off).ravel(), (N0+sta).ravel(), z.ravel())), fmt="%.4f")
    config = folder / "점군 설정.yaml"
    config.write_text(yaml.safe_dump(job.cfg, allow_unicode=True), encoding="utf-8")
    return execute("cad-sheets", folder/"도면", inputs=dict(source=config), options={})


def _template(tmp_path, **custom):
    path = tmp_path/"도면 서식.json"
    path.write_text(json.dumps(custom, ensure_ascii=False), encoding="utf-8")
    return path


def _civil(folder, source, **extra):
    return execute("civil-sheets", folder, inputs={"source": source, **extra}, options={})


def test_user_template_approved_features_dxf_units_and_real_data(source, tmp_path):
    pytest.importorskip("PySide6")
    from kpg.road_features import open_result, rebuild

    before = verify_result(source)
    pending = execute("road-features", tmp_path, inputs={"source": source}, options={})
    with pytest.raises(InputError, match="승인"):
        _civil(tmp_path, source, features=pending)
    session = open_result(pending)
    assert len(session.rows) >= 3
    edits = {p["id"]: dict(decision="approve") for p in session.rows[:-2]}
    edits[session.rows[-1]["id"]] = dict(decision="exclude")
    confirmed = rebuild(session, tmp_path, edits)
    template = _template(tmp_path, author="작성자", reviewer="검토자", project="합성 가상 도로",
                         number="X-15", profile_paper="A3", vertical_scale=20, profile_scale=200,
                         section_scale=125, plan_scale=400, datum="연습 기준면")
    design = tmp_path/"계획고.csv"
    design.write_text("station_m,design_m,datum\n0,49.8,연습 기준면\n50,50.8,연습 기준면\n", encoding="utf-8-sig")
    folder = _civil(tmp_path, source, template=template, design=design, features=confirmed)
    assert before == verify_result(source)
    stats = verify_result(folder)["summary"]
    assert (stats["pages"], stats["plan_pages"], stats["profile_pages"], stats["section_pages"]) == (4, 1, 1, 2)
    assert stats["features"] == len(edits)-1 and stats["source_record"] == before["record_sha256"]
    features = csv_rows(folder / "features.csv")
    assert {p["id"] for p in features} == {r["id"] for r in session.rows[:-2]}
    assert all(r["label"] and r["decision"] == "approve" for r in features)
    assert (folder / stats["pdf"]).read_bytes().startswith(b"%PDF")
    records = csv_rows(folder / "pages.csv")
    assert all((folder/p["preview"]).is_file() for p in records)
    assert [p["drawing_no"] for p in records] == ["X-15-001", "X-15-002", "X-15-003", "X-15-004"]
    levels = csv_rows(folder/"levels.csv")
    for value, original in zip(levels, csv_rows(source/"profile.csv"), strict=True):
        assert value["ground_m"] == original["elevation_m"]
        planned = 49.8+float(value["station_m"])*.02
        assert float(value["design_m"]) == pytest.approx(planned)
        if value["ground_m"]:
            assert float(value["cut_m"])-float(value["fill_m"]) == pytest.approx(float(value["ground_m"])-planned)
    world = ezdxf.readfile(folder / "plan_world.dxf")
    assert world.units == ezdxf.units.M and not world.audit().errors
    axis = world.modelspace().query('LWPOLYLINE[layer=="AXIS"]')[0]
    np.testing.assert_allclose(axis.get_points("xy"), [(E0, N0), (E0, N0+50)], atol=1e-8, rtol=0)
    points = {tuple(p.dxf.location) for p in world.modelspace().query("POINT")}
    assert points == {tuple(float(r[k]) for k in ("easting_m", "northing_m", "elevation_m")) for r in features}
    doc = ezdxf.readfile(folder / "civil_sheets.dxf")
    assert doc.units == ezdxf.units.MM and not doc.audit().errors
    space = doc.modelspace()
    assert {"작성자", "검토자", "합성 가상 도로", "X-15-003"} <= {t.dxf.text for t in space.query("TEXT")}
    origins = csv_rows(folder/"origins.csv")
    assert len(origins) == 8
    assert [p["station"] for p in origins[2:]] == [r["station"] for r in csv_rows(source/"section_summary.csv")]
    # 50 m 노선은 1:400 평면에서 125 mm, 1:200 종단에서 250 mm. 계획고 1 m 차는 1:20에서 50 mm다.
    axis = max(space.query('LINE[layer=="AXIS"]'), key=lambda p: p.dxf.end.distance(p.dxf.start))
    assert axis.dxf.end.distance(axis.dxf.start) == pytest.approx(125)
    slope = max(space.query('LINE[layer=="DESIGN"]'), key=lambda p: p.dxf.end.distance(p.dxf.start))
    assert slope.dxf.end.x - slope.dxf.start.x == pytest.approx(250)
    assert slope.dxf.end.y - slope.dxf.start.y == pytest.approx(50)
    # 종이 좌표를 단면 원점 기준으로 되돌려 원래 지반선과 대조한다.
    first = origins[2]
    baseline = float(records[2]["dxf_x_mm"])
    ground = next(p for p in space.query('LWPOLYLINE[layer=="GROUND"]') if p[0][0] >= baseline)
    raw = np.array(ground.get_points("xy"))
    raw = (raw-[baseline+float(first["paper_x_mm"]), float(first["paper_y_mm"])])*.125 + [0, float(first["y_m"])]
    expected = [[float(p["offset_m"]), float(p["elevation_m"])] for p in csv_rows(source/"section_profile.csv")
                if p["station"] == first["station"]]
    np.testing.assert_allclose(raw, expected, atol=1e-9, rtol=0)


@pytest.mark.parametrize("options", [
    dict(typo=1), dict(plan_paper="A0"), dict(profile_scale=0), dict(section_scale=1e3),
    dict(vertical_scale=True), dict(company=" "), dict(number="=SUM(A1)"), dict(project="a\nb"),
    dict(reviewer="한"*7), dict(per_sheet=4), dict(author="%%d"), dict(datum=["미터"]),
])
def test_invalid_template(options):
    with pytest.raises(InputError):
        validate_template(options)
    assert validate_template({}) == DEFAULT_TEMPLATE


@pytest.mark.parametrize("values,datum", [
    ("0,1,Z\n0,2,Z", "Z"), ("0,1,Z\n11,2,Z", "Z"), ("1,1,Z", "Z"),
    ("0,1,Z\n10,nan,Z", "Z"), ("0,1,Z\n10,2,다른 기준", "Z"), ("0,1,Z\n10,2,Z", ""),
])
def test_invalid_design(tmp_path, values, datum):
    design = tmp_path/"설계고.csv"
    design.write_text("station_m,design_m,datum\n"+values+"\n", encoding="utf-8")
    with pytest.raises(InputError):
        _design(design, [(0, 4), (10, 5)], datum, None)


def test_gaps_interpolation_and_join_at_page_boundary():
    plan = [(1., 4.), (5., 8.)]
    original = [(0., 0.), (1., None), (2., 5.), (3., 4.), (6., 6.)]
    rows = list(_levels([], original, plan))
    assert [r["design_m"] for r in rows] == [None, 4., 5., 6., None]
    assert [r["fill_m"] for r in rows] == [None, None, 0., 2., None]
    assert _window(original, .2, 1.6) == [(1., None)]
    assert _window(plan, 2, 4) == [(2, 5.), (4, 7.)]
    assert _window(plan, 1, 3)[-1] == _window(plan, 3, 5)[0]


def test_long_routes_do_not_shrink_or_drop_stations_and_missing_heights():
    cfg = validate_template(dict(plan_scale=250, profile_scale=200, profile_paper="A3"))
    pages, warnings = [], []
    draw_plans(pages, cfg, [(0, 0), (0, 200)], [], [], [], warnings, None)
    assert len(pages) == 5
    assert all(p.origins[0]["scale_x"] == 250 for p in pages)
    rows = [dict(station=f"No.{x}", station_m=x, ground_m=1., design_m=None, fill_m=None, cut_m=None)
            for x in range(0, 201, 4)]
    pages = []
    draw_profiles(pages, cfg, [(0., 1.), (100., None), (200., 1.)], [], rows, None)
    assert len(pages) >= 4
    labels = [text for p in pages for _, _, _, _, text in p.texts if text.startswith("No.")]
    assert labels == [r["station"] for r in rows]
    # 도면 밑 범례(높이 50 mm)를 제외하고 결측 양옆의 점을 잇는 선이 없어야 한다.
    traces = [pts for p in pages for layer, pts in p.lines if layer == "GROUND" and pts[0][1] > 65]
    assert traces and all(abs(pts[0][0]-pts[-1][0]) < 3 for pts in traces)
    assert not any(layer == "DESIGN" for p in pages for layer, pts in p.lines)


def test_tamper_reference_size_and_cancel_leave_no_outputs(source, tmp_path):
    target = tmp_path/"도면"
    with pytest.raises(InputError, match="표고 기준"):
        _civil(target, source, template=_template(tmp_path, datum="다른 기준"))
    with pytest.raises(InputError, match="횡단 폭"):
        _civil(target, source, template=_template(tmp_path, section_scale=50))
    changed = copytree(source, tmp_path/"변조")
    (changed/"profile.csv").write_bytes(b"")
    with pytest.raises(InputError, match="성과품"):
        _civil(target, changed)
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        build(source, target, cancel=cancel)
    assert not list(target.iterdir())
