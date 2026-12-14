"""도로 편집기의 읽기 전용 비교. 설계 결과의 면적·구간량·합계를 그대로 쓴다."""
from dataclasses import dataclass

from .design_overlay import load_reference, signed_value


def position(row):
    return row["station_m"], row["face"]


def same_section(old, new):
    # 같은 거리라도 측선 방향이나 원점이 달라지면 다른 지점을 비교하게 된다.
    fields = ("station_id", "station_m", "face", "axis_station_m", "e_m", "n_m", "right_e", "right_n")
    return old is not None and all(old.get(k) == new.get(k) for k in fields)


def read_fieldbook(path, route, rows, *, confirmed):
    """별도 사본으로 읽는다. 기존 야장 CSV에는 좌표계·표고 기준 메타데이터가 없다."""
    if not confirmed:
        raise ValueError("원점, 측선 방향, 좌표계와 표고 기준 일치를 먼저 확인하세요.")
    sections = load_reference(path)
    keys = {position(r) for r in rows}
    if not any(s.alignment_id == route and (s.station_m, s.face) in keys for s in sections):
        raise ValueError("같은 노선, 측점과 직전·직후 구분이 있는 야장을 선택하세요.")
    return sections


def center(points):
    """중심까지 닿지 않거나 중심이 단차이면 임의의 높이를 채우지 않는다."""
    prev = level = None
    for p in points or ():
        x, z = (p.offset_m, p.elevation_m) if hasattr(p, "offset_m") else p
        if x == 0:
            if level is not None and level != z:
                return None
            level = z
        elif x > 0:
            if level is not None or prev is None:
                return level
            a, b = prev
            return b+(z-b)*(-a)/(x-a)
        prev = x, z
    return level


def profile_pairs(comparison, rows, route, mode):
    """각 측점에서 (기준 지반고, 기준 계획고 또는 토공고)를 얻는다."""
    for row in rows:
        key = position(row)
        old = comparison.initial.get(key)
        if not same_section(old, row):
            yield None, None
        elif mode == "reference":
            ref = comparison.reference.get((route, *key))
            yield (center(ref.ground), center(ref.design)) if ref else (None, None)
        else:
            yield old.get("ground_z_m"), old.get("design_z_m")


def current_heights(row, mode):
    return (row.get("ground_z_m"), center(row.get("design")) if mode == "reference"
            else row.get("design_z_m"))


def difference(current, old):
    return current-old if current is not None and old is not None else None


@dataclass(frozen=True)
class Change:
    label: str
    old: tuple
    new: tuple
    reason: str = ""

    @property
    def delta(self):
        if self.reason:
            return None, None
        return tuple(difference(a, b) for a, b in zip(self.new, self.old))

    def display(self):
        return tuple("보류" if d is None else "0" if d == 0 else signed_value(d, 4) for d in self.delta)


class Review:
    """두 판에서 단면과 인접 구간을 각각 대응시킨다. 각 구간의 수량은 끝 행에 있다."""

    def __init__(self, baseline, current):
        self.before = baseline
        self.current = current
        self.rows = current["sections"]
        self.old = {position(r): (i, r) for i, r in enumerate(baseline["sections"])}
        old_rows = self.before["sections"]
        self.comparable = bool(old_rows and self.rows and all(
            same_section(old_rows[i], self.rows[i]) for i in (0, -1)
        ) and abs(sum(r["length_m"] or 0 for r in old_rows)
                  - sum(r["length_m"] or 0 for r in self.rows)) < 1e-8)

    def _match(self, row):
        i, prev = self.old.get(position(row), (None, None))
        return (i, prev) if same_section(prev, row) else (None, None)

    @staticmethod
    def _pair(label, old, new, unit, reason=""):
        def values(r):
            return tuple(r.get(k+unit) for k in ("cut_", "fill_")) if r else (None, None)
        return Change(label, values(old), values(new), reason)

    def _edge(self, label, end):
        if end <= 0 or end >= len(self.rows):
            return Change(label, (None, None), (None, None), "구간 없음")
        a, b = self.rows[end-1], self.rows[end]
        i, _ = self._match(a)
        j, old = self._match(b)
        reason = ""
        if i is None or j != i+1 or old["length_m"] != b["length_m"]:
            reason = "구간 변경"
            old = None
        elif any(r.get("terrain_span", {}).get("blocked") for r in (b, old)):
            reason = "지형 결측"
        name = f'{label}  {a["station_m"]:g}~{b["station_m"]:g} m'
        return self._pair(name, old, b, "m3", reason)

    def changes(self, index):
        row = self.rows[index]
        _, old = self._match(row)
        yield self._pair("선택 단면 ㎡", old, row, "m2", "" if old else "측선 변경")
        # 직전·직후 중 무엇을 선택해도 실거리 앞뒤와 길이 0인 경계를 함께 보여 준다.
        first = index - int(row["face"] == "after")
        last = index + int(row["face"] == "before")
        yield self._edge("앞", first)
        if last > first:
            yield self._edge("경계", last)
        yield self._edge("뒤", last+1)
        yield self._pair("노선 합계 ㎥", self.before, self.current, "m3",
                         "" if self.comparable else "범위 변경")
