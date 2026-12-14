"""60~63차. 원본 프로그램이나 설계 파일이 필요 없는 독립 수치 검산."""
from copy import deepcopy
import json
from math import cos, pi, sin
from pathlib import Path
import shutil

import ezdxf
from openpyxl import load_workbook
import pytest

from designcore.alignment import build_alignment, build_road_alignment
from designcore.road_materials import ITEMS, calculate_section
from designcore.road_mass import ledger
from designcore.road_slopes import crossing
from kpg import design_road
from kpg.road_mass import compute
from kpg.road_mass_example import example, from_road, standard

pytestmark = pytest.mark.unit


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("side", [1, -1])
def test_clothoid(side):
    ips = [dict(e_m=0,n_m=0), dict(e_m=80,n_m=0,radius_m=40,spiral_a_m=20),
           dict(e_m=80,n_m=80*side)]
    with pytest.raises(ValueError):
        build_alignment(ips)
    line = build_road_alignment(ips, 3)
    c, = line.curves
    assert c.bc_m-c.ts_m == pytest.approx(10)
    assert c.st_m-c.ec_m == pytest.approx(10)
    assert c.arc_length_m == pytest.approx(20*pi-10)
    assert line.end_sta_m == pytest.approx(163-2*c.tangent_length_m+20*pi+10)
    for s, a in ((c.ts_m, 0), (c.ts_m+5, 1/32), (c.bc_m, 1/8), (c.ec_m, pi/2-1/8),
                 (c.st_m-5, pi/2-1/32), (c.st_m, pi/2)):
        p = line.at(s)
        assert (p.tangent_e,p.tangent_n) == pytest.approx((cos(a),side*sin(a)), abs=1e-11)
        before = line.at(s-1e-5)
        assert ((p.e_m-before.e_m)*1e5,(p.n_m-before.n_m)*1e5) == pytest.approx(
            (p.tangent_e,p.tangent_n), abs=2e-7)
    for a in (0, -1, 100):
        ips[1]["spiral_a_m"] = a
        with pytest.raises(ValueError):
            build_road_alignment(ips)


def flat():
    t = standard()
    t["pavement"] = dict(asphalt_m=0, base_m=0, subbase_m=0)
    t["subgrade_m"] = .5
    for name in ("left", "right"):
        t[name] = dict(bands=[dict(kind="lane", width_m=3, slope_pct=0)])
    return t


def section(z, t=None, **station):
    return calculate_section([[-50,z], [50,z]], 100, t or flat(), station, "pre_demo")


def test_rock_separate_slope_rates():
    t = flat()
    t["slopes"].update(ripping_hv=1, blasting_hv=.5, cut_hv=2)
    rocks = [[[-15,z], [15,z]] for z in (102,101)]
    r = section(103,t,rock_lines=rocks)
    assert r["design"][-3:] == [(3.5,101), (4.5,102), (6.5,103)]
    assert r["raw_m2"] == pytest.approx(dict(soil=11, ripping=8, blasting=6.5, subgrade=0, embankment=0))
    assert not r["warnings"]
    with pytest.raises(ValueError):
        section(103,t,rock_lines=rocks[::-1])
    with pytest.raises(ValueError):
        section(103,t,rock_lines=rocks[:1])
    assert "소단" in section(107)["events"]["right"]
    assert "배수 구조물" in section(113)["events"]["left"]
    assert "성토 소단" in section(93)["events"]["right"]


def test_removal_recovers_shallow_fill_once():
    strips = [dict(start_m=-2,end_m=2,depth_m=.2)]
    r = section(100.1, removal=strips)
    assert r["waste_m2"] == pytest.approx(.8)
    assert r["raw_m2"]["soil"] == pytest.approx(.21)
    assert r["raw_m2"]["subgrade"] == pytest.approx(.4)
    full = section(100.1, removal=[dict(start_m=-3, end_m=3, depth_m=.2)])
    assert full["raw_m2"]["soil"] == 0
    assert full["waste_m2"] == pytest.approx(1.2)
    assert full["raw_m2"]["subgrade"] == pytest.approx(.6)
    assert crossing([(0,3),(1,3),(1,0),(3,0)], (0,0), 1) == (1,1)
    with pytest.raises(ValueError,match="중복"):
        calculate_section([[-8,101],[8,101]],100,flat(),dict(removal=strips),"post_demo")
    with pytest.raises(ValueError,match="겹"):
        section(102,removal=strips*2)


