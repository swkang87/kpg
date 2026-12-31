"""원곡선의 전 편경사와 접속설치율로 측점별 차로·노견 경사를 구한다."""
from math import isfinite
from typing import NamedTuple

from .crown_table import radius_peak


# 도로의 구조·시설 기준에 관한 규칙 제21조 제3항(2026-06-03 시행). 설계속도별 최대 접속설치율의 분모.
# 회전축에서 편경사를 설치하는 차로가 2개 이하일 때의 값이다. 3차로 이상의 보정계수는 넣지 않는다.
_RATIOS = {20: 85., 30: 95., 40: 105., 50: 115., 60: 125., 70: 135.,
           80: 150., 90: 160., 100: 175., 110: 185., 120: 200.}


def ratio_limit(speed):
    """설계속도에서 허용하는 가장 급한 접속설치율 1/n의 n."""
    if type(speed) not in (int, float) or speed not in _RATIOS:
        raise ValueError("설계속도 20~120 km/h(10 단위) 중에서 지정하세요.")
    return _RATIOS[speed]


class Plan(NamedTuple):
    peaks: tuple
    pivot: float | None
    rows: list
    transition: tuple | None


def _valid(x):
    return type(x) in (float, int) and isfinite(x)


def _step(width, ratio, peak, normal, shoulder, difference):
    if (not all(map(_valid, (width, ratio, peak, normal, shoulder, difference)))
            or not 0 < width <= 100 or not 0 < ratio <= 10000 or not -peak <= normal <= 0
            or not 0 < peak <= 20 or not -20 <= shoulder <= 0 or not 0 <= difference <= 40):
        raise ValueError("적용 폭, 접속설치율, 표준·최대 경사와 경사차를 확인하세요.")
    step = width * ratio / 100
    if step < 1e-6:
        raise ValueError("편경사 접속 길이가 너무 짧습니다.")
    return step


def _spiral(curve):
    return curve.bc_m-getattr(curve, "ts_m", curve.bc_m)


def _long_spirals(curves, peaks, normal, steps):
    """접속설치율로 구한 길이보다 완화곡선이 긴 반향곡선은 가운데 전환 구간을 정할 수 없다."""
    if any(rate and _spiral(c) > (rate-normal)*step for c, rate, step in zip(curves, peaks, steps)):
        raise ValueError("반향곡선의 완화곡선이 접속 길이보다 깁니다. 편경사를 측점별로 입력하세요.")


def calculate(line, stations, *, width, ratio=85., peak=6., normal=-2., shoulder=-4.,
              difference=7., pivot=None):
    """좌우 동폭, 단일 원호 또는 전이부가 겹친 반향곡선. 양쪽 모두 외측 하향이 음수다.

    반향곡선에서는 IP별 조정에서 확인한 0% 위치가 필요하다. 반경으로 최대값을
    선정하거나 역순인 종점부 조정점까지 외삽하지 않는다.
    """
    step = _step(width, ratio, peak, normal, shoulder, difference)
    curves = line.curves
    if len(curves) not in (1, 2) or (len(curves) == 2 and curves[0].direction == curves[1].direction):
        raise ValueError("한 원곡선 또는 서로 반대 방향인 두 원곡선에서 계산할 수 있습니다.")
    first = curves[0]
    if len(curves) == 2:
        if (not _valid(pivot) or pivot - peak*step < first.bc_m
                or pivot > curves[1].ec_m or pivot < first.ec_m
                or pivot + peak*step < line.end_sta_m):
            raise ValueError("반향곡선의 0% 조정 위치와 접속 길이를 확인하세요. 두 번째 전 경사 도달 이후는 수동 입력하세요.")
        _long_spirals(curves, (peak, peak), normal, (step, step))
    elif pivot is not None:
        raise ValueError("한 원곡선의 0% 조정 위치는 비워 두세요.")

    return _sample(line, stations, step, peak, normal, shoulder, difference, pivot)


