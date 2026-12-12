"""17~24차 사진·점군·지형 비교용 합성 현장을 만든다."""
import argparse
from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter
import rasterio

from kpg.report import write_csv
from .advanced_demo import generate as scene, _ground, _json, _surface
from .demo_cameras import enrich


def samples(dest):
    """가상 지형에 분포한 측점, 선형 제약, 별도로 계산한 검증점이다."""
    rng = np.random.default_rng(24)
    rows = []
    for r in range(13):
        for c in range(17):
            x = 4*c + (rng.uniform(-1, 1) if 0 < c < 16 else 0.)
            y = 4*r + (rng.uniform(-1, 1) if 0 < r < 12 else 0.)
            rows.append(dict(id=f"P{r:02}{c:02}", e_m=round(499968+x, 3), n_m=round(y, 3),
                             z_m=round(float(_surface(x, y)), 4)))
    checks = [dict(id=f"K{i:02}", e_m=499968+x, n_m=y, z_m=round(float(_surface(x, y)), 4))
              for i, (x, y) in enumerate(((8., 16.5), (47.5, 12.), (17.5, 38.), (32., 34.), (54., 26.)), 1)]
    write_csv(dest/"표고 측점.csv", list(rows[0]), rows)
    write_csv(dest/"독립 검증점.csv", list(checks[0]), checks)
    _json(dest/"삼각망 편집.json", dict(
        breaklines=[["P0104", "P0205", "P0306", "P0407", "P0507", "P0608", "P0708",
                     "P0809", "P0910", "P1010", "P1011", "P1012", "P1113", "P1114"]],
        edits=[dict(kind="move", id="P0509", xyz=[500004., 20., 11.3])]))


def generate(dest):
    dest = scene(dest, wire=True)
    project = dest/"모의 ODX"
    enrich(project)
    samples(dest)
    shots = dest/"화질 예제"
    shots.mkdir()
    with rasterio.open(project/"odm_orthophoto/odm_orthophoto.tif") as ds:
        rgb = ds.read((1, 2, 3)).transpose(1, 2, 0)
    photo = Image.fromarray(rgb)
    photo.save(shots/"01.jpg", quality=95)
    photo.filter(ImageFilter.GaussianBlur(5)).save(shots/"02.jpg")
    ImageEnhance.Brightness(photo).enhance(.12).save(shots/"03.jpg")
    ImageEnhance.Brightness(photo).enhance(2.).save(shots/"04.jpg")
    shutil.copyfile(shots/"01.jpg", shots/"05.jpg")
    photo.save(shots/"06.jpg", quality=70)
    # 세 시기에 높이가 다시 돌아오는 곳과 방향이 바뀌는 곳, 둘째 시기에만 비는 곳을 둔다.
    with rasterio.open(dest/"기존 지형.tif") as src:
        z = src.read(1).astype(float)
    y, x = np.indices(z.shape)
    x, y = x*.5+.25, 47.75-y*.5
    basin = np.maximum(0., 1 - ((x-17)/13)**2 - ((y-30)/9)**2)
    bank = np.clip(np.minimum(11-abs(x-47), 7-abs(y-16))/2., 0., 1.)
    strip = np.maximum(0., 1 - ((x-28)/9)**2 - ((y-8)/4)**2)
    middle = z - .55*basin + .17*bank + .4*strip
    last = z - 1.25*basin + .76*bank - .25*strip + .045*np.sin(x/2.)
    middle[(z == -9999) | ((x < 8) & (y > 43))] = -9999
    last[z == -9999] = -9999
    _ground(dest/"중간 지형.tif", middle)
    _ground(dest/"최종 지형.tif", last)
    shutil.copyfile(Path(__file__).with_name("monitoring_batch.yaml"), dest/"시기별 점검.yaml")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(generate(parser.parse_args().folder))
