"""현황도에 없는 얕은 측구를 넣은 100 m 합성 직선. 실측 정확도 판정에 쓰지 않는다."""
import laspy
import numpy as np
from pyproj import CRS

from . import design_start, plan_sample, terrain, terrain_link, tin
from .design_ground_stats import COLUMNS
from .plan_base import BaseMap
from .report import write_csv


def example(folder):
    folder.mkdir(parents=True)
    plan_sample.sample(folder)
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.scales = np.array([.001]*3)
    header.add_crs(CRS.from_epsg(5187))
    cloud = laspy.LasData(header)
    x, y = np.meshgrid(np.arange(-1.75, 102, .5), np.arange(-4.75, 5, .5))
    use = ~((x == 30.25) & (y == 1.25))
    x, y = x[use], y[use]
    cloud.x, cloud.y = x, y
    cloud.z = 30+.004*x+.012*y-.24*(y == -2.25)
    cloud.classification = np.full(len(x), 2, dtype=np.uint8)
    source = folder/"지면.las"
    cloud.write(source)
    raster, dest = folder/"격자", folder/"설계 지형"
    raster.mkdir()
    dest.mkdir()
    terrain.build(source, raster, resolution=.5, gap=1.)
    tin.build(raster/"dtm.tif", dest, datum="합성", max_edge=2.)
    surface = design_start.read_surface(dest/terrain_link.FILE)
    cfg = dict(name="합성 측구 대조", crs=surface.crs, datum=surface.datum, site=False,
               terrain=dict(kind="tin_link", stage="pre_demo", reviewer="합성 시험", reason="관측과 보간 구분"),
               layer="기존 중심", reverse=False, interval=10., left=3., right=3., start_z=30.15,
               end_z=30.55, cross=-2., pavement=.35)
    rows = [dict(id=f"S{s}-{j}", observation_id=f"OBS{s}-{j}", e_m=s, n_m=y, z_m=30+.004*s+.012*y-d, role="section",
                 zone="본선", surface=kind, step_id=f"D{s}" if j < 2 else "")
            for s in range(0, 101, 10)
            for j, (y, d, kind) in enumerate([(-1.75, 0., "포장"), (-2.25, .24, "포장"),
                                               (0., 0., "포장"), (1.25, 0., "나지")])]
    write_csv(folder/"검산.csv", COLUMNS+("observation_id",), rows)
    return design_start.create(folder, BaseMap(folder/"base.dxf"), surface, cfg)
