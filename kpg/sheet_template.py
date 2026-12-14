"""횡단면도 출력용 서식과 측점 순서를 보존하는 용지 배치. 모든 길이는 용지 mm다."""
from decimal import Decimal
from math import isfinite
from pathlib import Path

from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS

from designcore.project import parse_json, resource

from .config import layer_name

_PAPERS = {"A3": (420, 297), "A1": (841, 594)}
_FIELDS = set("format paper scale_x scale_y margin_mm gap_mm text_mm font company title prefix decimals layers".split())
_ROLES = set("frame grid text axis ground stripped design surface cut fill warning".split())


MASS_LAYERS = {
    "review_left": dict(name="검토_좌측사면", color=30, lineweight=30),
    "review_right": dict(name="검토_우측사면", color=30, lineweight=30),
    "ripping": dict(name="횡단_리핑암", color=34, lineweight=18),
    "blasting": dict(name="횡단_발파암", color=204, lineweight=18),
    "formation": dict(name="횡단_노상상단", color=136, lineweight=18),
    "bottom": dict(name="횡단_노상하단", color=164, lineweight=18),
    "step_path": dict(name="횡단_층따기", color=16, lineweight=18),
}


def dimensions(cfg):
    """가로 용지의 실제 폭과 높이. 자동 회전이나 축척 변경은 하지 않는다."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get("paper"), str) or cfg["paper"] not in _PAPERS:
        raise ValueError("횡단면도 용지는 A3 또는 A1을 선택하세요")
    return _PAPERS[cfg["paper"]]


def _body(cfg):
    width, height = dimensions(cfg)
    # 1.05 mm 같은 간격을 이진 소수로 더하면 마지막 단면이 빈 다음 장으로 밀릴 수 있다.
    margin, gap = Decimal(str(cfg["margin_mm"])), Decimal(str(cfg["gap_mm"]))
    # 표제란 22 mm, 머리말 16 mm, 본문 위아래에 단면 간격만큼의 여백을 둔다.
    return margin, margin + 22 + gap, width - margin, height - margin - 16 - gap, gap


def _finite(value):
    return (type(value) is int and abs(value) < 2**53) or (type(value) is float and isfinite(value))


def _text(value, field, limit):
    if (not isinstance(value, str) or not value or len(value) > limit or value != value.strip()
            or not value.isprintable() or any(token in value for token in ("%%", "%<", "\\"))):
        raise ValueError(f"횡단면도 서식 {field}에 CAD에서 사용할 문자 1~{limit}자를 입력하세요")


def _layers(layers):
    if not isinstance(layers, dict) or layers.keys() not in (_ROLES, _ROLES | MASS_LAYERS.keys()):
        raise ValueError("횡단면도 서식의 레이어 항목을 확인하세요")
    names = {"0", "defpoints"}
    for role, spec in layers.items():
        if not isinstance(spec, dict) or spec.keys() != {"name", "color", "lineweight"}:
            raise ValueError(f"{role} 레이어의 이름, 색상, 선두께를 지정하세요")
        name, color, weight = spec["name"], spec["color"], spec["lineweight"]
        _text(name, role, 255)
        layer_name(name, role)
        if name.casefold() in names:
            raise ValueError(f"{role} 레이어의 이름이 중복되거나 예약된 이름입니다")
        names.add(name.casefold())
        if type(color) is not int or not 1 <= color <= 255:
            raise ValueError(f"{role} 레이어 색상은 ACI 1~255 정수로 지정하세요")
        if type(weight) is not int or weight not in VALID_DXF_LINEWEIGHTS:
            raise ValueError(f"{role} 레이어의 DXF 선두께(0.01 mm 단위)를 확인하세요")


def validate(cfg):
    """외부 서식과 저장한 도면의 서식 사본에 같은 규칙을 적용한다."""
    if not isinstance(cfg, dict) or cfg.keys() != _FIELDS or cfg["format"] != "KPG-section-template/1":
        raise ValueError("KPG-section-template/1 횡단면도 서식의 필수 항목과 판본을 확인하세요")
    for key, low, high in (("scale_x", 1, 10000), ("scale_y", 1, 10000), ("decimals", 0, 6)):
        if type(cfg[key]) is not int or not low <= cfg[key] <= high:
            raise ValueError(f"횡단면도 서식 {key}에 {low}~{high} 정수를 입력하세요")
    for key, low in (("margin_mm", 5), ("gap_mm", 1), ("text_mm", 1.5)):
        if not _finite(cfg[key]) or cfg[key] < low:
            raise ValueError(f"횡단면도 서식 {key}에 {low} mm 이상의 수치를 입력하세요")
    if cfg["text_mm"] > 4:
        raise ValueError("횡단면도 문자 높이는 4 mm 이하여야 합니다")
    left, bottom, right, top, _ = _body(cfg)
    if left >= right or bottom >= top:
        raise ValueError("여백과 간격을 제외한 단면 배치 공간이 없습니다")
    for key, limit in (("title", 32), ("company", 32), ("prefix", 12), ("font", 128)):
        _text(cfg[key], key, limit)
    font = cfg["font"]
    if (font.startswith(".") or set('<>:"/|?*') & set(font)
            or not font.lower().endswith((".ttf", ".ttc", ".otf", ".shx"))):
        raise ValueError("도면 글꼴은 경로를 제외한 글꼴 파일명으로 지정하세요")
    _layers(cfg["layers"])
    return cfg


def load(path=None):
    """기본 서식 또는 외부 JSON 전체를 읽는다. 누락된 속성을 임의로 보충하지 않는다."""
    if path is None:
        return validate(resource("resources/section_sheet.json"))
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("횡단면도 서식 JSON 파일을 선택하세요")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("횡단면도 서식은 64 KiB 이하여야 합니다")
    return validate(parse_json(raw.decode("utf-8-sig")))


def arrange(cfg, sizes):
    """입력 순서대로 (장 번호, 단면 칸의 왼쪽 아래 x, y)를 반환한다.

    같은 줄은 위쪽에 맞추고 가장 높은 칸의 아래에서 다음 줄을 시작한다.
    남은 높이가 부족하면 다음 장으로 넘긴다. 각 칸의 폭과 높이에는 주기도 포함한다.
    """
    left, bottom, right, top, gap = _body(validate(cfg))
    page, x, y, row_height = 1, left, top, 0
    result = []
    for index, pair in enumerate(sizes, 1):
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not all(_finite(v) and v > 0 for v in pair)):
            raise ValueError(f"{index}번째 단면의 폭과 높이를 확인하세요")
        width, height = (Decimal(str(v)) for v in pair)
        if width > right - left or height > top - bottom:
            raise ValueError(f"{index}번째 단면({width:.2f} x {height:.2f} mm)이 도곽을 벗어납니다. "
                             "용지 또는 축척을 직접 조정하세요")
        if x + width > right:
            x, y, row_height = left, y - row_height - gap, 0
        if y - height < bottom:
            page, x, y, row_height = page + 1, left, top, 0
        result.append((page, float(x), float(y - height)))
        x += width + gap
        row_height = max(row_height, height)
    return result
