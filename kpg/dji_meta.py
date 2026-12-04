from collections import Counter
from statistics import median
from xml.etree import ElementTree

from PIL import Image

from .config import InputError, boolean, number
from .report import write_csv

XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\0"
EXTENDED_HEADER = b"http://ns.adobe.com/xmp/extension/\0"
DJI_NS = "http://www.dji.com/drone-dji/1.0/"
STD_TAGS = ("RtkStdLat", "RtkStdLon", "RtkStdHgt")
XMP_TAGS = (
    "GpsLatitude", "GpsLongitude", "AbsoluteAltitude", "RelativeAltitude", "AltitudeType",
    "RtkFlag", *STD_TAGS, "GimbalYawDegree", "GimbalPitchDegree", "GimbalRollDegree",
    "FlightYawDegree", "FlightPitchDegree", "FlightRollDegree", "ImageSource", "SurveyingMode", "DewarpFlag",
)
FIELDS = (
    "image", "path", "width", "height", "orientation", "camera_model", "capture_time",
    "latitude", "longitude", "latitude_source", "longitude_source", *XMP_TAGS,
    "missing_dji_tags", "unknown_dji_tags",
)


def dji_tags(segments):
    tags = {}
    for marker, packet in segments:
        if marker != "APP1":
            continue
        if packet.startswith(EXTENDED_HEADER):
            raise InputError("확장 XMP 패킷은 지원하지 않습니다. 표준 APP1 XMP를 확인하세요")
        if not packet.startswith(XMP_HEADER):
            continue
        root = ElementTree.fromstring(packet[len(XMP_HEADER):].strip(b"\x00 \r\n\t"))
        for element in root.iter():
            items = list(element.attrib.items())
            if element.text and element.text.strip():
                items.append((element.tag, element.text))
            for tag, value in items:
                if not tag.startswith("{" + DJI_NS + "}"):
                    continue
                name = tag.split("}", 1)[1]
                value = value.strip()
                if name in tags and tags[name] != value:
                    raise InputError(f"XMP 태그 값 충돌: {name}")
                tags[name] = value
    return tags


def gps_degrees(gps, coord, ref, directions):
    if coord not in gps or ref not in gps:
        return None
    sign = gps[ref]
    if isinstance(sign, bytes):
        sign = sign.decode("ascii")
    if sign not in directions or len(gps[coord]) != 3:
        raise InputError("EXIF GPS 도분초 또는 방위 표기가 잘못되었습니다")
    deg, minutes, seconds = (float(number(float(v), "EXIF GPS")) for v in gps[coord])
    if deg < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise InputError("EXIF GPS 도분초 범위 오류")
    result = deg + minutes / 60 + seconds / 3600
    return -result if sign == directions[1] else result


def photo_data(path, metadata=True):
    with Image.open(path) as image:
        # DJI M4E 원본은 본 영상 뒤에 미리보기 영상이 붙은 MPO(CIPA DC-007)다.
        # Pillow는 이를 "MPO"로 식별하며, 첫 프레임이 본 영상이고 크기·EXIF·XMP도 첫 프레임 것이다.
        if image.format not in ("JPEG", "MPO"):
            raise InputError("JPG 확장자의 내용이 JPEG가 아닙니다")
        exif = image.getexif()
        row = dict(image=path.name, path=path, width=image.width, height=image.height,
                   orientation=exif.get(274))
        if not metadata:
            return row
        tags = dji_tags(image.applist)
        row.update({key: tags.get(key) for key in XMP_TAGS})
        row["missing_dji_tags"] = "|".join(key for key in XMP_TAGS if not tags.get(key))
        row["unknown_dji_tags"] = "|".join(sorted(tags.keys() - set(XMP_TAGS)))
        exif_ifd = exif.get_ifd(34665)
        row["capture_time"] = exif_ifd.get(36867) or exif.get(36867) or exif.get(306)
        row["camera_model"] = exif.get(272)
        gps = exif.get_ifd(34853)
        for key, tag, coord, ref, directions in (
            ("latitude", "GpsLatitude", 2, 1, ("N", "S")),
            ("longitude", "GpsLongitude", 4, 3, ("E", "W")),
        ):
            if tags.get(tag):
                row[key], row[key + "_source"] = tags[tag], "XMP"
            else:
                row[key] = gps_degrees(gps, coord, ref, directions)
                row[key + "_source"] = "EXIF" if row[key] is not None else None
        return row


