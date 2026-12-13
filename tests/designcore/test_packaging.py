"""배포 원본 제한, 중첩 모듈 경로와 압축 해제 후 설계 결과 대조를 합성 자료로 확인한다."""
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest

from tools.windows_portable import build, design_smoke

pytestmark = pytest.mark.unit


def tracked(name, mode="100644"):
    return f"{mode} {'a'*40} 0\t{name}\0".encode("utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # 실제 작업 트리의 인덱스를 건드리지 않고 Git이 추적한 파일 목록을 재현한다.
    project = tmp_path / "소스"
    items = []
    names = sorted(build.REQUIRED | {"kpg/design_road.py", "designcore/road.py", "kpg/design_site.py",
                                     "designcore/section/__init__.py", "designcore/section/model.py",
                                     "designcore/model.py", "designcore/resources/sample-v1.json"})
    for name in [*names, "examples/design/field.csv", "examples/private.py", "designcore/resources/untracked.json"]:
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"synthetic": name}), encoding="utf-8")
        if name in names:
            items.append(tracked(name))

    def git(args, cwd):
        assert cwd == project and args[:4] == ["git", "ls-files", "--stage", "-z"]
        assert ":(glob)designcore/**/*.py" in args and ":(glob)designcore/resources/*.json" in args
        assert {s for s in args if s.startswith("examples/")} == {
            "examples/design/design.json", "examples/design/fieldbook.csv",
            "examples/design/design-v2.json", "examples/design/alignment.json",
            "examples/design/road.json", "examples/design/road_alignment.json", "examples/design/road_points.csv",
            "examples/design/road_detail.json", "examples/design/road_edit.json",
            "examples/design/road_edit_alignment.json", "examples/design/road_edit_points.csv",
            "examples/design/site.json", "examples/design/site_points.csv",
            "examples/design/ledger.json", "examples/design/ledger_next.json",
            "examples/design/trial_road.json", "examples/design/trial_site.json",
            "examples/design/trial_alignment.json", "examples/design/trial_points.csv",
            "examples/design/trial_registry.json", "examples/design/trial_protocol.json",
            "examples/design/trial_reference.csv", "examples/design/trial_time.json",
            "examples/design/pipe.json", "examples/design/coverage.json", "examples/design/coverage_points.csv",
            "examples/design/reconcile.json", "examples/design/audit_road.csv", "examples/design/ground.json", "examples/design/ground_survey.csv"}
        assert {s for s in args if s.startswith("designcore/schema/")} == {
            "designcore/schema/design-v1.schema.json", "designcore/schema/design-v2.schema.json",
            "designcore/schema/preflight-v1.schema.json"}
        return b"".join(items)

    monkeypatch.setattr(build, "REPO", project)
    monkeypatch.setattr(build.subprocess, "check_output", git)
    return project, items, names


def test_portable_contents_and_resources(repo, tmp_path, monkeypatch):
    project, _, names = repo
    root = tmp_path / "준비" / "KPG"
    build.copy_sources(root)
    package = tmp_path / "windows.zip"
    build.write_archive(root, package)
    unpack = tmp_path / "설치 없이 실행"
    with ZipFile(package) as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == sorted(("KPG/" if name.startswith("examples/") else "KPG/runtime/")
                                                   + name for name in names)
        archive.extractall(unpack)
    root = unpack / "KPG"
    monkeypatch.setattr(design_smoke, "files", lambda module: root / "runtime" / module)
    design_smoke.check_assets(project, root)
    for name in (*build.EXAMPLES, *build.SCHEMAS, "designcore/resources/rules.json",
                 "designcore/resources/workbook.json", "designcore/resources/ledger.json",
                 "designcore/resources/section_sheet.json", "designcore/resources/road_sheets.json"):
        path = root / name if name.startswith("examples/") else root / "runtime" / name
        original = path.read_bytes()
        path.write_bytes(b"{}")
        with pytest.raises(RuntimeError, match=path.name):
            design_smoke.check_assets(project, root)
        path.write_bytes(original)
    (root / "examples/design/private.csv").write_bytes(b"private")
    with pytest.raises(ValueError, match="private.csv"):
        build.write_archive(root, tmp_path / "rejected.zip")


