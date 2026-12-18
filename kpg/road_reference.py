"""같은 도로의 RP 출력 사본에서 측구 분할 순서 또는 사면 도면층만 읽는다."""
from collections import defaultdict
from hashlib import sha256
from itertools import pairwise
import json
from math import dist, floor, isfinite

GUTTER = "L형측구1"
SLOPES = ("땅깎기선", "흙쌓기선")


def _lines(doc, layers):
    for e in doc.modelspace():
        if e.dxf.layer not in layers or e.dxftype() == "TEXT":
            continue
        if (e.dxftype() != "LWPOLYLINE" or e.closed or e.has_arc or len(e) < 2
                or e.dxf.elevation or tuple(e.dxf.extrusion) != (0, 0, 1)):
            raise ValueError("평면 직선 구간으로 된 열린 폴리선만 지원합니다.")
        pts = [(float(x), float(y)) for x, y in e.get_points("xy")]
        if not all(isfinite(v) for p in pts for v in p):
            raise ValueError("도면 좌표를 확인하세요.")
        yield e, pts


def _key(points):
    return sha256(json.dumps(points, allow_nan=False).encode()).hexdigest()


def _grid(p, tol):
    return tuple(floor(v/tol) for v in p)


def _near(index, p, tol):
    x, y = _grid(p, tol)
    for i in range(x-1, x+2):
        for j in range(y-1, y+2):
            yield from index.get((i, j), ())


def _gutters(plot, docs):
    paths = [pts for _, pts in _lines(plot.doc, (GUTTER,))]
    if len(paths) != 2 or len(docs) != 1:
        raise ValueError("좌우 측구가 연속된 계획평면도 한 장을 선택하세요.")
    lookup = defaultdict(list)
    tol = .0001
    for i, path in enumerate(paths):
        for j, p in enumerate(path):
            lookup[_grid(p, tol)].append((i, j))
    runs = []
    for _, pts in _lines(docs[0], (GUTTER,)):
        nodes = []
        for p in pts:
            hits = [(i, j) for i, j in _near(lookup, p, tol) if dist(paths[i][j], p) <= tol]
            if len(hits) != 1:
                raise ValueError("측구 정점이 일치하지 않습니다. 같은 노선·구간·계산간격인지 확인하세요.")
            nodes.append(hits[0])
        if len({i for i, _ in nodes}) != 1:
            raise ValueError("한 측구선에 좌우가 섞여 있습니다.")
        runs.append([nodes[0][0], [j for _, j in nodes]])
    return {"key": _key(paths), "runs": runs}


def _cross(doc):
    # 표의 STA. 문자 정렬점에서 단면 지반 중심까지의 실제 출력 거리.
    tol = .001
    centers = {}
    for e in doc.modelspace():
        if e.dxftype() == "TEXT" and e.dxf.layer == "표내용문자" and "+" in e.dxf.text:
            label = e.dxf.text.strip()
            if label in centers:
                raise ValueError("단면 측점이 중복됩니다.")
            x, y, _ = e.get_placement()[1]
            centers[label] = (x-18.2, y+34.5)
    if not centers:
        raise ValueError("토공표의 측점 문자가 없습니다. 전체 양식으로 출력하세요.")
    index = defaultdict(list)
    for e, path in _lines(doc, SLOPES):
        for p in [path[0], path[-1]]:
            index[_grid(p, tol)].append((e, path))
    return centers, index


def _slope_keys(plot):
    lines = [e for e, _ in _lines(plot.doc, SLOPES)]
    if len(plot.positions)*2 != len(lines) or len(lines) != len(plot.slope_shapes):
        raise ValueError("좌우 사면이 있는 상세 단면을 선택하세요.")
    for index, (e, shape) in enumerate(zip(lines, plot.slope_shapes)):
        yield plot.positions[index//2]["label"], ("좌", "우")[index % 2], e, shape


def _slopes(plot, docs):
    refs = {}
    count = 0
    for doc in docs:
        centers, index = _cross(doc)
        count += sum(map(len, index.values()))//2
        for name, center in centers.items():
            if name in refs:
                raise ValueError("다른 장에 같은 측점이 있습니다.")
            refs[name] = (center, index)
    if count != 2*len(plot.positions) or len(refs) != len(plot.positions):
        raise ValueError("횡단면도 전 장과 현재 출력 구간의 측점 수를 확인하세요.")
    result, used = {}, set()
    for label, side, _, relative in _slope_keys(plot):
        if label not in refs:
            raise ValueError(f"{label} 횡단면도가 없습니다.")
        (cx, cy), index = refs[label]
        target = [(cx+x, cy+y) for x, y in relative]
        hits = []
        for e, path in _near(index, target[0], .001):
            if (len(path) == len(target) and any(all(dist(a, b) <= .001 for a, b in zip(target, order))
                                                  for order in (path, reversed(path)))):
                hits.append(e)
        if len(hits) != 1 or id(hits[0]) in used:
            raise ValueError(f"{label} {side} 사면 형상과 표 위치를 확인하세요. 동일 축척의 전체 양식이 필요합니다.")
        used.add(id(hits[0]))
        result[label+side] = [_key(relative), hits[0].dxf.layer]
    return {"layers": result}


def read(plot, docs):
    if not docs or any(doc.units != 6 for doc in docs):
        raise ValueError("삽입 단위 m인 RP DXF 사본을 선택하세요.")
    return _gutters(plot, docs) if plot.kind == "계획평면도" else _slopes(plot, docs)


def _apply_runs(plot, style):
    lines = list(_lines(plot.doc, (GUTTER,)))
    paths = [pts for _, pts in lines]
    if len(paths) != 2 or _key(paths) != style["key"]:
        raise ValueError("측구선이 변경됐습니다. 분할을 해제하고 다시 읽으세요.")
    spans = [[], []]
    for side, nodes in style["runs"]:
        if (type(side) is not int or side not in (0, 1) or not isinstance(nodes, list) or len(nodes) < 2
                or any(type(i) is not int or not 0 <= i < len(paths[side]) for i in nodes)
                or not (all(a < b for a, b in pairwise(nodes)) or all(a > b for a, b in pairwise(nodes)))):
            raise ValueError("측구선의 좌우 구분과 분할 순서를 확인하세요.")
        spans[side].append(sorted((nodes[0], nodes[-1])))
    for path, pieces in zip(paths, spans):
        prev = 0
        for start, end in sorted(pieces):
            if start != prev:
                raise ValueError("측구선에 겹침 또는 누락이 있습니다.")
            prev = end
        if prev != len(path)-1:
            raise ValueError("측구선이 끝까지 이어지지 않습니다.")
    for e, _ in lines:
        plot.space.delete_entity(e)
    for side, nodes in style["runs"]:
        plot.path(GUTTER, [paths[side][i] for i in nodes])
    plot.issues.append("RP 측구 분할 적용 · 중간 정점 생략, 설계 좌표 유지")


def apply(plot, style):
    try:
        if plot.kind == "계획평면도":
            _apply_runs(plot, style)
        elif plot.kind == "횡단면도":
            for label, side, e, path in _slope_keys(plot):
                key, layer = style["layers"][label+side]
                if key != _key(path) or layer not in SLOPES:
                    raise ValueError(f"{label} 사면이 변경됐습니다. 도면층을 다시 읽으세요.")
                e.dxf.layer = layer
            plot.issues.append("RP 사면 도면층 적용 · 절성토 판정은 형상 기준")
        else:
            raise ValueError("측구·사면 참조는 계획평면도와 횡단면도에만 적용합니다.")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("측구·사면 참조 설정을 다시 읽으세요.") from exc
