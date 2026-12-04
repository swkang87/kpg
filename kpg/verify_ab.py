"""verify-ab: ODX에 넣기 직전의 A/B 두 프로젝트 폴더가 같은 입력을 갖는지 대조한다.

각 프로젝트 폴더에는 평평한 images 폴더와 gcp_list.txt, geo.txt가 있어야 한다.
--selection(make-geo 후보 실행 폴더)과 --gcp-run(make-gcp 성공 실행 폴더)을 주면
두 프로젝트의 파일이 그 실행 결과와 같은지도 대조한다.
"""
import csv
import io
import json
from statistics import median

from . import __version__
from .config import InputError, number, positive
from .dji_meta import photo_data
from .selection import JUNK, SELECTION_FILES, geo_names
# 이전 처리 흔적. 남아 있으면 ODX가 images.json 등 이전 결과를 다시 쓸 수 있다.
ODX_OUTPUTS = ("opensfm", "images.json", "img_list.txt", "odm_georeferencing", "odm_orthophoto",
               "odm_texturing", "odm_meshing", "odm_filterpoints", "odm_dem", "odm_report", "submodels")
INPUT_FILES = ("gcp_list.txt", "geo.txt")


def read_project(run, side, folder):
    """프로젝트 하나의 사진 해시와 두 입력 파일의 해시·내용."""
    result = dict(images={}, hashes={}, texts={})
    if not folder.is_dir():
        run.error("project_missing", f"{side}: 프로젝트 폴더가 아닙니다: {folder}")
        return result
    for name in ODX_OUTPUTS:
        if (folder / name).exists():
            run.error("stale_project", f"{side}: 이전 처리 산출물 {name}이 있습니다. 비어 있는 새 프로젝트로 시작하세요",
                      source=str(folder / name))
    images = folder / "images"
    if not images.is_dir():
        run.error("images_missing", f"{side}: images 폴더가 없습니다: {images}")
    else:
        for path in sorted(images.iterdir(), key=lambda p: p.name):
            if path.name.casefold() in JUNK:
                run.error("windows_junk", f"{side}: Windows가 만든 {path.name}이 images 폴더에 있습니다. "
                          "탐색기의 미리보기·폴더 설정이 자동으로 만들 수 있습니다. 삭제한 뒤 다시 실행하세요",
                          image=path.name)
            elif not path.is_file() or path.suffix.lower() not in (".jpg", ".jpeg"):
                run.error("images_extra", f"{side}: images 폴더에 사진이 아닌 항목이 있습니다", image=path.name)
            else:
                result["images"][path.name] = run.digest(path)
        if not result["images"]:
            run.error("images_empty", f"{side}: images 폴더에 사진이 없습니다")
    for name in INPUT_FILES:
        path = folder / name
        if not path.is_file():
            run.error("input_missing", f"{side}: {name}이 프로젝트 폴더에 없습니다", source=str(path))
            continue
        result["hashes"][name] = run.digest(path)
        result["texts"][name] = run.read(path)
    return result


def check_inside(run, side, project):
    """한 프로젝트 안에서 geo·gcp·images가 서로 맞는지."""
    gcp, geo = (project["texts"].get(n) for n in INPUT_FILES)
    images = set(project["images"])
    counts = {}
    if geo is None or gcp is None:
        return counts
    header = geo.splitlines()[0] if geo.splitlines() else ""
    try:
        names = geo_names(geo, header)
        if names != images:
            run.error("geo_images", f"{side}: geo.txt 사진과 images 폴더 불일치: "
                      f"geo에만 {sorted(names - images)}, 폴더에만 {sorted(images - names)}")
    except InputError as exc:
        run.error("geo_format", f"{side}: {exc}")
    lines = gcp.splitlines()
    if not lines or lines[0] != header:
        run.error("gcp_header", f"{side}: gcp_list.txt 첫 줄 {lines[0] if lines else ''!r}이 geo.txt {header!r}와 다릅니다")
        return counts
    points = {}
    for row, line in enumerate(lines[1:], 2):
        fields = line.split()
        if len(fields) < 7:
            run.error("gcp_format", f"{side}: gcp_list.txt {row}행 열 수 부족", row=row)
            continue
        if fields[5] not in images:
            run.error("gcp_image", f"{side}: gcp_list.txt {row}행의 사진이 images 폴더에 없습니다", image=fields[5], row=row)
        points.setdefault(" ".join(fields[6:]), set()).add(fields[5])
    checks = [p for p in points if p.casefold().startswith("chk-")]
    counts = dict(photos=len(images), observations=len(lines) - 1,
                  gcp=len(points) - len(checks), check=len(checks))
    return counts


