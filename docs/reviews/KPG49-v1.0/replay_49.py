"""KPG 0.48.3 합성 반례 49-1A. 프로젝트 및 실제 현장 자료는 읽거나 변경하지 않는다.
0.48.3 소스의 의존성을 갖춘 환경에서 해당 폴더를 PYTHONPATH에 추가한 뒤 실행한다.
이 스크립트의 단언은 구판의 관측값이다. 개선판의 합격 기준은 계획서 4쪽을 따른다.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import numpy as np
import rasterio
from kpg import tin, __version__
from kpg.design_road import _terrain
from kpg.design_terrain import Terrain
from designcore.alignment import Position


def case(folder, missing):
    folder.mkdir()
    path = folder / "example.tif"
    heights = np.full((6, 6), 10.0)
    if missing:
        heights[1, 1] = np.nan
    with rasterio.open(path, 'w', driver='GTiff', width=6, height=6,
                       transform=rasterio.transform.from_origin(0, 6, 1, 1),
                       crs="EPSG:5187", nodata=np.nan, dtype="float64", count=1) as ds:
        ds.write(heights, 1)
        ds.update_tags(vertical_datum="합성")
    out = folder / 'tin'
    out.mkdir()
    stats = tin.build(path, out, datum="합성", stride=3, max_edge=10, max_slope=85)
    nodes, grid = tin._initial(path, 'EPSG:5187', '합성', 3, None)
    pts = np.asarray(list(nodes.values()), dtype=float)
    baseline = tin.triangulate(pts, [], 10, 85, grid)
    reference = Terrain(baseline)
    # 도로·단지가 공용하는 구판의 절점 파일 경로를 호출한다.
    rebuilt = _terrain(out/'nodes.csv', dict(kind='tin', path='nodes.csv',
                                              max_edge_m=10, max_slope_deg=85))
    pos = Position(0.0, 3.0, 4.25, 0.0, 1.0, 1.0, 0.0)
    control = Position(0.0, 3.0, 1.25, 0.0, 1.0, 1.0, 0.0)
    def area(model):
        a, b, c = model._xyz[model._triangles, :2].transpose(1, 0, 2)
        return float(abs(np.linalg.det(np.stack((b-a, c-a), axis=1))).sum()/2)
    assert area(reference) == stats['area_m2']
    with (out/'faces.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    assert sum(float(r['area_m2']) for r in rows if r['status']=='used') == area(reference)
    for model in (reference, rebuilt):
        assert model.section(control, 2.0, 2.0)
    data = (stats['nodes'], stats['rejected_nodata'], area(reference), area(rebuilt),
            bool(reference.section(pos, 2., 2.)), bool(rebuilt.section(pos, 2., 2.)))
    return data, (out/'nodes.csv').read_bytes()


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        print('KPG', __version__)
        a, anodes = case(Path(tmp)/'full', False)
        b, bnodes = case(Path(tmp)/'gap', True)
        print('nodes / skipped faces / source m2 / rebuilt m2 / source section / rebuilt section')
        print('full', a)
        print('gap ', b)
        print('same nodes.csv', anodes == bnodes)
        assert anodes == bnodes
        assert a == (9, 0, 25., 25., True, True)
        assert b == (9, 2, 16., 25., False, True)
