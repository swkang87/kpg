"""한글 경로에 푼 실행판과 같은 커밋의 소스에서 합성 야장, 도로와 단지를 계산한다."""
from collections import Counter
from copy import deepcopy
import csv
from hashlib import sha256
from importlib.resources import files
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys


PROJECT = "examples/design/design.json"
PAIR_PROJECT = "examples/design/design-v2.json"
ROAD_PROJECT = "examples/design/road.json"
ROAD_DETAIL = "examples/design/road_detail.json"
ROAD_EDIT = "examples/design/road_edit.json"
SITE_PROJECT = "examples/design/site.json"
LEDGER_PROJECTS = ("examples/design/ledger.json", "examples/design/ledger_next.json")
LEDGER_SHEETS = ("총괄표", "토적표", "터파기 및 되메우기", "토공유동표", "철거 수량표", "검산표", "설계조건")
TRIAL_PROJECTS = ("examples/design/trial_road.json", "examples/design/trial_site.json")


def check_assets(repo, root):
    """격리된 프로세스가 실제로 압축에서 푼 모듈과 기준표, 서식을 읽는지 확인한다."""
    for name in ("kpg", "designcore"):
        if Path(files(name)).resolve() != root / "runtime" / name:
            raise RuntimeError(f"실행판 밖에서 모듈을 불러왔습니다. {name}")
    design = files("designcore")
    for name in ("schema/design-v1.schema.json", "schema/design-v2.schema.json", "schema/preflight-v1.schema.json",
                 "resources/rules.json", "resources/workbook.json", "resources/ledger.json",
                 "resources/section_sheet.json", "resources/road_sheets.json"):
        data = design.joinpath(name).read_bytes()
        if not json.loads(data) or data != (repo / "designcore" / name).read_bytes():
            raise RuntimeError(f"설계 자료가 비었거나 원본과 다릅니다. {name}")
    for name in (PROJECT, "examples/design/fieldbook.csv", PAIR_PROJECT, "examples/design/alignment.json",
                 ROAD_PROJECT, "examples/design/road_alignment.json", "examples/design/road_points.csv", ROAD_DETAIL,
                 ROAD_EDIT, "examples/design/road_edit_alignment.json", "examples/design/road_edit_points.csv",
                 SITE_PROJECT, "examples/design/site_points.csv", *LEDGER_PROJECTS,
                 *TRIAL_PROJECTS, "examples/design/trial_alignment.json", "examples/design/trial_points.csv",
                 "examples/design/trial_registry.json", "examples/design/trial_protocol.json",
                 "examples/design/trial_reference.csv", "examples/design/trial_time.json",
                 "examples/design/pipe.json", "examples/design/coverage.json", "examples/design/coverage_points.csv",
                 "examples/design/reconcile.json", "examples/design/audit_road.csv", "examples/design/ground.json", "examples/design/ground_survey.csv"):
        if (root / name).read_bytes() != (repo / name).read_bytes():
            raise RuntimeError(f"합성 설계 입력이 원본과 다릅니다. {name}")


def calculation(folder):
    """한 판의 계산 결과와 수식이 포함된 통합 문서를 확인한다."""
    from openpyxl import load_workbook

    record = json.loads((folder / "result.json").read_bytes())
    if not isinstance(record, dict) or not record.get("rows") or record.get("quantity_complete") is not True:
        raise RuntimeError("설계 계산 결과가 비었거나 수량이 미산정되었습니다.")
    book = load_workbook(folder / "earthwork.xlsx", read_only=True)
    try:
        formulas = {(sheet.title, cell.coordinate): cell.value
                    for sheet in book for row in sheet for cell in row if cell.data_type == "f"}
    finally:
        book.close()
    if not formulas:
        raise RuntimeError("토적표에 계산 수식이 없습니다.")
    return record, formulas