@pytest.mark.parametrize("name", [*build.EXAMPLES, *build.SCHEMAS,
                                  "designcore/resources/rules.json", "designcore/resources/workbook.json",
                                  "designcore/resources/ledger.json", "designcore/resources/section_sheet.json",
                                  "designcore/resources/road_sheets.json"])
def test_missing_tracked_asset(repo, name):
    _, items, _ = repo
    items.remove(tracked(name))
    with pytest.raises(ValueError, match="빠졌습니다"):
        build.sources()


@pytest.fixture
def trial_files(tmp_path):
    for requirement in ("openpyxl", "scipy", "xlsxwriter", "jsonschema"):
        pytest.importorskip(requirement)
    root = tmp_path / "한글 폴더" / "KPG"
    files = {}
    for name in build.EXAMPLES:
        if Path(name).name.startswith("trial_"):
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            files[dest] = (build.REPO / name).read_bytes()
            dest.write_bytes(files[dest])
    return root, files


def test_sheet_trial_reintegrates_areas_read_from_dxf(tmp_path, trial_files):
    pytest.importorskip("PySide6.QtGui")
    root, files = trial_files
    design_smoke.check_section_sheets(root, tmp_path)
    assert all(path.read_bytes() == data for path, data in files.items())
    # '일치'로 표시됐어도 역검산한 면적의 합계가 달라지면 배포 검사를 통과하지 못한다.
    manifest, = tmp_path.rglob("sheets.json")
    sections = json.loads(manifest.read_bytes())["sections"]
    path, = tmp_path.rglob("comparison.json")
    data = json.loads(path.read_bytes())
    data["rows"][5]["fill_m2"] += 1
    path.write_bytes(json.dumps(data).encode())
    with pytest.raises(RuntimeError, match="횡단 도면 역검산 수량"):
        design_smoke._trial_sheet_result(path.parent, sections)
    # 인접 두 단면의 오류가 서로 상쇄되면 단면별 대조에서 검출해야 한다.
    data["rows"][6]["fill_m2"] -= 1
    path.write_bytes(json.dumps(data).encode())
    with pytest.raises(RuntimeError, match="단면적이 다릅니다"):
        design_smoke._trial_sheet_result(path.parent, sections)


def test_road_sheet_trial_checks_curved_axis_and_shared_profile(tmp_path, trial_files):
    pytest.importorskip("PySide6.QtGui")
    root, files = trial_files
    design_smoke.check_road_sheets(root, tmp_path)
    assert all(path.read_bytes() == data for path, data in files.items())
    manifest, = tmp_path.rglob("road_sheets.json")
    report = json.loads(manifest.read_bytes())
    sections = json.loads((manifest.parent / "sections" / "sheets.json").read_bytes())
    middle = report["stations"][5]
    middle["e_m"], middle["n_m"] = middle["n_m"], middle["e_m"]
    with pytest.raises(RuntimeError, match="원곡선 중앙"):
        design_smoke._trial_road_stations(report, sections)
    middle["e_m"], middle["n_m"] = middle["n_m"], middle["e_m"]
    middle["design_z_m"] -= .4  # 포장 두께를 계획고에서 잘못 뺀 경우
    with pytest.raises(RuntimeError, match="높이"):
        design_smoke._trial_road_stations(report, sections)


def test_editor_trials_use_packaged_examples_and_detect_ledger_drift(tmp_path, trial_files):
    from kpg.design_history import restore_history

    root, files = trial_files
    design_smoke.check_editor_trials(root, tmp_path)
    assert all(path.read_bytes() == data for path, data in files.items())
    trials = list((tmp_path / "실행판 편집 검사").glob("design-edit-*/output"))
    assert len(trials) == 2
    # 원본 예제 경로에 접근할 수 없어도 저장한 폴더만 옮겨서 복원할 수 있어야 한다.
    root.rename(tmp_path / "원본 보관")
    for output in trials:
        target = tmp_path / ("옮긴 도로" if (output / "road.json").is_file() else "옮긴 단지")
        output.parent.rename(target)
        doc, state, preview, _, _ = restore_history(target / "history.json")
        assert doc.preview(state) == preview
    road = tmp_path / "옮긴 도로" / "output"
    path = road / "ledger.json"
    original = path.read_bytes()
    data = json.loads(original)
    data["changes"]["totals"]["fill_m3"] = 0
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RuntimeError, match="증감 수량"):
        design_smoke._trial_ledger(road, (199, 247.5), (159.75, 319.5625))
    path.write_bytes(original)
    (road / "ledger_previous.json").write_bytes(b"{}")
    with pytest.raises(RuntimeError, match="지문.*ledger_previous"):
        design_smoke._trial_ledger(road, (199, 247.5), (159.75, 319.5625))


