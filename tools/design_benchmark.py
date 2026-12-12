"""python -m tools.design_benchmark 로 같은 TIN의 지반 반복 추출을 측정한다."""
from hashlib import sha256
from time import perf_counter
from types import SimpleNamespace

import numpy as np

from designcore.alignment import Position
from kpg.design_terrain import Terrain


def grid(width=200, length=1200):
    y, x = np.mgrid[:length+1, :width+1]
    xyz = np.column_stack((x.ravel(), y.ravel(), (np.sin(x/10) + y/100).ravel()))
    a = np.arange(len(xyz)).reshape(x.shape)[:-1, :-1].ravel()
    d = a + width + 1
    faces = np.vstack((np.column_stack((a, a+1, d)), np.column_stack((d, a+1, d+1))))
    return SimpleNamespace(xyz=xyz, triangles=faces, accepted=np.ones(len(faces), bool))


def main():
    mesh = grid()
    started = perf_counter()
    terrain = Terrain(mesh)
    print(f"삼각형 {len(mesh.triangles):,}개 색인 {perf_counter()-started:.3f}초")
    lines = [Position(i, 100., i+.25, 0, 1, 1, 0) for i in range(1200)]
    hashes = []
    for i in range(4):
        started = perf_counter()
        profiles = [terrain.section(line, 20, 20) for line in lines]
        elapsed = perf_counter()-started
        if not all(profiles):
            raise ValueError("합성 지형의 횡단 지반 누락")
        digest = sha256()
        for points in profiles:
            digest.update(np.asarray([(p.offset_m, p.elevation_m) for p in points], dtype="<f8").tobytes())
        hashes.append(digest.hexdigest())
        print(f"{i+1}회 횡단 {len(lines):,}개 {elapsed:.5f}초  {hashes[-1]}")
    if len(set(hashes)) != 1:
        raise ValueError("반복 추출 결과가 다릅니다.")


if __name__ == "__main__":
    main()
