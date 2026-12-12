"""시기별 표고 차의 방향, 집계 범위와 검토 기준을 함께 출력한다."""
import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError
from .earthwork_sections import check
from .report import write_csv


PERIOD = {
    "start": "첫 촬영일", "end": "끝 촬영일", "days": "기간(일)", "area_m2": "공통 면적(㎡)",
    "down_m2": "기준 초과 하강(㎡)", "up_m2": "기준 초과 상승(㎡)", "within_m2": "기준 이내(㎡)",
    "min_m": "최소 변화(m)", "max_m": "최대 변화(m)", "mean_m": "평균 변화(m)", "mean_mm_day": "일평균 변화(mm)",
    "cut_m3": "전체 감소량(㎥)", "fill_m3": "전체 증가량(㎥)", "net_m3": "증가−감소(㎥)",
    "down_m3": "기준 초과 감소량(㎥)", "up_m3": "기준 초과 증가량(㎥)",
}
ZONE = {
    "zone": "검토 구역", "direction": "방향", "cells": "격자 수", "area_m2": "면적(㎡)", "mean_m": "평균 변화(m)",
    "peak_m": "최대 변화점 차이(m)", "volume_m3": "부호 있는 부피(㎥)", "peak_e": "최대 변화점 동(m)", "peak_n": "최대 변화점 북(m)",
}


