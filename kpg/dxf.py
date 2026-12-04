"""가장 단순한 DXF(R12, AC1009) 쓰기. ZWCAD·AutoCAD가 모두 읽는 형식이며 외부 라이브러리가 필요 없다.

선(LINE), 2차원 폴리선(POLYLINE), 원(CIRCLE), 글자(TEXT), 점(POINT)만 쓴다. 글자와 레이어 이름은 ASCII만 허용한다.
R12에는 유니코드 규정이 없어 한글은 CAD의 코드페이지 설정에 따라 깨질 수 있기 때문이다.
"""
import math
from .config import InputError


def _number(value):
    if not math.isfinite(value):           # nan이 들어간 DXF는 CAD가 열지 못하거나 도면 범위가 망가진다
        raise InputError(f"DXF에 쓸 수 없는 수치입니다: {value}")
    return f"{value:.4f}"


class Dxf:
    def __init__(self):
        self.layers = {"0": 7}
        self.entities = []

    def layer(self, name, color):
        self._ascii(name)
        self.layers[name] = color

    @staticmethod
    def _ascii(value):
        if not value.isascii() or "\n" in value or "\r" in value:
            raise InputError(f"DXF에는 ASCII 글자만 쓸 수 있습니다: {value!r}")
        return value

    def _add(self, kind, layer, *pairs):
        if layer not in self.layers:
            raise InputError(f"정의하지 않은 DXF 레이어: {layer}")
        self.entities += [(0, kind), (8, layer), *pairs]

    def line(self, layer, x1, y1, x2, y2):
        self._add("LINE", layer, (10, _number(x1)), (20, _number(y1)), (30, "0.0"),
                  (11, _number(x2)), (21, _number(y2)), (31, "0.0"))

    def point(self, layer, x, y):
        self._add("POINT", layer, (10, _number(x)), (20, _number(y)), (30, "0.0"))

    def circle(self, layer, x, y, radius):
        self._add("CIRCLE", layer, (10, _number(x)), (20, _number(y)), (30, "0.0"), (40, _number(radius)))

    def text(self, layer, x, y, height, value, rotation=0):
        """rotation은 도(°), 반시계 방향. 90이면 아래에서 위로 읽는 세로쓰기."""
        self._add("TEXT", layer, (10, _number(x)), (20, _number(y)), (30, "0.0"), (40, _number(height)),
                  (1, self._ascii(value)), *([(50, _number(rotation))] if rotation else []))

    def polyline(self, layer, points):
        self._add("POLYLINE", layer, (66, 1), (10, "0.0"), (20, "0.0"), (30, "0.0"), (70, 0))
        for x, y in points:
            self._add("VERTEX", layer, (10, _number(x)), (20, _number(y)), (30, "0.0"))
        self._add("SEQEND", layer)

    def save(self, path):
        groups = [(0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1009"), (0, "ENDSEC"),
                  (0, "SECTION"), (2, "TABLES"),
                  (0, "TABLE"), (2, "LTYPE"), (70, 1),
                  (0, "LTYPE"), (2, "CONTINUOUS"), (70, 0), (3, "Solid line"), (72, 65), (73, 0), (40, "0.0"),
                  (0, "ENDTAB"),
                  (0, "TABLE"), (2, "LAYER"), (70, len(self.layers))]
        for name, color in self.layers.items():
            groups += [(0, "LAYER"), (2, name), (70, 0), (62, color), (6, "CONTINUOUS")]
        groups += [(0, "ENDTAB"),
                   (0, "TABLE"), (2, "STYLE"), (70, 1),
                   (0, "STYLE"), (2, "STANDARD"), (70, 0), (40, "0.0"), (41, "1.0"), (50, "0.0"), (71, 0),
                   (42, "0.2"), (3, "txt"), (4, ""),
                   (0, "ENDTAB"), (0, "ENDSEC"),
                   (0, "SECTION"), (2, "ENTITIES"), *self.entities, (0, "ENDSEC"), (0, "EOF")]
        with path.open("w", encoding="ascii", newline="\r\n") as stream:
            for code, value in groups:
                stream.write(f"{code:>3}\n{value}\n")
