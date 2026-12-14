"""DXF 검산에서 확인한 단면선의 표시 좌표. 토적표와 발행 자료는 변경하지 않는다."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Trace:
    role: str
    name: str
    original: tuple
    edited: tuple
    changed: bool

    def window(self):
        """양쪽의 공통 앞뒤를 제외하고 변화 구간을 잇는 양 끝점까지 포함한다."""
        a, b = self.original, self.edited
        n = min(len(a), len(b))
        start = end = 0
        while start < n and a[start] == b[start]:
            start += 1
        while end < n-start and a[-1-end] == b[-1-end]:
            end += 1
        left, stop = max(0, start-1), (1-end if end > 1 else None)
        return a[left:stop] + b[left:stop]


def metres(points, entry, sx, sy):
    x0, y0 = entry["origin"]
    line = tuple(((x-x0)*sx, (y-y0)*sy+entry["datum_m"]) for x, y in points)
    if len(line) < 2 or not all(isfinite(x) and isfinite(y) for x, y in line):
        raise ValueError("단면의 횡거리와 표고를 확인하세요")
    return line


def neighbours(rows):
    """구간량 검산과 같은 블록의 이전 단면을 찾는다. 길이 0 m는 연결, 미지정은 단절이다."""
    last, previous = {}, {}
    for row in rows:
        block = row["block_id"]
        if row["length_m"] is not None and block in last:
            previous[row["id"]] = last[block]
        last[block] = row["id"]
    return previous


# CAD 등의 실수 좌표를 같은 횡거리로 되돌릴 때의 부동소수 오차만 허용한다.
_EPS = 1e-9


def offsets(trace):
    """다른 판의 정점을 찾아 붙이지 않고 두 선에 있는 횡거리의 합집합을 쓴다."""
    return sorted({x for x, _ in trace.original + trace.edited})


def first_offset(trace):
    if trace.changed:
        # 한쪽에만 있는 정점을 우선한다. 동위치의 표고는 두 선에서 각자 구한다.
        before, after = set(trace.original), set(trace.edited)
        for line, other in ((trace.edited, before), (trace.original, after)):
            for xy in line:
                if xy not in other:
                    return xy[0]
    xs = offsets(trace)
    return min(max(0., xs[0]), xs[-1])


def _crossings(line, x):
    values = []
    for (a, u), (b, v) in zip(line, line[1:]):
        if not min(a, b)-_EPS <= x <= max(a, b)+_EPS:
            continue
        if abs(b-a) <= _EPS:
            values.extend((u, v))
        else:
            t = min(1., max(0., (x-a)/(b-a)))
            values.append(u + (v-u)*t)
    unique = []
    for z in sorted(values):
        if not unique or z-unique[-1] > _EPS:
            unique.append(z)
    return tuple(unique)


@dataclass(frozen=True)
class Reading:
    offset: float
    original: tuple
    edited: tuple

    @property
    def delta(self):
        if len(self.original) == len(self.edited) == 1:
            return self.edited[0]-self.original[0]
        return None

    @staticmethod
    def level(values):
        if not values:
            return "범위 밖"
        if len(values) > 1:
            return f"{values[0]:.4f}~{values[-1]:.4f} m"
        return f"{values[0]:.6f} m"

    def difference(self):
        if not self.original or not self.edited:
            return "공통 범위 밖"
        if self.delta is None:
            return "단차·복수 교점"
        return f"{self.delta:+.6f} m" if abs(self.delta) >= .0000005 else "0.000000 m"


def read_at(trace, offset):
    """선분 내부에서만 선형 보간한다. 단차·폐합선의 여러 표고를 한 값으로 치환하지 않는다."""
    if not isfinite(offset):
        raise ValueError("횡거리(m)를 숫자로 입력하세요.")
    return Reading(offset, _crossings(trace.original, offset), _crossings(trace.edited, offset))


def _number(value, sign=False):
    if value is None:
        return "미산정"
    if 0 < abs(value) < .0000005:
        return f"{value:+.7g}" if sign and abs(value) > 1e-7 else "0.000000"
    return f"{value:+.6f}" if sign and value else f"{value:.6f}"


def interval_title(row, previous):
    if row["length_m"] is None:
        return "앞 구간 없음"
    if previous is None:
        return "앞 단면 확인 필요"
    return f'{previous["label"]} → {row["label"]}   /   {row["length_m"]:g} m'


def quantity_rows(row, previous, kind):
    """검산표 원정밀도 값을 사용하고 표시용 반올림으로 구간량을 다시 계산하지 않는다."""
    def values(label, source, suffix):
        if source is None or suffix == "m3" and source["length_m"] is None:
            return label, "-", "-", "-"
        key = kind + "_" + suffix
        return label, _number(source["base_"+key]), _number(source[key]), _number(source["delta_"+key], True)

    return (values("앞 단면 ㎡", previous, "m2"), values("이 단면 ㎡", row, "m2"),
            values("앞 구간 ㎥", row, "m3"))


def other_quantities(row, kind):
    entries = ["사본 폐합 " + _number(row["boundary_"+kind+"_m2"]) + " ㎡"]
    if "ledger" in row:
        entries.append("원판 공종 채택 " + _number(row["adopted_"+kind+"_m2"]) + " ㎡")
    return "    ·    ".join(entries)


def primary_kind(row):
    for suffix in ("m2", "m3"):
        cut, fill = (abs(row["delta_"+k+"_"+suffix] or 0) for k in ("cut", "fill"))
        if max(cut, fill) > (1e-7 if suffix == "m2" else 1e-6):
            return "cut" if cut > fill else "fill"
    return "fill" if "fill" in row["changed_roles"] or (row["base_fill_m2"] or 0) > (row["base_cut_m2"] or 0) else "cut"
