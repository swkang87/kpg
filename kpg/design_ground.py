"""표고 기준과 지형점을 검토하고, 승인한 절점만 갱신한 설계 입력 사본을 발행한다."""
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np
import shapely

from designcore.project import parse_json
from . import __version__, tin, observation_history, terrain_link
from .design_document import Document, rows_of
from .design_ground_stats import camera_checks, height_checks, samples, surface_checks, survey_points
from .design_road import _fields, _label, _positive, _source
from .design_task import _digest, _file, _publish, _save, _verify_inputs
from .report import sha256, write_csv


def _known(text):
    return (isinstance(text, str) and text.isprintable() and text == text.strip()
            and text.casefold() not in ("", "-", "?", "미정", "불명", "미확인", "미지정", "없음",
                                       "unknown", "null", "none", "n/a", "미상", "미기재", "미검증", "미입력", "unverified"))


def _conditions(spec, design):
    survey = spec["survey"]
    _fields(survey, "path", "sha256 horizontal_crs vertical_datum length_unit checked_by position_verified")
    if (design.get("length_unit") != "m" or survey.get("length_unit") != "m"
            or not _known(survey.get("horizontal_crs"))
            or survey.get("horizontal_crs") != design.get("horizontal_crs")):
        raise ValueError("설계와 실측 자료의 평면 좌표계 및 m 단위를 확인하세요.")
    hold = []
    if not _known(survey.get("vertical_datum")) or survey.get("vertical_datum") != design.get("vertical_datum"):
        hold.append("수직 기준 불명 또는 불일치")
    if not _known(survey.get("checked_by")) or survey.get("position_verified") is not True:
        hold.append("실측 위치와 표적·안테나·봉 높이 검토 필요")
    models = set()
    for key, title in (("terrain_height", "지형"), ("survey_height", "실측")):
        h = spec.get(key, {})
        _fields(h, "", "original geoid_model geoid_version benchmark conversions")
        count = h.get("conversions")
        if type(count) is int:
            if h.get("original") == "H" and count == 0:
                continue
            if h.get("original") == "h" and count == 1 and _known(h.get("geoid_model")):
                models.add(h["geoid_model"])
                continue
        hold.append(f"{title}의 높이 종류, 지오이드 또는 변환 횟수 미확인")
    if len(models) > 1:
        hold.append("서로 다른 지오이드 모델을 사용함")
    return hold


def _policy(data):
    raw = data.get("policy", {})
    _fields(raw, "", "min_samples min_checks block_m zone_spread_m review_m gcp_radius_m gcp_radius_policy surface_min_checks")
    policy = dict(min_samples=3, min_checks=3, block_m=5., zone_spread_m=.3) | raw
    for field in ("min_samples", "min_checks"):
        if type(policy[field]) is not int or not 3 <= policy[field] <= tin.MAX_CHECKS:
            raise ValueError(f"{field}에는 3~{tin.MAX_CHECKS} 사이의 정수를 입력하세요.")
    from .design_ground_stats import SURFACES
    minima = policy.get("surface_min_checks", {})
    if not isinstance(minima, dict) or not minima.keys() <= set(SURFACES) or any(
            type(n) is not int or not policy["min_checks"] <= n <= tin.MAX_CHECKS for n in minima.values()):
        raise ValueError("지표별 표본 하한은 전체 기본 하한 이상으로 지정하세요")
    for field in ("block_m", "zone_spread_m", "review_m", "gcp_radius_m"):
        if field in policy:
            _positive(policy[field], field)
    if policy.get("gcp_radius_policy", "statistics") not in ("statistics", "exclude") or (
            "gcp_radius_policy" in policy and "gcp_radius_m" not in policy):
        raise ValueError("기준점 반경과 통계·제외 조건을 확인하세요")
    return policy


def _mesh(nodes, spec):
    _fields(spec, "kind path max_edge_m max_slope_deg", "breaklines sha256")
    if spec["kind"] != "tin":
        raise ValueError("지형 보완은 측점 CSV를 사용하는 제약 TIN만 지원합니다.")
    edge = _positive(spec["max_edge_m"], "최대 변 길이")
    slope = _positive(spec["max_slope_deg"], "최대 경사각")
    if slope >= 90:
        raise ValueError("최대 경사각은 90도보다 작아야 합니다.")
    xyz = np.asarray(list(nodes.values()), dtype=float)
    tin._validate_mesh_points(None, xyz)
    lines = tin._index_lines(spec.get("breaklines", []), nodes)
    return tin.triangulate(xyz, lines, edge, slope)