def automatic(line, stations, *, width, speed=20, ratio=None, peak=6., normal=-2.,
              shoulder=-4., difference=7., pivot=None, second_ratio=None):
    """좌우 동폭의 IP별 반경표와 접속설치율을 쓴다. 전환점 추정은 비교용이다.

    ratio를 생략하면 설계속도의 최대 접속설치율을 쓴다.
    """
    if ratio is None:
        ratio = ratio_limit(speed)
    step = _step(width, ratio, peak, normal, shoulder, difference)
    curves = line.curves
    if len(curves) not in (1, 2) or len(curves) == 2 and curves[0].direction == curves[1].direction:
        raise ValueError("한 원곡선 또는 반향곡선 한 쌍을 선택하세요.")
    if second_ratio is not None and len(curves) != 2:
        raise ValueError("두 번째 접속설치율은 반향곡선에만 지정하세요.")
    tail = step if second_ratio is None else _step(width, second_ratio, peak, normal, shoulder, difference)
    middle = (step+tail)/2
    transition = None
    peaks = tuple(radius_peak(c.radius_m, speed, peak) for c in curves)
    first = curves[0]
    if any(rate and rate < -normal for rate in peaks):
        raise ValueError("표준 경사의 접속을 수동으로 확인하세요.")
    if len(curves) == 2:
        _long_spirals(curves, peaks, normal, (step, tail))
    if len(curves) == 1:
        if pivot is not None:
            raise ValueError("한 원곡선의 0% 조정 위치는 비워 두세요.")
    else:
        second = curves[1]
        a, b = peaks
        if not a or not b:
            raise ValueError("표준 횡단경사(NC)가 포함된 반향곡선은 측점별로 입력하세요.")
        if pivot is None:
            if second.bc_m-first.ec_m >= (a-normal)*step+(b-normal)*tail:
                raise ValueError("접속부가 겹치지 않아 전환점 하나로 연결할 수 없습니다.")
            if hasattr(second, "ts_m"):
                raise ValueError("뒤 IP에 완화곡선이 있으면 0% 위치를 지정하세요.")
            if hasattr(first, "ts_m"):
                # 앞 완화곡선 출구와 뒤 원호 진입이 겹친 짧은 반향곡선.
                # 전 경사 두 지점의 중점에서 0%까지의 거리는 양쪽 접속 길이 차의 절반이다.
                spiral = first.st_m-first.ec_m
                midpoint = second.bc_m + (b*tail/3-spiral)/2
                pivot = midpoint + (a-b)*middle/2
            else:
                # 두 원호의 전 경사 끝에서 각자 0%까지 진행한 두 위치의 중점.
                pivot = (first.ec_m+second.bc_m+(a*step-b*tail)*2/3)/2
            pivot = round(pivot, 4)
        if (not _valid(pivot) or not first.ec_m <= pivot <= second.ec_m
                or pivot-a*middle < first.bc_m
                or second.ec_m < pivot+b*middle < line.end_sta_m):
            raise ValueError("0% 전환점과 전 경사 구간이 겹칩니다. 조정 위치나 접속설치율을 확인하세요.")
        transition = pivot-a*middle, pivot+b*middle
    rows = _sample(line, stations, step, peaks[0], normal, shoulder, difference, pivot,
                   last=peaks[-1], middle=middle, tail=tail)
    return Plan(peaks, pivot, rows, transition)


def _sample(line, stations, step, peak, normal, shoulder, difference, pivot, *, last=None, middle=None, tail=None):
    first = line.curves[0]
    # 완화곡선이 접속설치율로 구한 길이보다 길면 표준 경사(TS·ST)부터 전 경사까지 그 전체에 나눈다.
    # 짧으면 설치율을 지키도록 앞 직선부터 바꾼다.
    if peak and _spiral(first) > (peak-normal)*step:
        step = _spiral(first)/(peak-normal)

    def edge(lane):
        return min(lane, max(shoulder, lane-difference))

    result = []
    for s in stations:
        if not _valid(s) or not line.start_sta_m <= s <= line.end_sta_m or result and s <= result[-1][0]:
            raise ValueError("선형 범위와 편경사 측점 순서를 확인하세요.")
        if peak == 0:
            outer = inner = normal
        elif pivot is not None and last is not None and s > pivot+last*middle:
            away = max(0., s-line.curves[1].ec_m)
            outer = min(normal, -last+away/tail)
            inner = max(normal, last-away/tail)
        elif pivot is not None and s >= first.bc_m:
            outer = min(peak, (pivot-s)/(middle or step))
            inner = -outer
        else:
            away = max(first.bc_m-s, 0., s-first.ec_m)
            outer = max(normal, peak-away/step)
            inner = min(normal, -peak+away/step)
        a, b = (outer, inner) if first.direction == "right" else (inner, outer)
        result.append([s, a, b, edge(a), edge(b)])
    return result
