"""보간·의심 지면이 수량과 함께 드러나는지, 빈 구간이 전체 수량처럼 보이지 않는지 확인한다."""
import csv
import json

import laspy
import numpy as np
import openpyxl
from pyproj import CRS
import pytest

from kpg import design_ledger, design_road, design_terrain, ground_quality, road_sheets, terrain, terrain_link, tin
from kpg.config import InputError
from kpg.terrain_select import select
from kpg.widen_sample import sample_terrain

pytestmark = pytest.mark.unit


def _cloud(path, *, grass=None, hole=None, slope=.3):
    """동쪽으로 기운 60 x 40 m 지면. grass와 hole은 동·북 범위다."""
    r = np.random.default_rng(7)
    x, y = np.meshgrid(np.arange(0, 60, .25)+.125, np.arange(0, 40, .25)+.125)
    x, y = x.ravel(), y.ravel()
    z = 50 + slope*x + r.normal(0, .02, len(x))

    def inside(box):
        return (x > box[0]) & (x < box[1]) & (y > box[2]) & (y < box[3])
    if grass:
        z = z + np.where(inside(grass), r.uniform(0, .4, len(x)), 0)
    keep = ~inside(hole) if hole else np.ones(len(x), bool)
    head = laspy.LasHeader(point_format=6, version="1.4")
    head.add_crs(CRS.from_epsg(5187))
    head.scales = [.001]*3
    head.offsets = [200000, 600000, 0]
    las = laspy.LasData(head)
    las.x, las.y, las.z = x[keep]+200000, y[keep]+600000, z[keep]
    las.classification = np.full(keep.sum(), 2, dtype="u1")
    las.write(path)


def _mesh(root, gap=0., **cloud):
    source = root / "cloud.las"
    _cloud(source, **cloud)
    dtm, net = root / "dtm", root / "tin"
    dtm.mkdir()
    net.mkdir()
    stats = terrain.build(source, dtm, resolution=1., gap=gap)
    tin.build(dtm / "dtm.tif", net, datum="합성")
    return stats, dtm, net


def _row(face, x, y=20., half=8.):
    from designcore.alignment import Position
    pos = Position(station_m=0., e_m=200000+x, n_m=600000+y, right_e=0., right_n=-1.,
                   **{k: 0. for k in Position.__dataclass_fields__
                      if k not in ("station_m", "e_m", "n_m", "right_e", "right_n")})
    ground = [[p.offset_m, p.elevation_m] for p in face.section(pos, half, half)]
    return dict(e_m=pos.e_m, n_m=pos.n_m, right_e=0., right_n=-1., ground=ground, station_m=x, face="single")


def test_roughness_ignores_slope_but_marks_uneven_ground(tmp_path):
    stats, dtm, net = _mesh(tmp_path, slope=.8, grass=(20, 30, 15, 25))
    # 80% 경사면 자체는 거칠지 않다. 풀밭 100칸만 걸린다.
    assert 95 <= stats["dtm_rough_cells"] <= 100
    assert stats["dtm_roughness_median_m"] == pytest.approx(.02, abs=.005)
    assert (dtm / "ground_check.png").is_file()
    _, mesh, info = terrain_link.read(net / terrain_link.FILE)
    assert info["rough_m2"] == stats["dtm_rough_area_m2"] and info["rough_limit_m"] == .08
    face = design_terrain.Terrain(mesh)
    rows = [_row(face, 25.5), _row(face, 45.5)]
    before = json.dumps([r["ground"] for r in rows])
    ground_quality.annotate(face, rows)
    assert json.dumps([r["ground"] for r in rows]) == before
    assert 10 <= rows[0]["rough_m"] <= 12.01 and rows[0]["interpolated_m"] == 0
    assert rows[0]["ground_note"].startswith("의심 지면") and ground_quality.center_flagged(rows[0])
    assert rows[1]["ground_note"] == "" and not list(ground_quality.spans(rows[1]))
    assert ground_quality.summary(rows) == "지반 확인 1단면 (의심 1)"