def road_result(folder):
    """합성 도로의 측점, 재계산 자료, 실제로 읽을 수 있는 도면을 대조한다."""
    import ezdxf
    from PIL import Image

    record, formulas = calculation(folder)
    road = json.loads((folder / "road.json").read_bytes())
    table = json.loads((folder / "table.json").read_bytes())
    project = json.loads((folder / "design.json").read_bytes())
    sections = road.get("sections", [])
    if (road.get("format") != "KPG-road-result/1" or table.get("format") != "KPG-earthwork-table/1"
            or not project.get("sources") or len(sections) < 2 or len(sections) != len(record["rows"])
            or len(sections) != len(table["rows"])):
        raise RuntimeError("도로 설계 자료의 형식 또는 측점 수가 다릅니다.")
    for section, row, entry in zip(sections, record["rows"], table["rows"], strict=True):
        if (section.get("issue") or any(section[key] != row["section"][key]
                                        for key in ("station_id", "station_m", "face"))
                or any(entry[key] != value for key, value in row.items())
                or any(not math.isclose(section[key], row[key], abs_tol=1e-8) for key in ("cut_m2", "fill_m2"))):
            raise RuntimeError("도로 단면과 토적표의 측점 또는 수량이 다릅니다.")
        for key in ("ground", "stripped", "surface", "design"):
            line = section[key]
            if len(line) < 2 or not all(len(p) == 2 and all(map(math.isfinite, p)) for p in line):
                raise RuntimeError(f"도로 횡단선이 비었거나 좌표가 올바르지 않습니다. {key}")
        if not all(math.isfinite(section[key]) for key in ("station_m", "ground_z_m", "design_z_m")):
            raise RuntimeError("도로 측점의 거리 또는 표고가 올바르지 않습니다.")
    with (folder / "profile.csv").open(encoding="utf-8-sig", newline="") as stream:
        profile = list(csv.reader(stream))
    with (folder / "fieldbook.csv").open(encoding="utf-8-sig", newline="") as stream:
        fieldbook = list(csv.reader(stream))
    if len(profile) != len(sections) + 1 or len(fieldbook) < 2:
        raise RuntimeError("도로 종단표 또는 재계산용 야장이 누락되었습니다.")
    with Image.open(folder / "road.png") as image:
        if image.format != "PNG" or all(lo == hi for lo, hi in image.convert("RGB").getextrema()):
            raise RuntimeError("도로 미리보기가 비어 있습니다.")
        size = image.size
    drawing = ezdxf.readfile(folder / "road.dxf")
    entities = Counter((entity.dxftype(), entity.dxf.layer) for entity in drawing.modelspace())
    cross_layers = ("횡단_지반", "횡단_기존철거", "횡단_포장", "횡단_토공")
    if (drawing.audit().has_errors
            or any(not entities["LWPOLYLINE", layer] for layer in ("종단_지반", "종단_계획"))
            or any(entities["LWPOLYLINE", layer] != len(sections) for layer in cross_layers)):
        raise RuntimeError("도로 DXF의 종단선 또는 측점별 횡단선을 확인하세요.")
    return record, formulas, road, table, project, profile, fieldbook, size, entities


def road_detail_result(folder):
    """공종별 수량이 있는 상세 도로 예제를 별도 폴더에서 확인한다."""
    road = json.loads((folder / "road.json").read_bytes())
    if road.get("quantity_complete") is not True:
        raise RuntimeError("상세 도로 예제에 미산정 수량이 있습니다.")
    with (folder / "work_items.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    if len(rows) < 2 or not rows[0] or not any(any(row) for row in rows[1:]):
        raise RuntimeError("상세 도로 예제의 공종별 수량표가 비었습니다.")
    return rows


def site_result(folder):
    """단지 집계와 단면 수를 대조하고 평면·단면 레이어를 다시 읽는다."""
    import ezdxf

    site = json.loads((folder / "site.json").read_bytes())
    if (site.get("format") != "KPG-site-result/1" or site.get("quantity_complete") is not True
            or not site.get("summaries") or not site.get("rows") or any(r.get("issue") for r in site["rows"])):
        raise RuntimeError("단지 결과가 비었거나 수량이 미산정되었습니다.")
    for field in ("cut_m3", "fill_m3"):
        total = math.fsum(block[field] for block in site["summaries"])
        if not math.isclose(total, site[field], abs_tol=1e-8):
            raise RuntimeError("단지 블록별 수량과 전체 합계가 다릅니다.")
    tables = []
    for filename, key, fields in (("site_blocks.csv", "summaries", {"area_m2"}),
                                  ("site_sections.csv", "rows", {"station_m", "cut_m2", "fill_m2"})):
        with (folder / filename).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        required = fields | {"block_id", "cut_m3", "fill_m3"}
        if len(rows) != len(site[key]) + 1 or not required.issubset(rows[0]):
            raise RuntimeError(f"단지 수량표의 행 수 또는 제목을 확인하세요. {filename}")
        for row, entry in zip(rows[1:], site[key], strict=True):
            if row != ["" if entry[k] is None else str(entry[k]) for k in rows[0]]:
                raise RuntimeError(f"단지 결과와 수량표의 값이 다릅니다. {filename}")
        tables.append(rows)
    drawing = ezdxf.readfile(folder / "site.dxf")
    entities = Counter((e.dxftype(), e.dxf.layer) for e in drawing.modelspace())
    if (drawing.audit().has_errors or entities["LINE", "SITE_AXIS"] != 1
            or entities["LWPOLYLINE", "SITE_BLOCK"] != len(site["summaries"])
            or any(entities["LWPOLYLINE", layer] != len(site["rows"]) for layer in ("SITE_GROUND", "SITE_DESIGN"))):
        raise RuntimeError("단지 DXF의 평면과 횡단 레이어를 확인하세요.")
    return site, tables, entities


def result(parent, command, *, detail=False):
    folders = list(parent.glob(f"{command}-*"))
    if len(folders) != 1 or not folders[0].is_dir():
        raise RuntimeError(f"{command} 설계 작업 결과 폴더 수가 다릅니다.")
    folder = folders[0]
    if command == "design-run":
        return calculation(folder)
    if command == "design-road":
        return road_detail_result(folder) if detail else road_result(folder)
    if command == "design-site":
        return site_result(folder)

    reproduction = calculation(folder / "reproduction")
    improvement = calculation(folder / "improvement")
    before, after = reproduction[0], improvement[0]
    digest = before.get("input_sha256")
    if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or digest != after.get("input_sha256")):
        raise RuntimeError("재현판과 개선판의 입력 지문이 없거나 다릅니다.")
    revisions = [record.get("project", {}).get("revision") for record in (before, after)]
    if not all(isinstance(value, str) and value.strip() for value in revisions) or revisions[0] == revisions[1]:
        raise RuntimeError("재현판과 개선판의 판번호가 없거나 같습니다.")
    comparison = json.loads((folder / "comparison.json").read_bytes())
    if not isinstance(comparison, dict) or not comparison.get("rows") or comparison.get("quantity_complete") is not True:
        raise RuntimeError("설계 비교 결과가 비었거나 수량이 미산정되었습니다.")
    if (comparison.get("input_sha256") != digest or
            [comparison.get("before_revision"), comparison.get("after_revision")] != revisions):
        raise RuntimeError("설계 비교표의 입력 지문 또는 판번호가 각 판의 결과와 다릅니다.")
    return reproduction, improvement, comparison