def load_photos(cfg, run, metadata=True):
    folder = cfg.file("photos", "dir")
    run.track(folder)
    if not folder.is_dir():
        raise InputError(f"사진 폴더가 아닙니다: {folder}")
    recursive = boolean(cfg.section("photos").get("recursive", False), "photos.recursive")
    paths = sorted((p for p in folder.glob("**/*" if recursive else "*")
                    if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg")), key=str)
    if not paths:
        run.error("no_photos", f"JPG/JPEG 사진이 없습니다: {folder}")
    rows = []
    names = {}
    for path in paths:
        row = {"image": path.name, "path": path}
        key = path.name.casefold()
        if key in names:
            emit = run.warn if run.command == "inspect-photos" else run.error
            emit("image_collision", f"Windows 파일명 충돌: {names[key]} / {path}", image=path.name)
        names[key] = path
        if run.command != "inspect-photos" and (
            any(c.isspace() for c in path.name) or path.name.startswith("#") or "\ufeff" in path.name
        ):
            run.error("image_token", "ODX가 원본 사진명을 한 토큰으로 읽을 수 없습니다", image=path.name)
        try:
            run.track(path)
            row = photo_data(path, metadata)
        except (OSError, ValueError, TypeError, ZeroDivisionError, SyntaxError, Image.DecompressionBombError) as exc:
            run.error("photo_read", exc, source=str(path), image=path.name)
        rows.append(row)
    return rows


def camera_key(row):
    return (row.get("camera_model"), row.get("ImageSource"), row.get("width"), row.get("height"))


def check_camera(rows, run):
    """ODX에 함께 넣을 사진이 왜곡 보정 전 원본이고, 같은 카메라·같은 영상 조건인지 검사한다.
    읽기에 실패한 사진(크기 없음)은 이미 오류로 기록됐으므로 건너뛴다."""
    rows = [row for row in rows if row.get("width")]
    for row in rows:
        flag = row.get("DewarpFlag")
        try:
            corrected = number(flag, "DewarpFlag") != 0
        except InputError:
            run.error("dewarp", f"DewarpFlag={flag or '(없음)'}: 왜곡 보정 전 원본인지 확인할 수 없습니다",
                      image=row["image"])
            continue
        if corrected:
            run.error("dewarp", f"DewarpFlag={flag}: 왜곡 보정된 영상입니다. 원본(DewarpFlag=0)을 쓰세요",
                      image=row["image"])
    groups = Counter(camera_key(row) for row in rows)
    if len(groups) > 1:
        detail = "; ".join(f"모델 {m}, {src}, {w}x{h}: {n}장" for (m, src, w, h), n in groups.most_common())
        main = groups.most_common(1)[0][0]
        for row in rows:
            if camera_key(row) != main:
                run.error("camera_mix", f"카메라·영상 조건이 섞여 있습니다 ({detail})", image=row["image"])


def coordinates(row):
    """ODX 입력과 교차검사에 쓰는 (경도, 위도). 두 성분이 모두 DJI XMP에서 온 경우만 허용한다.
    출처가 섞이면(예: 위도 XMP, 경도 EXIF) 서로 다른 측위 결과가 한 좌표로 합쳐질 수 있다."""
    sources = (row.get("latitude_source"), row.get("longitude_source"))
    if sources != ("XMP", "XMP"):
        raise InputError(f"위도·경도가 모두 DJI XMP에 있어야 합니다(위도 {sources[0] or '없음'}, "
                         f"경도 {sources[1] or '없음'}). 사진 원본 여부를 확인하세요")
    lat = float(number(row.get("latitude"), "위도"))
    lon = float(number(row.get("longitude"), "경도"))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise InputError(f"위경도 범위 오류: {lat}, {lon}")
    return lon, lat


def inspect(cfg, run):
    photos = load_photos(cfg, run)
    write_csv(run.path / "photos_meta.csv", FIELDS, photos)
    stats = {tag: [] for tag in STD_TAGS}
    for row in photos:
        for key in ("latitude", "longitude", "AbsoluteAltitude", "RelativeAltitude", "RtkFlag",
                    *(tag for tag in XMP_TAGS if tag.endswith("Degree")), *STD_TAGS):
            if row.get(key) in (None, ""):
                continue
            try:
                value = float(number(row[key], key))
                if key in stats:
                    if value <= 0:
                        raise InputError(f"{key}: 0 이하입니다")
                    stats[key].append(value)
                if key in ("latitude", "longitude") and abs(value) > (90 if key == "latitude" else 180):
                    raise InputError(f"{key}: 허용 범위를 벗어났습니다")
            except InputError as exc:
                emit = run.warn if key in stats else run.error
                emit("metadata_value", exc, image=row["image"])
    run.summary(f"사진 {len(photos)}장")
    for tag in ("RtkFlag", "AltitudeType"):
        run.summary(f"{tag} 집계 {dict(Counter(r.get(tag) or '(없음)' for r in photos))}")
    for tag, values in stats.items():
        summary = f"{min(values):g} / {median(values):g} / {max(values):g}" if values else "자료 없음"
        run.summary(f"{tag} 유효 양수 최소 / 중앙 / 최대 (m)  {summary}")
    rotated = sum(r.get("orientation") not in (None, 1) for r in photos)
    absent = sum(r.get("orientation") is None for r in photos)
    run.summary(f"Orientation이 1이 아닌 사진 {rotated}장, 태그 없음 {absent}장")