def test_interpolated_width_and_old_terrain(tmp_path):
    stats, _, net = _mesh(tmp_path, gap=5., hole=(24, 28, 18, 22))
    assert stats["dtm_filled_cells"] == 16 and stats["dtm_rough_cells"] == 0
    path = net / terrain_link.FILE
    _, mesh, _ = terrain_link.read(path)
    face = design_terrain.Terrain(mesh)
    row = _row(face, 26.2)
    ground_quality.annotate(face, [row])
    # 칸 중심을 잇는 면이므로 빈 4 m 양쪽으로 한 칸 안쪽까지 보간의 영향을 받는다.
    assert row["interpolated_m"] == pytest.approx(5.) and row["rough_m"] == 0
    # 거칠기를 남기지 않던 지형도 열리고 보간만 표시한다.
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("record_sha256")
    for key in ("rough", "sparse", "rough_limit_m"):
        del data["grid"][key]
    terrain_link._save(path, data)
    _, mesh, info = terrain_link.read(path)
    assert "rough_m2" not in info
    old = _row(design_terrain.Terrain(mesh), 26.2)
    ground_quality.annotate(design_terrain.Terrain(mesh), [old])
    assert old["ground_note"] == row["ground_note"]
    # 관측하지 않은 칸을 거칠다고 적은 기록은 받지 않는다.
    data["grid"].update(rough=data["grid"]["valid"], sparse=data["grid"]["valid"], rough_limit_m="0.08")
    terrain_link._save(path, data)
    with pytest.raises(InputError, match="거칠기"):
        terrain_link.read(path)


def test_sparse_cells_are_unjudged_and_limit_can_be_disabled(tmp_path):
    r = ground_quality.Roughness((1, 3))
    key = np.zeros(12, int), np.repeat([0, 1], [5, 7])
    u = np.r_[np.linspace(-.4, .4, 5), np.linspace(-.4, .4, 7)]
    r.add(key, u, u, np.zeros(12))
    # 다섯 점은 부족하고, 한 줄로 놓인 일곱 점은 평면을 정할 수 없다.
    assert np.isnan(r.result(np.array([[5, 7, 0]]))).all()
    _cloud(tmp_path / "c.las", grass=(20, 30, 15, 25))
    (tmp_path / "out").mkdir()
    assert terrain.build(tmp_path / "c.las", tmp_path / "out", resolution=1., rough_limit=0)["dtm_rough_cells"] == 0


def _project(root, net):
    (root / "al.json").write_text(json.dumps(dict(
        schema_version="KPG-alignment/1", start_sta_m=0, station_interval_m=10,
        ips=[dict(e_m=200005., n_m=600020.), dict(e_m=200055., n_m=600020.)])))
    side = dict(width_m=3., slope_pct=-2., extension_m=.5)
    slope = dict(slope=dict(cut_hv=1., fill_hv=1.5, max_width_m=10.))
    path = root / "road.json"
    path.write_text(json.dumps(dict(
        schema_version="KPG-road/1", name="합성", revision="R1", alignment_id="본선", length_unit="m",
        horizontal_crs="EPSG:5187", vertical_datum="합성", alignment=dict(path="al.json"),
        terrain=dict(select(net, "pre_demo", "시험", "합성")),
        profile=[dict(station_m=0., elevation_m=50.), dict(station_m=50., elevation_m=65.)],
        templates={"기본": dict(left=side, right=side, pavement_m=.3, edges=dict(left=slope, right=slope))},
        template="기본", work_items={}), ensure_ascii=False), encoding="utf-8")
    return path