def _ledger_result(folder, project, previous):
    """합성 수량, 두 판을 잇는 실제 결과 파일 지문과 시트별 셀 내용을 확인한다."""
    report = json.loads((folder / "ledger.json").read_bytes())
    revision, cut = ("R01", 248.5) if previous is None else ("R02", 244.5)
    if (report["format"] != "KPG-ledger-result/1" or report["status"] != "calculated"
            or report["project"]["revision"] != revision or not report["rows"]
            or report["input_sha256"] != sha256(project.read_bytes()).hexdigest()
            or not math.isclose(report["totals"]["cut_m3"], cut)
            or not math.isclose(report["totals"]["fill_m3"], 132.0)):
        raise RuntimeError(f"design-ledger {revision} 합성 수량 또는 입력 지문이 다릅니다.")
    sheets = LEDGER_SHEETS
    if previous is None:
        if report["previous_sha256"] is not None or report["changes"] is not None:
            raise RuntimeError("design-ledger 최초판에 이전 결과가 연결됐습니다.")
    else:
        if (report["previous_sha256"] != sha256(previous.read_bytes()).hexdigest()
                or not report["changes"] or not report["changes"]["rows"]
                or not math.isclose(report["changes"]["totals"]["cut_m3"], -4.0)):
            raise RuntimeError("design-ledger 이전 결과 지문 또는 변경 수량이 다릅니다.")
        sheets += ("변경 비교",)
    return report, _ledger_sheets(folder, sheets)


def _ledger_sheets(folder, sheets):
    from openpyxl import load_workbook

    book = load_workbook(folder / "ledger.xlsx", read_only=True)
    contents = {}
    try:
        for title in sheets:
            if title not in book.sheetnames:
                raise RuntimeError(f"design-ledger 필수 시트가 없습니다. {title}")
            cells = {cell.coordinate: (cell.data_type, cell.value)
                     for row in book[title] for cell in row if cell.value is not None}
            if not cells or any(kind == "e" for kind, _ in cells.values()):
                raise RuntimeError(f"design-ledger 시트가 비었거나 오류 셀이 있습니다. {title}")
            contents[title] = cells
    finally:
        book.close()
    return contents


def _ledger_pair(root, work, python, flag, env):
    results, previous = [], None
    for project in LEDGER_PROJECTS:
        output = work / Path(project).stem
        args = [python, flag, "-B", "-X", "utf8", "-m", "kpg", "design-ledger",
                "--project", project, "--output", output]
        if previous is not None:
            args.extend(["--previous", previous])
        subprocess.run(args, cwd=root, env=env, check=True)
        folders = list(output.glob("design-ledger-*"))
        if len(folders) != 1 or not folders[0].is_dir():
            raise RuntimeError("design-ledger 결과 폴더 수가 다릅니다.")
        results.append(_ledger_result(folders[0], root / project, previous))
        previous = folders[0] / "ledger.json"
    return results


