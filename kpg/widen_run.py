"""확장 대안을 계산한다. 미산정 단면을 건너뛰어 앞뒤 구간을 연결하지 않는다."""

from dataclasses import asdict
from bisect import bisect_left

from designcore import widen as calc
from designcore.revisions import fingerprint
from designcore.widen_overlap import footprint, overlaps
from designcore.widen_state import compare, index_sections
from .design_alignment import _stations
from .design_document import _road_preview
from .design_lines import LineTerrain
from . import terrain_select, terrain_span
from .design_road import _fields, _label, _positive
from .design_width import WidthBoundary
from .plan_base import ROLES
from .plan_layout import _layout, _road, draw_axis
from .plan_review import inspect_layout
from .widen_map import controls, inventory, match_sources, suggestions


def _station_id(s):
    return "S" + str(s).removesuffix(".0")


def _old_rows(line, widths, planned):
    key = "plan_" if planned else ""
    return [
        dict(
            asdict(line.at(w["station_m"])),
            station_id=_station_id(w["station_m"]),
            axis_station_m=w["station_m"],
            face="single",
            template="계획",
            issue="",
            left_width_m=w[key + "left_m"],
            right_width_m=w[key + "right_m"],
        )
        for w in widths
    ]


def _amounts(option):
    removal = option.get("removal")
    if removal is None:
        return [], 0.0, False
    _fields(removal, "ranges depth_m ground_stage")
    if removal["ground_stage"] not in ("before", "after"):
        raise ValueError("철거 전후 지형을 확인하세요")
    ranges = calc.bands(removal["ranges"])
    depth = calc.scalar(removal["depth_m"], "철거 두께")
    if depth < 0 or not depth and ranges != []:
        raise ValueError("철거 두께는 양수로 입력하세요")
    return ranges, depth, removal["ground_stage"] == "after"


def _measure(line, label, option, spec, boundary, layer):
    s0, s1 = line.start_sta_m, line.end_sta_m
    share = {"A": 0.5, "B": 1.0, "C": 0.0, "E": 0.5}.get(label)
    knots = calc.taper(option["taper"], s0, s1) if label == "D" else []
    marks = {p["station_m"] for p in _stations(line, spec["interval_m"])}
    marks.update(s for s, _ in knots)
    extra = option.get("extra_stations_m", [])
    if not isinstance(extra, list):
        raise ValueError("추가 측점 목록을 확인하세요")
    for x in extra:
        s = calc.scalar(x, "추가 측점")
        if not s0 < s < s1 or s in marks:
            raise ValueError("추가 측점이 구간 밖이거나 중복됩니다")
        marks.add(s)
    if len(marks) > 100000:
        raise ValueError("측점이 10만 개를 넘습니다")
    corrections = option.get("corrections", [])
    if not isinstance(corrections, list):
        raise ValueError("폭 보정은 측점별 목록입니다")
    overrides = {}
    for c in corrections:
        _fields(c, "station_m source_sha256 left_m right_m reason")
        s = calc.scalar(c["station_m"])
        _label(c["reason"], "보정 사유")
        if s not in marks or s in overrides:
            raise ValueError("보정할 측점이 없거나 중복됩니다")
        overrides[s] = c
    ranges, depth, lowered = _amounts(option)
    rows, problems = [], []
    for s in sorted(marks):
        p = line.at(s)
        pos = [p.e_m, p.n_m, p.right_e, p.right_n]
        w = dict(station_m=s, position=pos)
        rows.append(w)
        try:
            left, right, handles = boundary.observe(p)
            source = fingerprint([pos, left, right, [(h, layer["objects"][h]) for h in handles]])
            w.update(observed_left_m=left, observed_right_m=right, handles=handles, source_sha256=source)
            if s in overrides:
                c = overrides[s]
                w["correction"] = c
                if c["source_sha256"] != source:
                    raise ValueError("수동 보정 충돌 · 근거 도형 또는 측선 변경")
                left, right = (_positive(c[k], "보정 폭") for k in ("left_m", "right_m"))
                if max(left, right) > boundary.max_width_m:
                    raise ValueError("보정 폭이 관측 범위를 넘습니다")
            q = calc.share(knots, s) if knots else share
            a, b = calc.expand(left, right, spec["target_m"], q)
            spans = [list(pair) for pair in calc.clipped(left, right, ranges)]
            w.update(
                left_m=left,
                right_m=right,
                q=q,
                plan_left_m=a,
                plan_right_m=b,
                ranges=spans,
                removal_sha256=fingerprint(
                    [label, pos, source, spans, depth, lowered, option.get("removal")]
                ),
            )
        except ValueError as exc:
            w["issue"] = str(exc)
            problems.append(f"{s:g} m · {exc}")
    return rows, problems


