"""사내 연습 전용 합성 단지. 원표와 횡단 해석해를 설계 계산보다 먼저 준비한다."""
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

from . import design_ground, design_site, tin, trial_handoff, trial_protocol, trial_register
from .design_ground_stats import COLUMNS
from .design_task import _save
from .evidence import read_record
from .report import sha256, write_csv
from .terrain_select import select
from .trial_receipts import inspect


def _sections(scope, coordinates):
    rows = []
    for line, stations in scope.items():
        for r in stations:
            s = r["station_m"]
            if line == "북측":
                left = -15 if s in (10, 60) else -23
                design = [[left-1, 30], [left, 29], [-5, 29], [-4, 30]]
            else:
                design = [[5, 31.15], [20, 30.85]]
            rows.append(dict(line=line, station_m=s, face=r["face"], e_m=s, n_m=20, right_e=0, right_n=-1,
                             ground=[[design[0][0], 30], [design[-1][0], 30]], design=design))
    return dict(coordinates, sections=rows)


def _handoff(keeper, recipient, plan):
    import ezdxf
    dxf = ezdxf.new("R2010", units=ezdxf.units.M)
    line = dxf.modelspace().add_line((0, 20), (80, 20))
    dxf.layers.new("HIDDEN_PLAN").freeze()
    dxf.modelspace().add_line((10, 35), (60, 35), dxfattribs={"layer": "HIDDEN_PLAN"})
    dxf.layout().add_text("ANSWER")
    path = keeper/"original.dxf"
    dxf.saveas(path)
    rules = keeper/"rules.json"
    _save(rules, dict(source_sha256=sha256(path), existing=[line.dxf.handle], exclude={},
                      reviewer="합성 보관자", operator=plan["operator"]))
    folder, _ = trial_handoff.handoff(path, rules, keeper)
    holder = folder/"holder.json"
    delivery, meta = trial_handoff.deliver(holder, recipient)
    if list(delivery.iterdir()) != [delivery/"existing.dxf"] or sha256(delivery/"existing.dxf") != meta["sha256"]:
        raise ValueError("현황 인계 목록 또는 지문 오류")
    return holder, meta


def _ground(base, keeper, recipient, registry, design, coords):
    terrain = recipient/"mesh"
    terrain.mkdir()
    copyfile(base/"trial_points.csv", recipient/"points.csv")
    tin.build(recipient/"points.csv", terrain, datum=coords["vertical_datum"], max_edge=30, max_slope=70)
    design.update(coords, terrain=select(terrain, "pre_demo", "합성 입력자", "평지 검산"))
    design["terrain"]["path"] = "mesh/terrain.kpgtin"
    _save(recipient/"design.json", design)
    height = dict(geoid_model="합성 모델", geoid_version="연습판 1")
    cfg = read_record(base/"ground.json")
    cfg.update(design=dict(path="../입력자/design.json"), survey=dict(coords, path="survey.csv",
               position_verified=True, checked_by="합성 보관자"), patches=[],
               observation_history=dict(path="history", initialize=True), control_record=dict(path="controls.json"))
    for k in ("survey_height", "terrain_height"):
        cfg[k].update(height)
    cfg["engine"] = "합성 처리 기록으로 절차만 검증"
    cfg["policy"].update(gcp_radius_m=5, gcp_radius_policy="exclude")
    rows = []
    for i, (e, n) in enumerate([(3, 5), (4, 40), (74, 42), (12, 10), (22, 15), (35, 8), (65, 20)]):
        rows.append(dict(id=f"T{i}", e_m=e, n_m=n, z_m=30, role="ground" if i < 3 else "check",
                         zone="합성", surface="포장", observation_id=f"OBS-{i}"))
    write_csv(keeper/"survey.csv", (*COLUMNS, "observation_id"), rows)
    ctrl = dict(name="CTRL", observation_id="PHOTO-01", axes="xy", xyz=[10, 10, 30])
    _save(keeper/"processing.json", dict(example=True, used=[ctrl], terrain=design["terrain"]["sha256"]))
    from .trial_points import SURVEY, USAGE
    write_csv(keeper/"targets.csv", SURVEY, [
        dict(name="CTRL", observation_id="PHOTO-01", role="gcp", e_m=10, n_m=10, z_m=30),
        dict(name="CHECK", observation_id="PHOTO-02", role="check", e_m=4, n_m=5, z_m=30)])
    write_csv(keeper/"usage.csv", USAGE, [dict(name=name, role=role, axes=axes, photo=f"{i}.jpg", reason="")
              for name, role, axes, n in (("CTRL", "used", "xy", 7), ("CHECK", "check", "", 4))
              for i in range(n)])
    evidence = {k: dict(path=f, sha256=sha256(keeper/f))
                for k, f in (("processing", "processing.json"), ("survey", "targets.csv"))}
    _save(keeper/"controls.json", dict(coords, method="PIX4Dmatic", processing_revision="합성 연습 1",
          reviewer="합성 검토자", reason="실제 처리 없이 기준점 접수 순서 시험",
          terrain_sha256=design["terrain"]["sha256"], points=[ctrl], height_reference=height,
          point_check=dict(survey=evidence["survey"], used_count=1,
                           usage=dict(path="usage.csv", sha256=sha256(keeper/"usage.csv"))),
          precision=dict(method="nearest", control_m=[.001]*3, survey_m=[.001]*3), evidence=evidence))
    _save(keeper/"ground.json", cfg)
    with trial_register.transaction(registry) as book:
        bundle = book.bundle("합성 관측")["stream"]
    _, result = design_ground.run(keeper/"ground.json", keeper, registry=registry, bundle=bundle)
    if not result["terrain_context"]["eligible"] or result["terrain_context"]["samples"][0]["independent_outside"] != 3:
        raise ValueError("합성 포장 검사점 4점 중 기준점 반경을 제외한 3점을 확인하세요")
    return {k: result["receipt"][k] for k in ("bundle", "sequence", "sha256")}