def _environments(repo, root):
    # 저장소 모듈을 우선하고 같은 wheel과 sitecustomize의 Windows DLL 검색 설정을 쓴다.
    runtime = root / "runtime"
    paths = os.pathsep.join(map(str, (repo, runtime / "packages", runtime)))
    source_env = dict(os.environ, PYTHONPATH=paths)
    packaged_env = os.environ.copy()
    packaged_env.pop("PYTHONPATH", None)
    return source_env, packaged_env


def source_interpreter(python, root, work):
    """인쇄 작업자가 PYTHONPATH를 제거해도 검사용 wheel과 DLL 경로를 찾게 한다."""
    venv = work / "source-venv"
    subprocess.run([python, "-I", "-m", "venv", "--without-pip", venv], check=True)
    if os.name == "nt":
        exe, lib = venv / "Scripts/python.exe", venv / "Lib"
    else:
        exe, lib = venv / "bin/python", venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    site = lib / "site-packages"
    # 저장소는 -m 작업 디렉터리로 우선한다. 상대경로로 한글 상위 폴더의 코드페이지 영향을 피한다.
    runtime = root / "runtime"
    paths = [os.path.relpath(p, site) for p in (runtime / "packages", runtime)]
    (site / "kpg-smoke.pth").write_text("\n".join(paths) + "\n", encoding="utf-8")
    return exe


def compare_release(repo, root, work, source_python, portable_python):
    source_env, packaged_env = _environments(repo, root)
    args = ["-B", "-X", "utf8", "-m", "kpg", "design-trial", "check-release", "--output"]
    dev = work/"개발판 검산"
    subprocess.run([source_python, "-s", *args, dev], cwd=repo, env=source_env, check=True)
    evidence, = dev.glob("*/verification.json")
    packaged = work/"압축판 검산"
    subprocess.run([portable_python, "-I", *args, packaged, "--against", evidence], cwd=root,
                   env=packaged_env, check=True)
    checked, = packaged.glob("*/verification.json")
    report = json.loads(checked.read_bytes())
    if (report["platform"] != "Windows" or not report["packaged"] or not report["compared"]
            or not report["warnings_verified"] or len(report["outputs"]) != 14):
        raise RuntimeError("한글 경로 실행판 재계산·경고 대조 불일치")
    print("51-4A Windows 한글 경로, 합성 단지와 지형, 구판 경고 14개 대조 완료", flush=True)


def compare(repo, root, work, source_python, portable_python):
    source_env, packaged_env = _environments(repo, root)
    for command, project in (("design-run", PROJECT), ("design-pair", PAIR_PROJECT),
                             ("design-road", ROAD_PROJECT), ("design-road", ROAD_DETAIL),
                             ("design-road", ROAD_EDIT), ("design-site", SITE_PROJECT)):
        args = ["-B", "-X", "utf8", "-m", "kpg", command, "--project", project, "--output"]
        detail = project == ROAD_DETAIL
        label = {ROAD_DETAIL: "design-road-detail", ROAD_EDIT: "design-road-edit"}.get(project, command)
        reference, actual = work / f"소스 설계 결과 {label}", work / f"실행판 설계 결과 {label}"
        subprocess.run([source_python, "-s", *args, reference], cwd=repo, env=source_env, check=True)
        subprocess.run([portable_python, "-I", *args, actual], cwd=root, env=packaged_env, check=True)
        subject = {ROAD_DETAIL: "상세 도로 공종별 수량표", ROAD_EDIT: "편집용 도로 예제와 토적표 수식",
                   SITE_PROJECT: "단지 수량표와 도면"}.get(project, "합성 설계 결과 및 토적표 수식")
        if result(reference, command, detail=detail) != result(actual, command, detail=detail):
            raise RuntimeError(f"{command} 소스와 실행판의 {subject} 대조 결과가 다릅니다.")
        print(f"{command} 소스와 실행판의 {subject} 일치")
    source = _ledger_pair(repo, work / "소스 수량표", source_python, "-s", source_env)
    packaged = _ledger_pair(root, work / "실행판 수량표", portable_python, "-I", packaged_env)
    if source != packaged:
        raise RuntimeError("design-ledger 소스와 실행판의 수량표 또는 변경 비교가 다릅니다.")
    print("design-ledger 소스와 실행판의 최초판 및 변경판 수량표 일치")


def _trial_totals(actual, expected, label):
    for key, value in zip(("cut_m3", "fill_m3"), expected, strict=True):
        if actual.get(key) is None or not math.isclose(actual[key], value, rel_tol=1e-11, abs_tol=1e-8):
            raise RuntimeError(f"편집 예제 {label} 수량이 다릅니다. {key}")


