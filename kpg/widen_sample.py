"""실측 자료를 쓰지 않는 100 m 가변폭 도로와 분리된 시설물·제외부 예제."""

from .plan_sample import sample, sample_section
from .plan_base import read_dxf
from .design_task import _save


def sample_widen(folder):
    spec = sample(folder)
    base = folder / "base.dxf"
    doc = read_dxf(base)
    space = doc.modelspace()
    for e in list(space):
        if e.dxf.layer not in ("기존 중심", "지형선"):
            space.delete_entity(e)

    def path(layer, points, close=False):
        return space.add_lwpolyline(points, close=close, dxfattribs={"layer": layer}).dxf.handle

    def rect(layer, a, b, c, d):
        return path(layer, [(a, c), (b, c), (b, d), (a, d)], True)

    path("기존 포장", [(0, 1.5), (50, 1.8), (100, 1.5)])
    path("기존 포장", [(0, -1.5), (50, -2.2), (100, -1.5)])
    rect("건축물", 20, 30, 2.5, 4.5)
    rect("건축물", 70, 80, -4.5, -3.5)
    path("담장", [(40, -2.5), (52, -2.5)])
    path("담장", [(48, -2.5), (60, -2.5)])
    outer = rect("지적선", 0, 100, 2, 6)
    hole = rect("지적선", 32, 36, 2.25, 2.75)
    doc.saveas(base)
    spec.pop("width")
    spec.update(
        format="KPG-widen/1",
        name="합성 도로 100 m · 가변폭 확장 검토",
        target_m=6.0,
        observed=dict(layer="기존 포장", purpose="existing_observed", max_width_m=8.0),
        holes={outer: [hole]},
        section=dict(sample_section(), removal_m=0.0),
        options={k: dict(removal=dict(depth_m=0.1, ranges=None, ground_stage="before")) for k in "ABCDE"},
    )
    spec["options"]["D"].update(taper=[[20, 0], [50, 1]])
    spec["options"]["E"].update(axis=dict(points=[[0, 0.5], [100, 0.5]]))
    _save(folder / "widen.json", spec)
    return spec