@pytest.mark.parametrize("kind", ["wall","curb","L","U","ditch"])
def test_structures_and_step(kind):
    t = flat()
    t["left"]["structures"] = [dict(kind=kind, when="cut",path=[[0,.25],[.25,.25]])]
    t["right"]["bands"].append(dict(kind="walk", width_m=1.25, slope_pct=2))
    assert section(101,t)["events"]["left"] == [kind]
    r = section(99,t,step=dict(target="embankment",path=[[-1,99],[0,98],[1,99]]))
    assert r["surface"][-1] == pytest.approx((4.25,100.025))
    assert r["events"]["left"] == [] and r["step_m2"] == 1.
    assert r["raw_m2"]["embankment"]-section(99,t)["raw_m2"]["embankment"] == pytest.approx(1)


def test_formation_and_vertical_thickness():
    t = flat()
    t["fill_basis"] = "formation"
    t["pavement"].update(asphalt_m=.1, base_m=.2, subbase_m=.2)
    r = section(98,t)
    assert r["formation"][-2] == (3.75,99.5)
    assert r["bottom"][-2] == (4.5,99)
    assert r["raw_m2"]["embankment"] == pytest.approx(10.5)
    assert r["raw_m2"]["subgrade"] == pytest.approx(4.125)
    assert section(102,t)["raw_m2"]["soil"] == pytest.approx(21.25)


def row(s, area, face="single"):
    return dict(station_m=s, face=face, raw_m2=dict.fromkeys(ITEMS,0.)|{"soil":area}, waste_m2=0.)


def test_area_then_length_then_conversion():
    p = dict(area_digits=1, converted_digits=2)
    rows = [row(0,2), row(10,4,"before"), row(10,8,"after"), row(15,10)]
    t = ledger(rows,p,"본선")
    assert t["cut_m3"] == 75 and t["haul_m3"] is t["converted_m3"] is None
    rows[2].update(manual_m2=dict(soil=9), note="단면 보정")
    assert ledger(rows,p,"본선")["cut_m3"] == 77.5
    assert [r["cut_m3"] for r in rows] == [0,30,0,47.5]
    rows[2]["manual_m2"]["soil"] = 0
    assert ledger(rows,p,"본선")["cut_m3"] == 55
    rows[2]["manual_m2"]["soil"] = None
    assert ledger(rows,p,"본선")["cut_m3"] == 75
    p.update(factors=dict.fromkeys(ITEMS,1.05), loose_factors=dict(soil=1.2,ripping=1.3,blasting=1.4))
    t = ledger([row(0,.05),row(1,.05),row(2,.05)],p,"본선")
    assert t["cut_m3"] == .2 and t["cumulative_m3"] == .22
    assert t["haul_m3"]["soil"] == pytest.approx(.22/1.05*1.2)


def test_same_number_twice_and_negative():
    rows = [row(0,0),row(20,0),row(40,0)]
    p = dict(area_digits=None, converted_digits=None)
    for r in rows:
        r["raw_m2"]["embankment"] = 10.
    d = dict(target="embankment", evidence="실연장", extras=[dict(id="X",kind="foundation",
             source="합성 설계",volume_m3=12)])
    rows[1]["deduction"] = d
    assert ledger(rows,p,"본선")["fill_m3"] == 388
    rows[2]["deduction"] = d
    with pytest.raises(ValueError,match="중복"):
        ledger(rows,p,"본선")
    d["extras"][0]["volume_m3"] = 201
    with pytest.raises(ValueError):
        ledger(rows,p,"본선")


