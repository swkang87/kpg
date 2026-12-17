"""평면 도형의 특징점과 기준점 변환. 단위와 좌표계는 바꾸지 않는다."""
from dataclasses import replace
from math import cos, dist, isfinite, radians, sin

OPERATIONS = {"erase": "도형 삭제", "move": "도형 이동", "copy": "도형 복사",
              "rotate": "도형 회전", "scale": "도형 축척적용"}
SNAPS = ("해제", "끝점", "중간점", "중심점", "사분점")


def snaps(obj, mode):
    if obj.kind == "TEXT" or mode == "해제":
        return ()
    if obj.radius:
        if mode == "중심점":
            return obj.points
        if mode == "사분점":
            return obj.vertices()[2:]
        if obj.kind == "ARC":
            if mode == "끝점":
                return obj.vertices()[:2]
            if mode == "중간점":
                return (obj.polar(obj.start+obj.sweep/2),)
    elif mode == "끝점":
        return obj.points
    elif mode == "중간점":
        return tuple(((a[0]+b[0])/2, (a[1]+b[1])/2) for a, b in obj.segments())
    return ()


def closest(visible, mode, point, limit):
    if mode == "해제":
        return None
    best = None
    for _, obj in visible:
        for p in snaps(obj, mode):
            gap = dist(p, point)
            if gap <= limit:
                best, limit = p, gap
    return best


def transform(obj, command, base, value):
    if obj.kind == "TEXT":
        raise ValueError("문자는 열람만 지원합니다. 문자를 선택 해제하세요.")
    x, y = base
    u, v = value if command in ("move", "copy") else base
    angle = value if command == "rotate" else 0
    scale = value if command == "scale" else 1
    if not isfinite(angle) or not isfinite(scale) or scale <= 0:
        raise ValueError("회전각 또는 양수인 축척을 지정하세요.")
    a, b = scale*cos(radians(angle)), scale*sin(radians(angle))

    def convert(p):
        if command in ("move", "copy"):
            return p[0]+(u-x), p[1]+(v-y)
        return u+(p[0]-x)*a-(p[1]-y)*b, v+(p[0]-x)*b+(p[1]-y)*a

    return replace(obj, points=tuple(map(convert, obj.points)), radius=obj.radius*scale,
                   start=(obj.start+angle) % 360 if obj.kind == "ARC" else obj.start,
                   handle="" if command == "copy" else obj.handle,
                   template=(obj.handle or obj.template) if command == "copy" else obj.template)


def modified(model, selection, command, base=None, value=None):
    if model.issues:
        raise ValueError("읽기 전용 도면입니다.")
    if not selection or command not in OPERATIONS:
        raise ValueError("수정할 도형을 선택하세요.")
    for i in selection:
        if not 0 <= i < len(model.objects):
            raise ValueError("도형을 다시 선택하세요.")
        obj = model.objects[i]
        if obj.layer in model.locked or obj.layer in model.hidden:
            raise ValueError("잠겼거나 숨긴 도면층의 객체가 있습니다.")
        if obj.kind == "TEXT":
            raise ValueError("문자는 열람만 지원합니다. 문자를 선택 해제하세요.")
    if command == "erase":
        return [obj for i, obj in enumerate(model.objects) if i not in selection]
    result = list(model.objects)
    for i in sorted(selection):
        obj = result[i]
        changed = transform(obj, command, base, value)
        if command == "copy":
            result.append(changed)
        else:
            result[i] = changed
    return result