def _polygon(boundary):
    if (not isinstance(boundary, list) or len(boundary) < 3
            or any(not isinstance(pt, list) or len(pt) != 2 or
                   any(type(v) not in (float, int) or abs(v) > 1e8 for v in pt) for pt in boundary)):
        raise ValueError("보완 경계에는 동·북 좌표를 3개 이상 지정하세요.")
    polygon = shapely.Polygon(boundary)
    if not polygon.is_valid or not polygon.area:
        raise ValueError("보완 다각형의 면적과 자기 교차를 확인하세요.")
    return polygon


def _patches(edits, points, nodes, mesh, spec, policy):
    """수평 위치는 고정한다. 한 점을 공유하는 모든 삼각형이 허용된 면 안에 있어야 한다."""
    if not isinstance(edits, list) or len(edits) > tin.MAX_EDITS:
        raise ValueError("보완 다각형은 1만 개 이내의 목록으로 입력하세요.")
    allowed = {k for k, v in points.items() if v["role"] == "patch"}
    if not allowed and not edits:
        return nodes, mesh, []
    polygons = []
    for edit in edits:
        _fields(edit, "id boundary reviewer samples", "reason")
        if mesh.link:
            _label(edit.get("reason"), "보완 근거")
        _label(edit["id"], "보완 구역")
        _label(edit["reviewer"], "보완 승인자")
        if not _known(edit["reviewer"]):
            raise ValueError("보완 승인자를 지정하세요.")
        if not isinstance(edit["samples"], list) or not edit["samples"]:
            raise ValueError("보완 다각형별로 승인한 보완점 ID가 필요합니다.")
        polygons.append(_polygon(edit["boundary"]))
    if len({e["id"] for e in edits}) != len(edits):
        raise ValueError("보완 다각형 ID가 중복됩니다.")
    regions = shapely.STRtree(polygons)
    faces = shapely.polygons(mesh.xyz[mesh.triangles, :2])
    face_index = shapely.STRtree(faces)
    eligible = terrain_link.original_only(mesh)
    adjacency = defaultdict(list)
    for face, triangle in enumerate(mesh.triangles):
        for index in triangle:
            adjacency[int(index)].append(face)
    fixed = {v for edge in mesh.constraints for v in edge}
    lines = [shapely.LineString(mesh.xyz[[a, b], :2]) for a, b in mesh.constraints]
    line_index = shapely.STRtree(lines)
    revised = nodes.copy()
    lookup = {name: i for i, name in enumerate(nodes)}
    logs = []
    for i, (edit, polygon) in enumerate(zip(edits, polygons)):
        if any(j < i and polygon.relate_pattern(polygons[j], "T********") for j in regions.query(polygon)):
            raise ValueError("보완 다각형의 내부가 겹칩니다.")
        if any(polygon.relate_pattern(lines[j], "T********") for j in line_index.query(polygon)):
            raise ValueError("보완 다각형이 브레이크라인을 포함하거나 가로지릅니다. 면별로 분리하세요.")
        near = face_index.query(polygon, predicate="intersects")
        if not shapely.union_all(faces[near[eligible[near]]]).covers(polygon):
            raise ValueError("보완 다각형이 지형 밖 또는 결측 구역까지 이어집니다.")
        for name in edit["samples"]:
            if not isinstance(name, str) or name not in allowed:
                raise ValueError("별도로 등록한 보완점만 한 번씩 사용할 수 있습니다.")
            allowed.remove(name)
            pt = points[name]
            tag = pt["target_id"]
            if tag not in nodes or (pt["e_m"], pt["n_m"]) != nodes[tag][:2]:
                raise ValueError(f"보완점 {name}과 대상 절점의 평면 위치가 다릅니다.")
            idx = lookup[tag]
            if idx in fixed:
                raise ValueError(f"브레이크라인 절점 {tag}의 높이를 변경할 수 없습니다.")
            if not polygon.contains(shapely.Point(*nodes[tag][:2])):
                raise ValueError(f"보완점 {name}은 다각형 내부에 있어야 합니다.")
            ids = adjacency[idx]
            if not eligible[ids].all() or not shapely.covers(polygon, faces[ids]).all():
                raise ValueError(f"절점 {tag}의 영향 삼각형이 다각형 밖 또는 결측 면까지 이어집니다.")
            e, n, before = nodes[tag]
            after = pt["z_m"]
            if abs(after-before) >= policy["block_m"]:
                raise ValueError(f"보완점 {name}의 표고차가 차단값 이상입니다. 높이 기준을 확인하세요.")
            revised[tag] = e, n, after
            logs.append(dict(patch=edit["id"], reason=edit.get("reason"), reviewer=edit["reviewer"], id=name, target_id=tag,
                             surface=pt["surface"], e_m=e, n_m=n, before_m=before, after_m=after,
                             delta_m=after-before, faces=[v+1 for v in ids]))
    if allowed:
        raise ValueError("보완점마다 승인자와 적용 다각형을 지정하세요.")
    after = terrain_link.revise(mesh, revised, logs) if mesh.link else _mesh(revised, spec)
    if not (np.array_equal(mesh.triangles, after.triangles) and np.array_equal(mesh.accepted, after.accepted)):
        raise ValueError("보완으로 삼각망 연결이나 유효 범위가 바뀝니다. 대상과 경사를 검토하세요.")
    return revised, after, logs