def _trial_ledger(output, before, after):
    ledger = json.loads((output / "ledger.json").read_bytes())
    if (ledger["format"] != "KPG-ledger-result/1" or ledger["status"] != "review"
            or not ledger["issues"] or not ledger["changes"]):
        raise RuntimeError("편집 예제의 토적표 검토 상태 또는 비교 결과가 다릅니다.")
    for key, name in (("input_sha256", "ledger_project.json"), ("previous_sha256", "ledger_previous.json")):
        if ledger[key] != sha256((output / name).read_bytes()).hexdigest():
            raise RuntimeError(f"편집 예제의 토적표 지문이 다릅니다. {name}")
    _trial_totals(ledger["totals"], after, "토적표")
    _trial_totals(ledger["changes"]["totals"], [b-a for a, b in zip(before, after, strict=True)], "증감")
    _ledger_sheets(output, (*LEDGER_SHEETS, "변경 비교"))


def check_editor_trials(root, work):
    """압축에서 푼 모듈만 사용해 합성 도로와 단지의 높이를 바꾸고 이력으로 복원한다."""
    from kpg.design_document import Document, rows_of
    from kpg.design_history import restore_history

    for project in TRIAL_PROJECTS:
        source = root / project
        doc = Document(source)
        state = deepcopy(doc.initial)
        if doc.site != project.endswith("trial_site.json"):
            raise RuntimeError(f"편집 예제의 설계 종류가 다릅니다. {project}")
        if doc.site:
            state.project["blocks"][0]["elevation_m"] += 0.5
            count, before, after = 12, (870, 750), (422.5, 750)
        else:
            state.project["profile"][1]["elevation_m"] += 0.25
            count, before, after = 11, (199, 247.5), (159.75, 319.5625)
        preview = doc.preview(state)
        if any(not record["quantity_complete"] or len(rows_of(record)) != count
               for record in (doc.baseline, preview)):
            raise RuntimeError(f"편집 예제 단면 수 또는 미산정 구간을 확인하세요. {project}")
        _trial_totals(doc.baseline, before, "원판")
        _trial_totals(preview, after, "미리보기")
        note = "계획고 변경 실습"
        folder, saved = doc.save(state, work / "실행판 편집 검사", note=note)
        _trial_ledger(folder / "output", before, after)
        restored, edited, record, _, report = restore_history(folder / "history.json")
        if (restored.initial.project["revision"] != doc.initial.project["revision"]
                or restored.original_source_sha256 != sha256(source.read_bytes()).hexdigest()
                or restored.history_entries[-1]["revision"] != saved["revision"]
                or report["note"] != note or report["ledger"]["path"] != "output/ledger.xlsx"
                or report["revision"] != saved["revision"] or record != restored.preview(edited)
                or rows_of(record) != rows_of(preview)):
            raise RuntimeError(f"편집 예제 원판 또는 이력 복원 결과가 다릅니다. {project}")
        _trial_totals(record, after, "이력 복원")
        print(f"{project} 편집, 토적표와 이력 복원 확인")


def _trial_prints(folder, stem, previews):
    from PIL import Image

    pdf = (folder / f"{stem}.pdf").read_bytes()
    if not previews or not pdf.startswith(b"%PDF-") or not pdf.rstrip().endswith(b"%%EOF"):
        raise RuntimeError(f"실행판 {stem} 도면의 미리보기 또는 PDF가 불완전합니다.")
    for name in previews:
        with Image.open(folder / name, formats=["PNG"]) as image:
            image.verify()


def check_section_sheets(root, work):
    """실행판의 기본 서식과 도로 예제로 도면을 만들고 DXF에서 읽은 면적을 다시 적산한다."""
    from kpg.design_sheets import check, run

    folder, _ = run(root / TRIAL_PROJECTS[0], work / "실행판 횡단 작도")
    manifest = folder / "sheets.json"
    sheets = json.loads(manifest.read_bytes())
    template = json.loads((folder / "template.json").read_bytes())
    if (sheets["format"] != "KPG-section-sheets/1" or sheets["pages"] < 1
            or template != sheets["template"] or template["format"] != "KPG-section-template/1"
            or [s["station_m"] for s in sheets["sections"]] != list(range(0, 101, 10))):
        raise RuntimeError("실행판 횡단 도면의 서식 또는 측점 구성을 확인하세요.")
    _trial_prints(folder, "sheets", [f"sheet-{page:03d}.png" for page in range(1, sheets["pages"] + 1)])

    drawing = folder / "sheets.dxf"
    digest = sha256(drawing.read_bytes()).digest()
    result, _ = check(manifest, drawing, work / "실행판 횡단 역검산")
    if sha256(drawing.read_bytes()).digest() != digest:
        raise RuntimeError("역검산 도중 원본 DXF가 변경됐습니다.")
    _trial_sheet_result(result, sheets["sections"])
    print("합성 도로 11단면의 횡단 도면, PDF 및 DXF 역검산 확인")