def _cross_sections(base, spec, label, option, line, widths, cache, revision, tracked):
    section = spec["section"]
    if not isinstance(section, dict) or section.get("removal_m") != 0:
        raise ValueError("공통 단면의 removal_m은 0으로 두고 대안별 철거만 사용하세요")
    first = widths[0]
    road = _road(spec, line, first["plan_left_m"], first["plan_right_m"])
    road.update(revision=revision, stations=[w["station_m"] for w in widths], section_edits=[])
    _, depth, lowered = _amounts(option)
    if depth and not lowered:
        road["removal_by_station"] = []
    for w in widths:
        values = dict(left_width_m=w["plan_left_m"], right_width_m=w["plan_right_m"])
        road["section_edits"].append(
            dict(station_m=w["station_m"], face="single", template="계획", values=values)
        )
        if depth and not lowered:
            road["removal_by_station"].append(
                dict(
                    station_m=w["station_m"],
                    face="single",
                    position=w["position"],
                    ranges=w["ranges"],
                    depth_m=depth,
                )
            )
    if "terrain" in spec:
        surface = terrain_select.load_cached(road, tracked, cache)
        if lowered != (spec["terrain"]["stage"] == "post_demo"):
            raise ValueError("지형 측량 시점과 대안의 철거 전후가 다릅니다. 두께 이중 공제를 확인하세요")
    else:
        layer, gap = section["layer"], _positive(section["max_gap_m"], "최대 간격")
        key = (base.digest, layer, gap)
        if key not in cache:
            cache[key] = LineTerrain(base.path, layer, gap)
        surface = cache[key]
    preview = _road_preview(
        road, line, spec["interval_m"], surface, None, section_cache=cache.setdefault("sections", {})
    )
    return road, preview


def _facilities(base, roles, holes, data, old, include_slopes, curved):
    objects, exclusions, used = [], {}, set()
    by_handle = {f.handle: f for f in base.features}
    for key, handles in holes.items():
        if (
            key not in by_handle
            or roles.get(by_handle[key].layer) != "parcel"
            or not isinstance(handles, list)
            or not handles
        ):
            raise ValueError("필지와 제외부 핸들을 확인하세요")
        exclusions[key] = []
        for h in handles:
            if (
                not isinstance(h, str)
                or h in used
                or h in holes
                or h not in by_handle
                or roles.get(by_handle[h].layer) != "parcel"
                or not by_handle[h].shape.is_ring
            ):
                raise ValueError("제외부 핸들·중복·폐합을 확인하세요")
            exclusions[key].append(by_handle[h].shape)
            used.add(h)
    for f in base.features:
        if f.layer in roles and f.handle not in used and f.kind not in ("TEXT", "MTEXT"):
            objects.append((roles[f.layer], f.handle, f.shape, f.closed))
    zone = footprint(data.plan, include_slopes)
    return overlaps(zone, footprint(old.plan), objects, exclusions, curved)


