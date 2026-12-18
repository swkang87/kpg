"""직원이 열어 수정하는 소형 합성 도로와 단순 도로 입력의 공종별 시산 사본."""
from copy import deepcopy

from . import design_road
from .design_section import FACE, edited_spec, index_edits
from .design_task import _publish, _save
from .road_mass import SCHEMA


def standard():
    """교육용 치수. 적용 기준이나 사내 표준이 아니다."""
    half = dict(bands=[dict(kind="lane", width_m=3, slope_pct=-2),
                       dict(kind="shoulder", width_m=.5, slope_pct=-3)],
                structures=[])
    return dict(left=half, right=deepcopy(half), fill_basis="design", median_half_m=0,
                pavement=dict(asphalt_m=.12, base_m=.18, subbase_m=.1), subgrade_m=.45,
                slopes=dict(cut_hv=1, upper_cut_hv=1.3, ripping_hv=.8, blasting_hv=.6,
                            rock_min_m=.1, cut_pitch_m=4, cut_clearance_m=1, bench=[[1, .02]],
                            drain_pitch_m=8, drain=[[.4, 0], [.4, -.25], [.9, -.25], [.9, 0], [1.3, 0]],
                            fill_hv=1.5, lower_fill_hv=2, fill_pitch_m=5, fill_bench=[[1, -.02]]))


def example(parent):
    def build(folder):
        xyz, triangles, stations = [], [], []
        for s in range(0, 101, 10):
            z = 97 + .06*s
            i = len(xyz)
            xyz.extend([[s, -20, z], [s, 20, z]])
            if i:
                triangles.extend([[i-2, i, i+1], [i-2, i+1, i-1]])
            for face in (["before", "after"] if s == 40 else ["single"]):
                stations.append(dict(station_m=s, face=face,
                                     template="기본" if s < 40 or face == "before" else "확폭",
                                     removal=[dict(start_m=-1.5, end_m=1.5, depth_m=.08)],
                                     rock_lines=[[[-15, z-h], [15, z-h]] for h in (1., 2.)]))
        stations[1]["deduction"] = dict(target="embankment", evidence="합성 관로 실연장",
            pipes=[dict(id="P1", source="합성 예제", outer_diameter_m=.4,
                        actual_length_m=10, excluded_length_m=1)])
        basic = standard()
        basic["left"]["structures"] = [dict(kind="U", when="cut",
            path=[[.2, 0], [.2, -.3], [.7, -.3], [.7, 0], [.9, 0]])]
        wide = deepcopy(basic)
        wide["right"]["bands"].append(dict(kind="extension", width_m=1, slope_pct=-2))
        _save(folder/"terrain.json", dict(xyz=xyz, triangles=triangles))
        _save(folder/"project.json", dict(
            schema_version=SCHEMA, name="합성 도로 · 공종별 연습", alignment_id="본선", length_unit="m",
            horizontal_crs="합성 직교좌표", vertical_datum="임의 표고", survey_half_m=15,
            ground_state="pre_demo", terrain=dict(kind="mesh", path="terrain.json"),
            alignment=dict(start_sta_m=0, station_interval_m=10, ips=[dict(e_m=x, n_m=0) for x in (0,100)]),
            profile=[dict(station_m=x, elevation_m=100) for x in (0,100)],
            template="기본", templates={"기본": basic, "확폭": wide}, stations=stations,
            policy=dict(area_digits=2, converted_digits=2,
                        factors=dict(soil=.92, ripping=1.05, blasting=1.2, subgrade=1., embankment=1.),
                        loose_factors=dict(soil=1.2, ripping=1.4, blasting=1.6))))
    folder, _ = _publish(parent, "road-example", build)
    return folder/"project.json"