def _sheet(book, title, fields, rows, cancel):
    ws = book.create_sheet(title)
    ws.freeze_panes = "B2"
    for i in range(1, len(fields) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 24
    ws.append(list(fields.values()))
    for cell in ws[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="13665F")
    for i, row in enumerate(rows):
        if i % 500 == 0:
            check(cancel)
        ws.append([row[k] for k in fields])
    ws.auto_filter.ref = ws.dimensions


def _plot(path, diff, review, t, stats, zones):
    face = _korean_font()
    if not face:
        raise InputError("시기별 변화 지도에 맑은 고딕 또는 Noto Sans CJK KR 글꼴이 필요합니다")
    fonts = {s: ImageFont.truetype(face[0], s, index=face[1]) for s in (20, 23, 28, 36)}
    image = Image.new("RGB", (1340, 968), "#f5f8fa")
    draw = ImageDraw.Draw(image)
    ink, muted, teal = "#112f42", "#496673", "#07786e"
    cold, hot = "#1b639c", "#c3532f"

    def text(x, y, msg, size=23, color=ink, align="lm"):
        draw.text((x, y), msg, fill=color, font=fonts[size], anchor=align)

    last = stats["periods"][-1]
    limit = stats["threshold_m"]
    text(44, 51, "시기별 지형 변화", 36)
    text(1296, 54, f"{last['start']}    →    {last['end']}   /   {last['days']:,}일", 28, teal, "rm")
    text(44, 110, "표고 차이 (이후 − 이전)     ·     북쪽이 위     ·     모든 촬영일의 공통 유효 격자", 23, muted)
    w, h = diff.shape[1] * t.a, diff.shape[0] * -t.e
    scale = min(822/w, 574/h)
    width, height = max(1, round(w*scale)), max(1, round(h*scale))
    left, top = 40 + (822-width)//2, 148+(574-height)//2
    # 지형 종횡비를 유지한다. 표시와 별도로 원래 해상도의 변화량과 구역 번호를 제공한다.
    colors = np.full((*diff.shape, 3), (224, 230, 232), dtype=np.uint8)
    colors[~np.isfinite(diff)] = [57, 73, 86]
    upper = max(abs(last["max_m"]), abs(last["min_m"]), limit)
    for mask, a, b in ((review < 0, [132, 194, 230], [8, 69, 132]),
                       (review > 0, [253, 191, 139], [168, 47, 23])):
        if mask.any():
            level = (np.abs(diff[mask]) - limit) / (upper - limit)
            colors[mask] = np.array(a) + level[:, None] * (np.array(b) - a)
    image.paste(Image.fromarray(colors).resize((width, height), Image.Resampling.NEAREST), (left, top))
    placed = []
    for z in sorted(zones, key=lambda row: -row["area_m2"])[:30]:
        x = left + round((z["peak_e"] - t.c)/w*width)
        y = top + round((t.f - z["peak_n"])/h*height)
        if any(abs(x-i) < 73 and abs(y-j) < 38 for i, j in placed):
            continue
        placed.append((x, y))
        r = max(18, len(str(z["zone"]))*7+5)
        draw.rounded_rectangle((x-r, y-16, x+r, y+16), 10, fill="#ffffff", outline=ink, width=2)
        text(x, y, str(z["zone"]), 20, ink, "mm")
    draw.rectangle((898, 146, 1297, 728), fill="white")
    text(925, 188, f"전체 기간   /   검토 {len(zones):,}구역", 28, teal)
    for i, (title, number, color) in enumerate((
        ("공통 면적", f"{last['area_m2']:,.2f} ㎡", ink), ("하강 면적", f"{last['down_m2']:,.2f} ㎡", cold),
        ("상승 면적", f"{last['up_m2']:,.2f} ㎡", hot), ("전체 감소", f"{last['cut_m3']:,.3f} ㎥", cold),
        ("전체 증가", f"{last['fill_m3']:,.3f} ㎥", hot), ("순변화", f"{last['net_m3']:+,.3f} ㎥", ink))):
        y = 246 + i*59
        text(925, y, title, 23, muted)
        text(1271, y, number, 23 if len(number) < 17 else 20, color, "rm")
    draw.line((925, 583, 1271, 583), fill="#c6d7df")
    text(925, 617, f"변화 기준    ±{limit:g} m", 23)
    text(925, 662, f"최소 표기 면적    {stats['min_area_m2']:g} ㎡", 23)
    text(925, 702, f"격자    {t.a:g} × {-t.e:g} m", 20, muted)
    for i, (name, color) in enumerate((("하강", cold), ("상승", hot), ("기준 이내", "#e0e6e8"), ("결측", "#394956"))):
        x = 44 + i * 206
        draw.rectangle((x, 765, x+26, 788), fill=color)
        text(x+39, 777, name, 23)
    text(44, 836, "지도 숫자는 주요 구역의 최대 변화점입니다. 하강·상승 면적에는 변화 기준을 넘은 칸을 모두 포함합니다.", 20, muted)
    text(44, 876, "전체 부피는 작은 변화도 합산합니다. 지표 변화의 원인은 현장 기록과 독립 검사점으로 확인하세요.", 20, muted)
    text(44, 924, f"KPG    /    {stats['valid_cells']:,}칸 유효 · {stats['cells']-stats['valid_cells']:,}칸 제외"
         + ("    /    일부만 겹치는 자료입니다" if stats["partial_overlap"] else ""), 20, teal)
    image.save(path)


def publish(folder, diff, review, trans, stats, zones, cancel):
    check(cancel)
    _plot(folder / "change.png", diff, review, trans, stats, zones)
    book = Workbook()
    note = book.active
    note.title = "검토 조건"
    note.column_dimensions["A"].width = 27
    note.column_dimensions["B"].width = 99
    for key, value in [
        ("높이 차이", "나중 시기에서 앞 시기를 뺀 값입니다. 하강은 음수, 상승은 양수입니다."),
        ("좌표계", stats["crs"]), ("공통 표고 기준", stats["datum"]),
        ("변화 기준 (m)", stats["threshold_m"]), ("최소 구역 면적 (㎡)", stats["min_area_m2"]),
        ("일부만 겹침", "예" if stats["partial_overlap"] else "아니요"),
        ("공통 유효 칸", stats["valid_cells"]), ("공통 범위 칸", stats["cells"]),
        ("시기 순서별 결측 칸", ", ".join(str(v) for v in stats["missing_by_date"])),
        ("부피", "전체 변화량과 기준 초과 칸의 변화량을 구분합니다. 순변화는 증가량에서 감소량을 뺀 값입니다."),
        ("기간", "마지막 행은 첫 촬영일부터 최종일까지입니다. 기간별 증가량이나 감소량을 단순 합산하지 마세요."),
        ("검토 구역", "전체 기간의 변화 기준을 초과하는 같은 부호의 8방향 연결 구역입니다. 면적 제한은 구역에만 씁니다."),
        ("현장 대조", "토공이나 침하를 판정하기 전에 표고 기준, 정합 오차, 수목과 장비 등 지표 상태를 대조하세요.")]:
        note.append([key, value])
        if isinstance(value, str):
            note.cell(note.max_row, 2).data_type = "s"
    for title, fields, rows, filename in (("기간별 변화", PERIOD, stats["periods"], "periods"),
                                           ("검토 구역", ZONE, zones, "zones")):
        _sheet(book, title, fields, rows, cancel)
        write_csv(folder / (filename + ".csv"), fields, rows)
    check(cancel)
    book.save(folder / "changes.xlsx")