def _check_inputs(base, spec):
    _fields(
        spec,
        "format name base unit_m horizontal_crs axis start_m interval_m roles observed target_m options",
        "reverse section holes include_slopes base_sha256 controls terrain",
    )
    if spec["format"] != "KPG-widen/1" or spec["unit_m"] is not True:
        raise ValueError("확장 설정 형식과 모형 1단위 = 1 m 확인이 필요합니다")
    _label(spec["name"], "공사명")
    _label(spec["horizontal_crs"], "좌표계")
    _positive(spec["target_m"], "계획 전폭")
    _positive(spec["interval_m"], "측점 간격")
    if (
        type(spec.get("include_slopes", False)) is not bool
        or spec.get("include_slopes")
        and "section" not in spec
    ):
        raise ValueError("사면 포함에는 지형과 단면이 필요합니다")
    if "section" in spec and "terrain" not in spec:
        section = spec["section"]
        if (
            not isinstance(section, dict)
            or not isinstance(section.get("layer"), str)
            or section["layer"] not in base.layers
        ):
            raise ValueError("지형선 레이어를 확인하세요")
    options = spec["options"]
    if not isinstance(options, dict) or not options or not options.keys() <= set("ABCDE"):
        raise ValueError("A~E 대안과 설정을 지정하세요")
    roles = spec["roles"]
    if (
        not isinstance(roles, dict)
        or any(n not in base.layers or not isinstance(v, str) or v not in ROLES for n, v in roles.items())
        or not isinstance(spec.get("holes", {}), dict)
    ):
        raise ValueError("시설물 역할과 필지 제외부를 확인하세요")
    obs = spec["observed"]
    _fields(obs, "layer max_width_m purpose", "handles")
    name = _label(obs["layer"], "기존 포장 레이어")
    if obs["purpose"] != "existing_observed" or name not in base.layers or name in roles:
        raise ValueError("관측 전용 포장 경계와 명시한 용도(existing_observed)가 필요합니다")
    handles = obs.get("handles")
    if handles is not None and (
        not isinstance(handles, list)
        or not handles
        or not all(isinstance(h, str) for h in handles)
        or len(set(handles)) != len(handles)
    ):
        raise ValueError("기존 포장에 사용할 객체를 지정하세요")
    for label, option in options.items():
        _fields(option, {"D": "taper", "E": "axis"}.get(label, ""), "removal corrections extra_stations_m")
        axis = option.get("axis", spec["axis"])
        if not isinstance(axis, dict) or axis.get("layer") == name:
            raise ValueError("중심선과 포장 경계 레이어를 구분하세요")
        if label == "E" and ("points" not in axis or axis == spec["axis"]):
            raise ValueError("E안은 수동으로 이동한 중심선을 지정하세요")
    if handles is None and len(suggestions(name)) > 1:
        raise ValueError("혼합 레이어입니다. 기존 포장 객체의 핸들을 지정하세요")
    if handles and not set(handles) <= {f.handle for f in base.features if f.layer == name}:
        raise ValueError("원도 핸들 불일치 · 이전 포장 매핑 재검토 필요")
    return WidthBoundary(base.path, name, obs["max_width_m"], handles=handles)


