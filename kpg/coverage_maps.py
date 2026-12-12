"""검수 격자를 북쪽이 위인 같은 축척의 세 장으로 그린다."""
import csv
from itertools import islice
import math

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError
from .coverage_camera import check


def render(folder, t, domain, views, density, flags, photos, s, cancel):
    face = _korean_font()
    if not face:
        raise InputError("검수 지도에 맑은 고딕 또는 Noto Sans CJK KR 글꼴이 필요합니다")
    fonts = {size: ImageFont.truetype(face[0], size, index=face[1]) for size in (19, 22, 26, 38)}
    cols, rows = s["width"], s["height"]
    scale = min(1070/cols, 748/rows)
    w, h = max(1, round(cols*scale)), max(1, round(rows*scale))
    x0, y0 = (1200-w)//2, 222+(748-h)//2
    ink, muted, teal = "#142e40", "#4c6676", "#00766c"
    palette = ("#e76a61", "#f4a556", "#e8d578", "#55c2a2", "#4485bf", "#766ac0")
    for key in ("coverage", "density", "review"):
        check(cancel)
        image = Image.new("RGB", (1200, 1280), "white")
        draw = ImageDraw.Draw(image)

        def text(x, y, value, size=22, color=ink, anchor="lm"):
            draw.text((x, y), value, fill=color, font=fonts[size], anchor=anchor)

        if key == "coverage":
            title = "사진별 촬영 위치와 추정 중복도"
            sub = (f"정렬 {s['aligned']}장   /   미정렬 {s['missing']}장   /   정렬 미확인 {s['unknown']}장"
                   f"   /   투영 가능 {s['projected']}장")
            legends = list(zip(palette, ("0장", "1장", "2장", "3장", "4장", "5장 이상")))
            values = np.clip(views, 0, 5)
            if not s["estimated"]:
                legends = [("#c7d1da", "중복도 미산정")]
            notes = ["원은 촬영 위치, 화살표는 사진 위쪽을 가리킵니다. 비행 방향과 다를 수 있습니다.",
                     "격자 중심이 화면에 들어오는 사진 수를 추정했습니다. 가림과 실제 매칭 성공 여부는 반영하지 않습니다."]
        elif key == "density":
            title = "밀집 점군 분포"
            sub = f"검사 범위 {s['in_grid_points']:,}점   /   격자 밀도 중앙값 {s['median_density']:,.1f}점/m²   /   빈 칸 {s['empty_cells']:,}개"
            legends = list(zip(palette, ("빈 칸", "0 초과", "10 이상", "20 이상", "100 이상", "300 이상")))
            values = np.digitize(density, [10, 20, 100, 300]) + 1
            values[density == 0] = 0
            notes = [f"밀도 기준 {s['min_density']:g}점/m²   ·   보류된 점을 제외한 전체 분류의 점 수를 격자 면적으로 나눕니다.",
                     "공백은 정사사진 안에서 점을 찾지 못한 칸입니다. 지면 분류 2만의 밀도와 다릅니다."]
        else:
            title = "재촬영 검토 구역"
            sub = (f"취약 {s['weak_cells']:,}칸   /   {s['areas']:,}구역   /   "
                   f"검토 기준 {s['min_views']}장 미만 또는 {s['min_density']:g}점/m² 미만")
            legends = list(zip(("#397d78", "#edcd69", "#ec9351", "#de574e", "#9759b0", "#e972a6"),
                               ("신호 없음", "중복 부족", "저밀도", "둘 다 부족", "점군 공백", "영상 공백")))
            values = flags & 3
            values[flags & 4 != 0] = 4
            values[flags & 8 != 0] = 5
            notes = ["영상 공백과 점군 공백을 우선 표시합니다. 번호는 큰 구역의 대표점입니다. 전체 목록은 areas.csv를 확인하세요.",
                     "수면·수목·가림과 처리 오류도 원인이 됩니다. 원본과 현장 범위를 확인한 뒤 추가 촬영 여부를 결정하세요."]
            if not s["estimated"]:
                sub = f"취약 {s['weak_cells']:,}칸   /   {s['areas']:,}구역   /   카메라 자료 부족으로 중복도 미산정"
        draw.rectangle((0, 0, 1199, 12), fill=teal)
        text(52, 62, "KPG   /   사진측량 검수", 22, teal)
        text(1148, 62, f"{s['crs']}    ·    격자 {t.a:g} m    ·    북쪽 ↑", 22, muted, "rm")
        text(52, 120, title, 38)
        text(52, 177, sub, 26, muted)
        draw.rectangle((50, 207, 1150, 986), fill="#edf2f5")
        colors = np.array([ImageColor.getrgb(color) for color, _ in legends], dtype=np.uint8)
        rgb = colors[values]
        rgb[~domain] = (237, 242, 245)
        image.paste(Image.fromarray(rgb).resize((w, h), Image.Resampling.NEAREST), (x0, y0))
        if key == "review":
            # 좁은 곳에서 번호가 서로 겹치면 넓은 구역을 우선한다.
            placed = []
            with (folder / "areas.csv").open(encoding="utf-8-sig", newline="") as table:
                for area in islice(csv.DictReader(table), 12):
                    px = x0+(float(area["easting_m"])-t.c)/t.a*scale
                    py = y0+(t.f-float(area["northing_m"]))/t.a*scale
                    radius = 18 + max(0, len(area["area_id"])-2)*6
                    if any(math.hypot(px-u, py-v) < radius+r+5 for u, v, r in placed):
                        continue
                    placed.append((px, py, radius))
                    draw.ellipse((px-radius, py-radius, px+radius, py+radius), fill=ink, outline="white", width=2)
                    text(px, py, area["area_id"], 19, "white", "mm")
        if key == "coverage":
            for p in photos:
                if "easting_m" not in p:
                    continue
                px = x0+(p["easting_m"]-t.c)/t.a*scale
                py = y0+(t.f-p["northing_m"])/t.a*scale
                if not (x0 <= px <= x0+w and y0 <= py <= y0+h):
                    continue
                size = 9 if len(photos) <= 100 else 4
                if p["heading_deg"] is not None:
                    a = math.radians(p["heading_deg"])
                    tip = (px+size*3*math.sin(a), py-size*3*math.cos(a))
                    draw.line((px, py, *tip), width=5, fill="white")
                    draw.line((px, py, *tip), width=3, fill=ink)
                    draw.polygon([tip, *((px+size*1.8*math.sin(a+b), py-size*1.8*math.cos(a+b))
                                         for b in (-.37, .37))], fill=ink)
                draw.ellipse((px-size, py-size, px+size, py+size), fill=ink, outline="white", width=2)
        for i, (color, caption) in enumerate(legends):
            x = 54+i*1092//len(legends)
            draw.rectangle((x, 1019, x+24, 1043), fill=color)
            text(x+36, 1030, caption)
        text(52, 1102, notes[0], 19)
        text(52, 1140, notes[1], 19)
        draw.line((52, 1189, 1148, 1189), fill="#c9d6df")
        text(52, 1227, f"검사 {s['cells']:,}칸   ·   회색은 검사 밖   ·   확인 사항 {len(s['warnings'])}건", 19, muted)
        # 인쇄 크기와 무관하게 쓸 수 있는 1·2·5 계열 막대 축척.
        target = 195*t.a/scale
        unit = 10**math.floor(math.log10(target))
        length = max(m*unit for m in (1, 2, 5) if m*unit <= target)
        left = 1148-length*scale/t.a
        draw.line([(left, 1227), (left, 1238), (1148, 1238), (1148, 1227)], fill=ink, width=3)
        text((left+1148)/2, 1216, f"{length:g} m", 19, ink, "mm")
        image.save(folder / (key+".png"))
