"""기존 폭 3 m 도로와 좌우의 검토 대상이 있는 전용 합성 예제."""
import ezdxf

from .design_task import _save


def sample(folder):
    path = folder/"base.dxf"
    if path.exists() or (folder/"plan.json").exists():
        raise ValueError("합성 예제는 빈 폴더에서 만드세요")
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    m = doc.modelspace()
    layers = {"기존 중심": 4, "기존 포장": 8, "건축물": 7, "담장": 2, "지적선": 3,
              "지형선": 9, "현황 주기": 7, "수목": 94}
    for k, color in layers.items():
        doc.layers.add(k, color=color)
    def add_line(layer, *points, close=False):
        m.add_lwpolyline(points, close=close, dxfattribs={"layer": layer})
    def text(x, y, label):
        m.add_text(label, height=.8, dxfattribs={"layer": "현황 주기"}).set_placement((x, y))
    for y in range(-18, 19, 2):
        m.add_polyline3d([(x, y, 30+.004*x+.012*y) for x in (-8, 0, 25, 50, 75, 100, 108)],
                         dxfattribs={"layer": "지형선"})
    for x, y, dx, dy, title in ((4, 7, 13, 6, "창고"), (23, 2.65, 10, 8, "주택 A"),
                                (45, 9, 10, 6, "주택 B"), (67, 6.5, 14, 6, "주택 C"),
                                (86, 7, 9, 6, "차고"), (7, -11, 12, 6, "작업장"),
                                (39, -14, 13, 7, "주택 D"), (76, -12, 13, 8.4, "주택 E")):
        add_line("건축물", (x,y), (x+dx,y), (x+dx,y+dy), (x,y+dy), close=True)
        text(x+dx/2-1.3, y+dy/2, title)
    for x in (-4, 20, 37, 62, 84, 104):
        add_line("지적선", (x, 18), (x+1, 5))
    for x in (-4, 28, 55, 73, 95):
        add_line("지적선", (x,-17), (x+2,-5))
    add_line("지적선", (-4,5), (51,5), (57,2.9), (61,2.9), (63,5), (105,5))
    add_line("지적선", (-4,-5), (30,-5), (61,-5), (77,-5), (97,-5))
    for x, y in ((0, 8), (14, 5), (35, 8), (41, 7), (68,-7), (72,-7), (91,-9), (98, 8)):
        m.add_circle((x, y), .75, dxfattribs={"layer": "수목"})
    add_line("담장", (42,-5), (42,-2.75), (48,-2.75), (48,-5))
    add_line("담장", (10,4.8), (17,4.8))
    for y in (-1.5, 1.5):
        add_line("기존 포장", (-7,y), (107,y))
    add_line("기존 중심", (0,0), (100,0))
    doc.saveas(path)
    spec = dict(format="KPG-plan/1", name="합성 마을안길 확장", base="base.dxf", unit_m=True,
                horizontal_crs="합성 직교좌표 E N", roles={"건축물": "building", "담장": "wall", "지적선": "parcel"},
                axis={"layer": "기존 중심"}, start_m=0., interval_m=10.,
                width=dict(left_m=1.5, right_m=1.5, target_m=6., side="both"))
    _save(folder/"plan.json", spec)
    return spec


def sample_section():
    return dict(layer="지형선", max_gap_m=3., datum="합성 임의 표고", start_z_m=30.15, end_z_m=30.55,
                slope_pct=-2., pavement_m=.35, removal_m=.1, cut_hv=1., fill_hv=1.5, max_width_m=4.)
