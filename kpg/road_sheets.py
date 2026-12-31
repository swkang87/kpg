"""한 설계판에서 실좌표 평면과 평면·종단·횡단 도면을 함께 발행한다."""
from pathlib import Path

from designcore.alignment import build_road_alignment
from designcore.project import parse_json, resource
from designcore.revisions import fingerprint
from designcore.road_plan import geometry

from . import __version__, design_sheets, road_drawing_changes, road_plan_sheets
from . import road_plan_world, road_profile_sheets, sheet_template
from .civil_sheets_layout import PAPERS
from .design_task import _file, _publish, _save, _verify_inputs
from .report import sha256, write_csv
from .road_sheet_paper import publish


def load(path=None):
    default = resource("resources/road_sheets.json")
    if path is None:
        return default
    if path.stat().st_size > 65536:
        raise ValueError("평면·종단 서식은 64 KiB 이하로 지정하세요")
    data = parse_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.keys() != default.keys() or data["format"] != default["format"]:
        raise ValueError("KPG-road-sheets/1 평면·종단 서식의 판본과 필수 항목을 확인하세요")
    for key in ("plan_paper", "profile_paper"):
        if not isinstance(data[key], str) or data[key] not in PAPERS:
            raise ValueError(f"{key}는 A3, A2, A1 중에서 선택하세요")
    for key in ("plan_scale", "profile_scale_x", "profile_scale_y"):
        if type(data[key]) is not int or not 1 <= data[key] <= 10000:
            raise ValueError(f"{key} 축척 분모는 1~10000 정수로 지정하세요")
    for key, size in dict(company=20, number=10, project=30, author=6, reviewer=6).items():
        if data[key] != "" or key in ("number", "company"):
            sheet_template._text(data[key], key, size)
    return data


def _rows(record, sections):
    rows = []
    for row, entry in zip(record["sections"], sections["sections"], strict=True):
        quantities = entry.get("ledger", entry)
        if (any(row[k] != entry[k] for k in ("station_m", "station_id", "face")) or
                any(row[k] != quantities[k] for k in ("length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3"))):
            raise ValueError("횡단면도 측점 또는 수량이 계산판과 다릅니다")
        rows.append(dict(row, sheet_id=entry["id"], sheet_label=entry["label"]))
    return rows


def _stations(rows, data, sections, profile):
    # 판본과 페이지가 바뀌어도 같은 단면을 찾는다. 앞 구간량을 단면 형상 지문에 섞지 않는다.
    skip = {"terrain_span", "sheet_id", "sheet_label", "length_m", "cut_m3", "fill_m3",
            "ground_marks", "ground_note", "interpolated_m", "rough_m", "sparse_m"}
    fields = ("sheet_id", "sheet_label", "station_id", "station_m", "face", "axis_station_m",
              "e_m", "n_m", "design_z_m", "ground_z_m", "length_m", "cut_m2", "fill_m2",
              "cut_m3", "fill_m3", "issue")
    width, height = sheet_template.dimensions(sections["template"])
    result = []
    for i, (row, pos, entry) in enumerate(zip(rows, data["stations"], sections["sections"], strict=True)):
        item = {k: row[k] for k in fields}
        for side in ("left", "right"):
            for part in ("edge", "toe"):
                key = f"{side}_{part}"
                item[key+"_m"] = pos[key+"_m"]
                item[key+"_e_m"], item[key+"_n_m"] = pos[key] or (None, None)
        # 횡단 CAD 도곽은 한 줄로 이어진다. 미리보기에는 해당 장의 좌측 상단 기준 비율을 남긴다.
        x0, y0, x1, y1 = entry["bbox"]
        dx = (entry["sheet"]-1)*(width+design_sheets.PAGE_GAP)
        item["section_box"] = [(x0-dx)/width, 1-y1/height, (x1-dx)/width, 1-y0/height]
        item.update(section_page=f'sheet-{entry["sheet"]:03d}.png', plan_pages=[], profile_pages=[],
                    fingerprint=fingerprint([{k: v for k, v in row.items() if k not in skip},
                                             pos["left_toe_m"], pos["right_toe_m"]]),
                    interval_fingerprint=None)
        if "ledger" in row:
            from .mass_drawings import local_digest
            item.update(ledger=row["ledger"], fingerprint=local_digest(row),
                        direction=[row["right_e"], row["right_n"]], design=row["design"],
                        ground=row["ground"], events=row["events"])
            if row["ground"] != row["stripped"]:
                item["stripped"] = row["stripped"]
        if i and row["length_m"]:
            a, b = rows[i-1]["station_m"], row["station_m"]
            # 두 측점 사이에만 있는 종곡선도 비교한다.
            item["interval_fingerprint"] = fingerprint([data["segments"][i-1]["axis"],
                                                        profile.span_signature(a, b)])
            if "ledger" in row:
                item["interval_fingerprint"] = fingerprint([item["interval_fingerprint"], row["deduction"],
                                                            row["volume_m3"], row["converted_m3"]])
        result.append(item)
    return result


