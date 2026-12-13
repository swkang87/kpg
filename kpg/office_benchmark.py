"""규모마다 새 프로세스에서 합성 LAS 색인·격자·제약 없는 TIN을 측정한다."""
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import laspy
import numpy as np
from pyproj import CRS

from .cloud_index import open_index
from .cloud_query import nearest
from .design_task import _publish
from .office_report import export, table
from .terrain import _grids
from .tin import MAX_NODES
from .tin_mesh import check, triangulate


SIZES = (50_000, 100_000, 200_000, 500_000)
QUICK = 2_000


def _peak_mib():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes as wt

        class Usage(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("peak", ctypes.c_size_t),
                        ("rest", ctypes.c_size_t * 7)]

        usage = Usage()
        usage.cb = ctypes.sizeof(usage)
        kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel.GetCurrentProcess.restype = wt.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = (wt.HANDLE, ctypes.POINTER(Usage), wt.DWORD)
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(usage), usage.cb):
            raise ctypes.WinError()
        return usage.peak / 2**20
    if sys.platform.startswith("linux"):
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == "darwin" else 1024)


def write_las(path, x, y, z):
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.add_crs(CRS.from_epsg(5187))
    header.scales = [.001]*3
    cloud = laspy.LasData(header)
    cloud.x, cloud.y, cloud.z = x, y, z
    cloud.classification = np.full(len(x), 2, dtype="uint8")
    cloud.write(path)


def _sample(folder, count):
    width = 100 if count == QUICK else 500
    height = count // width
    r, c = np.indices((height, width)).reshape((2, -1))
    source = folder / "synthetic.las"
    write_las(source, 200000.25+c*.5, 600000.25+r*.5, 30+.01*c-.005*r)
    begin = perf_counter()
    first = open_index(source, cache_dir=folder)
    indexed = perf_counter()
    again = open_index(source, cache_dir=folder)
    hit = nearest(again, 200000.25, 600000.25, .01)
    opened = perf_counter()
    _, transform, _, marked, stats = _grids(source, .5, 2, None)
    if (first.reused or not again.reused or hit is None or first.count != count
            or stats["ground_points"] != count or not np.isfinite(marked).all() or marked.shape != (height, width)):
        raise ValueError("점군 수, 재개방, 지면 격자 검산 실패")
    # _grids의 북쪽 첫 행을 실제 셀 중심 좌표로 복원한다.
    x, y = transform.c+(c+.5)*transform.a, transform.f+(r+.5)*transform.e
    xyz = np.column_stack((x, y, marked.ravel()))
    gridded = perf_counter()
    mesh = triangulate(xyz, [], 1., 90.)
    done = perf_counter()
    faces = int(mesh.accepted.sum())
    area = math.fsum(mesh.area[mesh.accepted])
    if faces != 2*(width-1)*(height-1) or not math.isclose(area, (width-1)*(height-1)*.25, abs_tol=1e-7):
        raise ValueError("삼각형 개수·수평면적 검산 실패")
    return dict(points=count, index_s=indexed-begin, reopen_query_s=opened-indexed,
                grid_s=gridded-opened, tin_s=done-gridded, elapsed_s=done-begin, peak_mib=_peak_mib(),
                faces=faces, area_m2=area, within_editor_limit=count <= MAX_NODES)


def _run(folder, count, cancel):
    cmd = [sys.executable, "-m", "kpg.office_benchmark", str(count), str(folder)]
    with subprocess.Popen(cmd, cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            while True:
                check(cancel)
                try:
                    data, errors = proc.communicate(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    if proc.returncode:
        raise ValueError(f"{count:,}점 성능 시험 실패. 여유 메모리와 저장 공간을 확인하세요. "
                         +errors.decode("utf-8", "replace")[-240:])
    return json.loads(data)


def benchmark(output, sizes=SIZES, cancel=None, progress=None):
    sizes = tuple(sizes)
    if (not sizes or any(type(n) is not int or n not in (QUICK, *SIZES) for n in sizes)
            or len(set(sizes)) != len(sizes)):
        raise ValueError("규모는 2000, 50000, 100000, 200000, 500000 중 중복 없이 선택하세요")

    def build(folder):
        import scipy
        rows = []
        for count in sizes:
            check(cancel)
            if progress:
                progress(f"{count:,}점 색인·격자·삼각망 계산 중")
            with TemporaryDirectory(dir=folder) as work:
                row = _run(Path(work), count, cancel)
            rows.append(row)
            if progress:
                progress(f"{count:,}점  {row['elapsed_s']:.2f}초  최대 {row['peak_mib']:.1f} MiB")
        system = dict(os=platform.system(), arch=platform.machine(), python=platform.python_version(),
                      scipy=scipy.__version__, numpy=np.__version__, laspy=laspy.__version__, logical_cpus=os.cpu_count())
        record = dict(format="KPG-office-benchmark/1", environment=system, editor_limit=MAX_NODES,
                      cell_m=.5, breaklines=0, runs=rows)

        def render(book):
            table(book, "처리 성능", "점 수|첫 색인 (초)|재개방·조회 (초)|지면 격자 (초)|TIN (초)|합계 (초)|최대 메모리 (MiB)|유효 면 수|수평면적 (㎡)|편집 점 수 한도",
                  ((*(v for k, v in r.items() if k != "within_editor_limit"),
                    "이내" if r["within_editor_limit"] else "초과 · 계산기만") for r in rows))
            table(book, "시험 조건", "구분|내용", [
                ("범위", "합성 LAS, 0.5 m 간격의 지면점. 각 규모별 새 프로세스 1회. 브레이크라인 없음."),
                ("시간", "색인 생성부터 삼각망까지. 자료 생성, 프로그램 시작, 화면과 도면 저장 제외."),
                ("메모리", "자료 생성과 라이브러리를 포함한 계산 프로세스의 최대 상주 메모리."),
                ("수평면적", "가장 바깥 셀의 중심을 연결한 면적. 격자 전체 면적과 다릅니다."),
                ("편집 한도", f"{MAX_NODES:,}절점. 더 큰 시험은 계산기 단독 성능입니다."), *system.items()])
        return export(folder, "benchmark", record, render, cancel)
    return _publish(output, "benchmark", build)


if __name__ == "__main__":
    n = int(sys.argv[1])
    if n not in (QUICK, *SIZES):
        raise ValueError("시험 규모를 확인하세요")
    print(json.dumps(_sample(Path(sys.argv[2]), n), allow_nan=False))
