"""13~16차 합성 자료. python -m examples.advanced_demo "새 연습 폴더"로 만든다."""
import argparse
import json
import math
from pathlib import Path

import laspy
import numpy as np
from PIL import Image
from pyproj import CRS
import rasterio
from rasterio.transform import from_origin

from kpg.engine import CLOUD, ORTHO


def _json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _surface(x, y):
    return 10 + .022*x + .008*y + .47*np.sin((x+2*y)/12) + .3*np.cos(y/4)


def _ground(path, z):
    with rasterio.open(path, "w", driver="GTiff", width=128, height=96, count=1,
                       transform=from_origin(499968, 48, .5, .5), dtype="float32", nodata=-9999,
                       crs="EPSG:32652", compress="deflate") as ds:
        ds.write(z.astype("float32"), 1)
        ds.set_band_unit(1, "m")
        ds.update_tags(vertical_datum="합성 기준 Z")


def _scene(root, *, wire=False):
    # 중앙 자오선과 적도에서 시작하는 64 m × 48 m 가상 부지다.
    row, col = np.indices((384, 512))
    x, y = (col+.5)/8, (row+.5)/8
    trees = ((x-49)**2 + (y-36)**2 <= 4.8**2) | ((x-20)**2 + (y-12)**2 <= 3**2)
    roof = ((x >= 8) & (x < 17) & (y >= 30) & (y < 38)) | (
            (x >= 42) & (x < 55) & (y >= 6) & (y < 13))
    cars = (x >= 23) & (x < 27) & (((y >= 25) & (y < 27)) | ((y >= 21) & (y < 23)))
    road = (abs(x-32) < 4) | (abs(y-24) < 4)
    z = _surface(x, y)
    z += 5*roof + 1.45*cars + trees*(3.1 + (np.floor(x*2)+np.floor(y*2))%2)
    rgb = np.empty((384, 512, 3), dtype=np.uint8)
    rgb[:] = (181, 163, 124)
    rgb[road] = (99, 115, 131)
    rgb[roof] = (200, 110, 74)
    rgb[trees] = (39, 152, 79)
    rgb[cars] = (240, 224, 174)
    rgb += ((row//7 + col//17) % 10).astype(np.uint8)[:, :, None]
    hole = (x-39)**2+(y-35)**2 < 2.6**2
    use = ~hole & ~((x > 6) & (x < 14) & (y > 6) & (y < 14) & ((col+row)%8 != 0))
    las = laspy.create(point_format=7, file_version="1.4")
    las.header.add_crs(CRS.from_epsg(32652))
    las.header.scales = np.full(3, .001)
    las.header.offsets = np.array([499968., 0., 0.])
    east, north, height, colors = x[use], y[use], z[use], rgb[use]
    if wire:
        # 도로 위 56 m에 걸쳐 처진 공중선을 가상 점군에만 449점 덧붙인다.
        u = np.arange(4., 60.01, .125)
        east = np.r_[east, u]
        north = np.r_[north, np.full_like(u, 24.)]
        height = np.r_[height, 16.5 + .004*(u - 32)**2]
        colors = np.vstack((colors, np.tile([70, 77, 86], (len(u), 1))))
    las.x, las.y, las.z = east+499968, north, height
    las.classification[:] = 1
    las.return_number[:] = las.number_of_returns[:] = 1
    las.red, las.green, las.blue = colors.astype("uint16").T * 257
    (root/CLOUD).parent.mkdir(parents=True)
    las.write(root/CLOUD)
    (root/ORTHO).parent.mkdir(parents=True)
    with rasterio.open(root/ORTHO, "w", driver="GTiff", crs="EPSG:32652",
                       width=512, height=384, count=4, dtype="uint8", compress="deflate",
                       transform=from_origin(499968, 48, .125, .125)) as ds:
        ds.write(rgb[::-1].transpose(2, 0, 1), indexes=[1, 2, 3])
        ds.write(np.where(hole[::-1], 0, 255).astype("uint8"), 4)
    return rgb[::-1]


def _photos(root, rgb):
    # 정렬 기록을 읽는 실습이다. 실제 드론 사진으로 다시 처리할 수 있는 입력은 아니다.
    (root/"images").mkdir()
    frames = [(-20, 11), (0, 11), (20, 11), (20, 24), (0, 24), (-20, 24),
              (-20, 37), (0, 37), (20, 37)]
    shots = {}
    for i, (x, y) in enumerate(frames, 1):
        name = f"연습_{i:02}.jpg"
        # 42 m × 31.5 m 폭의 가상 직하 촬영 범위.
        cx, cy = (x+32)*8, (48-y)*8
        photo = Image.fromarray(rgb).crop((cx-168, cy-126, cx+168, cy+126))
        photo.save(root/"images"/name)
        if i != 9:
            shots[name] = dict(camera="demo", rotation=[math.pi, 0, 0], translation=[-x, y, 44])
    camera = dict(projection_type="perspective", width=336, height=252, focal=33/42, k1=0., k2=0.)
    _json(root/"opensfm/reconstruction.topocentric.json",
          [dict(reference_lla=dict(longitude=129., latitude=0., altitude=0.), shots=shots, cameras={"demo": camera})])
    _json(root/"opensfm/stats/stats.json", dict(reconstruction_statistics=dict(
        reconstructed_shots_count=8, initial_shots_count=9, components=1)))
    _json(root/"log.json", dict(images=9, success=True, stages=[dict(name="opensfm", messages=[
        dict(message="Cannot align 연습_09.jpg (synthetic exercise)", type="warning")])]))


def generate(dest, *, wire=False):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    project = dest/"모의 ODX"
    _photos(project, _scene(project, wire=wire))
    y, x = np.indices((96, 128))
    x, y = x*.5+.25, 47.75-y*.5
    z = _surface(x, y)
    z[(x-39)**2+(y-35)**2 < 2.6**2] = -9999
    _ground(dest/"기존 지형.tif", z)
    _ground(dest/"계획고.tif", 10.1 + .024*x + .007*y)
    _json(dest/"편집 지시.json", dict(
        edits=[
            dict(kind="flat", vertices=[[499976, 12], [499991, 12], [499991, 31], [499976, 31]], value=11.2),
            dict(kind="offset", vertices=[[500009, 14], [500024, 14], [500024, 28], [500009, 29]], value=-.4),
            dict(kind="breakline", vertices=[[499999, 5, 10.4], [500003, 25, 10.25], [500008, 43, 10.5]], width=1.2)],
        section=[[499970, 20], [500030, 24]], step=.25, datum="합성 기준 Z"))
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(generate(parser.parse_args().folder))