def _section_changes(before, after, folder):
    rows, changes = [], []
    for a, b in zip(rows_of(before), rows_of(after), strict=True):
        if any(a.get(k) != b.get(k) for k in ("block_id", "station_m", "face", "e_m", "n_m")):
            raise ValueError("재계산한 단면과 원본 측점 대응이 다릅니다.")
        changed = a["ground"] != b["ground"] or a["design"] != b["design"]
        row = dict(block_id=b.get("block_id", ""), station_m=b["station_m"], face=b["face"],
                   e_m=b["e_m"], n_m=b["n_m"], changed=changed,
                   before_issue=a["issue"], after_issue=b["issue"])
        rows.append(row)
        if changed:
            changes.append(dict(**row, before=a["ground"], after=b["ground"],
                                design_before=a["design"], design_after=b["design"]))
    write_csv(folder / "sections.csv", list(rows[0]), rows)
    _save(folder / "section_lines.json", changes)
    return rows


def _transfer(path, nodes, logs, folder, tracked, hold, updated):
    """사본에서 동일 설계로 단면을 다시 자른다. 결측이면 전달용 사본을 남기지 않는다."""
    doc = Document(path)
    _verify_inputs(tracked)
    with TemporaryDirectory(dir=folder) as root:
        draft, data = doc._write_sources(Path(root) / "input", doc.initial, doc.baseline)
        terrain = draft.parent / data["terrain"]["path"]
        if logs:
            if updated.link:
                terrain_link._save(terrain, updated.link)
            else:
                write_csv(terrain, ("id", "e_m", "n_m", "z_m"),
                          (dict(id=tag, e_m=e, n_m=n, z_m=z) for tag, (e, n, z) in nodes.items()))
            data["terrain"]["sha256"] = sha256(terrain)
            data["revision"] = "GROUND-" + uuid4().hex[:10]
            _save(draft, data)
        check = Document(draft)
        rows = _section_changes(doc.baseline, check.baseline, folder)
        _verify_inputs(doc.tracked)
        _verify_inputs(check.tracked)
        _verify_inputs(tracked)
        tracked.update(doc.tracked)
        if not doc.baseline["quantity_complete"] or not check.baseline["quantity_complete"]:
            hold.append("지형 또는 사면 결측으로 전후 비교 미완료")
            return None, rows
        draft.parent.rename(folder / "input")
        return "input/" + draft.name, rows


