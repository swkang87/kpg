"""지형 분석 지도. 좌표가 담긴 수치 격자와 검토용 그림을 구분한다."""
from functools import lru_cache
from math import floor, log10

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import rasterio

from .cad_preview import _korean_font
from .earthwork_sections import check
from .report import write_csv


INK, MUTED, TEAL = "#153342", "#516a77", "#087965"
EMPTY, FLAT = "#253645", "#d6dfe3"
COMPASS = ("#37559e", "#4592cd", "#22a39c", "#99c765", "#ffd676", "#ee9147", "#ca5460", "#9665ab")
DIRECTIONS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
MAPS = (
    ("slope", "경사도", "Slope"),
    ("aspect", "경사 방향", "Aspect"),
    ("hillshade", "음영기복도", "Hillshade"),
    ("flow_direction", "배수 방향", "Drainage direction"),
    ("flow_area", "누적 흐름 면적", "Contributing area"),
    ("depression", "함몰 깊이", "Depression depth"),
)


def _summary(folder, stats):
    fields = [
        ("crs", "투영 좌표계", ""), ("dx", "동서 격자 간격", "m"), ("dy", "남북 격자 간격", "m"),
        ("width", "열 수", "칸"), ("height", "행 수", "칸"), ("cells", "전체", "칸"),
        ("valid_cells", "유효 표고", "칸"), ("missing_cells", "결측 표고", "칸"),
        ("valid_area_m2", "유효 수평 면적", "m²"), ("slope_cells", "경사와 음영 계산 가능", "칸"),
        ("flat_cells", "경사 0", "칸"), ("aspect_cells", "경사 방향 계산 가능", "칸"),
        ("slope_mean_deg", "평균 경사", "도"), ("slope_max_deg", "최대 경사", "도"),
        ("azimuth", "광원 방위각", "도"), ("altitude", "광원 고도각", "도"),
        ("stop_cells", "더 낮은 유효 이웃 없음", "칸"),
        ("max_flow_area_m2", "최대 누적 흐름 면적(자기 칸 포함)", "m²"),
        ("depression_cells", "함몰 깊이 양수", "칸"), ("depression_area_m2", "함몰 면적", "m²"),
        ("max_depth_m", "최대 함몰 깊이", "m"), ("depression_volume_m3", "월류 표고까지의 함몰 체적", "m³"),
    ]
    rows = [dict(key=key, label=title, value=stats[key], unit=unit) for key, title, unit in fields]
    rows.extend([
        dict(key="d8", label="원지형 배수 코드", value="0 정지, 1 동, 2 남동, 4 남, 8 남서, 16 서, 32 북서, 64 북, 128 북동, 255 결측"),
        dict(key="boundary", label="함몰 계산", value="바깥 경계와 결측에 닿는 유효 칸을 열린 경계로 처리"),
        dict(key="scope", label="적용 범위", value="강우, 침투, 배수시설을 반영하지 않은 지형 분석. 빈칸은 계산 불가"),
    ])
    write_csv(folder / "summary.csv", ("key", "label", "value", "unit"), rows)


def _rgb(color):
    return tuple(bytes.fromhex(color[1:]))


def _ramp(fraction, colors):
    stops = np.linspace(0., 1., len(colors))
    channels = np.array([_rgb(c) for c in colors]).T
    lut = np.column_stack([np.interp(np.linspace(0, 1, 256), stops, c) for c in channels])
    return lut[np.clip(np.rint(fraction*255), 0, 255).astype(int)].astype("uint8")


