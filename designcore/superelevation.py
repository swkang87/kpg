"""원곡선의 전 편경사와 접속설치율로 측점별 차로·노견 경사를 구한다."""
from math import isfinite


def calculate(line, stations, *, width, ratio=85., peak=6., normal=-2., shoulder=-4.,
              difference=7., pivot=None):
    """좌우 동폭, 단일 원호 또는 전이부가 겹친 반향곡선. 양쪽 모두 외측 하향이 음수다.

    반향곡선에서는 IP별 조정에서 확인한 0% 위치가 필요하다. 반경으로 최대값을
    선정하거나 역순인 종점부 조정점까지 외삽하지 않는다.
    """
    def valid(x):
        return type(x) in (float, int) and isfinite(x)

    if (not all(map(valid, (width, ratio, peak, normal, shoulder, difference)))
            or not 0 < width <= 100 or not 0 < ratio <= 10000 or not -peak <= normal <= 0
            or not 0 < peak <= 20 or not -20 <= shoulder <= 0 or not 0 <= difference <= 40):
        raise ValueError("적용 폭, 접속설치율, 표준·최대 경사와 경사차를 확인하세요.")
    curves = line.curves
    if len(curves) not in (1, 2) or (len(curves) == 2 and curves[0].direction == curves[1].direction):
        raise ValueError("한 원곡선 또는 서로 반대 방향인 두 원곡선에서 계산할 수 있습니다.")
    first = curves[0]
    step = width * ratio / 100  # 1%p 변화에 필요한 거리
    if step < 1e-6:
        raise ValueError("편경사 접속 길이가 너무 짧습니다.")
    if len(curves) == 2:
        if (not valid(pivot) or pivot - peak*step < first.bc_m
                or pivot > curves[1].ec_m or pivot < first.ec_m
                or pivot + peak*step < line.end_sta_m):
            raise ValueError("반향곡선의 0% 조정 위치와 접속 길이를 확인하세요. 두 번째 전 경사 도달 이후는 수동 입력하세요.")
    elif pivot is not None:
        raise ValueError("한 원곡선의 0% 조정 위치는 비워 두세요.")

    def edge(lane):
        return min(lane, max(shoulder, lane-difference))

    result = []
    for s in stations:
        if not valid(s) or not line.start_sta_m <= s <= line.end_sta_m or result and s <= result[-1][0]:
            raise ValueError("선형 범위와 편경사 측점 순서를 확인하세요.")
        if pivot is not None and s >= first.bc_m:
            outer = min(peak, (pivot-s)/step)
            inner = -outer
        else:
            away = max(first.bc_m-s, 0., s-first.ec_m)
            outer = max(normal, peak-away/step)
            inner = min(normal, -peak+away/step)
        a, b = (outer, inner) if first.direction == "right" else (inner, outer)
        result.append([s, a, b, edge(a), edge(b)])
    return result
