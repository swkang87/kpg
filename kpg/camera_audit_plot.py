"""카메라 초기 위치·보정 위치의 평면 변위와 사진별 연결점 RMS를 같은 장에 표시한다."""
import math

from PIL import Image, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError


def _fmt(value, digits=3):
    return "미산정" if value is None else f"{value:,.{digits}f}"


def draw(path, stats, rows):
    face = _korean_font()
    if not face:
        raise InputError("카메라 검수 지도에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    fonts = {s: ImageFont.truetype(face[0], s, index=face[1]) for s in (19, 21, 24, 33, 41)}
    ink, muted, teal, rust, blue = "#122f46", "#4a6679", "#04756d", "#ad451d", "#255994"
    image = Image.new("RGB", (1280, 1410), "white")
    d = ImageDraw.Draw(image)

    def text(x, y, value, size=21, color=ink, anchor="lm", limit=1165):
        font = fonts[size]
        value = str(value)
        if d.textlength(value, font=font) > limit:
            value = value[:100]
            while d.textlength(value+"…", font=font) > limit:
                value = value[:-1]
            value += "…"
        d.text((x, y), value, font=font, fill=color, anchor=anchor)

    d.rectangle((0, 0, 1279, 13), fill=teal)
    text(54, 64, "KPG    /    사진측량 검수", 21, teal)
    text(1225, 64, stats["crs"], 21, muted, "rm", 570)
    text(54, 128, "카메라 보정과 연결점 재투영", 41)
    text(54, 188, "같은 정렬 자료 안에서 위치 변화와 영상 잔차를 검토합니다. 측량 정확도는 독립 검사점으로 확인하세요.", 21, muted)
    cards = [("사진 정렬", f"{stats['aligned']:,} / {stats['photos']:,}장"),
             ("초기 GPS 대조", f"{stats['gps_pairs']:,}장"),
             ("연결점 관측", f"{stats['observations']:,}건" if stats["observations"] else "미산정"),
             ("전체 관측 RMS", _fmt(stats["rmse_px"]) + (" px" if stats["observations"] else ""))]
    for i, (label, value) in enumerate(cards):
        x = 54+i*296
        d.rounded_rectangle((x, 230, x+282, 351), radius=14, fill="#edf5f6")
        text(x+20, 262, label, 19, muted)
        text(x+20, 312, value, 33, teal, limit=254)

    text(54, 414, "보정 광심 위치와 수평 변위", 24)
    text(1225, 414, "도북 ↑    /    화살표는 초기 GPS에서 보정 위치 방향", 19, muted, "rm")
    d.rectangle((54, 453, 808, 870), fill="#f1f5f8")
    points = [p for p in rows if "easting_m" in p]
    if points:
        ex, ny = ([p[k] for p in points] for k in ("easting_m", "northing_m"))
        e0, n0 = (min(ex)+max(ex))/2, (min(ny)+max(ny))/2
        scale = min(570/max(max(ex)-min(ex), .001), 250/max(max(ny)-min(ny), .001), 100)
        biggest = max((p.get("horizontal_m", 0.) for p in points), default=0)
        factor = min(1000, 48/max(scale*biggest, 1e-9)) if biggest else 1.
        radius = 6 if len(points) < 80 else 3
        for p in points:
            x = 431 + scale*(p["easting_m"]-e0)
            y = 650 - scale*(p["northing_m"]-n0)
            if "gps_easting_m" in p:
                dx, dy = (p["easting_m"]-p["gps_easting_m"])*scale*factor, (p["gps_northing_m"]-p["northing_m"])*scale*factor
                length = math.hypot(dx, dy)
                if length > 2*radius:
                    tail = x-dx, y-dy
                    d.line([tail, (x, y)], fill=rust, width=3)
                    d.ellipse((tail[0]-4, tail[1]-4, tail[0]+4, tail[1]+4), fill="white", outline=rust, width=2)
                    angle = math.atan2(dy, dx)
                    d.polygon([(x, y), *((x-14*math.cos(angle+a), y-14*math.sin(angle+a))
                                         for a in (-.38, .38))], fill=rust)
            d.ellipse((x-radius, y-radius, x+radius, y+radius), fill=blue, outline="white")
        text(76, 841, f"파란 점  보정 광심    /    주황색  수평 변위 길이 {factor:.3g}배", 19, muted)
    else:
        text(430, 650, "위치 미산정", 24, muted, "mm")
    details = (("가장 큰 3차원 변위 (m)", _fmt(stats["max_position_m"])),
               ("변위 기준 초과 사진", "기준 미지정" if stats["position"] is None else _fmt(stats["position_exceeded"], 0)),
               ("평균 재투영 잔차 (px)", _fmt(stats["mean_px"])),
               (f"{stats['residual']:g} px 초과 관측", _fmt(stats["over_limit"], 0)))
    for i, (name, value) in enumerate(details):
        y = 478+i*103
        text(856, y, name, 19, muted)
        text(856, y+44, value, 33, ink)

    text(54, 933, "사진별 연결점 RMS  (px)", 24)
    text(1225, 933, "큰 순서로 최대 6장    /    전체 목록은 camera_positions.csv", 19, muted, "rm")
    top = sorted((p for p in rows if p.get("rmse_px") is not None),
                 key=lambda p: (-p["rmse_px"], p["image"]))[:6]
    if not top:
        text(54, 1048, "관측을 재계산할 수 없습니다. camera_diagnostics.csv에서 원인을 확인하세요.", 21, muted)
    for i, p in enumerate(top):
        y = 994+i*44
        text(54, y, p["image"], 19, limit=493)
        d.rectangle((565, y-9, 1110, y+9), fill="#e5edf2")
        if p["rmse_px"]:
            d.rectangle((565, y-9, 565+545*p["rmse_px"]/top[0]["rmse_px"], y+9), fill=teal)
        text(1225, y, _fmt(p["rmse_px"]), 21, ink, "rm")
    d.line((54, 1270, 1225, 1270), fill="#cedae4")
    note = stats["warnings"][0] if stats["warnings"] else "초기 위치는 OpenSfM에 입력된 GPS이며 사진 원본 EXIF와 다를 수 있습니다."
    text(54, 1311, note, 19, rust if stats["warnings"] else muted)
    text(54, 1354, f"확인 사항 {len(stats['warnings'])}건   ·   타이포인트 잔차는 제외 기준을 적용하지 않은 전체 유효 관측으로 계산했습니다.", 19, muted)
    image.save(path)
