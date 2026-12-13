"""실측 자료를 쓰지 않는 100 m 가변폭 도로와 분리된 시설물·제외부 예제."""

from .plan_sample import sample, sample_section
from .plan_base import read_dxf
from .design_task import _save


def sample_widen(folder):
    spec = sample(folder)
    base = folder / "base.dxf"
    doc = read_dxf(base)
    space = doc.modelspace()
    for e in list(space):
        if e.dxf.layer not in ("기존 중심", "지형선"):
            space.delete_entity(e)

    def path(layer, points, close=False):
        return space.add_lwpolyline(points, close=close, dxfattribs={"layer": layer}).dxf.handle

    def rect(layer, a, b, c, d):
        return path(layer, [(a, c), (b, c), (b, d), (a, d)], True)

    path("기존 포장", [(0, 1.5), (50, 1.8), (100, 1.5)])
    path("기존 포장", [(0, -1.5), (50, -2.2), (100, -1.5)])
    rect("건축물", 20, 30, 2.5, 4.5)
    rect("건축물", 70, 80, -4.5, -3.5)
    path("담장", [(40, -2.5), (52, -2.5)])
    path("담장", [(48, -2.5), (60, -2.5)])
    outer = rect("지적선", 0, 100, 2, 6)
    hole = rect("지적선", 32, 36, 2.25, 2.75)
    doc.saveas(base)
    spec.pop("width")
    spec.update(
        format="KPG-widen/1",
        name="합성 도로 100 m · 가변폭 확장 검토",
        target_m=6.0,
        observed=dict(layer="기존 포장", purpose="existing_observed", max_width_m=8.0),
        holes={outer: [hole]},
        section=dict(sample_section(), removal_m=0.0),
        options={k: dict(removal=dict(depth_m=0.1, ranges=None, ground_stage="before")) for k in "ABCDE"},
    )
    spec["options"]["D"].update(taper=[[20, 0], [50, 1]])
    spec["options"]["E"].update(axis=dict(points=[[0, 0.5], [100, 0.5]]))
    _save(folder / "widen.json", spec)
    return spec


def sample_terrain(folder, *, missing=True):
    """두 측선 사이에서만 2 × 2 m가 빠지는 지형. 측선 자체는 모두 유효하다."""
    import numpy as np
    import rasterio
    from . import tin, terrain_select

    spec = sample_widen(folder)
    base = folder / "base.dxf"
    drawing = read_dxf(base)
    for entity in drawing.modelspace().query('LWPOLYLINE[layer=="기존 포장"]'):
        y = entity[0][1]
        entity.set_points([(-10, y), (110, y)])
    drawing.saveas(base)
    spec.update(name="합성 도로 100 m · 지형 피복", horizontal_crs="EPSG:5187", interval_m=10.0)
    spec["section"].update(
        datum="합성", fixed_edges=True, start_z_m=100.0, end_z_m=100.0, slope_pct=0.0, pavement_m=0.0
    )
    path = folder / "grid.tif"
    z = np.full((13, 101), 100.3)
    if missing:
        z[3, 45] = np.nan
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=101,
        height=13,
        dtype="float64",
        count=1,
        crs=spec["horizontal_crs"],
        nodata=np.nan,
        transform=rasterio.transform.from_origin(-0.5, 6.5, 1, 1),
    ) as dst:
        dst.write(z, 1)
        dst.update_tags(vertical_datum="합성")
    out = folder / "tin"
    out.mkdir()
    tin.build(path, out, datum="합성", stride=2)
    spec["terrain"] = terrain_select.select(out, "pre_demo", "합성 예제", "철거 전 격자에서 만든 검토 삼각망")
    spec["terrain"].update(path="tin/terrain.kpgtin", selected_at="2026-12-13T00:00:00+00:00")
    _save(folder / "widen.json", spec)
    return spec