def _csv(folder, manifest):
    keys = dict(sheet_id="단면 번호", sheet_label="측점", station_m="누가거리(m)", face="전후 구분",
                axis_station_m="평면 측선(m)", e_m="중심 E(m)", n_m="중심 N(m)",
                ground_z_m="지반고(m)", design_z_m="계획고(m)", length_m="구간 거리(m)")
    for side, name in (("left", "좌측"), ("right", "우측")):
        for part, feature in (("edge", "포장 끝"), ("toe", "사면 끝")):
            for suffix, label in (("_m", "횡거리"), ("_e_m", "E"), ("_n_m", "N")):
                keys[f"{side}_{part}{suffix}"] = f"{name} {feature} {label}(m)"
    keys.update(cut_m2="절토(㎡)", fill_m2="성토(㎡)", cut_m3="구간 절토(㎥)", fill_m3="구간 성토(㎥)",
                plan_pages="평면도", profile_pages="종단면도", section_page="횡단면도", issue="검토 사항")

    def export(name, records, columns):
        def cell(value):
            return " / ".join(value) if isinstance(value, list) else design_sheets._cell(value)
        write_csv(folder/name, list(columns.values()),
                  ({v: cell(row[k]) for k, v in columns.items()} for row in records))

    export("stations.csv", manifest["stations"], keys)
    if "basis" in manifest:
        export("cumulative.csv", manifest["stations"],
               dict(sheet_id="단면 번호", sheet_label="측점", previous_cumulative_m3="이전 환산 누계(㎥)",
                    cumulative_m3="현재 환산 누계(㎥)", delta_cumulative_m3="환산 누계 증감(㎥)"))
    if manifest["previous_sha256"]:
        columns = dict(sheet_id="단면 번호", sheet_label="측점", status="구분", reason="변경 사유", pages="영향 도면")
        for key in ("design_z_m", "ground_z_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3"):
            for prefix, label in (("before_", "이전"), ("after_", "현재"), ("delta_", "증감")):
                columns[prefix+key] = label+" "+keys[key]
        export("changes.csv", manifest["changes"], columns)


def _finish(folder, manifest, previous, inputs):
    manifest["changes"] = road_drawing_changes.compare(previous, manifest, folder=folder) if previous else []
    manifest["status"] = "review" if manifest["issues"] else "calculated"
    _csv(folder, manifest)
    path = folder/"road_sheets.json"
    _save(path, manifest)
    if path.stat().st_size > 64*1024**2:
        raise ValueError("도서 기록이 64 MiB를 넘습니다. 범위를 나눠 주세요")
    hashes = [f"{sha256(p)}  {p.relative_to(folder).as_posix()}\n"
              for p in sorted(folder.rglob("*")) if p.is_file()]
    (folder/"road_sheets.sha256").write_text("".join(hashes), encoding="utf-8", newline="\n")
    _verify_inputs(inputs)
    return manifest


