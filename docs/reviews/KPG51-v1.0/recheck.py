"""0.50.0(cacf82d) 검토용 합성 반례. 지적한 현상을 재현하며 제품 인수시험과 구별한다."""
import csv
import json
from math import hypot, isclose
from pathlib import Path
from shutil import copyfile, copytree
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from kpg import __version__, design_ground, design_road, tin, trial_compare, trial_protocol, trial_register
from kpg.design_audit_io import COLUMNS
from kpg.gcp_writer import verify_gcp
from kpg.report import write_csv
from kpg.terrain_select import select

EXAMPLE = ROOT / "examples/design"


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def points(root):
    design = read(EXAMPLE / "site.json")
    spec = read(EXAMPLE / "ground.json")
    opts = read(EXAMPLE / "trial_registry.json")
    opts["horizontal_crs"] = design["horizontal_crs"] = spec["survey"]["horizontal_crs"] = "EPSG:5187"
    mesh = root / "mesh"
    mesh.mkdir()
    tin.build(EXAMPLE / "site_points.csv", mesh, datum=design["vertical_datum"], max_edge=15, max_slope=70)
    design["terrain"] = select(mesh, "pre_demo", "합성", "검토용 평면 위치 대조")
    save(root / "site.json", design)
    spec["patches"] = []
    with (EXAMPLE / "ground_survey.csv").open(encoding="utf-8-sig") as src:
        rows = [dict(r, observation_id="O-" + r["id"]) for r in csv.DictReader(src) if r["role"] != "patch"]
    assert [r["id"] for r in rows if r["role"] == "gcp"] == ["G01"]
    csv_file = root / "ground_survey.csv"

    def start(tag, tol=.02):
        db = root / (tag + ".db")
        trial_register.initialize(db, dict(opts, horizontal_m=tol, height_m=tol))
        with trial_register.transaction(db) as book:
            return db, book.bundle("공개 합성")["stream"]

    def run(pair, folder, data, radius=None):
        spec["observation_history"] = dict(path=folder, initialize=not (root / folder).exists())
        spec["policy"].pop("gcp_radius_m", None)
        if radius:
            spec["policy"]["gcp_radius_m"] = radius
        write_csv(csv_file, list(data[0]), data)
        path = save(root / "ground.json", spec)
        folder, report = design_ground.run(path, root, registry=pair[0], bundle=pair[1])
        with (folder / "influence.csv").open(encoding="utf-8-sig") as stream:
            detail = {r["id"]: r for r in csv.DictReader(stream)}
        paved = next(s for s in report["influence"] if s["surface"] == "포장")
        assert report["independence"] == "독립 검증 후보"
        return report, detail, paved

    def extra(name, e, n, role):
        return dict(rows[0], id=name, observation_id="OBS-"+name, role=role, e_m=e, n_m=n, z_m="50.031")

    # 형식만 재현한 외부 사진측량 목록이다. 실제 ODX나 PIX4Dmatic 처리를 수행하지 않는다.
    gcp = root / "gcp_list.txt"
    gcp.write_text("EPSG:5187\n17.000 7.000 50.031 12 20 a.jpg P7\n"
                   "17.000 7.000 50.031 33 42 b.jpg P7\n"
                   "33.000 -5.000 50.024 56 65 a.jpg CHK-C04\n", encoding="utf-8")
    verify_gcp(gcp, "EPSG:5187", [("a.jpg", "P7"), ("b.jpg", "P7"), ("a.jpg", "CHK-C04")],
               {"a.jpg", "b.jpg"})
    no_gcp = [dict(r, role="ground") if r["role"] == "gcp" else r for r in rows]
    incoming = extra("NEW", "17", "7", "check")
    trial = start("photo")
    _, _, before = run(trial, "local", no_gcp)
    report, detail, after = run(trial, "local", [*no_gcp, incoming])
    assert [before["independent_outside"], after["independent_outside"]] == [3, 4]
    assert detail["NEW"]["influence"] == "밖" and detail["NEW"]["nearest_gcp_m"] == ""
    print("50-1G  사진측량 표적을 새 ID로 입력 / 보완 영향권 밖 포장 후보 3 -> 4, 최근접 기준점 거리 공란")
    _, _, near = run(start("radius"), "ring", rows, 40)
    assert near["gcp_stats"]["valid"] == near["independent_outside"] == 3
    print("50-5D  반경 40 m 안 포장 3점 / 보완 영향권 밖 후보 3점에 모두 포함")
    for index, (tol, n, rounded) in enumerate([(.001, "7", "7"), (.005, "7.006", "7.01")]):
        tag = f"digits{index}"
        db = start(tag, tol)
        run(db, tag, [*rows, extra("OLD", "17.006", n, "gcp")])
        _, _, summary = run(db, tag, [*rows, extra("RENAMED", "17.01", rounded, "check")])
        assert summary["independent_outside"] == 4
        distance = hypot(.004, float(n)-float(rounded))
        print(f"50-1F  평면차 {1000*distance:.6f} mm / 허용 {tol*1000:g} mm, 이름을 바꾼 검사점 접수")
    # 대장의 전체 순번과 묶음 안 관측 순번은 다르다. 두 시점 모두 임시 사본으로만 시험한다.
    current = start("primary")
    for _ in range(3):
        run(current, "original", rows)
    backup = copyfile(current[0], root / "backup.db"), current[1]
    copytree(root / "original", root / "backup")
    copytree(root / "original", root / "branch")
    x = run(current, "original", [*rows, extra("G07", "17", "7", "gcp")])[0]
    y_data = [*rows, extra("G07", "17", "7", "check")]
    try:
        run(current, "branch", y_data)
    except ValueError as exc:
        assert "분기" in str(exc)
    else:
        raise AssertionError("최신 대장에서 분기 사본도 접수됨")
    y = run(backup, "backup", y_data)[0]
    assert x["receipt"]["sequence"] == y["receipt"]["sequence"] == 4
    assert x["receipt"]["registry"] == y["receipt"]["registry"]
    with trial_register.transaction(current[0]) as a, trial_register.transaction(backup[0]) as b:
        assert len(a.events) == len(b.events) == 6 and a.head != b.head
        assert a.events[-1]["parent"] == b.events[-1]["parent"]
    print("51-1D  최신 대장 Y4 거부 / 이전 백업 Y4 접수 / 전체 순번 6 동일, 마지막 지문 다름")