def from_road(data, path, tracked, *, keep_edges=False):
    """단순한 도로의 선형·종단·지형·포장·철거를 복사한다. 해석 못하는 조건은 넘기지 않는다."""
    design_road._validate(data)
    if "cross_detail" in data:
        raise ValueError("L형 측구 1의 공종별 분리는 미지원입니다. 도로 설계의 형상 기준 절성토 합계를 확인하세요.")
    base = "name alignment_id horizontal_crs vertical_datum length_unit alignment terrain profile template".split()
    extras = data.keys() - set(base) - set("schema_version revision templates changes overrides stations work_items quantity_policy".split())
    if keep_edges:
        # 이력과 검토 결과는 저장된 도로판에 남긴다. 수동 설계기준을 공종판에 승계하지 않는다.
        extras.difference_update(("scenario_role", "base_revision", "change_note", "additional_stations_m",
                                  "section_edits"))
        for field in ("ground_levels", "section_lines"):
            if field in data:
                base.append(field)
                extras.discard(field)
    reviews = data.get("geometry_reviews")
    if reviews == [] or (keep_edges and isinstance(reviews, list) and all(
            isinstance(row, dict) and row.get("manual") is None for row in reviews)):
        extras.discard("geometry_reviews")
    if (extras or data.get("work_items") or set(data.get("quantity_policy", {})) - {"transition_mode"}
            or data.get("quantity_policy", {}).get("transition_mode") not in (None, "existing_only", "warn_and_suggest")):
        raise ValueError("단순 도로 사본만 지원합니다. 보정·별도 공종이 있는 원판은 기존 메뉴에서 계산하세요.")
    spec = data["alignment"]
    line, interval = design_road._alignment(design_road._source(path.parent, spec, tracked)[0], spec)
    # 공종판은 단면별 표준을 참조한다. 개별 형상은 수동 수량 없이 해당 측점에만 연결한다.
    specs = dict(data["templates"])
    stations = []
    edits = index_edits(data)
    for s, _, _, face, key in design_road._schedule(data, line, interval, data["templates"], []):
        change = edits.pop((s, face), None)
        if change:
            name = f"개별 {s:g} m {FACE[face]}"
            while name in specs:
                name += "_"
            specs[name] = edited_spec(data, change, key)
            key = name
        item = dict(station_m=s, face=face, template=key)
        r = specs[key].get("removal")
        if r is not None:
            design_road._fields(r, "left_m right_m depth_m")
            item["removal"] = [dict(start_m=-r["left_m"], end_m=r["right_m"], depth_m=r["depth_m"])]
        stations.append(item)
    if edits:
        raise ValueError("공종판에 연결되지 않은 개별 단면이 있습니다")
    templates = {}
    width = 0.
    planned = keep_edges or any("edges" in old for old in data["templates"].values() if isinstance(old, dict))
    for key, old in specs.items():
        design_road._fields(old, "left right pavement_m", "removal edges")
        t = standard()
        t["pavement"] = dict(asphalt_m=0, base_m=old["pavement_m"], subbase_m=0)
        t["subgrade_m"] = 0
        if planned:
            del t["slopes"]
            t["plan_edges"] = deepcopy(old.get("edges", {}))
            t["pavement"] = dict(total_m=old["pavement_m"])
            template, edges = design_road._template(old)
            width = max(width, *edges.bounds(template.design(0)))
        for side in ("left", "right"):
            v = old[side]
            design_road._fields(v, "width_m slope_pct", "extension_m")
            t[side]["bands"] = [dict(kind="lane", width_m=v["width_m"], slope_pct=v["slope_pct"])]
            if v.get("extension_m"):
                t[side]["bands"].append(dict(kind="extension", width_m=v["extension_m"], slope_pct=0 if planned else v["slope_pct"]))
            width = max(width, v["width_m"]+v.get("extension_m", 0))
        templates[key] = t
    return dict({k: deepcopy(data[k]) for k in base}, schema_version=SCHEMA,
                ground_state=data["terrain"].get("stage", "pre_demo"), survey_half_m=width if planned else width+5,
                templates=templates, stations=stations,
                policy=dict(area_digits=None, converted_digits=None, soil_manual_digits=1))