@pytest.mark.parametrize("name", ["examples/other.py", "examples/design/private.json",
                                  "designcore/schema/design-v3.schema.json", "designcore/schema/preflight-v2.schema.json",
                                  "designcore/../kpg/desktop.py",
                                  "designcore/upper/data.json",
                                  "designcore/__pycache__/model.py", "C:/x.py", "designcore/MODEL.py"])
def test_invalid_paths_and_case_collisions(repo, name):
    project, items, _ = repo
    if name == "designcore/MODEL.py":
        (project / name).touch()
    items.append(tracked(name))
    with pytest.raises(ValueError, match="배포할"):
        build.sources()


def test_git_link_rejected_even_if_checked_out_as_text(repo):
    _, items, _ = repo
    name = build.EXAMPLES[0]
    items[items.index(tracked(name))] = tracked(name, "120000")
    with pytest.raises(ValueError, match="배포할"):
        build.sources()


def write_road(folder, fault=None):
    import ezdxf
    from PIL import Image
    from openpyxl import Workbook

    folder.mkdir(parents=True)
    rows, sections = [], []
    for station in (0, 20):
        key = {"station_id": f"S{station}", "station_m": station, "face": "single"}
        rows.append({"section": key, "cut_m2": 2, "fill_m2": 0})
        sections.append(dict(key, ground_z_m=10, design_z_m=9, issue="", cut_m2=2, fill_m2=0,
                             ground=[[-1, 10], [1, 10]], stripped=[[-1, 10], [1, 10]],
                             surface=[[-1, 9], [1, 9]], design=[[-1, 9], [1, 9]]))
    if fault == "station":
        sections[-1]["station_id"] = "잘못된 번호"
    if fault == "line":
        sections[0]["design"] = []
    if fault == "road-change":
        sections[0]["ground"][0][1] = 10.1
    for name, record in (
        ("result", {"rows": rows, "quantity_complete": True}),
        ("table", {"format": "KPG-earthwork-table/1", "rows": rows}),
        ("design", {"sources": [{"path": "fieldbook.csv"}]}),
        ("road", {"format": "KPG-road-result/1", "sections": sections}),
    ):
        (folder / f"{name}.json").write_text(json.dumps(record), encoding="utf-8")
    book = Workbook()
    book.active["C2"] = "=2*20"
    book.save(folder / "earthwork.xlsx")
    (folder / "fieldbook.csv").write_text("station_id\nS0\nS20\n", encoding="utf-8-sig")
    profile = "station_m\n0\n" if fault == "profile" else "station_m\n0\n20\n"
    (folder / "profile.csv").write_text(profile, encoding="utf-8-sig")
    image = Image.new("RGB", (8, 8), "white")
    if fault != "png":
        image.putpixel((2, 2), (0, 0, 0))
    image.save(folder / "road.png")
    drawing = ezdxf.new()
    for layer in ("종단_지반", "종단_계획", "횡단_지반", "횡단_기존철거", "횡단_포장", "횡단_토공"):
        drawing.layers.add(layer)
        count = 1 if layer.startswith("종단") or fault == "dxf" and layer == "횡단_토공" else len(sections)
        for i in range(count):
            drawing.modelspace().add_lwpolyline([(0, i), (20, i)], dxfattribs={"layer": layer})
    drawing.saveas(folder / "road.dxf")


@pytest.mark.parametrize(("fault", "error"), [
    ("station", "측점"), ("line", "횡단선"), ("profile", "종단표"), ("png", "미리보기"), ("dxf", "DXF")
])
def test_road_output_rejected(tmp_path, fault, error):
    pytest.importorskip("openpyxl")
    folder = tmp_path / "도로"
    write_road(folder, fault)
    with pytest.raises(RuntimeError, match=error):
        design_smoke.road_result(folder)


