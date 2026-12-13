"""49-1, 49-2. 절점이 같은 두 격자의 유효면과 결측 위치를 복원한다."""

import json
from pathlib import Path

import numpy as np
import pytest
import rasterio

from designcore.alignment import Position
from kpg import tin, terrain_link as link, tin_mesh, terrain
from kpg.design_road import _terrain
from kpg.report import sha256
from kpg.terrain_select import select, attach

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1] / "examples" / "design"


def grid(root, n, missing=None):
    root.mkdir()
    src = root / "test.tif"
    z = np.full((n, n), 10.0)
    if missing:
        z[missing, missing] = np.nan
    with rasterio.open(
        src,
        "w",
        driver="GTiff",
        width=n,
        height=n,
        count=1,
        dtype="float64",
        nodata=np.nan,
        crs="EPSG:5187",
        transform=rasterio.transform.from_origin(0, n, 1, 1),
    ) as dst:
        dst.write(z, 1)
        dst.update_tags(vertical_datum="합성")
    out = root / "out"
    out.mkdir()
    tin.build(src, out, datum="합성", stride=3)
    return out


def test_same_nodes(tmp_path, monkeypatch):
    dirs = [grid(tmp_path / str(i), n, m) for i, (n, m) in enumerate(((6, None), (6, 1), (7, 1), (7, 5)))]
    assert all(
        (a / "nodes.csv").read_bytes() == (b / "nodes.csv").read_bytes() for a, b in [dirs[:2], dirs[2:]]
    )
    monkeypatch.setattr(tin_mesh, "Delaunay", lambda *a: pytest.fail("재분할"))
    for folder, area, north, south, y in zip(
        dirs,
        [25, 16, 27, 27],
        [True, False, False, True],
        [True, True, True, False],
        [4.25, 4.25, 5.25, 5.25],
    ):
        spec = select(folder, "pre_demo", "담당", "원본 지면")
        path = folder / link.FILE
        for _ in range(2):
            t = _terrain(path, spec)
            assert link.describe(t)["area_m2"] == area
            assert link.describe(t)["observed_pct"] is None
            for n, ok in [(y, north), (1.25, south)]:
                assert bool(t.section(Position(0, 3, n, 0, 1, 1, 0), 2, 2)) == ok


def test_seal_references_mask_and_missing_files(tmp_path):
    d = grid(tmp_path / "terrain", 6, 1)
    p = d / link.FILE
    original = p.read_bytes()
    data = json.loads(original)
    data.pop("record_sha256")
    for change in ("state", "node", "constraint", "face", "units", "source", "origin"):
        damaged = json.loads(json.dumps(data))
        if change == "state":
            next(r for r in damaged["faces"] if r[3])[3] = 0
        if change == "node":
            damaged["faces"][0][1] = -1
        if change == "constraint":
            damaged["constraints"] = [[1, 2, 3, 4, 1]]
        if change == "face":
            damaged["faces"][0] = damaged["faces"][1]
        if change == "units":
            damaged["unit"] = "ft"
        if change == "origin":
            damaged["grid"]["transform"][2] -= 0.01
        if change == "source":
            damaged["grid"]["sha256"] = "0" * 64
        link._save(p, damaged)
        with pytest.raises(ValueError):
            link.read(p)
    p.write_bytes(original)
    for key in ("horizontal_crs", "vertical_datum", "length_unit"):
        project = dict(horizontal_crs="EPSG:5187", vertical_datum="합성", length_unit="m")
        project[key] = "?"
        with pytest.raises(ValueError):
            link.read(p, project=project)
    for name in ("faces.csv", "nodes.csv", "constraints.csv"):
        path = d / name
        raw = path.read_bytes()
        path.write_bytes(raw + b"x")
        with pytest.raises(ValueError, match="지문"):
            select(d, "pre_demo", "홍", "근거")
        path.write_bytes(raw)


def test_user_selection(tmp_path):
    import shutil
    from kpg.design_document import Document

    folder = tmp_path / "구판"
    shutil.copytree(EXAMPLE, folder)
    p = folder / "road.json"
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    data["horizontal_crs"] = "EPSG:5187"
    p.write_text(json.dumps(data))
    plan = tmp_path / "break.json"
    plan.write_text(json.dumps(dict(breaklines=data["terrain"]["breaklines"])))
    dest = tmp_path / "out"
    dest.mkdir()
    tin.build(
        folder / "road_points.csv", dest, datum=data["vertical_datum"], max_edge=24, max_slope=80, plan=plan
    )
    old = sha256(p)
    out, record = attach(p, dest, tmp_path, stage="pre_demo", reviewer="확인자", reason="측량 기록 대조")
    assert sha256(p) == old
    assert record["previous_source"]["status"] == "원본 유효면 미확인"
    assert record["selection"]["reason"] == "측량 기록 대조"
    assert record["before"] == record["after"]
    assert Document(out / record["design"]).terrain.mesh.constraints
    assert Document(out / record["original"]).terrain.mesh.link is None


