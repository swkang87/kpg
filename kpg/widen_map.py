"""현황 역할은 제안만 한다. 원도 핸들과 실좌표·표고 지문을 별도로 보존한다."""

from collections import Counter, defaultdict
from math import dist

from designcore.revisions import fingerprint
from designcore.widen import scalar
from .plan_output import _original_geometry


_NAMES = {
    "axis": ("중심", "center", "axis"),
    "existing_observed": ("포장", "asphalt", "pave"),
    "terrain": ("지형", "등고", "contour"),
    "wall": ("담장", "울타리", "wall", "fence"),
    "building": ("건물", "건축", "building"),
    "parcel": ("지적", "필지", "parcel"),
    "drain": ("측구", "drain"),
}


def suggestions(name):
    return [k for k, words in _NAMES.items() if any(x in name.lower() for x in words)]


def inventory(base):
    layers = {}
    features = {f.handle: f for f in base.features}
    for name in base.layers:
        layers[name] = dict(
            layer=name,
            count=base.layers[name],
            kinds=Counter(),
            closed=0,
            with_z=0,
            suggestions=suggestions(name),
            objects={},
            issues=[],
        )
    seen = defaultdict(dict)
    if len(base.doc.modelspace()) != sum(base.layers.values()):
        raise ValueError("현황 도형 목록이 바뀌었습니다. 원도를 다시 여세요")
    names = {n.casefold(): n for n in layers}
    for e in base.doc.modelspace():
        if e.dxf.layer.casefold() not in names:
            raise ValueError("현황 레이어가 바뀌었습니다. 원도를 다시 여세요")
        layer = layers[names[e.dxf.layer.casefold()]]
        handle = e.dxf.handle
        kind = e.dxftype()
        layer["kinds"][kind] += 1
        f = features.get(handle)
        if not f:
            layer["issues"].append(f"#{handle} {kind} 미해석")
        else:
            layer["closed"] += int(f.closed)
            if kind == "LINE" and (e.dxf.start.z or e.dxf.end.z) or kind == "POLYLINE" and e.is_3d_polyline:
                layer["with_z"] += 1
            if not f.shape.is_simple:
                layer["issues"].append(f"#{handle} 자기 교차")
            if not f.label:
                group = seen[f.layer]
                shape = f.shape.normalize().wkb
                if shape in group:
                    layer["issues"].append(f"#{handle} / #{group[shape]} 중복 도형")
                group[shape] = handle
        # WCS와 원도 기하를 함께 묶는다. 재저장이나 핸들 재할당을 승인으로 간주하지 않는다.
        layer["objects"][handle] = fingerprint([kind, _original_geometry(e), f.shape.wkb_hex if f else None])
    for v in layers.values():
        v["sha256"] = fingerprint(v["objects"])
    return layers


def match_sources(old, current):
    changes = []
    for name, layer in old.items():
        objects = current.get(name, {}).get("objects", {})
        index = defaultdict(list)
        for h, sig in objects.items():
            index[sig].append(h)
        for h, sig in layer["objects"].items():
            if objects.get(h) != sig:
                changes.append(
                    dict(
                        layer=name,
                        handle=h,
                        candidates=sorted(index[sig]),
                        reason="원도 핸들 불일치" if index[sig] else "원도 도형 변경 또는 누락",
                    )
                )
    return changes


def controls(spec):
    """동일 원도 한 장을 쓰는 경우와 외부 기준점으로 대조하는 경우를 구분한다."""
    if spec is None:
        return "단일 원도 · 외부 좌표 정합 미검토"
    if not isinstance(spec, dict) or spec.keys() != {"pairs", "tolerance_m"}:
        raise ValueError("공통점 쌍과 허용값을 함께 입력하세요")
    pairs = spec["pairs"]
    tol = scalar(spec["tolerance_m"], "공통점 허용값")
    if tol < 0 or not isinstance(pairs, list):
        raise ValueError("공통점과 허용값을 확인하세요")
    points = set()
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 4:
            raise ValueError("공통점은 [도면 E, 도면 N, 기준 E, 기준 N]입니다")
        e, n, x, y = map(scalar, pair)
        if dist((e, n), (x, y)) > tol:
            raise ValueError("공통점 오차가 입력한 허용값을 넘습니다")
        points.add((e, n))
    if len(points) < 2:
        raise ValueError("서로 다른 공통점 두 곳 이상이 필요합니다")
    return "지정한 공통점 대조 범위 이내"