def _trial_sheet_result(result, sections):
    report = json.loads((result / "comparison.json").read_bytes())
    rows = report["rows"]
    with (result / "comparison.csv").open(encoding="utf-8-sig", newline="") as stream:
        count = sum(1 for _ in csv.DictReader(stream))
    if (report["format"] != "KPG-sheet-check/1" or count != len(rows)
            or report["status"] != "calculated" or any(row["status"] != "same" for row in rows)
            or [r["id"] for r in rows] != [s["id"] for s in sections]):
        raise RuntimeError("실행판에서 만든 원본 DXF의 단면별 역검산 결과가 다릅니다.")
    # 합성 도로는 10 m 등간격이다. 양단면 평균으로 산출한 원판 토량과 비교한다.
    totals = {key + "_m3": math.fsum((a[key + "_m2"] + b[key + "_m2"]) * 5
                                     for a, b in zip(rows, rows[1:])) for key in ("cut", "fill")}
    _trial_totals(totals, (199, 247.5), "횡단 도면 역검산")
    if any(not math.isclose(row[key], section[key], abs_tol=1e-8)
           for row, section in zip(rows, sections, strict=True) for key in ("cut_m2", "fill_m2")):
        raise RuntimeError("실행판에서 만든 원본 DXF의 절토 또는 성토 단면적이 다릅니다.")


def _trial_road_stations(report, sections):
    rows = report["stations"]
    if (report["format"] != "KPG-road-drawings/1" or report["revision"] != sections["revision"]
            or report["source_sha256"] != sections["source_sha256"]
            or [row["station_m"] for row in rows] != list(range(0, 101, 10))
            or report["section_pages"] != [f"sheet-{p:03d}.png" for p in range(1, sections["pages"] + 1)]
            or len(rows) != len(sections["sections"])):
        raise RuntimeError("실행판 도로 설계도서의 판본 또는 측점 구성이 다릅니다.")
    for data in (report, sections):
        _trial_totals(data, (199, 247.5), "도로 설계도서")
    for row, section in zip(rows, sections["sections"], strict=True):
        if (row["sheet_id"] != section["id"] or row["section_page"] != f'sheet-{section["sheet"]:03d}.png'
                or any(row[key] != section[key] for key in ("station_id", "station_m", "face", "length_m",
                                                            "cut_m2", "fill_m2", "cut_m3", "fill_m3"))
                or not math.isclose(row["ground_z_m"], 30, abs_tol=1e-8)
                or not math.isclose(row["design_z_m"], 29.5 + row["station_m"] * .02, abs_tol=1e-8)):
            raise RuntimeError("실행판 도로 설계도서의 측점별 단면, 높이 또는 구간량이 다릅니다.")
    # 40 m 원호의 중앙점. 동쪽으로 30 m 진행한 뒤 좌회전하는 90도 원곡선이다.
    r = 80 / math.pi
    center = (30 + r / math.sqrt(2), r - r / math.sqrt(2))
    error = math.dist((rows[5]["e_m"], rows[5]["n_m"]), center)
    if not math.isfinite(error) or error > 1e-7:
        raise RuntimeError("실행판 도로 평면의 원곡선 중앙 좌표가 다릅니다.")


def check_road_sheets(root, work):
    """한 설계판에서 만든 세 도면의 측점 대응과 원위치 평면의 CAD 단위를 대조한다."""
    import ezdxf
    from kpg.road_sheets import run

    folder, _ = run(root / TRIAL_PROJECTS[0], work / "실행판 도로 설계도서")
    report = json.loads((folder / "road_sheets.json").read_bytes())
    sections = json.loads((folder / "sections" / "sheets.json").read_bytes())
    _trial_road_stations(report, sections)
    _trial_prints(folder / "sections", "sheets", report["section_pages"])
    for kind in ("plan", "profile"):
        key = kind + "_pages"
        names = {page["page"] for page in report[key]}
        if any(not row[key] or not names.issuperset(row[key]) for row in report["stations"]):
            raise RuntimeError(f"실행판 {kind} 도면과 측점의 연결을 확인하세요.")
        _trial_prints(folder / kind, kind, [page["preview"] for page in report[key]])
    for name in ("plan_world.dxf", "plan/plan.dxf", "profile/profile.dxf", "sections/sheets.dxf"):
        doc = ezdxf.readfile(folder / name)
        expected = ezdxf.units.M if name == "plan_world.dxf" else ezdxf.units.MM
        if doc.units != expected or not len(doc.modelspace()) or doc.audit().has_errors:
            raise RuntimeError(f"실행판 DXF의 단위 또는 도형을 확인하세요. {name}")
    print("합성 도로 11단면의 평면, 종단, 횡단 및 실좌표 DXF 단위 확인")


