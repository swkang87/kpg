"""복합 반향곡선의 L형 측구 중심을 평면도에 표현한다. 설계·적산 좌표에는 쓰지 않는다."""
from bisect import bisect_left, bisect_right
from itertools import pairwise
from math import sqrt

# 평면도 출력 비교로 선정한 표시용 허용차(m). RP 자체 설정값은 아니다.
_CHORD = .0445
_MAX = .125


def _within(path, a, b, tolerance):
    start = path[a]
    step = path[b]-start
    if not abs(step):
        return False
    unit = step/abs(step)
    previous = 0.
    for j in range(a+1, b):
        local = (path[j]-start)/unit
        if not previous <= local.real <= abs(step) or abs(local.imag) > tolerance:
            return False
        previous = local.real
    return True


def _thin(path, start, stop):
    # 직선부의 긴 현에서는 길이 비례 여유를 주되 절대 상한을 넘지 않는다.
    keep = [start]
    for i in range(start+2, stop+1):
        a = keep[-1]
        tol = min(_MAX, max(_CHORD, abs(path[i]-path[a])*.008))
        if i-a > 64 or not _within(path, a, i, tol):
            keep.append(i-1)
    return keep+[stop]


def runs(points, stations, curves, offset):
    """앞쪽 완화곡선과 뒤쪽 단곡선의 전 구간. 분할 조건 밖에서는 원래 정점을 보존한다."""
    first, last = curves
    outside = (first.direction == "right") == (offset < 0)
    radius = last.radius_m+(-1 if outside else 1)*abs(offset)
    if radius <= _MAX or not stations or first.ts_m <= stations[0] or last.ec_m >= stations[-1]:
        return
    # 완화 출구 1/3과 직선부의 접속 여유, 뒤쪽 원호의 현 중앙에 가까운 실제 표본을 택한다.
    # 현 길이는 측구 반경에서 산출하고 누가거리는 중심선 반경에서 산출한다.
    lead = sqrt(8*radius*.1)
    half = last.radius_m*sqrt(2*_CHORD/radius)
    exit_spiral = bisect_left(stations, first.ec_m+(first.st_m-first.ec_m)/3)
    between = bisect_left(stations, first.st_m+lead)
    entry = bisect_left(stations, last.bc_m+half)
    tail = bisect_right(stations, last.ec_m+lead)-1
    end = len(points)-1
    if not (0 < exit_spiral < between < entry < tail < end
            and stations[between] < last.bc_m < stations[entry] < last.ec_m):
        return
    path = [complex(*p) for p in points]
    left = _thin(path, 0, exit_spiral)
    arc_end = bisect_left(stations, last.ec_m)-1
    if arc_end <= entry:
        return
    right = _thin(path, entry, arc_end)
    # 종점의 반 현보다 짧은 나머지는 직선 접속부와 합친 뒤 편차를 다시 검사한다.
    if stations[arc_end]-stations[right[-2]] < half:
        right.pop()
    right.append(tail)
    nodes = left+[between]+right+[end]
    if not all(_within(path, a, b, _MAX) for a, b in pairwise(nodes)):
        return
    pivot = bisect_left([stations[i] for i in left], first.bc_m) - (0 if outside else 1)
    if not 0 < pivot < len(left)-1:
        return
    before = [points[i] for i in nodes[:pivot+1]]
    after = [points[i] for i in nodes[pivot:]]
    return (before[::-1], after) if outside else (before, after[::-1])