def compare(run, a, b):
    names_a, names_b = set(a["images"]), set(b["images"])
    if names_a != names_b:
        run.error("ab_images", f"A/B 사진 집합이 다릅니다: A에만 {sorted(names_a - names_b)}, B에만 {sorted(names_b - names_a)}")
    for name in sorted(names_a & names_b):
        if a["images"][name] != b["images"][name]:
            run.error("ab_image_bytes", "A/B 같은 이름 사진의 내용이 다릅니다", image=name)
    for name in INPUT_FILES:
        if name in a["hashes"] and name in b["hashes"] and a["hashes"][name] != b["hashes"][name]:
            run.error("ab_" + name.split(".")[0], f"A/B {name} 내용이 다릅니다")


def check_selection(run, folder, project):
    """make-geo 후보 실행과 프로젝트(A, 이미 B와 같음을 확인)의 대조."""
    manifest = json.loads(run.read(folder / "selection.json"))
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict) or set(files) != set(SELECTION_FILES):
        raise InputError("selection.json 형식이 맞지 않습니다")
    for name in SELECTION_FILES:
        if run.digest(folder / name) != files[name]:
            raise InputError(f"선정 이후 파일 내용이 바뀌었습니다: {name}")
    if project["hashes"].get("geo.txt") != files["geo.txt"]:
        run.error("selection_geo", "프로젝트 geo.txt가 선정 실행의 geo.txt와 다릅니다")
    selected = set(run.read(folder / "selected_photos.txt").splitlines())
    details = {d["image"]: d for d in csv.DictReader(io.StringIO(run.read(folder / "geo_detail.csv"), newline=""))}
    if set(project["images"]) != selected:
        run.error("selection_images", "images 폴더가 선정 목록과 다릅니다: "
                  f"누락 {sorted(selected - set(project['images']))}, 잔여 {sorted(set(project['images']) - selected)}")
    for name, digest in project["images"].items():
        if name in details and details[name].get("sha256") != digest:
            run.error("selection_image_bytes", "images 폴더 사진이 선정 당시 원본과 다릅니다", image=name)
    return files