def road_input(source):
    if source.name.lower() != "history.json":
        from . import road_mass
        data = parse_json(source.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and data.get("schema_version") == road_mass.SCHEMA:
            from .mass_drawings import prepare
            return prepare(source, data)
    doc, state, record, revision = design_sheets._input(source)
    if doc.site:
        raise ValueError("도로 설계도서에는 도로 입력이 필요합니다. 단지 횡단은 design-sheets를 이용하세요")
    project = state.project
    line = doc.line
    if state.alignment != doc.initial.alignment:
        line = build_road_alignment(state.alignment["ips"], state.alignment["start_sta_m"])
    return doc, project, record, revision, line


def run(source: Path, output: Path, template: Path | None = None, previous: Path | None = None,
        section_template: Path | None = None, *, partial: bool = False):
    source, template, previous, section_template = (
        _file(Path(p)) if p is not None else None for p in (source, template, previous, section_template))
    inputs = {p: sha256(p) for p in (source, template, previous, section_template) if p is not None}
    if previous:
        digest = _file(previous.with_name("road_sheets.sha256"))
        inputs[digest] = sha256(digest)
    cfg, cross = load(template), sheet_template.load(section_template)
    if section_template is None:
        cross["company"] = cfg["company"]
    doc, project, record, revision, line = road_input(source)
    if "basis" in record:
        cross["layers"] = sheet_template.MASS_LAYERS | cross["layers"]
        sheet_template.validate(cross)
    gaps = []
    if any(row.get("terrain_span", {}).get("blocked") for row in record["sections"]):
        if not partial:
            raise ValueError("측선 사이 지형 결측 검토 전 도서 발행을 보류합니다. 산정한 구간만 보려면 --partial을 지정하세요")
    if "basis" not in record and record["cut_m3"] is None:
        from .partial_quantity import NOTICE, summary
        part = summary(record["sections"])
        gaps = part["gaps"]
        record = dict(record, partial=part, terrain_review=dict(record.get("terrain_review") or {},
                                                                partial_notice=NOTICE))
    identity = {k: project[k] for k in ("name", "alignment_id", "horizontal_crs", "vertical_datum")}

    def build(folder):
        (folder/"sections").mkdir()
        sections = design_sheets.write(folder/"sections", doc, project, record, revision, cross, inputs[source])
        rows = _rows(record, sections)
        data = geometry(rows, line, project["templates"])
        from .terrain_link import notice
        road_plan_world.write(folder/"plan_world.dxf", data, notice(record.get("terrain_review")))
        issues = [*(f"빠진 구간 {g['start_label']} ~ {g['end_label']} {g['length_m']:.3f} m · {g['reason']}"
                    for g in gaps), *sections["issues"], *data["issues"]]
        manifest = dict(format="KPG-road-drawings/1", version=__version__, revision=revision,
                        terrain_review=record.get("terrain_review"),
                        **identity, project_id=fingerprint(identity), source_sha256=inputs[source],
                        input_sha256=sections["input_sha256"], previous_sha256=inputs.get(previous),
                        layout_sha256=fingerprint([cfg, cross]), issues=issues,
                        cut_m3=record["cut_m3"], fill_m3=record["fill_m3"],
                        section_pages=[f"sheet-{i+1:03d}.png" for i in range(sections["pages"])],
                        stations=_stations(rows, data, sections, road_profile_sheets.Signature(project)))
        _save(folder/"template.json", cfg)
        plans = road_plan_sheets.build(rows, data, cfg, issues)
        profiles = road_profile_sheets.build(rows, project, line, cfg, issues)
        publish(folder, plans, profiles, cfg, manifest)
        if "basis" in record:
            from .road_mass_book import write
            from .road_mass import snapshot
            snapshot(project, source.parent, folder/"input", doc.tracked)
            manifest.update(basis=record["basis"], section_id=sections["id"], section_style=cross,
                            snapshot_sha256=sha256(folder/"input/project.json"))
            record["project_sha256"] = inputs[source]
            for station in manifest["stations"]:
                station.update(cumulative_m3=station["ledger"]["cumulative_m3"],
                               previous_cumulative_m3=None, delta_cumulative_m3=None)
            write(folder/"earthwork.xlsx", record, manifest)
        _verify_inputs(doc.tracked)
        return _finish(folder, manifest, previous, inputs)

    return _publish(output, "design-drawings", build)


def command(args):
    folder, data = run(args.project, args.output, args.template, args.previous, args.section_template,
                       partial=args.partial)
    print(f'도로 설계도서 {len(data["stations"])}단면  평면 {len(data["plan_pages"])}장  '
          f'종단 {len(data["profile_pages"])}장  횡단 {len(data["section_pages"])}장')
    from .terrain_link import notice
    if warning := notice(data.get("terrain_review")):
        print(warning)
    print(f'검토 사항 {len(data["issues"])}건   {folder}')
    if args.previous:
        print(f'이전 판과 다른 측점 {len(data["changes"])}건')
    return 3 if data["issues"] else 0
