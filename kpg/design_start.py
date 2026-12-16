"""현황·지형에서 설계 편집을 시작한다. 계산과 저장은 기존 Document를 사용한다."""
from dataclasses import dataclass
from math import hypot
from pathlib import Path
import shutil
from tempfile import mkdtemp

import ezdxf

from .design_document import Document
from .design_road import _alignment, _label
from .design_task import _file, _save
from .report import sha256, write_csv


@dataclass
class Surface:
    path: Path
    digest: str
    points: list
    crs: str = ""
    datum: str = ""
    layers: tuple = ()
    summary: str = ""
    unit_missing: bool = False


def read_surface(source, *, expected=None):
    """검토용 표시는 표본을 쓴다. 계산은 Document에서 원래 해상도로 수행한다."""
    path = _file(Path(source))
    digest = sha256(path)
    if expected is not None and digest != expected:
        raise ValueError("삼각망 결과가 변경되었습니다. 원본 결과를 다시 확인하세요.")
    suffix = path.suffix.lower()
    crs = datum = ""
    if suffix == ".csv":
        from .tin import _csv, MAX_NODES
        points = list(_csv(path, MAX_NODES, None).values())
    elif suffix == ".kpgtin":
        from .terrain_link import read
        _, mesh, info = read(path)
        crs, datum = mesh.link["crs"], mesh.link["datum"]
        points = mesh.xyz
    elif suffix == ".dxf":
        from .plan_base import read_dxf
        doc = read_dxf(path)
        layers = {e.dxf.layer for e in doc.modelspace() if e.dxftype() == "LINE"
                  or e.dxftype() == "POLYLINE" and e.is_3d_polyline}
        if not layers:
            raise ValueError("표고가 있는 LINE 또는 3D POLYLINE 레이어를 선택하세요.")
        return Surface(path, digest, [], layers=tuple(sorted(layers)), unit_missing=doc.units == 0)
    else:
        raise ValueError("표고점 CSV, 설계 삼각망 또는 지형선 DXF를 선택하세요.")
    summary = (f"지형 {len(points):,}점    /    표고 {min(p[2] for p in points):,.3f} ~ "
               f"{max(p[2] for p in points):,.3f} m")
    if suffix == ".kpgtin":
        pct = info.get("observed_pct")
        status = f"관측 {pct:.3f}%" if pct is not None else "관측률 미확인"
        summary = f'{info.get("source", "제약 삼각망")} · {status}\n'+summary
    return Surface(path, digest, [tuple(p) for p in points[::(len(points)+1999)//2000]],
                   crs, datum, summary=summary)


def boundaries(base):
    """직선으로 구성된 폐합 경계만 나열한다. 원호를 현으로 바꿔 물량을 내지 않는다."""
    from .design_width import _edges
    for f in base.features:
        if not f.closed or f.kind not in ("LWPOLYLINE", "POLYLINE") or f.layer in base.hidden:
            continue
        if any(bulge for _, _, bulge in _edges(base.doc.entitydb[f.handle])):
            continue
        vertices = [list(v) for v in f.vertices[:-1]]
        if len(vertices) >= 3:
            yield f, vertices


def site_axis(blocks, interval, direction="east", points=(), margin=0):
    vertices = [xy for b in blocks for xy in b["boundary"]]
    if not vertices:
        raise ValueError("단지 경계를 선택하거나 그려 주세요.")
    xs, ys = zip(*vertices)
    e, n = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    if direction == "east":
        a, b = [min(xs), n], [max(xs), n]
    elif direction == "north":
        a, b = [e, min(ys)], [e, max(ys)]
    elif direction == "draw" and len(points) == 2:
        a, b = points
    else:
        raise ValueError("평면에서 기선 시점과 종점을 차례로 찍어 주세요.")
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = hypot(dx, dy)
    if not length:
        raise ValueError("시점과 종점 또는 경계 폭을 확인하세요.")
    offsets = [((x-a[0])*dy-(y-a[1])*dx)/length for x, y in vertices]
    return dict(start=a, end=b, interval_m=interval,
                left_m=max(-min(offsets), .01)+margin, right_m=max(max(offsets), .01)+margin)


def road_input(folder, base, cfg):
    rev = cfg["reverse"]
    interval = cfg["interval"]
    plan = cfg.get("plan")
    if cfg["layer"]:
        if plan is not None:
            raise ValueError("IP 선형과 DXF 중심선 중 하나를 선택하세요.")
        spec = dict(path="existing.dxf", layer=cfg["layer"], start_sta_m=0,
                    station_interval_m=interval, reverse=rev, sha256=base.digest)
    elif plan is not None:
        ips = plan["ips"]
        _save(folder/"alignment.json", dict(schema_version="KPG-alignment/1",
              start_sta_m=plan["start_sta_m"], station_interval_m=interval,
              ips=ips[::-1] if rev else ips))
        spec = dict(path="alignment.json")
    else:
        pts = cfg["points"][::-1] if rev else cfg["points"]
        if len(pts) != 2:
            raise ValueError("평면에서 도로 시점과 종점을 찍거나 중심선 레이어를 고르세요.")
        _save(folder/"alignment.json", dict(schema_version="KPG-alignment/1", start_sta_m=0,
              station_interval_m=interval, ips=[dict(e_m=e, n_m=n) for e, n in pts]))
        spec = dict(path="alignment.json")
    line, _ = _alignment(folder/spec["path"], spec)
    template = dict(left=dict(width_m=cfg["left"], slope_pct=cfg["cross"]),
                    right=dict(width_m=cfg["right"], slope_pct=cfg["cross"]),
                    pavement_m=cfg["pavement"])
    if cfg.get("removal"):
        template["removal"] = cfg["removal"]
    return dict(alignment_id="본선", alignment=spec,
                profile=[dict(station_m=line.start_sta_m, elevation_m=cfg["start_z"]),
                         dict(station_m=line.end_sta_m, elevation_m=cfg["end_z"])],
                template="기본", templates={"기본": template}, work_items={},
                quantity_policy=dict(transition_mode="existing_only"))


def _copy(path, dest, digest):
    shutil.copyfile(path, dest)
    if sha256(dest) != digest:
        raise ValueError(f"열어 둔 자료가 변경됐습니다. {path.name}을 다시 선택하세요.")


def create(parent, base, surface, cfg):
    """새 프로젝트 사본에만 기록한다. 실패하면 작성 중인 사본만 정리한다."""
    if not surface or not base and (cfg["site"] or not cfg.get("plan") or cfg.get("layer")):
        raise ValueError("현황 DXF와 지형을 선택하세요. 도로 선형계획 직접 입력은 지형만 필요합니다.")
    if (base and base.doc.units == 0 or surface.unit_missing) and not cfg.get("metric"):
        raise ValueError("단위가 지정되지 않은 DXF 한 단위가 1 m인지 확인하세요.")
    name = _label(cfg["name"], "설계명")
    crs = _label(cfg["crs"], "평면좌표계")
    datum = _label(cfg["datum"], "표고 기준")
    site = cfg["site"]
    kind = "site" if site else "road"
    parent = Path(parent).resolve()
    parent.mkdir(exist_ok=True, parents=True)
    folder = Path(mkdtemp(prefix=("단지" if site else "도로")+" 설계 ", dir=parent))
    try:
        if base:
            _copy(base.path, folder/"existing.dxf", base.digest)
        dest = folder/("terrain"+surface.path.suffix.lower())
        _copy(surface.path, dest, surface.digest)
        terrain = dict(cfg["terrain"], path=dest.name, sha256=surface.digest)
        if site:
            blocks = cfg["blocks"]
            args = dict(blocks=blocks, axis=site_axis(blocks, cfg["interval"], cfg["direction"],
                                                       cfg["points"], cfg["margin"]))
        else:
            args = road_input(folder, base, cfg)
        path = folder/(kind+".json")
        _save(path, dict(schema_version=f"KPG-{kind}/1", name=name, revision="01",
                         horizontal_crs=crs, vertical_datum=datum, length_unit="m",
                         terrain=terrain, **args))
        doc = Document(path)
        if base and (site or not cfg["layer"]):
            doc.background = folder/"existing.dxf"
            doc.tracked[doc.background] = base.digest
        return doc
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def example(parent):
    """공개 예제 60 x 40 m 단지와 100 m 도로. 입력 원도와 지형은 직원이 보는 파일과 같다."""
    root = Path(parent)
    root.mkdir(exist_ok=True, parents=True)
    path, terrain = root/"현황.dxf", root/"표고점.csv"
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    model = doc.modelspace()
    for key in ("부지 경계", "도로 중심선", "현황", "시설물"):
        doc.layers.add(key)
    model.add_lwpolyline([(20, 10), (80, 10), (80, 50), (20, 50)], close=True, dxfattribs={"layer": "부지 경계"})
    model.add_line((0, 0), (100, 0), dxfattribs={"layer": "도로 중심선"})
    for y in (-3, 3, 6, 54):
        model.add_line((-5, y), (105, y), dxfattribs={"layer": "현황"})
    for x in (4, 88):
        for y in (12, 27, 42):
            model.add_lwpolyline([(x, y), (x+8, y), (x+8, y+6), (x, y+6)], close=True, dxfattribs={"layer": "시설물"})
    for x, y, name in ((22, 53, "부지 경계"), (4, -7, "도로 중심선"), (89, 23, "현황")):
        model.add_text(name, height=1, dxfattribs=dict(layer="현황", insert=(x, y)))
    doc.saveas(path)
    write_csv(terrain, ["id", "e_m", "n_m", "z_m"],
              (dict(id=f"P{i}_{j}", e_m=i, n_m=j, z_m=30)
               for i in range(-10, 111, 10) for j in range(-10, 71, 10)))
    return path, terrain