def delivery(root):
    import ezdxf
    from kpg.report import sha256
    from kpg.trial_handoff import handoff

    drawing = ezdxf.new("R2010", units=ezdxf.units.M)
    line = drawing.modelspace().add_line((0, 0), (10, 0))
    drawing.layers.new("PLAN_ANSWER").freeze()
    drawing.modelspace().add_line((0, 2), (10, 2), dxfattribs={"layer": "PLAN_ANSWER"})
    drawing.layout().add_text("ANSWER")
    src = root / "drawing.dxf"
    drawing.saveas(src)
    mapping = save(root / "rules.json", dict(source_sha256=sha256(src), reviewer="합성 검토자",
                                            operator="합성 입력자", existing=[line.dxf.handle], exclude={}))
    folder, report = handoff(src, mapping, root)
    assert report["ready"] and report["approved"] == 1
    names = sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file())
    assert names == ["holder.json", "input/existing.dxf"]
    assert any(item["layer"] == "PLAN_ANSWER" for item in read(folder / "holder.json")["removed"])
    assert b"ANSWER" not in (folder / "input/existing.dxf").read_bytes()
    print("51-2A  상위 폴더 파일 2개 / 전달용 하위 폴더 1개, 제외 레이어명은 holder.json에 남음")


def road(root):
    project = read(EXAMPLE / "trial_road.json")
    copyfile(EXAMPLE / "trial_points.csv", root / "trial_points.csv")
    alignment = read(EXAMPLE / "trial_alignment.json")
    alignment["ips"] = [dict(e_m=s, n_m=0) for s in (0, 100)]
    save(root / "trial_alignment.json", alignment)
    side = dict(width_m=3, slope_pct=0)
    template = dict(left=side, right=side, pavement_m=.3, removal=dict(left_m=1.5, right_m=1.5, depth_m=.105))
    project.update(profile=[dict(station_m=s, elevation_m=30) for s in (0, 100)],
                   work_items={}, template="합성", templates={"합성": template})
    path = save(root / "road.json", project)
    folder, result = design_road.run(path, root)
    assert len(result["sections"]) == 11 and isclose(result["work_item_totals"]["removal_m3"], 31.5)
    line = project["alignment_id"]
    scope, refs, sections = [], [], []
    for s in range(0, 101, 10):
        length = 10 if s else None
        scope.append(dict(station_m=s, face="single", extent=length))
        sections.append(dict(line=line, station_m=s, face="single", e_m=s, n_m=0, right_e=0, right_n=-1,
                             ground=[[-3, 30], [3, 30]], design=[[-3, 29.7], [3, 29.7]],
                             stripped=[[-3, 30], [-1.5, 30], [-1.5, 29.9], [1.5, 29.9], [1.5, 30], [3, 30]]))
        for item, area in (("cut", 1.5), ("fill", 0), ("removal", .3)):
            refs.append(dict(alignment_id=line, station_m=s, face="single", item=item, scope="same",
                             area_m2=area, length_m=length, volume_m3=area*length if length else None,
                             source_cell=f"합성 {item} {s}"))
    save(root / "sections.json", dict(horizontal_crs=project["horizontal_crs"], length_unit="m",
                                      vertical_datum=project["vertical_datum"], sections=sections))
    rule = dict(volume_rate=.95, max_abs_m3=.2)
    plan = dict(read(EXAMPLE / "trial_protocol.json"), kind="road", design="road.json", field_id="합성 직선",
                reference="quantities.csv", sections="sections.json", scope={line: scope},
                section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01),
                limits=dict(extent_rate=.95, cut=rule, fill=rule))
    db = root / "road.db"
    trial_register.initialize(db, read(EXAMPLE / "trial_registry.json"))
    for present in (True, False):
        plan["reference"] = f"reference-{int(present)}.csv"
        write_csv(root / plan["reference"], COLUMNS, [r for r in refs if present or r["item"] != "removal"])
        key = trial_protocol.freeze(db, save(root / f"protocol-{int(present)}.json", plan))["stream"]
        trial_protocol.submit(db, key, folder)
        out, trial = trial_protocol.unseal(db, key, root)
        audit = read(next(out.glob("design-audit-*/audit.json")))
        measured = [r for r in audit["rows"] if r["item"] == "removal" and "delta_volume_m3" in r]
        assert len(measured) == (10 if present else 0)
        if present:
            assert isclose(sum(r["delta_volume_m3"] for r in measured), 1.5)
        cut, fill = trial["summaries"]
        assert cut["status"] == fill["status"] == "수치 충족"
        assert isclose(cut["kpg_m3"], 148.5) and isclose(cut["max_m3"], .15)
        assert not any(r["holds"] for r in trial["sections"])
        assert trial["classification"] == "합성" and not trial["field_approved"]
        print("51-3D  철거 원표", "있음" if present else "없음", "/ 하위 검산 철거", len(measured),
              "구간 / 횡단 11개 보류 0 / 요약 절토·성토만 수치 충족 / 현장 승인 전")
    print("51-3D  철거 30 -> 31.5 m3 (+5%), 절토 150 -> 148.5 m3, 구간별 절대차 0.15 m3")
    from kpg.trial_sections import compare
    single_ref = dict(read(root / "sections.json"), sections=sections[:1])
    for z, blocked in ((29.89, False), (29.889, True)):
        row = dict(result["sections"][0], stripped=[[-3, 30], [-1.5, 30], [-1.5, z],
                                                   [1.5, z], [1.5, 30], [3, 30]])
        check = compare(dict(result, sections=[row]), single_ref, plan["section_limits"])[0]
        assert bool(check["holds"]) == blocked
    print("51-3D  저면과 단차 허용 10 mm / 단면 검사에서 차이 10 mm 허용, 11 mm 보류")
    # 구간 절대차만 보는 짧은 구간 반례
    plan["scope"] = {line: [scope[0], dict(station_m=1.3, face="single", extent=1.3)]}
    plan["limits"]["cut"]["max_abs_m3"] = 5
    row = dict(alignment_id=line, station_m=1.3, face="single", item="cut", reference_volume_m3=.5,
               kpg_volume_m3=2., delta_volume_m3=1.5)
    item = trial_compare.score(plan, [row])[0][0]
    assert item["status"] == "수치 충족" and item["absolute_m3"] == 1.5
    print("51-3E  구간 1.3 m / 0.5 -> 2 m3 (+300%), 절대차 1.5 m3 / 허용 5 m3에서 절토 수치 충족")


if __name__ == "__main__":
    if __version__ != "0.50.0":
        raise SystemExit("0.50.0 검토용입니다. 기준판 코드에서 실행하세요.")
    with TemporaryDirectory() as directory:
        points(Path(directory))
        delivery(Path(directory))
        road(Path(directory))
