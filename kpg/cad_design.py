"""한 도로의 확정된 모델 좌표를 설계 이력과 독립 CAD 사이에서 교환한다."""
from copy import deepcopy

from .cad_drawing import Drawing, Shape
from .design_section import FACE
from .section_lines import replace_lines

SPACES = {
    "plan": ("평면선형", "동 E, 북 N"),
    "profile": ("종단 계획", "누가거리, 계획고"),
    "section": ("현재 횡단", "중심거리(좌 음수), 절대 표고"),
}
PREFIX = "KPG_설계_"


def target(state, row):
    project = state.project
    return (f"{project['name']} / {project.get('alignment_id', '')}   "
            f"{row['station_m']:g} m {FACE[row['face']]}")


def scope(kind, row):
    if kind == "section":
        return f"횡단_{float(row['station_m'])}_{row['face']}"
    return SPACES[kind][0].replace(" ", "")


def control_points(state, kind):
    if kind == "plan":
        if state.alignment is None:
            raise ValueError("IP 좌표가 있는 평면선형이 필요합니다.")
        ips = state.alignment["ips"]
        if any(ip.get("radius_m") or ip.get("spiral_a_m") for ip in ips):
            raise ValueError("곡선부는 직선으로 치환하지 않습니다.")
        return tuple((ip["e_m"], ip["n_m"]) for ip in ips)
    if kind != "profile":
        raise ValueError("평면 또는 종단을 선택하세요.")
    points = state.project["profile"]
    if any(p.get("curve_length_m") for p in points):
        raise ValueError("종곡선이 있는 계획선은 지원하지 않습니다.")
    return tuple((p["station_m"], p["elevation_m"]) for p in points)


def extract(state, row, kind):
    drawing = Drawing()
    layers = drawing.layers.copy()
    objects = []
    def add(label, color, points):
        layer = PREFIX+scope(kind, row)+"_"+label
        layers[layer] = color
        xy = tuple(tuple(p) for p in points)
        objects.append(Shape("LINE" if len(xy) == 2 else "LWPOLYLINE", xy, layer))
    if kind == "section":
        for name, label, color in (("ground", "지반선", 3), ("design", "토공선", 2)):
            if not row.get(name):
                raise ValueError("지반선과 토공선이 있는 단면을 선택하세요.")
            add(label, color, row[name])
        for line in row.get("cad_lines", []):
            add("보조선", 4, line)
    else:
        add("계획", 2, control_points(state, kind))
    drawing.change(objects, layers=layers)
    return drawing


def proposed(state, row, kind, drawing, selected):
    if drawing.units != 6 or drawing.issues:
        raise ValueError("편집 가능한 m 단위의 모델 도면만 연결할 수 있습니다.")
    if len(selected) != 1:
        raise ValueError("반영할 선 또는 열린 연결선 하나만 선택하세요.")
    obj = drawing.objects[next(iter(selected))]
    if obj.kind not in ("LINE", "LWPOLYLINE") or obj.closed or obj.points[0] == obj.points[-1]:
        raise ValueError("직선 또는 열린 직선 연결선만 사용할 수 있습니다.")
    if obj.layer in drawing.hidden:
        raise ValueError("숨겨진 도면층은 지원하지 않습니다.")
    prefix = PREFIX+scope(kind, row)+"_"
    if any(n.startswith(PREFIX) and not n.startswith(prefix) for n in drawing.layers):
        raise ValueError("도면의 좌표 기준이나 횡단 측점이 대상과 다릅니다.")
    if kind == "section":
        if obj.layer in (prefix+"지반선", prefix+"토공선"):
            raise ValueError("지반선·토공선은 참조용입니다. 보조선을 별도로 그리세요.")
        lines = list(row.get("cad_lines", []))
        for a, b in obj.segments():
            line = [list(a), list(b)]
            if line in lines or line[::-1] in lines:
                raise ValueError("이미 있는 보조선입니다.")
            lines.append(line)
        return replace_lines(state, row, lines)

    old = control_points(state, kind)
    if len(old) != len(obj.points):
        raise ValueError("기존 설계와 절점 개수가 같아야 합니다.")
    change = deepcopy(state)
    if kind == "plan":
        for (a, b), (c, d) in zip(zip(old, old[1:]), obj.segments()):
            if (b[0]-a[0])*(d[0]-c[0]) + (b[1]-a[1])*(d[1]-c[1]) <= 0:
                raise ValueError("진행 방향이 뒤집히거나 직각으로 바뀝니다. 선형계획에서 검토하세요.")
        for ip, (x, y) in zip(change.alignment["ips"], obj.points):
            ip.update(e_m=x, n_m=y)
    else:
        for p, (x, y) in zip(change.project["profile"], obj.points):
            if abs(x-p["station_m"]) > 1e-7:
                raise ValueError("종단 절점의 누가거리와 순서를 유지하세요.")
            p["elevation_m"] = y
    if change == state:
        raise ValueError("기존 설계와 같습니다.")
    return change