def _fmt(v):
    if v is None:
        return "-"
    if 0 < abs(v) < .01:
        return f"{v:.3g}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def _shade(name, data, stats):
    """반환할 RGB와 범례의 눈금은 동일한 정규화 규칙으로 구성한다."""
    rgb = np.full((*data.shape, 3), _rgb(EMPTY), dtype="uint8")
    ok = data != 255 if name == "flow_direction" else np.isfinite(data)
    v = data[ok]
    if name in ("aspect", "flow_direction"):
        if name == "aspect":
            sectors = ((v+22.5)//45).astype(int) % 8
        else:
            codes = np.full(256, 8)
            codes[[64, 128, 1, 2, 4, 8, 16, 32]] = np.arange(8)
            sectors = codes[v]
        colors = COMPASS + (FLAT,)
        rgb[ok] = np.array([_rgb(c) for c in colors])[sectors]
        return rgb, colors, DIRECTIONS
    if name == "slope":
        colors = ("#dcefe4", "#74cca8", "#299398", "#f0d26e", "#e68243", "#99384a")
        ticks = (0, 5, 15, 30, 45, 90)
        t = np.interp(v, ticks, np.linspace(0., 1., len(ticks)))
    elif name == "hillshade":
        colors = ("#000000", "#ffffff")
        ticks = (0, 51, 102, 153, 204, 255)
        t = v/255
    elif name == "flow_area":
        colors = ("#edf4d6", "#acdcb5", "#48bfb3", "#2689b8", "#343e93", "#5e2274")
        first, last = stats["dx"]*stats["dy"], stats["max_flow_area_m2"]
        ticks = np.geomspace(first, last, 5) if last > first else [first]
        t = np.log(v/first)/np.log(last/first) if last > first else np.zeros_like(v)
    else:
        colors = ("#8ae7ed", "#25a9ce", "#2262b8", "#533093", "#831e65")
        highest = stats["max_depth_m"]
        ticks = np.linspace(0., highest, 5) if highest else [0]
        t = v/(highest or 1)
    rgb[ok] = _ramp(t, colors)
    if name == "depression":
        rgb[data == 0] = _rgb(FLAT)
        if len(ticks) == 1:
            colors = (FLAT, FLAT)
    return rgb, colors, [_fmt(x) for x in ticks]


def _value(name, s, ko):
    if name == "slope":
        return (("평균 " if ko else "Mean ") + _fmt(s["slope_mean_deg"]) + "°    "
                + ("최대 " if ko else "Max ") + _fmt(s["slope_max_deg"]) + "°")
    if name == "aspect":
        return f"{s['aspect_cells']:,}" + ("칸   ·   북쪽 기준 시계 방향" if ko else " cells   ·   clockwise from N")
    if name == "hillshade":
        return (("광원 방위 " if ko else "Azimuth ") + f"{s['azimuth']:g}°    "
                + ("고도 " if ko else "Altitude ") + f"{s['altitude']:g}°")
    if name == "flow_direction":
        return f"D8    ·    {s['stop_cells']:,}" + ("칸 정지" if ko else " stops")
    if name == "flow_area":
        return (("최대 " if ko else "Max ") + _fmt(s["max_flow_area_m2"]) + " m²   ·   "
                + ("로그 눈금" if ko else "log scale"))
    return (("최대 " if ko else "Max ") + _fmt(s["max_depth_m"]) + " m    "
            + ("면적 " if ko else "Area ") + _fmt(s["depression_area_m2"]) + " m²")


def _legend(image, draw, name, colors, ticks, font, ko):
    left, top, width = 76, 910, 1128
    if name in ("aspect", "flow_direction"):
        title = ("평탄" if ko else "Flat") if name == "aspect" else ("정지" if ko else "Stop")
        for i, (label, color) in enumerate(zip((*ticks, title), colors)):
            x = left+i*width//9
            draw.rectangle((x, top, x+width//9-6, top+24), fill=color)
            draw.text((x+width//18, top+51), label, font=font(25), anchor="mm", fill=INK)
    else:
        bar = _ramp(np.linspace(0., 1. if len(ticks) > 1 else 0., width), colors)
        image.paste(Image.fromarray(np.repeat(bar[None], 25, axis=0)), (left, top))
        for i, label in enumerate(ticks):
            x = left+width*(i/(len(ticks)-1) if len(ticks)>1 else .5)
            draw.text((x, top+51), label, font=font(24), anchor="mm", fill=INK)
    unit = {"slope": "°", "hillshade": "0 - 255", "flow_area": "m²", "depression": "m"}.get(name, "")
    if unit:
        draw.text((left+width, top-36), unit, font=font(24), anchor="rm", fill=MUTED)
    if name == "depression":
        draw.rectangle((left+250, top-46, left+273, top-24), fill=FLAT)
        draw.text((left+283, top-35), "함몰 없음" if ko else "No depression", font=font(23), anchor="lm", fill=MUTED)


def _map(folder, index, entry, stats, font, ko):
    name, title, english = entry
    width, height = stats["width"]*stats["dx"], stats["height"]*stats["dy"]
    scale = min(1100/width, 710/height)
    w, h = max(1, round(width*scale)), max(1, round(height*scale))
    with rasterio.open(folder / (name+".tif")) as ds:
        data = ds.read(1, out_shape=(h, w))
    rgb, colors, ticks = _shade(name, data, stats)
    if name == "aspect":
        with rasterio.open(folder / "slope.tif") as ds:
            rgb[ds.read(1, out_shape=(h, w)) == 0] = _rgb(FLAT)

    image = Image.new("RGB", (1280, 1000), "white")
    draw = ImageDraw.Draw(image)
    draw.text((50, 58), f"{index:02}", font=font(36), anchor="lm", fill=TEAL)
    draw.text((130, 58), title if ko else english, font=font(42), stroke_width=1, anchor="lm", fill=INK)
    draw.text((1230, 58), _value(name, stats, ko), font=font(29), anchor="rm", fill=MUTED)
    draw.rectangle((36, 111, 1244, 845), fill="#ecf1f4")
    left, top = (1280-w)//2, (957-h)//2
    image.paste(Image.fromarray(rgb), (left, top))
    draw.text((1216, 146), "N", font=font(25), fill=INK, anchor="mm")
    draw.polygon([(1216, 165), (1204, 208), (1216, 198), (1228, 208)], fill=INK)
    draw.rectangle((76, 864, 99, 886), fill=EMPTY)
    draw.text((110, 875), "결측 · 미산정" if ko else "NoData", font=font(23), fill=MUTED, anchor="lm")
    base = 10**floor(log10(180/scale))
    length = max(v*base for v in (1, 2, 5, 10) if v*base*scale <= 180.000001)
    draw.line((606, 880, 606, 870, 606+length*scale, 870, 606+length*scale, 880), fill=INK, width=3)
    draw.text((590, 873), _fmt(length)+" m", font=font(23), fill=INK, anchor="rm")
    _legend(image, draw, name, colors, ticks, font, ko)
    image.save(folder / (name+".png"), compress_level=3)
    return image


def report(folder, stats, cancel):
    _summary(folder, stats)
    face = _korean_font()

    @lru_cache(maxsize=20)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1]) if face else ImageFont.load_default(size=size)

    ko = bool(face)
    overview = Image.new("RGB", (1696, 2210), "#e4edf1")
    draw = ImageDraw.Draw(overview)
    draw.rectangle((0, 0, 1696, 160), fill=INK)
    draw.text((36, 49), "KPG   /   " + ("지형과 배수 분석" if ko else "Terrain and drainage"),
              font=font(43), fill="white", anchor="lm", stroke_width=1)
    crs = stats["crs"]
    crs = crs if len(crs)<35 else ("투영 좌표계" if ko else "Projected CRS")
    draw.text((1660, 48), crs, font=font(31), fill="#aff3df", anchor="rm")
    dimensions = (f"{stats['width']:,} × {stats['height']:,}    /    "
                  f"{stats['dx']:g} × {stats['dy']:g} m    /    ")
    valid = stats["valid_area_m2"]
    missing = stats["missing_cells"]
    description = (f"유효 면적 {_fmt(valid)} m²    /    결측 {missing:,}칸" if ko else
                   f"Valid area {_fmt(valid)} m²    /    {missing:,} missing cells")
    draw.text((36, 114), dimensions+description, font=font(29), fill="white", anchor="lm")
    for i, entry in enumerate(MAPS):
        check(cancel)
        card = _map(folder, i+1, entry, stats, font, ko)
        overview.paste(card.resize((816, 638), Image.Resampling.LANCZOS), (22+836*(i%2), 182+658*(i//2)))
    footer = ("원지형의 내리막만 추적합니다. 함몰은 외곽과 결측을 열린 경계로 본 결과이며 침수 예측값이 아닙니다." if ko else
              "Downhill only. Edges and NoData are open for depression depth. Not a flood forecast.")
    draw.text((848, 2172), footer, font=font(26), fill=INK, anchor="mm")
    overview.save(folder / "landform.png", compress_level=3)