def write_site(folder, fault=None):
    import ezdxf

    folder.mkdir(parents=True)
    site = dict(format="KPG-site-result/1", quantity_complete=fault != "site-incomplete",
                summaries=[{"block_id": "B1", "area_m2": 100, "cut_m3": 25, "fill_m3": 0}],
                rows=[{"block_id": "B1", "station_m": 10, "cut_m2": 2, "fill_m2": 0, "cut_m3": None, "fill_m3": None},
                      {"block_id": "B1", "station_m": 20, "cut_m2": 3, "fill_m2": 0, "cut_m3": 25, "fill_m3": 0}],
                cut_m3=0 if fault == "site-total" else 25, fill_m3=0)
    if fault == "site-change":
        site["revision"] = "변경"
    (folder / "site.json").write_text(json.dumps(site), encoding="utf-8")
    blocks = "block_id,area_m2,cut_m3,fill_m3\n"
    if fault != "site-blocks":
        blocks += "B1,100,25,0\n"
    if fault == "site-column":
        blocks = "block_id,area_m2\nB1,100\n"
    sections = "block_id,station_m,cut_m2,fill_m2,cut_m3,fill_m3\nB1,10,2,0,,\nB1,20,3,0,25,0\n"
    if fault == "site-sections":
        sections = sections.replace("20,3", "20,4")
    (folder / "site_blocks.csv").write_text(blocks, encoding="utf-8-sig")
    (folder / "site_sections.csv").write_text(sections, encoding="utf-8-sig")
    drawing = ezdxf.new()
    for layer in ("SITE_AXIS", "SITE_BLOCK", "SITE_GROUND", "SITE_DESIGN"):
        drawing.layers.add(layer)
    model = drawing.modelspace()
    model.add_line((0, 2), (20, 3), dxfattribs={"layer": "SITE_AXIS"})
    model.add_lwpolyline([(0, 0), (0, 10), (10, 10), (10, 0)], close=True, dxfattribs={"layer": "SITE_BLOCK"})
    for y in (10, 20):
        model.add_lwpolyline([(0, y+1), (10, y+1)], dxfattribs={"layer": "SITE_GROUND"})
        if fault != "site-dxf" or y == 10:
            model.add_lwpolyline([(0, y), (10, y)], dxfattribs={"layer": "SITE_DESIGN"})
    drawing.saveas(folder / "site.dxf")


@pytest.mark.parametrize(("fault", "error"), [
    ("site-incomplete", "미산정"), ("site-total", "합계"), ("site-blocks", "site_blocks.csv"),
    ("site-column", "site_blocks.csv"), ("site-sections", "site_sections.csv"), ("site-dxf", "단지 DXF"),
])
def test_site_output_rejected(tmp_path, fault, error):
    folder = tmp_path / "단지"
    write_site(folder, fault)
    with pytest.raises(RuntimeError, match=error):
        design_smoke.site_result(folder)


def write_ledger(folder, project, previous, fault):
    openpyxl = pytest.importorskip("openpyxl")
    folder.mkdir(parents=True)
    project.parent.mkdir(parents=True, exist_ok=True)
    revision = "R01" if previous is None else "R02"
    project.write_bytes(json.dumps({"revision": revision}).encode())
    titles = ["총괄표", "토적표", "터파기 및 되메우기", "토공유동표", "철거 수량표", "검산표", "설계조건"]
    report = {"format": "KPG-ledger-result/1", "project": {"revision": revision},
              "input_sha256": sha256(project.read_bytes()).hexdigest(), "status": "calculated",
              "previous_sha256": None, "changes": None, "rows": [{"station_id": "A"}],
              "totals": {"cut_m3": 248.5 if previous is None else 244.5, "fill_m3": 132}}
    if previous is not None:
        report["previous_sha256"] = "0" * 64 if fault == "ledger-hash" else sha256(previous.read_bytes()).hexdigest()
        report["changes"] = {"rows": [{"status": "changed"}], "totals": {"cut_m3": 4 if fault == "ledger-delta" else -4}}
        if fault != "ledger-sheet":
            titles.append("변경 비교")
    if fault == "ledger-fill":
        report["totals"]["fill_m3"] = 0
    (folder / "ledger.json").write_text(json.dumps(report), encoding="utf-8")
    book = openpyxl.Workbook(write_only=True)
    for title in titles:
        sheet = book.create_sheet(title)
        sheet.append([title, 1 if fault == "ledger-cell" else 0])
    book.save(folder / "ledger.xlsx")