def test_flags_reach_every_quantity_document(tmp_path):
    _, _, net = _mesh(tmp_path, grass=(22, 28, 15, 25))
    path = _project(tmp_path, net)
    folder, record = design_road.run(path, tmp_path)
    flagged = [r for r in record["sections"] if r["ground_note"]]
    assert [r["station_m"] for r in flagged] == [20.] and record["quantity_complete"]
    note = flagged[0]["ground_note"]
    with (folder / "profile.csv").open(encoding="utf-8-sig") as f:
        assert [r["ground_note"] for r in csv.DictReader(f)].count(note) == 1
    book = openpyxl.load_workbook(folder / "earthwork.xlsx")
    cells = [str(c.value) for row in book["본표"] for c in row if c.value]
    assert note in cells and any("지반 확인 1단면" in c for c in cells)
    out, sheets = road_sheets.run(path, tmp_path)
    assert sheets["status"] == "review" and any(note in s for s in sheets["issues"])
    assert "지반 확인 1단면" in (out / "sections/sheets.dxf").read_text(encoding="utf-8")
    out, ledger = design_ledger.run(path, tmp_path)
    assert any(note in s for s in ledger["issues"]) and ledger["totals"]["cut_m3"] is not None
    values = [str(c.value) for row in openpyxl.load_workbook(out / "ledger.xlsx")["토적표"] for c in row]
    assert sum(note in v for v in values) == 1


def test_partial_output_never_looks_complete(tmp_path):
    # 40~50 m 사이만 비었다. 양 끝 단면은 온전하다.
    sample_terrain(tmp_path)
    from kpg.widen_task import run
    out, _ = run(tmp_path / "widen.json", tmp_path)
    project = out / "A" / "road.json"
    folder, record = design_road.run(project, tmp_path)
    part = record["partial"]
    assert not record["summaries"] and not (folder / "earthwork.xlsx").exists()
    assert (part["covered_m"], part["length_m"], part["subtotal_cut_m3"]) == (90., 100., 135.)
    (gap,) = part["gaps"]
    assert (gap["start_m"], gap["end_m"], gap["reference_cut_m3"]) == (40., 50., 15.)
    sheet = openpyxl.load_workbook(folder / "earthwork_partial.xlsx")["산정 구간"]
    assert sheet["B2"].value == sheet["B3"].value == "미산정" and "전체 수량이 아닙니다" in sheet["A1"].value
    held = [r for r in sheet.iter_rows(min_row=9, max_row=19) if r[5].value == "빠짐"]
    assert len(held) == 1 and held[0][1].value == 50 and held[0][7].value == 15
    assert "전체 수량 아님" in sheet["A20"].value
    dest, ledger = design_ledger.run(project, tmp_path, partial=True)
    assert ledger["totals"]["cut_m3"] is None and ledger["totals"]["fill_m3"] is None
    assert not (dest / "ledger.xlsx").exists()
    values = [c.value for row in openpyxl.load_workbook(dest / "ledger_partial.xlsx")["토적표"] for c in row]
    assert "빠짐" in values and "미산정" in values
    # 저장한 결과를 이전 판으로 다시 열어도 빠진 구간이 채워지지 않는다.
    assert design_ledger._previous(dest / "ledger.json", {})[0]["totals"]["cut_m3"] is None
    dest, sheets = road_sheets.run(project, tmp_path, partial=True)
    assert sheets["cut_m3"] is None and sheets["issues"][0].startswith("빠진 구간 STA 40 ~ STA 50")
    for name in ("sections/sheets.dxf", "plan/plan.dxf", "profile/profile.dxf", "plan_world.dxf"):
        assert "부분 산정" in (dest / name).read_text(encoding="utf-8")
    # 사이 지형이 비었는데 수량을 채워 넣은 결과는 토적표로 옮기지 않는다.
    record["sections"][5].update(cut_m3=15., fill_m3=0.)
    with pytest.raises(ValueError, match="구간량"):
        from kpg.ledger_sources import convert
        convert(record, partial=True)


def test_settings_saved_before_the_limit_still_open(tmp_path):
    from kpg.field_tasks import read_preset
    path = tmp_path / "settings.json"
    options = dict(ground_class=2, resolution=.5, interval=1., gap=0.)
    path.write_text(json.dumps(dict(format="KPG-settings-1", command="terrain", options=options)), encoding="utf-8")
    assert read_preset("terrain", path) == dict(options, rough_limit=.08)
    del options["gap"]
    path.write_text(json.dumps(dict(format="KPG-settings-1", command="terrain", options=options)), encoding="utf-8")
    with pytest.raises(InputError):
        read_preset("terrain", path)