def check_plan(root, work):
    """합성 DXF를 발행하고 독립 사본의 지형·단면·간섭 위치를 다시 계산한다."""
    import ezdxf
    from kpg.plan_base import BaseMap
    from kpg.plan_sample import sample, sample_section
    from kpg.plan_task import publish, run
    from kpg.report import sha256

    example = work / "현황도 합성 실습"
    example.mkdir(parents=True)
    spec = sample(example)
    spec["section"] = sample_section()
    base = BaseMap(example / "base.dxf")
    folder, report = publish(base, spec, work)
    _, replay = run(folder / "plan.json", work)
    combined = ezdxf.readfile(folder / "combined.dxf")
    if (report != replay or report["object_count"] != 3 or len(report["stations"]) != 11
            or not math.isclose(report["cut_m3"], 114.91305948, abs_tol=1e-7)
            or not (folder / "road.json").is_file() or sha256(folder / "base.dxf") != base.digest
            or combined.units != ezdxf.units.M or combined.audit().has_errors):
        raise RuntimeError("현황도 위 도로 계획과 발행판 재계산을 확인하세요.")
    print("합성 현황도 11측점의 계획선, 간섭 후보, 토공량과 도면 재개방 확인")


def check_widen(root, work):
    """압축을 푼 실행판에서 한글 경로의 원도와 변경 판을 재계산한다."""
    from kpg.widen_sample import sample_widen
    from kpg.widen_task import run, verify
    sample_dir = work / "가변폭 확장 연습"
    sample_dir.mkdir(parents=True)
    sample_widen(sample_dir)
    folder, data = run(sample_dir / "widen.json", work)
    old = verify(folder / "comparison.json")
    _, again = run(folder / "widen.json", work, previous=folder / "comparison.json")
    for key, option in old["options"].items():
        if (option["blockers"] or option["digest"] != again["options"][key]["digest"]
                or not math.isclose(option["totals"]["removal_plan_m3"], 35, abs_tol=1e-6)):
            raise RuntimeError(f"{key}안의 철거량 또는 판별 재계산을 확인하세요")
    print("한글 경로 확장 대안 5건 재계산 및 도면 지문 확인")
    from kpg.widen_sample import sample_terrain
    linked = work / "지형 전달 연습"
    linked.mkdir()
    sample_terrain(linked)
    folder, _ = run(linked / "widen.json", work)
    first = verify(folder / "comparison.json")
    _, second = run(folder / "widen.json", work, previous=folder / "comparison.json")
    for key, missing in zip("ABCDE", (2, 4, 0, 3.95, 2)):
        before, after = (v["options"][key] for v in (first, second))
        if (before["digest"] != after["digest"] or not math.isclose(after["totals"]["missing_m2"], missing,
                abs_tol=1e-6) or after["totals"]["cut_m3"] != (None if missing else 150)):
            raise RuntimeError(f"{key}안의 지형 결측 검산에 실패했습니다")
    print("한글 경로 설계 삼각망 5건 재개방과 구간 결측 확인")