def _run(project, spec, tracked, folder, custody=None):
    _fields(spec, "schema_version design survey", "policy terrain_height survey_height patches raw_terrain "
            "camera_checks engine minutes observation_history control_record")
    if spec["schema_version"] != "KPG-ground/1":
        raise ValueError("표고 검증은 KPG-ground/1 설정을 선택하세요.")
    policy = _policy(spec)
    _fields(spec["design"], "path", "sha256")
    path, _ = _source(project.parent, spec["design"], tracked)
    design = parse_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(design, dict) or design.get("schema_version") not in ("KPG-road/1", "KPG-site/1"):
        raise ValueError("도로나 단지의 설계 입력 JSON을 지정하세요.")
    terrain = design.get("terrain")
    if not isinstance(terrain, dict) or terrain.get("kind") not in ("tin", "tin_link"):
        raise ValueError("설계 입력의 terrain.kind에 tin_link 또는 tin이 필요합니다.")
    hold = _conditions(spec, design)
    if custody and hold:
        raise ValueError("관측 기준 미확인으로 접수 보류 " + " / ".join(hold))
    obs_path, _ = _source(project.parent, spec["survey"], tracked)
    src_path, _ = _source(path.parent, terrain, tracked)
    points = survey_points(obs_path)
    if terrain["kind"] == "tin_link":
        nodes, mesh, _ = terrain_link.read(src_path, terrain, design)
    else:
        nodes = tin._csv(src_path, tin.MAX_NODES, None)
        mesh = _mesh(nodes, terrain)
    history = observation_history.prepare(project.parent, spec, points, tracked[obs_path], design, mesh, hold)
    from .geometry_runtime import faces_sha256, versions
    from .ground_influence import influence
    link = mesh.link or {}
    context = dict(terrain_sha256=tracked[src_path], faces_sha256=faces_sha256(mesh),
                   origin_sha256=link.get("origin", {}).get("source_sha256", tracked[src_path]),
                   grid_sha256=(link.get("grid") or {}).get("grid_reference_sha256"), policy=policy,
                   patches=spec.get("patches", []), survey_reference=[spec["survey"].get(key) for key in
                   ("horizontal_crs", "vertical_datum", "length_unit")])
    if "control_record" in spec:
        from . import trial_controls
        if not custody:
            raise ValueError("조정 기록 확인에는 보관 대장과 묶음 ID가 필요합니다")
        context["controls"] = trial_controls.read(project.parent, spec, custody[0], context, tracked)
    source = samples(mesh, nodes, points, "지면 분류 후")
    checks, blocked, warnings = height_checks(source, policy)
    hold.extend(warnings)
    records = []
    if "raw_terrain" in spec:
        raw = spec["raw_terrain"]
        raw_path, _ = _source(project.parent, raw, tracked)
        if tracked[raw_path] == tracked[src_path]:
            raise ValueError("원자료와 지면 분류 후 지형은 다른 파일을 지정하세요.")
        if raw.get("kind") == "tin_link":
            raw_nodes, raw_mesh, _ = terrain_link.read(raw_path, raw, design)
        else:
            raw_nodes = tin._csv(raw_path, tin.MAX_NODES, None)
            raw_mesh = _mesh(raw_nodes, raw)
        records.append(samples(raw_mesh, raw_nodes, points, "원자료"))
    records.append(source)
    logs, sections = [], []
    result = None
    if not blocked and not hold:
        revised, updated, logs = _patches(spec.get("patches", []), points, nodes, mesh, terrain, policy)
        if logs:
            after = samples(updated, revised, points, "보완 후")
            records.append(after)
            review, failed, warnings = height_checks(after, policy)
            checks.extend(review)
            blocked.extend(failed)
            hold.extend(warnings)

    quality = [summary for stage in records for summary in surface_checks(stage, policy["min_checks"])]
    targets = {pt["surface"] for pt in points.values() if pt["role"] in ("patch", "check", "section")}
    if not targets:
        hold.append("독립 검사점 또는 횡단 실측점 부족")
    for item in quality:
        if item["valid"] < policy.get("surface_min_checks", {}).get(item["surface"], policy["min_checks"]):
            item["review"] = "미검증"
        if item["stage"] != "원자료" and item["surface"] in targets and item["review"] == "미검증":
            hold.append(item["surface"] + " 독립 실측 표본 또는 단차 대조 부족")
    camera = None
    if "camera_checks" in spec:
        _fields(spec["camera_checks"], "path", "sha256")
        camera_path, _ = _source(project.parent, spec["camera_checks"], tracked)
        observed = tin._csv(camera_path, tin.MAX_CHECKS, None)
        rows, camera = camera_checks(observed, points)
        write_csv(folder / "camera_checks.csv", tuple(rows[0]), rows)
    if "engine" in spec:
        _label(spec["engine"], "엔진과 처리 조건")
    if "minutes" in spec:
        _fields(spec["minutes"], "", "machine operator survey")
        for value in spec["minutes"].values():
            if type(value) not in (int, float) or value < 0:
                raise ValueError("작업시간에는 0 이상인 숫자(분)를 입력하세요.")
    if not blocked and not hold:
        if logs and updated.link:
            updated.link["revisions"][-1]["observations"] = history[-1]["sha256"]
        result, sections = _transfer(path, revised, logs, folder, tracked, hold, updated)

    controls = context.get("controls")
    eligible = bool(custody and "custody" in custody[0].config and controls and result and mesh.link)
    context["eligible"] = eligible
    if eligible:
        # 보완 전 지형으로 보완 후 통계를 승인하거나 반대로 적용하지 않는다.
        transferred = folder / result
        record = parse_json(transferred.read_text(encoding="utf-8"))
        context["verified_terrain_sha256"] = sha256(_file(transferred.parent / record["terrain"]["path"]))
    details, impacts = influence(mesh, logs, source, records[-1], policy, eligible,
                                (controls or {}).get("points", []))
    context["samples"] = [{k: row[k] for k in ("surface", "minimum", "independent_outside", "review")}
                          for row in impacts if row["surface"] in targets]
    receipt = None
    if custody:
        registry, bundle, proofs = custody
        event = registry.accept(bundle, history, context, proofs)
        receipt = dict(bundle=bundle, sequence=event["data"]["sequence"], received=event["received"],
                       registry=registry.config["id"], sha256=event["sha256"])
        from .trial_receipts import receipt as ticket
        receipt.update(number=event["number"])
        _save(folder / "receipt.json", ticket(registry, event))
    registered = eligible
    if details:
        write_csv(folder / "influence.csv", tuple(details[0]), details)
    summaries = [{**{k: v for k, v in item.items() if not isinstance(v, dict) and k != "gcp_stats"},
                  **{stage+"_rmse_m": (item[stage] or {}).get("rmse_m")
                     for stage in ("before", "after", "outside_stats", "gcp_stats")}}
                 for item in impacts]
    write_csv(folder / "influence_summary.csv", tuple(summaries[0]), summaries)
    observations = [point for stage in records for point in stage]
    for row in observations:
        if not registered and row["purpose"] == "독립 검증":
            row["purpose"] = "참고 대조 · 독립성 미확인"
        delta = row["delta_m"]
        row["candidate"] = ("결측" if delta is None else
                            "표고차 이상" if abs(delta) >= policy["block_m"] else
                            "검토값 초과" if "review_m" in policy and abs(delta) > policy["review_m"] else "")
    write_csv(folder / "observations.csv", tuple(observations[0]), observations)
    write_csv(folder / "height_checks.csv", tuple(checks[0]), checks)
    write_csv(folder / "surfaces.csv", tuple(quality[0]), quality)
    if logs:
        write_csv(folder / "edits.csv", tuple(logs[0]), logs)
    status = "차단" if blocked else "보류" if hold else "검토 가능"
    reasons = list(dict.fromkeys(blocked+hold))
    report = dict(format="KPG-ground-result/1", kpg_version=__version__,
                  status=status, reasons=reasons, transfer_ready=result is not None, design=result,
                  assessment=status + " - " + (" / ".join(reasons) if reasons else "설계 입력 사본 생성, 정확도 승인 전"),
                  input=spec, policy=policy, revision=design.get("revision"),
                  source_sha256={str(k): v for k, v in tracked.items()},
                  checks=checks, surfaces=quality, camera_checks=camera, edits=logs,
                  receipt=receipt, terrain_context=context, runtime=versions(), influence=impacts,
                  independence="독립 검증 후보" if registered else "독립성 미확인",
                  omission_approved=False,
                  affected_sections=sum(r["changed"] for r in sections), sections=len(sections))
    from .design_ground_plot import draw
    draw(folder, report, mesh, records[-1], sections)
    report["output_sha256"] = {p.relative_to(folder).as_posix(): sha256(p)
                               for p in sorted(folder.rglob("*")) if p.is_file()}
    if history:
        report["observation_sha256"] = history[-1]["sha256"]
    _save(folder / "ground.json", report)
    _verify_inputs(tracked)
    if history:
        observation_history.append(history)
    return report


def run(project_path: Path, output: Path, *, registry=None, bundle=None, proofs=None) -> tuple[Path, dict]:
    project = _file(Path(project_path))
    raw = project.read_bytes()
    spec = parse_json(raw.decode("utf-8-sig"))
    if registry is not None or bundle is not None or proofs is not None:
        from .trial_register import transaction
        if not registry or not bundle:
            raise ValueError("독립 접수는 보관 대장과 발급된 묶음 ID를 함께 지정하세요")
        with transaction(registry) as book:
            return _publish(output, "design-ground", lambda folder: _run(
                project, spec, {project: _digest(raw)}, folder, (book, bundle, proofs or {})))
    return _publish(output, "design-ground", lambda folder: _run(project, spec, {project: _digest(raw)}, folder))


def command(args):
    from .evidence import read_record
    folder, result = run(args.project, args.output, registry=args.registry, bundle=args.bundle,
                         proofs=read_record(args.proofs) if args.proofs else None)
    print(result["independence"], "/ 실측 생략 승인 전")
    print(f"{result['assessment']}   {folder}")
    if result["transfer_ready"]:
        print(f"설계 입력  {folder / result['design']}")
        return 0
    return 3