@pytest.mark.parametrize("gap", [0, 1])
def test_original_mask(tmp_path, gap):
    import laspy
    from pyproj import CRS

    head = laspy.LasHeader(point_format=7, version="1.4")
    head.add_crs(CRS.from_epsg(5187))
    cloud = laspy.LasData(head)
    x, y = map(np.array, zip(*[(i, j) for i in range(4) for j in range(4) if (i, j) != (1, 1)]))
    cloud.x = 0.25 + 0.5 * x
    cloud.y = 0.25 + 0.5 * y
    cloud.z = 10.0 + x * 0.01
    cloud.classification = np.full(15, 2, dtype=np.uint8)
    src = tmp_path / "cloud.las"
    cloud.write(src)
    ras = tmp_path / "raster"
    ras.mkdir()
    terrain.build(src, ras, resolution=0.5, gap=gap)
    for name in ("dtm", "dsm"):
        out = tmp_path / name
        out.mkdir()
        tin.build(ras / (name + ".tif"), out, datum="합성")
        if name == "dsm":
            with pytest.raises(ValueError, match="DSM"):
                link.read(out / link.FILE)
            continue
        _, mesh, summary = link.read(out / link.FILE)
        assert summary["observed_pct"] == 93.75
        assert summary["observed_m2"] == 3.75
        assert summary["interpolated_m2"] == gap * 0.25
        if gap:
            assert sum(mesh.area[mesh.accepted]) == 2.25
            assert link.original_only(mesh).sum() < mesh.accepted.sum()


def test_linked_patch_and_independence_across_revisions(tmp_path):
    import csv
    import shutil
    from kpg import design_ground
    from kpg.report import write_csv

    root = tmp_path / "원판"
    shutil.copytree(EXAMPLE, root)
    dest = tmp_path / "원지형"
    dest.mkdir()
    site = json.loads((root / "site.json").read_text(encoding="utf-8-sig"))
    site["horizontal_crs"] = "EPSG:5187"
    tin.build(root / "site_points.csv", dest, datum=site["vertical_datum"], max_edge=15, max_slope=70)
    site["terrain"] = select(dest, "pre_demo", "검토", "보완 전 원지형 검토")
    (root / "site.json").write_text(json.dumps(site))
    p = root / "ground.json"
    ground = json.loads(p.read_text(encoding="utf-8-sig"))
    ground["survey"]["horizontal_crs"] = site["horizontal_crs"]
    ground["patches"][0]["reason"] = "보완 실측값"
    ground["observation_history"] = dict(path="registry", initialize=True)
    p.write_text(json.dumps(ground))
    survey = root / "ground_survey.csv"
    with survey.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["observation_id"] = "O-" + r["id"]
    write_csv(survey, list(rows[0]), rows)
    out, record = design_ground.run(p, tmp_path)
    assert record["affected_sections"] == 1
    revised = link.read(out / "input" / link.FILE)[1]
    original = link.read(dest / link.FILE)[1]
    assert np.array_equal(original.triangles, revised.triangles)
    assert not original.link["revisions"]
    assert revised.link["revisions"][-1]["observations"] == record["observation_sha256"]
    old = root / "registry" / "00000001.json"
    seal = sha256(old)
    rows.reverse()
    target = next(r for r in rows if r["id"] == "G01")
    target.update(id="renamed", role="check")

    def rerun():
        write_csv(survey, list(rows[0]), rows)
        return design_ground.run(p, tmp_path)[1]

    with pytest.raises(ValueError, match="최초 관측"):
        rerun()
    target["observation_id"] = "fake"
    with pytest.raises(ValueError, match="동일 관측"):
        rerun()
    target["z_m"] = "50.091"
    result = rerun()
    assert result["status"] == "보류" and any("재관측" in t for t in result["reasons"])
    assert sha256(old) == seal
    old.write_text(old.read_text(encoding="utf-8").replace("G01", "fake"), encoding="utf-8")
    with pytest.raises(ValueError, match="관측 이력 지문"):
        rerun()


def test_independent_missing_point_and_step():
    from kpg.design_ground_stats import surface_checks

    records = [
        dict(
            role="section",
            stage="시험",
            surface="포장",
            z_m=i,
            step_id="step" if i >= 2 else "",
            delta_m=dz,
            step_error_m=None,
        )
        for i, dz in enumerate([0.03, -0.01, 0.02, None])
    ]
    row = surface_checks(records, 3)[0]
    assert row["bias_m"] == pytest.approx(0.013333333)
    assert row["rmse_m"] == pytest.approx(0.021602, abs=1e-6)
    assert row["missing_rate"] == 0.25
    assert row["valid_steps"] == 0 and row["max_step_abs_m"] is None and row["review"] == "미검증"