def _geometry(base, spec, label, option, layers, boundary, cache, out):
    active = dict(spec, axis=option.get("axis", spec["axis"]))
    vertices, line = draw_axis(base, active)
    axis_sha = fingerprint([vertices, spec.get("reverse", False), spec["start_m"]])
    out["axis_sha256"] = axis_sha
    ranges, depth, lowered = _amounts(option)
    layer = layers[spec["observed"]["layer"]]
    widths, problems = _measure(line, label, option, spec, boundary, layer)
    out.update(widths=widths, blockers=problems)
    if problems:
        return None
    out.update(calc.quantities(widths, line, ranges, depth))
    if line.curves and any(abs(r["plan_m2"] - r["axis_m2"]) > 1e-6 for r in out["segments"]):
        out["notes"].append("비대칭 곡선 · 구간별 평면적과 중심선 적산 면적의 적용 근거를 확인하세요")
    # 직선에서 기존 경계의 꺾임점이 두 측선 사이에 숨으면 선형 보간 면적은 확정하지 않는다.
    if not line.curves and not line.corner_stations:
        start = line.at(line.start_sta_m)
        marks = [row["station_m"] for row in widths]
        missed = set()
        for a, b, bulge in boundary.edges:
            for xy in (a, b):
                x, y = xy.real - start.e_m, xy.imag - start.n_m
                station = line.start_sta_m + x * start.tangent_e + y * start.tangent_n
                offset = x * start.right_e + y * start.right_n
                i = bisect_left(marks, station)
                if (
                    0 < i < len(marks)
                    and marks[i - 1] + 1e-8 < station < marks[i] - 1e-8
                    and abs(offset) <= boundary.max_width_m
                ):
                    t = (station - marks[i - 1]) / (marks[i] - marks[i - 1])
                    side = "observed_left_m" if offset < 0 else "observed_right_m"
                    value = (1 - t) * widths[i - 1][side] + t * widths[i][side]
                    if abs(value - abs(offset)) > 1e-7:
                        missed.add(station)
        if missed:
            out["missing_stations_m"] = sorted(missed)
            problems.append(
                "기존 경계 꺾임점 측선 추가 필요 · " + ", ".join(f"{s:g} m" for s in sorted(missed)[:10])
            )
    if depth and out["transitions_m"]:
        problems.append("철거 교차 측점 추가 검토 필요 · 입력 측점 적산과 분할 적분을 비교하세요")
    if label == "D":
        out["notes"].append("접속길이·폭 변화율 과업 기준 미검토")
    if line.corner_stations:
        problems.append("원곡선 없는 절점의 이등분 측선 · 면적과 접속 검토 필요")
    old = _layout(_old_rows(line, widths, False), line, {"계획": {}}, {})
    tracked = {base.path: base.digest}
    terrain_sha = None
    if label == "E" and not depth:
        out["notes"].append("이동 축의 별도 철거 조건 확인")
    if "removal" not in option:
        for record in [out["totals"], *out["segments"]]:
            for key in record:
                if key.startswith("removal_"):
                    record[key] = None
        problems.append("기존 포장 철거 또는 존치 여부 미입력")
    if "section" in spec and "removal" in option:
        road, profile = _cross_sections(
            base, active, label, option, line, widths, cache, out["revision"], tracked
        )
        if "terrain" in spec:
            item = spec["terrain"]
            out["terrain"] = {k: v for k, v in item.items() if k != "path"}
            out["coverage"] = terrain_span.summary(profile["sections"])
            # 실제 측선의 표고·단부·토공선은 단면 지문에, 면과 제약선은 구간 지문에 둔다.
            terrain_sha = fingerprint([item["stage"], road["horizontal_crs"], road["vertical_datum"]])
            for k, v in out["coverage"].items():
                if k != "intervals":
                    out["totals"][k] = v
            for interval in out["coverage"]["intervals"]:
                if interval.get("boundary_contact"):
                    out["notes"].append(
                        f"{interval['start_m']:g}~{interval['end_m']:g} m 제외면 경계 접촉 검토"
                    )
        else:
            terrain_sha = layers[_label(spec["section"]["layer"], "지형선")]["sha256"]
        data = _layout(
            profile["sections"],
            line,
            road["templates"],
            tracked,
            axis=vertices,
            road=road,
            revision=road["revision"],
            cut_m3=profile["cut_m3"],
            fill_m3=profile["fill_m3"],
        )
        if not profile["quantity_complete"]:
            held = [s for s in out.get("coverage", {}).get("intervals", []) if s["blocked"]]
            if held:
                problems.extend(f"{s['start_m']:g}~{s['end_m']:g} m 지형 보류 · {s['reason']}" for s in held)
            else:
                problems.append("미산정 단면 · 사면 교점 또는 지형 범위 확인")
    else:
        data = _layout(_old_rows(line, widths, True), line, {"계획": {}}, tracked, axis=vertices)
        out["notes"].append("평면 검토 · 토공량 미산정")
    if lowered:
        out["notes"].append("철거 후 지형 · 원도 철거량만 검산하고 지반을 다시 낮추지 않음")
    out["totals"].update(cut_m3=data.cut_m3, fill_m3=data.fill_m3)
    context = fingerprint([spec["horizontal_crs"], spec["name"], label, spec.get("section")])
    out["sections"], out["edges"] = index_sections(
        data.rows, widths, axis_sha=axis_sha, terrain_sha=terrain_sha, context=context
    )
    result = inspect_layout(base, spec["roles"], data)
    problems.extend(data.plan["issues"])
    out["notes"].extend(r for r in result.issues if r not in problems)
    if any("중심선 일부" in note for note in result.issues):
        problems.append("검사 범위 밖 노선 · 해당 수량 확인 필요")
    out["objects"] = len({r["handle"] for r in result.conflicts})
    out["hits"] = len(result.conflicts)
    if not spec["roles"]:
        problems.append("검사 역할 미지정 · 저촉 미검토")
    blocked = {
        n
        for n in spec["roles"]
        if not any(f.layer == n and f.kind not in ("TEXT", "MTEXT") for f in base.features)
    }
    # 블록 내부의 다른 레이어에 검사 대상이 있을 수도 있다.
    blocked.update(x["layer"] for x in base.unread if x["layer"] in spec["roles"] or x["kind"] == "INSERT")
    if blocked:
        problems.append("검사 누락 가능 · " + ", ".join(sorted(blocked)))
    if not blocked and not data.plan["issues"] and not any(r["issue"] for r in data.rows):
        try:
            measures, details, notes = _facilities(
                base,
                spec["roles"],
                spec.get("holes", {}),
                data,
                old,
                spec.get("include_slopes", False),
                bool(line.curves),
            )
            out["totals"].update(measures)
            out["details"] = details
            out["notes"].extend(notes)
        except ValueError as exc:
            problems.append(str(exc))
    for role in sorted(set(spec["roles"].values())):
        names = {k: layers[k]["sha256"] for k, v in spec["roles"].items() if v == role}
        geometry = [
            (w["position"], w["plan_left_m"], w["plan_right_m"], w["left_m"], w["right_m"]) for w in widths
        ]
        out["roles"][role] = fingerprint(
            [
                names,
                geometry,
                spec.get("holes") if role == "parcel" else None,
                data.plan["stations"] if spec.get("include_slopes") else None,
            ]
        )
    return result