def preview(editor, kind, drawing, selected):
    row = current(editor)
    before = editor.record
    new = proposed(editor.state, row, kind, drawing, selected)
    after = editor.doc.preview(new)
    if not before["quantity_complete"] or not after["quantity_complete"]:
        raise ValueError("지형 범위와 단면을 확인하세요. 전체 수량이 확정되지 않았습니다.")
    def keys(record):
        return [(r["station_m"], r["face"]) for r in record["sections"]]
    if keys(before) != keys(after):
        raise ValueError("측점 구성이 달라집니다. 선형계획에서 구간과 지형을 확인하세요.")
    obj = drawing.objects[next(iter(selected))]
    first, last = obj.points[0], obj.points[-1]
    p = new.project
    desc = [target(new, row), f"{SPACES[kind][0]}   X,Y = {SPACES[kind][1]} (m)",
            f"{p.get('horizontal_crs', '')} / {p.get('vertical_datum', '')}",
            f"시작 ({first[0]:.4f}, {first[1]:.4f}) → 끝 ({last[0]:.4f}, {last[1]:.4f})"]
    if kind == "section":
        desc.append(f"이 측점의 보조선 {len(obj.segments())}개 추가   ·   지반선과 토공선 유지")
        if any(after[k] != before[k] for k in ("cut_m3", "fill_m3")):
            raise ValueError("보조선 추가 후 수량이 바뀌었습니다.")
    else:
        old = control_points(editor.state, kind)
        changes = [(i, a, b) for i, (a, b) in enumerate(zip(old, control_points(new, kind)), 1) if a != b]
        desc.append(f"변경 절점 {len(changes)}개   ·   전체 노선 재계산")
        for i, a, b in changes[:5]:
            desc.append(f"{i}번  ({a[0]:.4f}, {a[1]:.4f}) → ({b[0]:.4f}, {b[1]:.4f})")
    for name, key in (("절토", "cut_m3"), ("성토", "fill_m3")):
        desc.append(f"{name}   {before[key]:,.3f} → {after[key]:,.3f} ㎥")
    if not any(n.startswith(PREFIX) for n in drawing.layers):
        desc.append("좌표 기준 미표기 도면입니다. 출력지 좌표는 사용할 수 없습니다.")
    desc.append("좌표 기준과 진행 방향을 확인하세요. 설계 편집 이력에 적용하며 저장은 별도입니다.")
    return new, "\n".join(desc)


def current(editor):
    if (not editor.doc or editor.doc.site or not editor.record or editor.invalid or editor.job
            or editor.timer.isActive() or not 0 <= editor.index < len(editor.model.rows)):
        raise ValueError("계산이 완료된 도로 설계에서 측점을 먼저 선택하세요.")
    return editor.model.rows[editor.index]
