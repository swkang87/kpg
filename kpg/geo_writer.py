from math import hypot

from pyproj.exceptions import ProjError

from .config import InputError, choice, number, positive, required
from .crs import Plane, survey_crs
from .dji_meta import STD_TAGS, check_camera, coordinates, load_photos
from .geoid import Heights
from .report import sha256, write_csv, write_lines
from .selection import Selection, geo_names, same_names, write_manifest

DETAIL_FIELDS = (
    "image", "path", "sha256", "latitude", "longitude", "latitude_source", "longitude_source",
    "AltitudeType", "AbsoluteAltitude", "h_ellipsoid_m", "geoid_N_m", "H_orthometric_m", "z_output_m",
    "easting_m", "northing_m", "RtkFlag", *STD_TAGS, "horizontal_accuracy_m", "vertical_accuracy_m",
    "included", "reason",
)


class Rtk:
    def __init__(self, cfg):
        group = cfg.section("rtk")
        self.policy = choice(required(group, "non_fixed_policy"), ("exclude", "downweight"), "non_fixed_policy")
        flags = group.get("fixed_flag_values", [50])
        if not isinstance(flags, list) or not flags:
            raise InputError("fixed_flag_values에 정수 목록이 필요합니다")
        self.fixed = {number(flag, "fixed_flag_values") for flag in flags}
        if any(f != f.to_integral_value() for f in self.fixed):
            raise InputError("fixed_flag_values는 정수여야 합니다")
        self.method = choice(group.get("horizontal_accuracy_method", "max"), ("max", "rss"), "horizontal_accuracy_method")
        self.minimum = positive(group.get("min_accuracy_m", 0.01), "min_accuracy_m")
        if self.policy == "downweight":
            weak = group.get("downweight_accuracy_m", {"horizontal": 5.0, "vertical": 5.0})
            if not isinstance(weak, dict):
                raise InputError("downweight_accuracy_m는 수평·수직 매핑이어야 합니다")
            self.weak = tuple(positive(required(weak, k), k) for k in ("horizontal", "vertical"))
            if min(self.weak) < self.minimum:
                raise InputError("downweight_accuracy_m가 정확도 하한보다 작습니다")

    def accuracy(self, row):
        reasons = []
        flag = row.get("RtkFlag")
        if flag not in (None, ""):
            flag = number(flag, "RtkFlag")
            if flag != flag.to_integral_value():
                raise InputError("RtkFlag는 정수여야 합니다")
        if flag not in self.fixed:
            reasons.append(f"RtkFlag={flag if flag is not None else '(없음)'}")
        std = []
        for tag in STD_TAGS:
            try:
                std.append(positive(row.get(tag), tag))
            except InputError:
                reasons.append(f"{tag}={row.get(tag) or '(없음)'}")
        if reasons:
            return (None if self.policy == "exclude" else self.weak), self.policy + " " + ", ".join(reasons)
        lat, lon, hgt = std
        horizontal = max(lat, lon) if self.method == "max" else hypot(lat, lon)
        return (max(self.minimum, horizontal), max(self.minimum, hgt)), "fixed"


def make_geo(cfg, run, stage, args):
    photos = load_photos(cfg, run)
    details = [{**p, "included": "error", "reason": "설정 또는 입력 검증 미완료"} for p in photos]
    detail_path = run.path / "geo_detail.csv"
    write_csv(detail_path, DETAIL_FIELDS, details)
    plane = Plane(cfg)
    survey_crs(cfg, plane)
    rtk = Rtk(cfg)
    heights = Heights(cfg, run)
    previous = Selection.load(args.selection, args.processing_dir, cfg, run, photos, plane.header)
    lines, selected, excluded = [], [], []
    for d in details:
        name = d["image"]
        try:
            d["sha256"] = run.digest(d["path"])
            accuracy, reason = rtk.accuracy(d)
            d["reason"] = reason
            is_excluded = accuracy is None
            if is_excluded:
                d["included"] = "no"
                excluded.append(name + "\t" + reason)
            try:
                lon, lat = coordinates(d)
                d["easting_m"], d["northing_m"] = plane.forward(lon, lat)
                h, n, H, z = heights.convert(d, lon, lat)
                d.update(h_ellipsoid_m=h, geoid_N_m=n, H_orthometric_m=H, z_output_m=z)
            except (InputError, ProjError) as exc:
                if not is_excluded:
                    raise
                d["reason"] += f" / 좌표·높이 미사용: {exc}"
            if is_excluded:
                run.record("EXCLUDED", "rtk", d["reason"], image=name)
                continue
            ha, va = accuracy
            d.update(included="yes", horizontal_accuracy_m=ha, vertical_accuracy_m=va)
            if reason != "fixed":
                run.warn("downweight", reason, image=name)
            selected.append(name)
            lines.append(f"{name} {d['easting_m']:.6f} {d['northing_m']:.6f} {z:.6f} nan nan nan {ha} {va}")
        except (ValueError, OSError, ProjError) as exc:
            d.update(included="error", reason=str(exc))
            run.error("geo_photo", exc, image=name)
    check_camera([d for d in details if d["included"] == "yes"], run)
    write_csv(detail_path, DETAIL_FIELDS, details)
    # Exclusion reasons remain available even if no candidate file can be published.
    write_lines(run.path / "excluded_photos.txt", excluded)
    run.summary(f"사진 {len(details)}장, 포함 {len(selected)}장, RTK 정책 제외 {len(excluded)}장")
    if not selected:
        run.error("empty_selection", "포함할 사진이 없습니다")
    if run.errors:
        return
    if previous:
        same_names(set(selected), previous.names, "현재 RTK 선정과 전달받은 목록 불일치")
    write_lines(stage / "geo.txt", [plane.header, *lines])
    same_names(geo_names((stage / "geo.txt").read_text(encoding="utf-8"), plane.header), set(selected), "geo 재독해")
    if previous and (sha256(stage / "geo.txt") != previous.geo_hash or heights.mode != previous.mode):
        raise InputError("선정 당시와 geo.txt 또는 높이 모드가 다릅니다. 현재 설정으로 다시 선정하세요")
    write_lines(stage / "selected_photos.txt", selected)
    write_manifest(cfg, run, stage, plane.header, heights.mode)
    if heights.mode == "constant_n":
        return "고정 N 시험 확인용"
    return "처리 폴더와 대조한 A/B 사진 위치 입력" if previous else "처리 폴더 대조 전 후보"