def test_outputs_and_copy(tmp_path):
    p = example(tmp_path/"실습 자료")
    folder, rec = design_road.run(p,tmp_path)
    assert rec["quantity_complete"] and len(rec["sections"]) == 12
    assert rec["summaries"][0]["deduction_m3"] == pytest.approx(pi*.2**2*9)
    assert rec["summaries"][0]["waste_m3"] == pytest.approx(24)
    assert rec["sections"][5]["length_m"] == 0
    assert (folder/"road.png").stat().st_size and (folder/"fieldbook.csv").stat().st_size
    drawing = ezdxf.readfile(folder/"road.dxf")
    assert not drawing.audit().errors
    assert len(drawing.modelspace().query('LWPOLYLINE[layer=="횡단_발파암"]')) == 12
    book = load_workbook(folder/"earthwork.xlsx",data_only=True)
    assert book["요약"]["B10"].value == pytest.approx(1250.1)
    assert book["요약"]["B12"].value == pytest.approx(rec["summaries"][0]["net_m3"])
    assert book["구간 토량"]["C9"].value == 0
    assert book["환산 누계"]["O15"].value == rec["summaries"][0]["cumulative_m3"]
    assert load_workbook(folder/"earthwork.xlsx")["구간 토량"]["M5"].value == "=(H4+H5)*C5/2-O5"
    dest = shutil.copytree(folder/"input",tmp_path/"복사")
    _, again = design_road.run(dest/"project.json",tmp_path)
    assert rec["sections"] == again["sections"]
    (dest/"terrain.json").write_bytes(b"{}")
    with pytest.raises(ValueError,match="SHA-256"):
        design_road.run(dest/"project.json",tmp_path)


def test_hold_and_no_extrapolation(tmp_path):
    p = example(tmp_path)
    d = read(p)
    d["stations"][0]["rock_lines"] = [[[-5,z],[5,z]] for z in (95,94)]
    d["policy"] = dict(area_digits=None,converted_digits=None)
    write(p,d)
    folder, r = design_road.run(p,tmp_path)
    assert not r["quantity_complete"] and "암선" in r["issues"][0]
    b = load_workbook(folder/"earthwork.xlsx",data_only=True)
    assert "확인" in b["요약"]["A1"].value
    assert "암선" in b["검토"]["H4"].value and b["요약"]["B15"].value == "미검토"
    d["stations"] = [dict(station_m=0),dict(station_m=100)]
    mesh = read(p.parent/"terrain.json")
    mesh["triangles"].pop(10)
    write(p.parent/"terrain.json",mesh)
    with pytest.raises(ValueError,match="지형 결측"):
        compute(d,p.parent,{})
    mesh["triangles"].append(mesh["triangles"][0])
    write(p.parent/"terrain.json",mesh)
    with pytest.raises(ValueError,match="중첩"):
        compute(d,p.parent,{})


def test_auto_stations_and_dxf_lines(tmp_path):
    d = read(example(tmp_path))
    del d["stations"]
    drawing = ezdxf.new(units=ezdxf.units.M)
    m = drawing.modelspace()
    m.add_line((0,0),(100,0),dxfattribs={"layer":"중심"})
    for y in range(-15,16,3):
        m.add_line((0,y,101+y*.02),(100,y,101+y*.02),dxfattribs={"layer":"지형"})
    drawing.saveas(tmp_path/"입력.dxf")
    d.update(alignment=dict(path="입력.dxf",layer="중심",start_sta_m=0,station_interval_m=20),
             terrain=dict(kind="lines",path="입력.dxf",layer="지형",max_gap_m=4),
             profile=[dict(station_m=0,elevation_m=100),dict(station_m=45,elevation_m=100.9,curve_length_m=20),
                      dict(station_m=100,elevation_m=99.8)])
    result = compute(d,tmp_path,{})
    rows = result["sections"]
    assert [r["station_m"] for r in rows] == [0,20,35,40,45,55,60,80,100]
    assert rows[4]["design_z_m"] == pytest.approx(100.8)
    assert rows[4]["ground"][0][1] == pytest.approx(101.3)
    assert rows[4]["ground"][-1][1] == pytest.approx(100.7)