def calculate(base, spec, previous=None, *, cache=None):
    """같은 입력의 모든 안을 다시 평가한다. 이전 보고서는 비교용이며 계산 입력이 아니다."""
    base.verify()
    previous = previous or {}
    cache = {} if cache is None else cache
    spec = terrain_select.resolve_input(dict(spec), base.path.parent)
    boundary = _check_inputs(base, spec)
    if "terrain" in spec:
        terrain_select.load_cached(
            dict(
                terrain=spec["terrain"],
                length_unit="m",
                horizontal_crs=spec["horizontal_crs"],
                vertical_datum=spec["section"]["datum"],
            ),
            {},
            cache,
        )
    layers = inventory(base)
    changes = match_sources(previous.get("layers", {}), layers)
    inputs = {k: v for k, v in spec.items() if k not in ("base", "base_sha256")}
    if "terrain" in inputs:
        inputs["terrain"] = {k: v for k, v in spec["terrain"].items() if k != "path"}
    digest = fingerprint([base.digest, inputs])
    report = dict(
        format="KPG-widen-result/1",
        source_sha256=base.digest,
        input_sha256=digest,
        name=spec["name"],
        layers=layers,
        controls=controls(spec.get("controls")),
        source_changes=changes,
        options={},
        previous=previous.get("input_sha256"),
    )
    changed = base.digest != spec.get("base_sha256", base.digest)
    views = {}
    for label, option in sorted(spec["options"].items()):
        prior = previous.get("options", {}).get(label, {})
        item = dict(
            revision=label + "-" + digest[:12],
            widths=[],
            notes=[],
            blockers=[],
            totals={},
            roles={},
            sections={},
            edges={},
            details=[],
            transitions_m=[],
            segments=[],
        )
        try:
            result = _geometry(base, spec, label, option, layers, boundary, cache, item)
            if result:
                views[label] = result
        except ValueError as exc:
            item["blockers"].append(str(exc))
            item["totals"] = {}
        if changed or changes or previous and previous["source_sha256"] != base.digest:
            item["blockers"].append("원도 지문 변경 · 핸들 및 대응표 재검토 필요")
        item["digest"] = fingerprint({k: v for k, v in item.items() if k != "revision"})
        item["changes"] = compare(prior, item)
        item["approvals"] = {}
        item["prior_approvals"] = dict(prior.get("prior_approvals", {}))
        for key, proof in prior.get("approvals", {}).items():
            if (
                key in item["sections"]
                and proof["section_sha256"] == item["sections"][key]["digest"]
                and not changed
                and not changes
            ):
                item["approvals"][key] = proof
            else:
                item["prior_approvals"][key] = proof
        if "coverage" in item:
            item["edge_approvals"] = {}
            item["prior_edge_approvals"] = dict(prior.get("prior_edge_approvals", {}))
            for key, proof in prior.get("edge_approvals", {}).items():
                same = (
                    key in item["changes"]["edges"]["unchanged"]
                    and proof["edge_sha256"] == item["edges"][key]
                )
                target = "edge_approvals" if same and not changed and not changes else "prior_edge_approvals"
                item[target][key] = proof
            before = {(s["start_id"], s["end_id"]): s for s in prior.get("coverage", {}).get("intervals", [])}
            for s in item["coverage"]["intervals"]:
                old = before.get((s["start_id"], s["end_id"]))
                same = old and old["footprint_sha256"] == s["footprint_sha256"]
                s["terrain_delta_m3"] = (
                    s["z_integral_m3"] - old["z_integral_m3"]
                    if same and None not in (s["z_integral_m3"], old["z_integral_m3"])
                    else None
                )
        item["state"] = (
            "보류" if item["blockers"] else "재검토 필요" if item["changes"]["stale"] else "검토용"
        )
        report["options"][label] = item
    report["removed_options"] = sorted(previous.get("options", {}).keys() - report["options"].keys())
    report["comparison_stale"] = bool(previous and digest != previous["input_sha256"])
    base.verify()
    return report, views
