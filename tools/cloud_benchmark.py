"""대용량 점군 시험용 합성 LAS. 저장소 루트에서 python -m tools.cloud_benchmark 로 실행한다."""
import argparse
from math import isqrt
from pathlib import Path
import shutil
import sys
from tempfile import mkdtemp
from time import perf_counter

import laspy
import numpy as np
from pyproj import CRS


CHUNK = 250_000


def generate(path: Path, side: int) -> None:
    """매 행을 서쪽에서 동쪽으로, 행들은 남쪽에서 북쪽으로 이어 쓴다."""
    if path.suffix.lower() != ".las" or type(side) is not int or not 2 <= side <= CHUNK:
        raise ValueError(f".las 경로와 2~{CHUNK:,} 사이의 정수 한 변 점 수를 지정하세요")
    header = laspy.LasHeader(point_format=7, version="1.4")
    header.add_crs(CRS.from_epsg(5187))
    header.scales = np.full(3, 0.001)
    header.offsets = np.array([200000., 600000., 0.])
    path.parent.mkdir(parents=True, exist_ok=True)
    needed = side * side * header.point_format.size + 4096
    if shutil.disk_usage(path.parent).free < needed:
        raise ValueError(f"합성 점군을 저장할 공간이 부족합니다. 약 {needed:,}바이트가 필요합니다")
    # 동시에 두 번 실행하더라도 기존 파일은 열거나 지우지 않는다.
    stream = path.open("xb+")
    try:
        with stream, laspy.open(stream, mode="w", header=header, closefd=False) as writer:
            _write_grid(writer, header, side)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _write_grid(writer, header, side):
    axis = np.arange(side, dtype=np.int32)
    col = axis[None, :]
    # 완만한 기복과 경사를 가진 지반에 도로와 6 m 높이 건물을 반복 배치한다.
    east = 2 * axis + np.rint(3500 * np.sin(axis / 500)).astype(np.int32)
    north = axis + np.rint(2100 * np.cos(axis / 380)).astype(np.int32)
    block = max(8, min(side // 4, 800))
    u = col % block
    rows = CHUNK // side
    for first in range(0, side, rows):
        row = axis[first:first + rows, None]
        v = row % block
        road = (u < block // 8) | (v < block // 8)
        roof = (u >= block // 4) & (u < block // 2) & (v >= block // 4) & (v < block * 3 // 4)
        points = laspy.ScaleAwarePointRecord.zeros(row.size * side, header=header)
        points.return_number[:] = 1
        points.number_of_returns[:] = 1
        grid = points.array.reshape(row.size, side)
        # 13 mm와 37 mm 오프셋으로 큰 좌표를 float32로 바꿀 때 생기는 오차를 드러낸다.
        grid["X"] = col * 100 + 13
        grid["Y"] = row * 100 + 37
        grid["Z"] = 10000 + east[col] + north[row] + roof * 6000
        grid["classification"] = np.where(roof, 6, 2)
        shade = (col // 11 + row // 13) % 19
        for channel, grass, asphalt, tile in (("red", 103, 144, 181), ("green", 146, 145, 201),
                                             ("blue", 75, 141, 218)):
            grid[channel] = (np.where(roof, tile, np.where(road, asphalt, grass)) + shade) * 257
        writer.write_points(points)


def _timed(label, operation, *args, **kwargs):
    started = perf_counter()
    result = operation(*args, **kwargs)
    elapsed = (perf_counter() - started) * 1000
    memory = ""
    if sys.platform in ("linux", "darwin"):
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        mib = rss / (1024 if sys.platform == "linux" else 1024 ** 2)
        memory = f", 프로세스 누적 최대 RSS {mib:.1f} MiB"
    print(f"{label} {elapsed:.2f} ms{memory}", flush=True)
    return result


def measure(path: Path, cache_dir: Path | None = None) -> Path:
    """같은 프로세스에서 새 인덱스와 재사용을 비교하고, 조회값은 LAS의 원본 행과 대조한다."""
    from kpg.cloud_index import open_index
    from kpg.cloud_query import Camera, nearest, pick, visible

    with laspy.open(path) as source:
        count = source.header.point_count
        side = isqrt(count)
        if side < 2 or side * side != count:
            raise ValueError("create로 만든 정사각 격자 LAS가 필요합니다")
        point_id = (side // 2) * (side + 1)
        source.seek(point_id)
        point = source.read_points(1)
        if len(point) != 1:
            raise ValueError("LAS에서 기준점을 읽지 못했습니다")
        xyz = np.array([point.x[0], point.y[0], point.z[0]])
        classification = int(point.classification[0])

    if cache_dir is None:
        cache_dir = Path(mkdtemp(prefix="index-", dir=path.parent))
    print(f"원본 {count:,}점, 캐시 폴더 {cache_dir}", flush=True)
    first = _timed("색인 첫 열기", open_index, path, cache_dir=cache_dir)
    print("저장된 색인 재사용" if first.reused else "새 색인 생성")
    folder = first.folder
    del first
    index = _timed("색인 다시 열기", open_index, path, cache_dir=cache_dir)
    if not index.reused or index.folder != folder or index.count != count or index.sizes.sum() != count:
        raise ValueError("색인 재사용과 점 수 대조에 실패했습니다")
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    print(f"색인 {len(index.sizes):,}페이지, {size:,}바이트")

    center = (600., 400.)
    for label, scale in (("전체 화면 표본 조회", 760 / (side * 0.1)), ("확대 화면 표본 조회", 64.)):
        cam = Camera(origin=xyz, axes=np.diag([1., -1., 1.]), center=center,
                     scale=scale, width=1200, height=800)
        result = _timed(label, visible, index, cam, budget=450_000)
        shown = len(result.points.xyz)
        if not 0 < shown <= 450_000:
            raise ValueError(f"{label}의 표시 점 수가 잘못되었습니다")
        print(f"  표시 {shown:,}점, 후보 {result.candidates:,}점, 대상 페이지 {result.pages:,}개, 검사 {result.scanned:,}점")
        print("  기준점이 화면 표본에 " + ("있음" if point_id in result.points.ids else "없음"))
        if scale == 64. and result.candidates <= 450_000:
            # 1200 x 800, 6.4픽셀 간격의 화면에 중심에서 좌우 93열, 앞뒤 62행까지 들어온다.
            mid = side // 2
            cols = np.arange(max(0, mid - 93), min(side, mid + 94))
            rows = np.arange(max(0, mid - 62), min(side, mid + 63))
            expected = (rows[:, None] * side + cols).ravel()
            if not np.array_equal(np.sort(result.points.ids), expected):
                raise ValueError("확대 화면의 원본 점 번호가 격자 범위와 다릅니다")
        del result

    # 확대 화면에서는 이웃점 간격이 6.4픽셀이라 반경 5픽셀 안에 기준점 하나만 있다.
    screen = _timed("화면에서 점 선택", pick, index, cam, *center, radius=5)
    nearby = _timed("평면 최근접점", nearest, index, xyz[0] + 0.003, xyz[1] + 0.004, 0.02)
    for hit in (screen, nearby):
        if (hit is None or hit.id != point_id or hit.classification != classification
                or not np.allclose(hit.xyz, xyz, rtol=0, atol=1e-8)):
            raise ValueError("검색한 원본 번호, 좌표 또는 분류가 LAS와 다릅니다")
    if abs(nearby.distance - 0.005) > 1e-8:
        raise ValueError("평면 최근접점까지의 거리가 5 mm와 다릅니다")
    print(f"원본 점 번호 {point_id + 1:,} (1부터), E {xyz[0]:.3f}, N {xyz[1]:.3f}, Z {xyz[2]:.3f}, 분류 {classification} 일치")
    return folder


def main(argv=None):
    parser = argparse.ArgumentParser(description="0.1 m 간격, EPSG:5187 합성 컬러 점군 성능 시험")
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="합성 LAS 생성 (기존 파일 보호)")
    create.add_argument("path", type=Path, help="새 .las 파일 경로")
    create.add_argument("--side", type=int, default=1000,
                        help="한 변 점 수 (기본 1000, 10000을 입력하면 1억 점, 약 3.6 GB)")
    check = actions.add_parser("measure", help="색인 생성·재열기, 확대 화면 표본 조회와 점 검색 시간 확인")
    check.add_argument("path", type=Path, help="create로 만든 .las 파일")
    check.add_argument("--cache-dir", type=Path, help="기존 색인 재사용 가능. 생략하면 LAS 옆에 새 폴더 생성")
    args = parser.parse_args(argv)
    try:
        if args.action == "measure":
            measure(args.path, args.cache_dir)
        else:
            _timed("합성 LAS 생성", generate, args.path, args.side)
            print(f"합성 LAS {args.side ** 2:,}점, {args.path.stat().st_size:,}바이트")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
