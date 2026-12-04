from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
from math import hypot
from statistics import median
import ntpath
from pathlib import PureWindowsPath
import re
import unicodedata

from PIL import Image, ImageDraw
from pyproj.exceptions import ProjError

from .config import InputError, number, positive
from .crs import Plane
from .dji_meta import check_camera, coordinates, load_photos
from .marks import Names, marks
from . import __version__
from .report import sha256 as file_sha256, write_csv, write_lines
from .selection import Selection
from .survey import read_survey


def preview_names(points):
    result, used = {}, set()
    for key, p in points.items():
        name = p.label
        canonical = unicodedata.normalize("NFC", name).casefold()
        reserved = ntpath.isreserved(name) if hasattr(ntpath, "isreserved") else PureWindowsPath(name).is_reserved()
        invalid = (re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((" ", "."))
                   or reserved or len(name.encode("utf-16-le")) > 160)
        if invalid or canonical in used:
            name = "_점_" + sha256(p.label.encode("utf-8")).hexdigest()[:16]
            canonical = name.casefold()
            while canonical in used:
                name += "_"
                canonical = name.casefold()
        result[key] = name
        used.add(canonical)
    return result


def previews(stage, observations, points, dirs):
    index = []
    for key, images in observations.items():
        if not images:
            continue
        def distance(obs):
            photo, x, y = obs
            return hypot((float(x) + 0.5) / photo["width"] - 0.5, (float(y) + 0.5) / photo["height"] - 0.5)
        ordered = sorted(images.values(), key=distance)
        positions = sorted({0, len(ordered) // 2, len(ordered) - 1})
        directory = stage / "preview" / dirs[key]
        directory.mkdir(parents=True)
        for n, i in enumerate(positions, 1):
            photo, x, y = ordered[i]
            with Image.open(photo["path"]) as source:
                cx, cy = round(float(x)), round(float(y))
                left, top = max(cx - 80, 0), max(cy - 80, 0)
                crop = source.crop((left, top, min(cx + 81, source.width), min(cy + 81, source.height))).convert("RGB")
            dx, dy = cx - left, cy - top
            draw = ImageDraw.Draw(crop)
            for a, b in ((-12, -2), (2, 12)):
                draw.line((dx+a, dy, dx+b, dy), fill=(255, 35, 35))
                draw.line((dx, dy+a, dx, dy+b), fill=(255, 35, 35))
            dest = directory / f"{n:02}.png"
            crop.save(dest)
            index.append(dict(point=points[key].label, image=photo["image"], px=x, py=y,
                              file=dest.relative_to(stage).as_posix()))
    write_csv(stage / "preview_index.csv", ("point", "image", "px", "py", "file"), index)


def verify_gcp(path, header, expected, selected):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != header or len(lines) != len(expected) + 1:
        raise InputError("gcp_list.txt 재독해: 헤더 또는 마킹 수 불일치")
    for line, (image, point) in zip(lines[1:], expected, strict=True):
        fields = line.split()
        if len(fields) < 7 or fields[5] != image or " ".join(fields[6:]) != point or image not in selected:
            raise InputError(f"gcp_list.txt 재독해: 사진명·점명 불일치 {line!r}")
        for value in fields[:5]:
            number(value, "gcp_list.txt 수치")


# 측량점과 그 점을 마킹한 사진의 촬영 위치 사이 최대 평면거리(m). 직하 촬영 고도 150 m의
# 사진 모서리까지 거리(약 0.9 x 고도)에 여유를 둔 값이다. 경사 촬영이 많으면 설정으로 늘린다.
DEFAULT_PHOTO_DISTANCE_M = 300
# 검사점 관측 사진 사이 최대 거리(기선)와 촬영 높이의 비. 작으면 높이 방향 교차가 약하다.
DEFAULT_CHECK_BASE_HEIGHT_RATIO = 0.3


def baseline(images, position):
    """관측 사진 투영 위치 사이 최대 거리(m)와, 그 값을 RelativeAltitude 중앙값으로 나눈 비."""
    places = [position(photo) for photo, _, _ in images.values()]
    if len(places) < 2 or any(isinstance(p, Exception) for p in places):
        return None, None
    longest = max(hypot(a[0] - b[0], a[1] - b[1]) for a, b in combinations(places, 2))
    try:
        heights = [float(number(photo.get("RelativeAltitude"), "RelativeAltitude")) for photo, _, _ in images.values()]
    except InputError:
        return longest, None
    height = median(heights)
    return longest, (longest / height if height > 0 else None)


def photo_positions(plane):
    """사진명별 투영 위치 (E, N), 또는 위치를 구할 수 없는 이유(예외)를 한 번만 계산한다."""
    cache = {}

    def position(photo):
        name = photo["image"]
        if name not in cache:
            try:
                cache[name] = plane.forward(*coordinates(photo))
            except (InputError, ProjError, TypeError) as exc:
                cache[name] = exc
        return cache[name]
    return position


def write_gcp_manifest(cfg, run, stage, plane, args, selection, used):
    """gcp_list.txt를 만든 입력의 SHA-256 기록. verify-ab가 A/B 프로젝트와 대조한다."""
    def entry(path):
        return {"path": str(path), "sha256": run.digest(path)}
    group = cfg.section("marks")
    chosen = None
    if selection:
        chosen = {name: run.digest(args.selection / name) for name in ("selection.json", "selected_photos.txt", "geo.txt")}
        chosen["folder"] = str(args.selection)
    data = dict(
        version=1, kpg=__version__, horizontal=plane.header,
        config=entry(cfg.path), marks=entry(cfg.file("marks", "file")), survey=entry(cfg.file("survey", "file")),
        pixel_offset=[str(group.get("pixel_offset_x", 0.0)), str(group.get("pixel_offset_y", 0.0))],
        selection=chosen, processing_dir=str(args.processing_dir) if args.processing_dir else None,
        images={name: run.digest(photo["path"]) for name, photo in sorted(used.items())},
        outputs={"gcp_list.txt": file_sha256(stage / "gcp_list.txt")},
    )
    (stage / "gcp_manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
    run.note(f"gcp_list.txt SHA256={data['outputs']['gcp_list.txt']}")


def make_gcp(cfg, run, stage, args):
    names = Names(cfg)
    plane = Plane(cfg)
    limit = positive(cfg.section("crs").get("max_photo_distance_m", DEFAULT_PHOTO_DISTANCE_M),
                     "crs.max_photo_distance_m")
    min_ratio = positive(cfg.section("marks").get("min_check_base_height_ratio", DEFAULT_CHECK_BASE_HEIGHT_RATIO),
                         "marks.min_check_base_height_ratio")
    # 측량점과 사진 위치를 교차검사하기 위해 XMP 위치까지 읽는다.
    photos = load_photos(cfg, run, metadata=True)
    position = photo_positions(plane)
    images = {names.image(p["image"]): p for p in photos}
    selection = Selection.load(args.selection, args.processing_dir, cfg, run, photos, plane.header)
    selected = selection.names if selection else {p["image"] for p in photos}
    check_camera([p for p in photos if p["image"] in selected], run)
    points = read_survey(cfg, run, names, plane)
    dirs = preview_names(points)
    seen, obs, distances = set(), defaultdict(dict), defaultdict(list)
    lines, expected = [], []
    for where, x, y in marks(cfg, run):
        try:
            key = names.point(where["point"])
        except InputError as exc:
            run.error("empty_point", exc, **where)
            continue
        photo = images.get(names.image(where["image"]))
        valid = True
        if key not in points:
            run.error("missing_point", "측량좌표표에 유효한 점이 없습니다", **where)
            valid = False
        if photo is None:
            run.error("missing_image", "사진 폴더에서 이름이 일치하는 파일을 찾을 수 없습니다", **where)
            continue
        image = photo["image"]
        if (key, image) in seen:
            run.error("duplicate_mark", "같은 사진·같은 점의 중복 마킹", **where)
            valid = False
        seen.add((key, image))
        if image not in selected:
            run.record("EXCLUDED", "excluded_mark", selection.reasons[image], **where)
            continue
        if photo.get("orientation") not in (None, 1):
            run.error("orientation", f"EXIF Orientation={photo['orientation']}, 원본 배열과 마킹 방향 확인 필요", **where)
            valid = False
        if not (0 <= x < photo.get("width", 0) and 0 <= y < photo.get("height", 0)):
            run.error("pixel_bounds", f"보정 후 픽셀 ({x}, {y})이 원본 영상 범위 밖입니다", **where)
            valid = False
        distance = None
        if key in points:
            # 축 반전, 좌표계 오류, 점명 오대응은 측량점을 사진에서 멀리 떨어뜨린다.
            located = position(photo)
            if isinstance(located, Exception):
                run.error("photo_position", f"사진 위치를 구할 수 없어 측량점과 대조할 수 없습니다: {located}", **where)
                valid = False
            else:
                e, n = (float(v) for v in points[key].enh[:2])
                distance = hypot(located[0] - e, located[1] - n)
                if distance > limit:
                    run.error("photo_distance",
                              f"측량점이 마킹 사진의 촬영 위치에서 {distance:.1f} m 떨어져 있습니다(허용 {limit:g} m). "
                              "측량표 X·Y 열 순서, 좌표계, 마킹 점명과 측량 점명의 대응을 확인하세요", **where)
                    valid = False
        if valid:
            point = points[key]
            obs[key][image] = (photo, x, y)
            distances[key].append(distance)
            lines.append(" ".join((*point.enh, format(x, "f"), format(y, "f"), image, point.label)))
            expected.append((image, point.label))
            run.record("OK", "mark", f"출력 {image}, {point.label}; 보정 후 ({x}, {y}); 촬영 위치까지 {distance:.1f} m",
                       **where)

    totals = {"gcp": 0, "check": 0}
    single, multi = 0, 0
    mapping = []
    for key, p in points.items():
        count = len(obs[key])
        if count:
            totals[p.role] += 1
        if p.role == "check":
            single += count == 1
            multi += count >= 2
        if count < 3:
            run.warn("unmarked" if count == 0 else "few_images", f"선정 사진에 남은 마킹 {count}장", point=p.label)
        run.summary(f"{p.label} ({p.role}) 마킹 사진 {count}장")
        farthest = f"{max(distances[key]):.1f}" if distances[key] else ""
        longest, ratio = baseline(obs[key], position)
        if p.role == "check" and count >= 2:
            if ratio is None:
                run.warn("check_geometry", "RelativeAltitude가 없어 검사점 기선/높이 비를 계산하지 못했습니다", point=p.label)
            elif ratio < min_ratio:
                run.warn("weak_check_geometry",
                         f"관측 사진 사이 최대 거리 {longest:.1f} m, 기선/높이 비 {ratio:.2f} < {min_ratio:g}. "
                         "높이 방향 검사가 약합니다. 더 떨어진 사진에도 마킹하세요", point=p.label)
        mapping.append(dict(original=p.raw, output=p.label, role=p.role, marked_images=count,
                            max_photo_distance_m=farthest,
                            max_baseline_m=f"{longest:.1f}" if longest is not None else "",
                            base_height_ratio=f"{ratio:.2f}" if ratio is not None else "",
                            preview_dir=dirs[key]))
    write_csv(run.path / "point_name_map.csv",
              ("original", "output", "role", "marked_images", "max_photo_distance_m", "max_baseline_m",
               "base_height_ratio", "preview_dir"), mapping)
    run.summary(f"마킹된 GCP {totals['gcp']}개, 검사점 {totals['check']}개 (단일 사진 {single}, 2장 이상 {multi})")
    for role, count in totals.items():
        if count == 0:
            run.error("missing_" + role, f"사용할 사진에 마킹된 {role} 점이 0개입니다")
    if 0 < totals["gcp"] < 5:
        run.warn("few_gcps", f"마킹된 GCP가 {totals['gcp']}개입니다")
    if multi == 0:
        emit = run.error if selection else run.warn
        emit("no_multiview_check", "2장 이상의 서로 다른 사진에 남은 검사점이 없어 독립 평가용 입력 확정 불가")
    if run.errors:
        return
    write_lines(stage / "gcp_list.txt", [plane.header, *lines])
    verify_gcp(stage / "gcp_list.txt", plane.header, expected, selected)
    write_gcp_manifest(cfg, run, stage, plane, args, selection,
                       {p["image"]: p for p in photos if p["image"] in selected})
    if args.preview:
        previews(stage, obs, points, dirs)
    if selection and selection.mode == "constant_n":
        run.warn("test_height", "선정된 geo.txt는 고정 N 시험 확인용입니다")
        return "고정 N 시험 확인용"
    return "처리 폴더와 대조한 A/B 마킹 입력" if selection else "전체 원본 기준 GCP 단독 점검"


