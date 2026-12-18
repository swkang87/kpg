"""원지반 단면 중 확인한 범위에만 상하단이 구분된 측량 단면을 연결한다."""
from bisect import bisect_left
from dataclasses import dataclass
from itertools import pairwise

from .geometry import _line, number
from .model import Point


def _level(points, x):
    for a, b in pairwise(points):
        if a.offset_m <= x <= b.offset_m and a.offset_m < b.offset_m:
            # 같은 표고의 가중합에서 생기는 미소 성토가 평탄 절토 도면을 바꾸지 않도록 한다.
            if a.offset_m == x or a.elevation_m == b.elevation_m:
                return a.elevation_m
            if b.offset_m == x:
                return b.elevation_m
            t = (x - a.offset_m) / (b.offset_m - a.offset_m)
            return a.elevation_m * (1-t) + b.elevation_m * t
    raise ValueError("경계 접속 위치가 지반선 범위 밖입니다")


def clip(points, left, right):
    """지정 범위만 남긴다. 경계에 수직벽이 있으면 두 높이를 유지한다."""
    if not points:
        return ()
    if not points[0].offset_m <= left < right <= points[-1].offset_m:
        raise ValueError("입력 지반 밖으로 연장할 수 없습니다")
    selected = [p for p in points if left <= p.offset_m <= right]
    if not selected or selected[0].offset_m != left:
        selected.insert(0, Point(left, _level(points, left)))
    if selected[-1].offset_m != right:
        selected.append(Point(right, _level(points, right)))
    return tuple(selected)


@dataclass(frozen=True)
class Feature:
    source_id: str
    role: str
    face: str
    stations: tuple
    sections: tuple

    def at(self, station, face):
        s = number(station, "측점")
        if self.face not in ("both", face) or not self.stations[0] <= s <= self.stations[-1]:
            return None
        i = bisect_left(self.stations, s)
        if self.stations[i] == s:
            return self.sections[i]
        # 같은 형상의 대응 정점끼리만 보간한다. 수직면 위아래를 별도로 추적한다.
        t = (s-self.stations[i-1]) / (self.stations[i]-self.stations[i-1])
        return tuple((x+(u-x)*t, None if z is None else z+(v-z)*t)
                     for (x, z), (u, v) in zip(self.sections[i-1], self.sections[i], strict=True))


def _vertices(raw):
    if not isinstance(raw, list) or len(raw) < 3:
        raise ValueError("지반 보완에는 양쪽 접속점과 내부 정점이 필요합니다")
    points, pattern = [], []
    for i, item in enumerate(raw):
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("지반 보완 정점에는 [횡거리, 표고]를 입력하세요")
        x = number(item[0], "보완 횡거리")
        z = None if item[1] is None else number(item[1], "보완 표고")
        if z is None and 0 < i < len(raw)-1:
            raise ValueError("양 끝 접속점만 표고를 null로 지정할 수 있습니다")
        if points:
            a, b = points[-1]
            if x < a:
                raise ValueError("보완 횡거리가 역순입니다")
            step = 0
            if x == a:
                if z is None or b is None or z == b or pattern and pattern[-1]:
                    raise ValueError("수직 경계에는 서로 다른 표고 두 개가 필요합니다")
                step = 1 if z > b else -1
            pattern.append(step)
        points.append((x, z))
    return tuple(points), (tuple(pattern), points[0][1] is None, points[-1][1] is None)


def build_features(raw):
    if not isinstance(raw, list):
        raise ValueError("ground_features에 지반 보완 목록을 입력하세요")
    result, used = [], set()
    for row in raw:
        keys = {"source_id", "role", "profiles"}
        if not isinstance(row, dict) or not keys <= row.keys() <= keys | {"face"}:
            raise ValueError("지반 보완 자료의 source_id, role, profiles, 선택 face를 확인하세요")
        key, role, face = row["source_id"], row["role"], row.get("face", "both")
        if (not isinstance(key, str) or not key.isprintable() or not key.strip()
                or key != key.strip() or key[0] in "=+-@" or len(key) > 128 or key in used):
            raise ValueError("중복과 수식 기호가 없는 지반 보완 자료 이름이 필요합니다")
        used.add(key)
        if role not in ("terrain_survey", "drawing", "trial"):
            raise ValueError("지반 보완 자료는 지형 실측, 도면 또는 시험 입력만 허용합니다")
        if face not in ("both", "before", "after") or (face != "both" and
                isinstance(row["profiles"], list) and len(row["profiles"]) != 1):
            raise ValueError("직전 또는 직후 보완은 한 위치씩 지정하세요")
        if not isinstance(row["profiles"], list) or not row["profiles"]:
            raise ValueError("보완 단면 목록이 비었습니다")
        stations, sections = [], []
        for p in row["profiles"]:
            if not isinstance(p, dict) or set(p) != {"station_m", "points"}:
                raise ValueError("보완 단면의 station_m과 points를 확인하세요")
            s = number(p["station_m"], "지반 보완 측점")
            if s < 0 or stations and s <= stations[-1]:
                raise ValueError("보완 측점은 중복 없이 오름차순으로 지정하세요")
            points, pattern = _vertices(p["points"])
            if stations and pattern != prior_pattern:
                raise ValueError("연속 보완 단면의 정점 수, 단차 방향과 접속 방식을 맞추세요")
            prior_pattern = pattern
            stations.append(s)
            sections.append(points)
        result.append(Feature(key, role, face, tuple(stations), tuple(sections)))
    return tuple(result)


def apply_features(ground, features, station, face):
    """지정한 부분만 바꾼다. 결측과 알려진 지형 밖은 새 표고로 메우지 않는다."""
    changes = []
    for feature in features:
        nodes = feature.at(station, face)
        if nodes is not None:
            changes.append((nodes[0][0], nodes[-1][0], feature.source_id, nodes))
    if not changes or not ground:
        return ground, ()
    changes.sort()
    left, right = ground[0].offset_m, ground[-1].offset_m
    result, cursor = [], 0
    for i, (low, high, key, nodes) in enumerate(changes):
        if i and changes[i-1][1] >= low:
            raise ValueError(f"{station} m 지반 보완 범위가 겹칩니다")
        lo, hi = float(low), float(high)
        if hi <= left or lo >= right:
            raise ValueError(f"{station} m {key} 보완 범위가 계산 폭 밖입니다")
        while cursor < len(ground) and ground[cursor].offset_m < lo:
            result.append(ground[cursor])
            cursor += 1
        while cursor < len(ground) and ground[cursor].offset_m <= hi:
            cursor += 1
        patch = []
        for x, z in nodes:
            x = float(x)
            if z is None:
                z = _level(ground, x)
            elif x in (lo, hi) and left < x < right and float(z) != _level(ground, x):
                raise ValueError(f"{key} 양 끝 표고를 null로 두어 원지반에 접속하세요")
            patch.append(Point(x, float(z), key))
        _line(patch, key)
        result.extend(clip(patch, max(left, lo), min(right, hi)))
    result.extend(ground[cursor:])
    if not any(p.offset_m == 0 for p in result):
        i = next(i for i, p in enumerate(result) if p.offset_m > 0)
        result.insert(i, Point(0., _level(result, 0.)))
    if sum(p.offset_m == 0 for p in result) > 1:
        raise ValueError("중심에 두 표고가 있어 지반고를 정할 수 없습니다. 측선을 확인하세요")
    final = tuple(Point(p.offset_m, p.elevation_m, p.source_id, p.source_row, i)
                  for i, p in enumerate(result, 1))
    _line(final, "보완 후 지반")
    return final, tuple(c[2] for c in changes)
