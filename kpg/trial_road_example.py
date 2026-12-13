"""신규 도로 20 m의 승인 현황 인계와 두 설계판, 100 m 편측 확장의 별도 합성 검산."""
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

import ezdxf

from . import trial_handoff, trial_protocol, trial_register, trial_stages
from .design_audit_io import COLUMNS
from .design_task import _save
from .evidence import read_record
from .report import sha256, write_csv
from .site_example import examples


def width_example(root):
    from .plan_base import BaseMap
    from .widen_run import calculate
    from .widen_sample import sample_widen
    root.mkdir()
    spec = sample_widen(root)
    spec.pop("section")
    base = root/"base.dxf"
    doc = ezdxf.readfile(base)
    for entity in doc.modelspace().query('LWPOLYLINE[layer=="기존 포장"]'):
        y = entity[0][1]
        entity.set_points([(-10, y), (110, y)])
    doc.saveas(base)
    _save(root/"widen.json", spec)
    item = calculate(BaseMap(base), spec)[0]["options"]["B"]
    totals = item["totals"]
    if item["blockers"] or totals["plan_m2"] != 600 or totals["added_m2"] != 300:
        raise ValueError("합성 도로 100 m 편측 확장 면적 오류")
    return totals


def make(root):
    base = examples()
    home, worker = root/"보관자", root/"입력자"
    home.mkdir(parents=True)
    worker.mkdir()
    db = home/"registry.db"
    trial_register.initialize(db, read_record(base/"trial_registry.json"))
    plan = read_record(base/"trial_protocol.json")
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    edges = [doc.modelspace().add_line((0, y), (20, y)) for y in (1.5, -1.5)]
    src = home/"현황.dxf"
    doc.saveas(src)
    _save(home/"rules.json", dict(source_sha256=sha256(src), existing=[e.dxf.handle for e in edges],
                                  exclude={}, reviewer="합성 보관자", operator=plan["operator"]))
    holder = trial_handoff.handoff(src, home/"rules.json", home)[0]/"holder.json"
    delivery, _ = trial_handoff.deliver(holder, worker)
    copyfile(base/"trial_points.csv", worker/"trial_points.csv")
    copyfile(base/"trial_time.json", worker/"work.json")
    road = read_record(base/"trial_road.json")
    align = read_record(base/"trial_alignment.json")
    align["ips"] = [dict(e_m=s, n_m=0) for s in (0, 20)]
    _save(worker/"trial_alignment.json", align)
    side = dict(width_m=3, slope_pct=0)
    templates = {}
    for label, thickness in (("A", .100), ("B", .105)):
        templates[label] = dict(left=side, right=side, pavement_m=.30,
                                removal=dict(left_m=1.5, right_m=1.5, depth_m=thickness))
        road.update(profile=[dict(station_m=s, elevation_m=30) for s in (0, 20)], revision=label,
                    work_items={}, template=label, templates={label: templates[label]})
        _save(worker/f"{label}.json", road)
    _save(home/"templates.json", templates)
    (home/"standards.txt").write_text("합성 도로 · 폭 6 m, 기존 3 m. 기준은 시험 전용", encoding="utf-8")
    line = road["alignment_id"]
    scope, refs, sections = [], [], []
    for s in (0, 10, 20):
        length = 10 if s else None
        scope.append(dict(station_m=s, face="single", extent=length))
        sections.append(dict(line=line, station_m=s, face="single", e_m=s, n_m=0, right_e=0, right_n=-1,
                             ground=[[-3, 30], [3, 30]], design=[[-3, 29.7], [3, 29.7]],
                             stripped=[[-3, 30], [-1.5, 30], [-1.5, 29.9], [1.5, 29.9], [1.5, 30], [3, 30]]))
        for item, area in (("cut", 1.5), ("fill", 0), ("removal", .3)):
            refs.append(dict(alignment_id=line, station_m=s, face="single", item=item, scope="same",
                             area_m2=area, length_m=length, volume_m3=area*length if s else None,
                             source_cell=f"합성 {item} {s}"))
    write_csv(home/"reference.csv", COLUMNS, refs)
    _save(home/"sections.json", dict(horizontal_crs=road["horizontal_crs"], vertical_datum=road["vertical_datum"],
                                     length_unit="m", sections=sections))
    rule = dict(volume_rate=.95, max_abs_m3=.2, max_total_m3=1, max_total_rate=.02, max_rate=.06)
    plan.pop("design")
    plan.update(field_id="합성 직선 20 m", kind="road", reference="reference.csv", source="직선 해석해",
                conditions="전폭 6 m · 철거 폭 3 m", handoff=str(holder.relative_to(home)),
                scope={line: scope}, sections="sections.json",
                section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.1),
                removal_scope=dict(boundary="기존 포장 전폭", intervals=[1, 2]),
                limits=dict(extent_rate=.95, cut=rule, fill=rule, removal=rule))
    project = home/"prepare.json"
    _save(project, dict(plan=plan, terrain="../입력자/trial_points.csv", delivery="../입력자/"+delivery.name,
                        templates_file="templates.json", standards_file="standards.txt"))
    return db, project, worker


def rehearse(output):
    root = Path(output).resolve()/("도로 두 단계 연습 "+uuid4().hex[:10])
    db, project, worker = make(root)
    first = trial_stages.prepare(db, project)
    key = first["stream"]
    options = [trial_stages.candidate(db, key, worker/f"{name}.json", worker) for name in ("A", "B")]
    result = trial_stages.lock(db, key, options[-1]["number"], "포장 두께 차이 검출 연습", worker)
    trial_protocol.submit(db, key, result["data"]["files"]["result"]["path"], worker/"work.json")
    folder, data = trial_protocol.unseal(db, key, db.parent)
    removal = data["summaries"][-1]
    if removal["status"] != "보류" or abs(removal["delta_rate"]-.05) > 1e-10:
        raise ValueError("철거량 총량 차율 5% 보류 오류")
    _save(root/"summary.json", dict(events=trial_stages.describe(db, key), width=width_example(root/"폭원"),
                                     comparison=str(folder.relative_to(root)), example=True))
    return folder, data