def rehearse(output, examples=None):
    src = Path(__file__).resolve().parents[1]
    if src.name.lower() == "runtime":
        src = src.parent
    base = examples or src/"examples/design"
    # 대장의 입력 지문 경로를 유지하고 중단된 연습의 원본도 남긴다.
    root = Path(output).resolve()/("rehearsal-"+uuid4().hex[:10])
    keeper, recipient = root/"보관자", root/"입력자"
    keeper.mkdir(parents=True)
    recipient.mkdir()
    registry = keeper/"registry.db"
    plan = read_record(base/"trial_protocol.json")
    design = read_record(base/"trial_site.json")
    coords = dict(horizontal_crs="EPSG:5187", vertical_datum=design["vertical_datum"], length_unit="m")
    settings = dict(read_record(base/"trial_registry.json"), **coords,
                    custody=dict(archive="../별도 기록", receipts="../제출자 접수증"))
    trial_register.initialize(registry, settings)
    holder, delivery = _handoff(keeper, recipient, plan)
    obs = _ground(base, keeper, recipient, registry, design, coords)
    copyfile(base/"trial_reference.csv", keeper/"reference.csv")
    copyfile(base/"trial_time.json", recipient/"work.json")
    _save(keeper/"sections.json", _sections(plan["scope"], coords))
    plan.update(observation=obs, design="../입력자/design.json", reference="reference.csv",
                handoff=str(holder.relative_to(keeper)), sections="sections.json",
                gcp_radius_m=5, gcp_radius_policy="exclude",
                section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01))
    _save(keeper/"plan.json", plan)
    key = trial_protocol.freeze(registry, keeper/"plan.json")["stream"]
    source, _ = design_site.run(recipient/"design.json", recipient)
    trial_protocol.submit(registry, key, source, recipient/"work.json")
    first, result = trial_protocol.unseal(registry, key, keeper)
    original = sha256(first/"trial.json")
    _save(keeper/"exclude.json", dict(exclude=[dict(line="북측", item="cut", interval=1, reason="보완 검토 연습")]))
    adjusted, other = trial_protocol.unseal(registry, key, keeper, adjustments=keeper/"exclude.json")
    if (sha256(first/"trial.json") != original or result["classification"] != "합성" or result["holds"]
            or result["field_approved"] or other["classification"] != "조정용"
            or abs(other["summaries"][0]["extent_rate"]-680/820) > 1e-9
            or [round(s["kpg_m3"], 6) for s in result["summaries"]] != [870, 0, 0, 750]):
        raise ValueError("연습 최초판 또는 조정판 검산 오류 " + " / ".join(result["holds"]))
    _save(root/"rehearsal.json", dict(first=str(first.relative_to(root)), first_sha256=original,
          adjusted=str(adjusted.relative_to(root)), trial=key, latest=inspect(registry), delivery=delivery,
          classification="합성", field_approved=False))
    return first, result