@pytest.mark.parametrize(("change", "error"), [
    (None, None),
    ("v1-warning", "design-run .*다릅니다"),
    ("v1-formula", "design-run .*다릅니다"),
    ("v1-static", "수식이 없습니다"),
    ("reproduction-warning", "design-pair .*다릅니다"),
    ("improvement-formula", "design-pair .*다릅니다"),
    ("comparison", "design-pair .*다릅니다"),
    ("hash", "입력 지문"),
    ("missing-hash", "입력 지문"),
    ("revision", "판번호"),
    ("empty-comparison", "비었거나"),
    ("wrong-before", "비교표의 입력 지문 또는 판번호"),
    ("road-change", "design-road .*다릅니다"),
    ("detail-incomplete", "상세 도로 예제에 미산정"),
    ("detail-empty", "공종별 수량표가 비었습니다"),
    ("detail-change", "공종별 수량표 .*다릅니다"),
    ("edit-change", "편집용 도로 .*다릅니다"),
    ("site-change", "design-site .*다릅니다"),
    ("ledger-hash", "이전 결과 지문"),
    ("ledger-delta", "변경 수량"),
    ("ledger-sheet", "필수 시트가 없습니다. 변경 비교"),
    ("ledger-fill", "합성 수량 또는 입력 지문"),
    ("ledger-cell", "수량표 또는 변경 비교가 다릅니다"),
])
def test_compare_checks_full_result_and_formulas(tmp_path, monkeypatch, change, error):
    openpyxl = pytest.importorskip("openpyxl")
    repo, root = tmp_path / "repo", tmp_path / "압축 푼 곳" / "KPG"
    reference = {"rows": ["0", "10 직전", "10 직후"], "quantity_complete": True,
                 "cut_m3": 20, "fill_m3": 0, "warnings": ["확인"]}
    projects = [("design-run", "examples/design/design.json"), ("design-pair", "examples/design/design-v2.json"),
                ("design-road", "examples/design/road.json"), ("design-road", "examples/design/road_detail.json"),
                ("design-road", "examples/design/road_edit.json"), ("design-site", "examples/design/site.json")]
    calls = []
    prior_files = {}

    def run(args, *, cwd, env, check):
        previous = None
        if "--previous" in args:
            assert args[-2] == "--previous"
            previous, args = args[-1], args[:-2]
        command, project = args[-5], args[-3]
        calls.append((cwd, command, project))
        assert check and args[-6:-1] == ["kpg", command, "--project", project, "--output"]
        if cwd == repo:
            assert args[0] == "source" and "-s" in args
            assert list(map(Path, env["PYTHONPATH"].split(os.pathsep))) == [repo, root / "runtime/packages",
                                                                         root / "runtime"]
        else:
            assert cwd == root and args[0] == "portable" and "-I" in args and "PYTHONPATH" not in env
        fault = change if cwd == root else None
        folder = args[-1] / f"{command}-0001"
        if command == "design-ledger":
            if project == "examples/design/ledger_next.json":
                assert previous == prior_files[cwd]
            else:
                assert previous is None
                prior_files[cwd] = folder / "ledger.json"
            write_ledger(folder, cwd / project, previous, fault)
            return
        if project == "examples/design/road_detail.json":
            folder.mkdir(parents=True)
            data = {"quantity_complete": fault != "detail-incomplete"}
            (folder / "road.json").write_text(json.dumps(data), encoding="utf-8")
            items = "공종,수량\n"
            if fault != "detail-empty":
                items += "절토,21\n" if fault == "detail-change" else "절토,20\n"
            (folder / "work_items.csv").write_text(items, encoding="utf-8-sig")
            return
        if command == "design-road":
            if project == "examples/design/road_edit.json" and fault == "edit-change":
                fault = "road-change"
            write_road(folder, fault)
            return
        if command == "design-site":
            write_site(folder, fault)
            return
        versions = ["v1"] if command == "design-run" else ["reproduction", "improvement"]
        for version in versions:
            path = folder if version == "v1" else folder / version
            path.mkdir(parents=True)
            record = dict(reference)
            if version != "v1":
                record["project"] = {"revision": "same" if fault == "revision" else version}
                if fault != "missing-hash":
                    record["input_sha256"] = ("b" if fault == "hash" and version == "improvement" else "a") * 64
            if fault == f"{version}-warning":
                record["warnings"] = []
            (path / "result.json").write_text(json.dumps(record), encoding="utf-8")
            book = openpyxl.Workbook()
            book.active["B2"] = "=1+2" if fault == f"{version}-formula" else "=1+1"
            if fault == f"{version}-static":
                book.active["B2"] = 2
            book.save(path / "earthwork.xlsx")
        if command == "design-pair":
            data = {"quantity_complete": True, "input_sha256": "a" * 64,
                    "before_revision": "wrong" if fault == "wrong-before" else "reproduction",
                    "after_revision": "improvement", "rows": [{"difference": int(fault == "comparison")}]}
            if fault == "empty-comparison":
                data = {}
            (folder / "comparison.json").write_text(json.dumps(data), encoding="utf-8")

    monkeypatch.setattr(design_smoke.subprocess, "run", run)
    if error:
        with pytest.raises(RuntimeError, match=error):
            design_smoke.compare(repo, root, tmp_path, "source", "portable")
    else:
        design_smoke.compare(repo, root, tmp_path, "source", "portable")
        ledger = [(cwd, "design-ledger", project) for cwd in (repo, root)
                  for project in ("examples/design/ledger.json", "examples/design/ledger_next.json")]
        assert calls == [(cwd, command, project) for command, project in projects for cwd in (repo, root)] + ledger