def test_import_excludes_hidden_rules(tmp_path):
    path = Path(__file__).parents[1]/"examples/design/road.json"
    d = read(path)
    converted = from_road(d,path,{})
    assert d == read(path)
    assert converted["schema_version"] != d["schema_version"]
    assert [s["face"] for s in converted["stations"] if s["station_m"]==60] == ["before","after"]
    with pytest.raises(ValueError,match="지형 결측"):
        compute(converted,path.parent,{})
    with pytest.raises(ValueError,match="사면 미교차"):
        compute(dict(converted,survey_half_m=7),path.parent,{})
    points = tmp_path/"충분한 폭.csv"
    points.write_text("id,e_m,n_m,z_m\n" + "".join(
        f"P{i},{x},{y},50\n" for i,(x,y) in enumerate(
            ( (x,y) for x in range(0,121,5) for y in range(-15,16,5) ))), encoding="utf-8")
    converted["terrain"].update(path=str(points),breaklines=[[f"P{n}" for n in range(3,175,7)]])
    result = compute(converted,path.parent,{})
    assert result["sections"][0]["waste_m2"] == pytest.approx(.48)
    assert not result["quantity_complete"]  # 절점 CSV는 유효 원면을 증명하지 않는다.
    with pytest.raises(ValueError):
        from_road(dict(d,section_edits=[{}]),path,{})


def test_protected_schedule(tmp_path):
    p = example(tmp_path)
    d = read(p)
    for face in ("before", "single"):
        data = deepcopy(d)
        data["stations"][5]["face"] = face
        with pytest.raises(ValueError, match="직전"):
            compute(data,p.parent,{})
    e = dict(station_m=40,face="after",manual_m2=dict(soil=0))
    with pytest.raises(ValueError,match="사유"):
        compute(dict(d,edits=[e]),p.parent,{})
    with pytest.raises(ValueError,match="대상"):
        compute(dict(d,edits=[dict(e,station_m=42)]),p.parent,{})


def test_edit_manual_and_clear(tmp_path,monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.road_mass_dialog import MassDialog
    app = QApplication.instance() or QApplication([])
    p = example(tmp_path)
    _, base = design_road.run(p,tmp_path)
    old = p.read_bytes()
    q = MassDialog(None,p,tmp_path,base)
    q.section.setCurrentIndex(5)
    q.manual["subgrade"][2].setText("0")
    q.note.setText("직후 단면 수동 검산")
    q.save()
    assert q.saved and old == p.read_bytes()
    _, second = design_road.run(q.saved,tmp_path)
    assert second["sections"][:5] == base["sections"][:5]
    assert [r["volume_m3"] for r in second["sections"][7:]] == [
        r["volume_m3"] for r in base["sections"][7:]]
    assert second["summaries"][0]["fill_m3"] == pytest.approx(base["summaries"][0]["fill_m3"]-8.3)
    view = MassDialog(None,q.saved,tmp_path,second)
    view.section.setCurrentIndex(5)
    view.manual["subgrade"][2].clear()
    view.note.setText("자동값 복원")
    view.save()
    _, third = design_road.run(view.saved,tmp_path)
    assert third["summaries"] == base["summaries"]
    assert app and old == p.read_bytes()


def test_attached_terrain_and_datum(tmp_path):
    import numpy as np
    import rasterio
    from kpg import tin, terrain_select
    from kpg.config import InputError
    src = tmp_path/"합성.tif"
    with rasterio.open(src, "w", driver="GTiff", width=125, height=41, count=1, dtype="float64",
                       transform=rasterio.transform.from_origin(-10,20,1,1), crs="EPSG:5187") as out:
        out.write(np.full((41,125),101.),1)
        out.update_tags(vertical_datum="합성")
    dest = tmp_path/"지형"
    dest.mkdir()
    tin.build(src, dest, datum="합성", stride=4)
    data = read(example(tmp_path))
    data.pop("stations")
    data.update(terrain=terrain_select.select(dest,"pre_demo","담당자","합성 지형"),
                horizontal_crs="EPSG:5187",vertical_datum="합성")
    result = compute(data,tmp_path,{})
    assert result["quantity_complete"] and len(result["sections"]) == 11
    assert result["sections"][3]["ground_z_m"] == pytest.approx(101.)
    with pytest.raises(InputError):
        compute(dict(data,vertical_datum="다른 표고"),tmp_path,{})