def check_gcp_run(run, folder, project, selection_files):
    manifest = json.loads(run.read(folder / "gcp_manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise InputError("make-gcp 실행 폴더에 gcp_manifest.json(version 1)이 필요합니다")
    produced = manifest.get("outputs", {}).get("gcp_list.txt")
    if run.digest(folder / "gcp_list.txt") != produced:
        raise InputError("make-gcp 실행 이후 gcp_list.txt가 바뀌었습니다")
    if project["hashes"].get("gcp_list.txt") != produced:
        run.error("gcp_run_file", "프로젝트 gcp_list.txt가 지정한 make-gcp 실행 결과와 다릅니다")
    if manifest.get("images") != project["images"]:
        run.error("gcp_run_images", "make-gcp가 대조한 사진(이름·해시)과 프로젝트 images 폴더가 다릅니다")
    chosen = manifest.get("selection")
    if chosen is None:
        run.error("gcp_run_selection", "make-gcp가 --selection 없이 실행됐습니다. A/B 입력은 선정 실행과 함께 만드세요")
    elif selection_files and chosen.get("geo.txt") != selection_files["geo.txt"]:
        run.error("gcp_run_selection", "make-gcp가 쓴 선정 실행과 --selection이 다릅니다")
    return manifest


# 지오이드 누락·이중 적용은 국내에서 약 23~32 m 차이를 만든다. 현장 지형 차이를 감안한 경고 기준.
DEFAULT_PRECHECK_WARN_M = 15


def height_precheck(cfg, run, folder, project):
    """geo.txt 높이 - RelativeAltitude(이륙 지점 높이)와 측량점 높이를 비교해 높이 기준 오류를 경고한다."""
    limit = positive(cfg.section("height").get("precheck_warn_m", DEFAULT_PRECHECK_WARN_M), "height.precheck_warn_m")
    geo, gcp = project["texts"].get("geo.txt"), project["texts"].get("gcp_list.txt")
    if not geo or not gcp:
        return None
    takeoff = []
    for line in geo.splitlines()[1:]:
        fields = line.split()
        try:
            row = photo_data(folder / "images" / fields[0])
            takeoff.append(float(fields[3]) - float(number(row.get("RelativeAltitude"), "RelativeAltitude")))
        except (OSError, ValueError, IndexError) as exc:
            run.warn("height_precheck", f"높이 사전 점검을 할 수 없습니다: {exc}", image=fields[0] if fields else "")
            return None
    heights = {" ".join(f[6:]): float(f[2]) for f in (l.split() for l in gcp.splitlines()[1:]) if len(f) >= 7}
    if not takeoff or not heights:
        return None
    result = dict(takeoff_median_m=round(median(takeoff), 3), takeoff_min_m=round(min(takeoff), 3),
                  takeoff_max_m=round(max(takeoff), 3), survey_median_m=round(median(heights.values()), 3))
    result["difference_m"] = round(result["takeoff_median_m"] - result["survey_median_m"], 3)
    run.summary(f"높이 사전 점검: 이륙 지점(사진 Z - RelativeAltitude) 중앙값 {result['takeoff_median_m']} m "
                f"[{result['takeoff_min_m']} ~ {result['takeoff_max_m']}], 측량점 높이 중앙값 {result['survey_median_m']} m, "
                f"차이 {result['difference_m']} m")
    if abs(result["difference_m"]) > limit:
        run.warn("height_reference",
                 f"사진 높이와 측량점 높이가 {result['difference_m']} m 다릅니다(경고 기준 {limit:g} m). "
                 "지오이드 누락·이중 적용, 측량 높이 종류(타원체고/표고) 오류를 먼저 확인하세요. "
                 "이륙 지점이 현장보다 크게 높거나 낮아도 생길 수 있습니다")
    return result


def verify_ab(cfg, run, stage, args):
    a = read_project(run, "A", args.a)
    b = read_project(run, "B", args.b)
    counts = check_inside(run, "A", a)
    check_inside(run, "B", b)
    compare(run, a, b)
    selection_files = None
    if args.selection:
        selection_files = check_selection(run, args.selection, a)
    else:
        run.warn("no_selection", "--selection이 없어 make-geo 선정 실행과의 대조를 생략했습니다")
    if args.gcp_run:
        check_gcp_run(run, args.gcp_run, a, selection_files)
    else:
        run.warn("no_gcp_run", "--gcp-run이 없어 make-gcp 실행 기록과의 대조를 생략했습니다")
    if run.errors:
        return
    heights = height_precheck(cfg, run, args.a, a)
    data = dict(version=1, kpg=__version__, projects=dict(A=str(args.a), B=str(args.b)), height_precheck=heights,
                selection=str(args.selection) if args.selection else None,
                gcp_run=str(args.gcp_run) if args.gcp_run else None,
                files=a["hashes"], images=a["images"], counts=counts)
    (stage / "ab_manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    run.summary(f"A/B 입력 동일: 사진 {counts['photos']}장, GCP {counts['gcp']}점, 검사점 {counts['check']}점, "
                f"마킹 관측 {counts['observations']}개")
    run.summary(f"gcp_list.txt SHA256={a['hashes']['gcp_list.txt']}")
    run.summary(f"geo.txt      SHA256={a['hashes']['geo.txt']}")
    return "A/B 프로젝트 입력 동일" + ("" if args.selection and args.gcp_run else " (출처 대조 일부 생략)")
