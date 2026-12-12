"""설계와 검수에서 함께 쓰는 공종·재료 식별자와 구간 검산."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, localcontext
import re

from .quantity import _volume


@dataclass(frozen=True, order=True)
class WorkItemKey:
    work_item: str
    material_class: str = "unspecified"

    def __post_init__(self):
        for code in (self.work_item, self.material_class):
            if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code):
                raise ValueError("공종과 재료 코드는 영문 소문자로 시작하고 소문자, 숫자, 밑줄만 사용하세요")

    @classmethod
    def read(cls, record):
        return cls(record["work_item"], record.get("material_class", "unspecified"))


def rounded(value, digits, mode="round"):
    if mode not in ("round", "truncate") or type(digits) is not int or not 0 <= digits <= 10:
        raise ValueError("반올림·절사 방법과 소수 자릿수를 확인하세요")
    policy = ROUND_HALF_UP if mode == "round" else ROUND_DOWN
    with localcontext() as context:
        context.prec = 50
        return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=policy))


def interval(a, b, distance, digits, mode="round"):
    """저장 거리의 미세한 차이를 임의로 반올림하지 않는다."""
    if a is None or b is None or distance is None:
        return None
    # 엑셀의 유효숫자 15자리에서 이진 덧셈 찌꺼기만 정리한 뒤 구간 정책을 적용한다.
    amount = _volume(a, b, distance)
    return rounded(format(amount, ".15g"), digits, mode)


def difference(a, b):
    if a is None or b is None:
        return None
    return float(Decimal(str(a)) - Decimal(str(b)))


def adjacent_impacts(rows, index, replacement):
    """같은 공종의 끝측점별 계산 행에서 한 단면 변경 가정의 영향만 구한다."""
    changes = []
    for right in (index, index + 1):
        if not 0 < right < len(rows):
            continue
        left, end = rows[right - 1], rows[right]
        if not end["can_simulate"]:
            return []
        a = replacement if right != index else left["input_used"]
        b = replacement if right == index else end["input_used"]
        after = interval(a, b, end["distance_m"], end["digits"], end["rounding"])
        before = end["expected"]
        changes.append(dict(start_m=left["station_m"], end_m=end["station_m"],
                            before=before, after=after, delta=difference(after, before)))
    return changes