def check_review_examples(root, work, python):
    """미확인 자료를 포함한 지형 예제는 결과가 발행되고 검토 코드 3이 반환돼야 한다."""
    from openpyxl import load_workbook
    from PIL import Image

    target = work/"합성 단지 검산"
    subprocess.run([python, "-I", "-B", "-X", "utf8", "-m", "kpg", "design-trial",
                    "demo", "--output", target], cwd=root, check=True)
    summary, = target.glob("design-trial-*/trial.json")
    trial = json.loads(summary.read_bytes())
    if trial["field_approved"] or [r["kpg_m3"] for r in trial["summaries"]] != [870, 0, 0, 750]:
        raise RuntimeError("합성 단지 원표 대조 결과가 다릅니다.")
    practice = work / "보관자와 입력자 연습"
    subprocess.run([python, "-I", "-B", "-X", "utf8", "-m", "kpg", "design-trial",
                    "rehearse", "--output", practice], cwd=root, check=True)
    info, = practice.glob("rehearsal-*/rehearsal.json")
    data = json.loads(info.read_bytes())
    first = json.loads((info.parent / data["first"] / "trial.json").read_bytes())
    changed = json.loads((info.parent / data["adjusted"] / "trial.json").read_bytes())
    if (first["holds"] or first["field_approved"] or first["samples"][0]["independent_outside"] != 3
            or changed["first_receipt"] != first["first_receipt"]
            or not math.isclose(changed["summaries"][0]["extent_rate"], 680/820)):
        raise RuntimeError("실행판의 합성 접수·조정판 대조가 다릅니다.")
    book = load_workbook(info.parent / data["first"] / "comparison.xlsx", read_only=True)
    try:
        if book.sheetnames != ["비교 범위", "구간 대조"]:
            raise RuntimeError("공종별 구간 대조표가 없습니다.")
    finally:
        book.close()
    for name, code in (("pipe", 0), ("coverage", 3)):
        output = work / f"실행판 검산 {name}"
        args = ["-I", "-B", "-X", "utf8", "-m", "kpg", f"design-{name}",
                "--project", f"examples/design/{name}.json", "--output", output]
        if subprocess.run([python, *args], cwd=root).returncode != code:
            raise RuntimeError(f"{name} 합성 검산 종료 코드가 다릅니다.")
        folder, = output.glob(f"design-{name}-*")
        result = json.loads((folder / f"{name}.json").read_bytes())
        if name == "pipe":
            if (result["status"] != "calculated" or not math.isclose(result["net_m3"], 26-10*math.pi/16)
                    or result["balance"]["totals"]["generated_bank_m3"] != 88):
                raise RuntimeError("관로 공제 또는 중첩 검산 결과가 다릅니다.")
            book = load_workbook(folder / "pipe.xlsx", read_only=True)
            try:
                if not {"검산 요약", "단면 검산", "실연장 공제", "재료별 수급"} <= set(book.sheetnames):
                    raise RuntimeError("관로 검산표에 필요한 시트가 없습니다.")
            finally:
                book.close()
        else:
            if (result["status"] != "review" or not result["survey"]
                    or [r["covered"] for r in result["summary"]] != [3, 0, 0, 3, 3, 0]):
                raise RuntimeError("지형 피복 검산 결과가 다릅니다.")
            with Image.open(folder / "coverage.png", formats=["PNG"]) as image:
                image.verify()
            with (folder / "survey.csv").open(encoding="utf-8-sig", newline="") as stream:
                if sum(1 for _ in csv.reader(stream)) != len(result["survey"])+1:
                    raise RuntimeError("보완측량 목록의 행 수가 다릅니다.")


def check_intake(root, work, python):
    """압축판의 공개 시연 명령이 실제 XLSX와 대장, 두 단계 설계를 처리하는지 확인한다."""
    out = work/"단지와 도로 연습"
    for command in ("site-demo", "road-demo"):
        subprocess.run([python, "-I", "-B", "-X", "utf8", "-m", "kpg", "design-trial", command,
                        "--output", out], cwd=root, check=True)
    stages, = out.glob("단지 원표 연습 */stages.json")
    pair = json.loads(stages.read_bytes())
    before, after = [json.loads((stages.parent/pair[k]/"intake.json").read_bytes())
                     for k in ("pending", "resolved")]
    proof, = stages.parent.glob("site-repeat-*/repeat.json")
    if (before["ready"] or sum(bool(r["holds"]) for r in before["rows"]) != 1 or not after["ready"]
            or not json.loads(proof.read_bytes())["matched"] or len(after["sections"]) != 12):
        raise RuntimeError("단지 저장값·제출 근거 또는 재계산 불일치")
    summary, = out.glob("도로 두 단계 연습 */summary.json")
    meta = json.loads(summary.read_bytes())
    road = json.loads((summary.parent/meta["comparison"]/"trial.json").read_bytes())
    if ([v["selected"] for v in road["choice"]["options"]] != [False, True]
            or "총량 차율 초과" not in road["summaries"][-1]["reasons"]
            or meta["width"]["added_m2"] != 300):
        raise RuntimeError("신규 도로 판 선정·철거 검산 불일치")
    print("52차 단지 12단면 재계산, 원표 근거와 도로 두 단계 고정 대조 완료", flush=True)


if __name__ == "__main__":
    runtime = Path(sys.executable).resolve().parent
    if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError("외부 Python 경로를 참조합니다.")
    repo = Path(__file__).resolve().parents[2]
    root = runtime.parent
    check_assets(repo, root)
    source_python = source_interpreter(Path(sys.argv[1]), root, Path.cwd())
    compare_release(repo, root, Path.cwd(), source_python, Path(sys.executable))
    check_intake(root, Path.cwd(), Path(sys.executable))
    compare(repo, root, Path.cwd(), source_python, Path(sys.executable))
    check_review_examples(root, Path.cwd(), Path(sys.executable))
    check_editor_trials(root, Path.cwd())
    check_section_sheets(root, Path.cwd())
    check_road_sheets(root, Path.cwd())
    check_plan(root, Path.cwd())
    check_widen(root, Path.cwd())