@pytest.mark.parametrize("fault", ["", "platform", "missing", "warning", "compare"])
def test_release_verification_requires_real_target_and_all_outputs(tmp_path, monkeypatch, fault):
    source, root = tmp_path/"개발", tmp_path/"실행"
    reference = tmp_path/"개발판 검산"/"예제"/"verification.json"

    def run(args, *, cwd, env, check):
        assert args[4:9] == ["utf8", "-m", "kpg", "design-trial", "check-release"]
        assert check
        if cwd == source:
            assert args[0] == "source" and "PYTHONPATH" in env
            target = reference
        else:
            assert cwd == root and args[0] == "run" and "PYTHONPATH" not in env and "-I" in args
            assert args[-2:] == ["--against", reference]
            target = tmp_path/"압축판 검산"/"예제"/"verification.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(dict(platform="Linux" if fault == "platform" else "Windows",
            compared=fault != "compare", packaged=True, warnings_verified=fault != "warning",
            outputs=[{}]*(13 if fault == "missing" else 14))), encoding="utf-8")

    monkeypatch.setattr(design_smoke.subprocess, "run", run)
    if fault:
        with pytest.raises(RuntimeError, match="대조 불일치"):
            design_smoke.compare_release(source, root, tmp_path, "source", "run")
    else:
        design_smoke.compare_release(source, root, tmp_path, "source", "run")


def test_source_print_worker_uses_repo_and_bundled_packages_without_pythonpath(tmp_path):
    work = tmp_path / "한글 실행 검사"
    repo, root = work / "source", work / "KPG"
    repo.mkdir(parents=True)
    packages = root / "runtime" / "packages"
    packages.mkdir(parents=True)
    (packages / "test_wheel.py").write_text("value = 51", encoding="utf-8")
    (root / "runtime" / "print_example.py").write_text("raise RuntimeError('wrong source')", encoding="utf-8")
    (repo / "print_example.py").write_text("import test_wheel\nprint(test_wheel.value)", encoding="utf-8")
    python = design_smoke.source_interpreter(sys.executable, root, work)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    value = subprocess.check_output([python, "-B", "-X", "utf8", "-m", "print_example"], env=env, cwd=repo)
    assert value.strip() == b"51"
