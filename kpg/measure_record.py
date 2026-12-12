"""측정 기록은 원본 점 번호와 조건만 저장하고 다시 열 때 원본에서 재계산한다."""
from dataclasses import dataclass
from math import isfinite

import laspy

from .cloud_query import Hit
from .config import InputError
from .measure_source import check_index


MODES = {"distance": "거리", "area": "면적", "volume": "체적", "profile": "종횡단"}
FIELDS = {"distance": (), "area": (), "volume": ("base_z", "step"),
          "profile": ("step", "band", "spacing", "width")}
LIMITS = {"base_z": (-1_000_000, 1_000_000), "step": (0.01, 1000), "band": (0.01, 1000),
          "spacing": (0.01, 10000), "width": (0.01, 10000)}


@dataclass(frozen=True)
class Record:
    mode: str
    ids: tuple[int, ...]
    ground: bool
    settings: dict[str, float]
    auto_base: bool = False

    def __post_init__(self):
        if not isinstance(self.mode, str) or self.mode not in MODES or type(self.ground) is not bool:
            raise InputError("측정 종류와 분류 조건을 확인하세요")
        if type(self.auto_base) is not bool or (self.auto_base and self.mode != "volume"):
            raise InputError("자동 기준고 설정을 확인하세요")
        if self.mode in ("distance", "profile"):
            if len(self.ids) != 2:
                raise InputError("시작점과 끝점을 선택하세요")
        elif len(self.ids) < 3:
            raise InputError("경계점을 세 곳 이상 선택하세요")
        if (any(type(i) is not int or i < 0 for i in self.ids)
                or len(set(self.ids)) != len(self.ids)):
            raise InputError("중복되거나 유효하지 않은 원본 점 번호입니다")
        if self.ground and not FIELDS[self.mode]:
            raise InputError("거리와 면적에서는 지면 필터를 사용하지 않습니다")
        if not isinstance(self.settings, dict) or set(self.settings) != set(FIELDS[self.mode]):
            raise InputError("측정 조건 항목을 확인하세요")
        for key, value in self.settings.items():
            low, high = LIMITS[key]
            if type(value) not in (int, float) or not low <= value <= high:
                raise InputError("측정 범위 또는 간격을 확인하세요")

    def encode(self):
        return dict(mode=self.mode, numbers=[i + 1 for i in self.ids],
                    ground=self.ground, settings=self.settings.copy(), auto_base=self.auto_base)

    @classmethod
    def decode(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"mode", "numbers", "ground", "settings", "auto_base"}:
            raise InputError("측정 기록 형식이 올바르지 않습니다")
        numbers = raw["numbers"]
        if not isinstance(numbers, list) or any(type(n) is not int for n in numbers):
            raise InputError("원본 점 번호 목록이 올바르지 않습니다")
        return cls(raw["mode"], tuple(n-1 for n in numbers), raw["ground"], raw["settings"], raw["auto_base"])

    def read_hits(self, index, cancel=None):
        """저장된 좌표를 믿거나 전역 표본을 검색하지 않고 원본 LAS 행을 읽는다."""
        check_index(index, cancel)
        if max(self.ids) >= index.count:
            raise InputError("측정 기록에 원본 범위를 벗어난 점 번호가 있습니다")
        hits = {}
        with laspy.open(index.path) as reader:
            for i in sorted(self.ids):
                check_index(index, cancel)
                reader.seek(i)
                p = reader.read_points(1)
                if len(p) != 1:
                    raise InputError("측정한 원본 점을 읽을 수 없습니다")
                xyz = tuple(float(axis[0]) for axis in (p.x, p.y, p.z))
                if not all(map(isfinite, xyz)):
                    raise InputError("원본 점 좌표가 유한하지 않습니다")
                hits[i] = Hit(xyz, i, int(p.classification[0]), 0.)
        check_index(index, cancel)
        return [hits[i] for i in self.ids]

    def calculate(self, index, hits, cancel=None):
        from .measure import area, distance, volume
        from .measure_sections import profiles

        check_index(index, cancel)
        if tuple(hit.id for hit in hits) != self.ids or max(self.ids) >= index.count:
            raise InputError("선택한 점 번호가 측정 기록과 일치하지 않습니다")
        vertices = [hit.xyz for hit in hits]
        if self.auto_base and min(p[2] for p in vertices) != self.settings["base_z"]:
            raise InputError("자동 기준고와 선택한 경계점의 최저 높이가 다릅니다")
        if self.mode == "distance":
            result = distance(vertices)
        elif self.mode == "area":
            result = area(vertices)
        else:
            operation = volume if self.mode == "volume" else profiles
            result = operation(index, vertices, ground=self.ground, cancel=cancel, **self.settings)
        check_index(index, cancel)
        return result
