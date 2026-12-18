"""상세 단면의 도면 요소. 수량 적분용 굴착선과 눈에 보이는 측구 외곽을 구분한다."""
from itertools import pairwise
from math import floor

from . import road_gutter


def cross_paths(row):
    detail = row["cross_detail"]
    yield "횡단계획선", row["surface"]
    # 측구 밑까지의 포장 저면은 계획선, 그 바깥 굴착선은 측구 배면과 겹친다.
    left, right = detail["slopes"]
    yield "횡단계획선", row["design"][len(left["points"])+1:-(len(right["points"])+1)]
    for segment in detail["gutters"]:
        yield "측구구조물", segment
    for side in detail["slopes"]:
        yield "땅깎기선" if side["cut"] else "흙쌓기선", side["points"]


def _samples(rows, line, step):
    """누가거리 간격과 실제 측점을 함께 쓴다. 전후 단면을 건너뛰어 잇지 않는다."""
    first = rows[0]["axis_station_m"]
    if (rows[-1]["axis_station_m"]-first)/step + len(rows) > 200000:
        raise ValueError("계획평면도 분할점이 너무 많습니다. 계산간격을 늘리세요.")
    for a, b in pairwise(rows):
        start, end = a["axis_station_m"], b["axis_station_m"]
        if start == end:
            yield None
            continue
        yield a, b, 0., line.at(start)
        i = floor((start-first)/step + 1e-8)+1
        while first+i*step < end-1e-8:
            s = first+i*step
            yield a, b, (s-start)/(end-start), line.at(s)
            i += 1
        if b is rows[-1] or b["face"] == "before":
            yield a, b, 1., line.at(end)


def _xy(position, x):
    return position.e_m+x*position.right_e, position.n_m+x*position.right_n


def _limits(a, b, t, slot):
    sa, sb = (r["cross_detail"]["slopes"][slot] for r in (a, b))
    def offset(index):
        x, y = sa["points"][index][0], sb["points"][index][0]
        return x+(y-x)*t
    cut = (sb if t == 1. else sa)["cut"]
    if sa["cut"] != sb["cut"] and t not in (0., 1.):
        cut = None
    return offset(0), offset(-1), cut


def draw_plan(plot, rows, line, cfg, segments):
    if any(seg["axis"] and not all(seg[side+key] for side in ("left", "right")
                                   for key in ("_edge", "_toe")) for seg in segments):
        raise ValueError("사면 끝선 또는 길어깨가 안쪽 곡선 반지름을 벗어납니다.")
    for side, sign, slot in (("left", -1, 0), ("right", 1, 1)):
        paths = {k: [] for k in ("길어깨선", "절성토경계", "중앙분리대선", "L형측구1")}

        stations = []

        def flush():
            for layer, points in paths.items():
                if layer == "L형측구1" and plot.native_detail and points and len(rows) > 1:
                    offset = (sign*rows[0][side+"_width_m"]+_limits(rows[0], rows[1], 0., slot)[0])/2
                    runs = road_gutter.runs(points, stations, line.curves, offset)
                    if not runs:
                        plot.issues.append(f"{'좌' if slot == 0 else '우'}측 측구 원 정점 유지")
                    for run in runs or (points,):
                        plot.path(layer, run)
                elif layer != "길어깨선" or cfg.shoulders:
                    plot.path(layer, points)
                points.clear()
            stations.clear()

        previous = None
        for item in _samples(rows, line, cfg.plan_step):
            if item is None:
                flush()
                previous = None
                continue
            a, b, t, pos = item

            wa, wb = a[side+"_width_m"], b[side+"_width_m"]
            width = wa+(wb-wa)*t
            start, end, _ = _limits(a, b, t, slot)
            paths["길어깨선"].append(_xy(pos, sign*width))
            paths["절성토경계"].append(_xy(pos, end))
            paths["중앙분리대선"].append(_xy(pos, sign*a["cross_detail"]["median_edge_m"]))
            stations.append(pos.station_m)
            paths["L형측구1"].append(_xy(pos, (sign*width+start)/2))
            if previous is not None:
                plot.line("절성토경계", previous, _xy(pos, start))
            previous = _xy(pos, start)
        flush()

    # 사면 무늬 간격은 외곽선 분할 간격과 별도로 유지한다.
    for item in _samples(rows, line, 2.):
        if item is None:
            continue
        a, b, t, pos = item
        index = (pos.station_m-rows[0]["axis_station_m"])/2
        if abs(index-round(index)) >= 1e-7:
            continue
        for slot in (0, 1):
            start, end, cut = _limits(a, b, t, slot)
            if cut is None:
                continue
            outer, inner = (end, start) if cut else (start, end)
            plot.line("절토사면" if cut else "성토사면", _xy(pos, outer),
                      _xy(pos, (outer+inner)/2 if round(index) % 5 else inner))
