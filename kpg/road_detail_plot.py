"""상세 단면의 도면 요소. 수량 적분용 굴착선과 눈에 보이는 측구 외곽을 구분한다."""
from itertools import pairwise
from math import floor

from designcore.road_detail import GUTTER_BACK
from . import road_gutter


def cross_paths(row):
    detail = row["cross_detail"]
    yield "횡단계획선", row["surface"]
    # 측구 밑까지의 포장 저면은 계획선, 그 바깥 굴착선은 측구 배면과 겹친다.
    left, right = detail["slopes"]
    def skip(side):
        if side.get("bare"):
            return 0 if side["vertical"] else 1
        return len(side["points"])+1
    yield "횡단계획선", row["design"][skip(left):len(row["design"])-skip(right)]
    for segment in detail["gutters"]:
        yield "측구구조물", segment
    for side in detail["slopes"]:
        points = side["points"]
        if side is left and detail.get("auto_gutter"):
            points = points[::-1]
        yield "땅깎기선" if side["cut"] else "흙쌓기선", points


def _samples(rows, line, step, mids=()):
    """누가거리 간격과 실제 측점을 함께 쓴다. 전후 단면을 건너뛰어 잇지 않는다."""
    first = rows[0]["axis_station_m"]
    if (rows[-1]["axis_station_m"]-first)/step + len(rows) + len(mids) > 200000:
        raise ValueError("계획평면도 분할점이 너무 많습니다. 계산간격을 늘리세요.")
    for a, b in pairwise(rows):
        start, end = a["axis_station_m"], b["axis_station_m"]
        if start == end:
            yield None
            continue
        yield a, b, 0., line.at(start)
        i = floor((start-first)/step + 1e-8)+1
        middle = (start+end)/2 if start in mids else None
        while first+i*step < end-1e-8:
            s = first+i*step
            if middle is not None and middle <= s+1e-8:
                yield a, b, .5, line.at(middle)
                middle = None
                if abs((start+end)/2-s) <= 1e-8:
                    i += 1
                    continue
            yield a, b, (s-start)/(end-start), line.at(s)
            i += 1
        if middle is not None:
            yield a, b, .5, line.at(middle)
        if b is rows[-1] or b["face"] == "before":
            yield a, b, 1., line.at(end)


def _xy(position, x):
    return position.e_m+x*position.right_e, position.n_m+x*position.right_n


def _crossings(rows):
    # RP의 도면 전환점은 인접 두 측점의 중간이다. 토량 계산용 단면은 추가하지 않는다.
    for a, b in pairwise(rows):
        if a["axis_station_m"] == b["axis_station_m"]:
            continue
        for slot in (0, 1):
            sa, sb = (row["cross_detail"]["slopes"][slot] for row in (a, b))
            if sa["cut"] != sb["cut"]:
                yield (a["axis_station_m"], slot), .5


def _limits(a, b, t, slot, crossing=None):
    sa, sb = (r["cross_detail"]["slopes"][slot] for r in (a, b))
    def offset(index):
        x, y = sa["points"][index][0], sb["points"][index][0]
        return x+(y-x)*t
    if crossing is not None:
        # 도면 전환점에서 사면 폭도 0이 되도록 양쪽 사면을 각각 잇는다.
        side = sa if t <= crossing else sb
        fraction = (crossing-t)/crossing if t <= crossing else (t-crossing)/(1-crossing)
        start = offset(0)
        width = side["points"][-1][0] - side["points"][0][0]
        return start, start+width*fraction, side["cut"]
    cut = (sb if t == 1. else sa)["cut"]
    if sa["cut"] != sb["cut"] and t not in (0., 1.):
        cut = None
    return offset(0), offset(-1), cut


def draw_plan(plot, rows, line, cfg, segments):
    if any(seg["axis"] and not all(seg[side+key] for side in ("left", "right")
                                   for key in ("_edge", "_toe")) for seg in segments):
        raise ValueError("사면 끝선 또는 길어깨가 안쪽 곡선 반지름을 벗어납니다.")
    crossings = dict(_crossings(rows)) if plot.layout == 16 else {}
    if crossings:
        plot.issues.append(f"사면 전환 {len(crossings)}곳 · 두 측점 중간에서 사면 폭 0으로 표시")
    mids = {s for s, _ in crossings}
    for side, sign, slot in (("left", -1, 0), ("right", 1, 1)):
        paths = {k: [] for k in ("길어깨선", "절성토경계", "중앙분리대선")}
        stations, points, present = [], [], []

        def flush():
            for layer, path in paths.items():
                if layer != "길어깨선" or cfg.shoulders:
                    plot.path(layer, path)
                path.clear()
            if plot.native_detail and points and any(present):
                offset = sign*(rows[0][side+"_width_m"] + GUTTER_BACK/2)
                runs = road_gutter.runs(points, stations, line.curves, offset, refine=plot.layout == 16)
                if not runs:
                    plot.issues.append(f"{'좌' if slot == 0 else '우'}측 측구 원 정점 유지")
            else:
                runs = None
            for run in road_gutter.visible(points, present, runs):
                plot.path("L형측구1", run)
            stations.clear()
            points.clear()
            present.clear()

        previous = None
        for item in _samples(rows, line, cfg.plan_step, mids):
            if item is None:
                flush()
                previous = None
                continue
            a, b, t, pos = item
            wa, wb = a[side+"_width_m"], b[side+"_width_m"]
            width = wa+(wb-wa)*t
            cross = crossings.get((a["axis_station_m"], slot))
            start, end, _ = _limits(a, b, t, slot, cross)
            paths["길어깨선"].append(_xy(pos, sign*width))
            paths["절성토경계"].append(_xy(pos, end))
            paths["중앙분리대선"].append(_xy(pos, sign*a["cross_detail"]["median_edge_m"]))
            # 측구는 양 끝에 설치된 구간만 그린다. 성토부 길어깨 위에 경계선을 중복하지 않는다.
            left = not a["cross_detail"]["slopes"][slot].get("bare")
            right = not b["cross_detail"]["slopes"][slot].get("bare")
            # 사면 전환을 위해서만 넣은 추가점은 측구의 현 분할에 영향을 주지 않는다.
            index = (pos.station_m-rows[0]["axis_station_m"])/cfg.plan_step
            if t != .5 or abs(index-round(index)) < 1e-8:
                stations.append(pos.station_m)
                points.append(_xy(pos, sign*(width+GUTTER_BACK/2)))
                present.append((left or t == 1.) and (right or t == 0.))
            current = _xy(pos, start)
            if previous is not None and previous[1]:
                plot.line("절성토경계", previous[0], current)
            previous = current, left or right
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
            cross = crossings.get((a["axis_station_m"], slot))
            start, end, cut = _limits(a, b, t, slot, cross)
            if cut is None:
                continue
            outer, inner = (end, start) if cut else (start, end)
            u, v = outer, (outer+inner)/2 if round(index) % 5 else inner
            if plot.native_detail and plot.layout == 16:
                tangent = pos.station_m < line.curves[0].ts_m or pos.station_m > line.curves[1].ec_m
                if (slot == int(tangent)) == cut:
                    u, v = v, u
            plot.line("절토사면" if cut else "성토사면", _xy(pos, u), _xy(pos, v))
