"""현장 검토용 대조점 분포와 지표별 수직 오차를 한 장에 그린다."""
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .cad_preview import _korean_font


def draw(folder, report, mesh, samples, sections):
    face = _korean_font()
    if not face:
        raise ValueError("표고 검토 그림에는 한글 글꼴 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다.")
    image = Image.new("RGB", (1200, 1230), "#edf3f6")
    d = ImageDraw.Draw(image)
    ink, muted, blue, green, orange, red = "#143044", "#4b6474", "#2465a6", "#087565", "#a05716", "#ae372f"

    @lru_cache(maxsize=16)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1])

    def text(x, y, value, size=24, color=ink, width=1080, anchor="lm"):
        f = font(size)
        if f.getlength(value) > width:
            while value and f.getlength(value+"…") > width:
                value = value[:-1]
            value += "…"
        d.text((x, y), value, font=f, fill=color, anchor=anchor)

    d.rectangle((0, 0, 1199, 168), ink)
    text(46, 42, "KPG     /     설계 지형   ·   높이 기준과 보완 범위 검토", 26, "#9be4d9")
    text(46, 108, report["status"], 46, "#ffffff")
    text(1144, 105, report["input"].get("engine", "지형 표고 대조"), 27, "#ffffff", 780, "rm")
    text(46, 209, report["assessment"], 26, green if report["transfer_ready"] else red)
    d.rounded_rectangle((33, 250, 1167, 758), 16, "#ffffff")
    text(62, 288, "평면   /   북쪽 ↑", 26)
    text(1138, 288, f"검토 보완점 {len(report['edits'])}개    ·    변경 단면 {report['affected_sections']}개",
         23, muted, anchor="rm")
    xs, ys = zip(*[(p["e_m"], p["n_m"]) for p in samples], *mesh.xyz[:, :2].tolist())
    scale = min(1040 / (max(xs)-min(xs)), 350 / (max(ys)-min(ys)))

    xmid, ymid = (max(xs)+min(xs))/2, (max(ys)+min(ys))/2

    def pixel(e, n):
        return 600 + scale*(e-xmid), 515 - scale*(n-ymid)

    xy = [pixel(*v) for v in mesh.xyz[:, :2]]
    for triangle in mesh.triangles[mesh.accepted]:
        d.polygon([xy[j] for j in triangle], "#eef5f8", "#d5e1e7")
    for i, j in mesh.constraints:
        d.line((xy[i], xy[j]), ink, 4)
    for patch in report["input"].get("patches", []) if report["edits"] else []:
        d.polygon([pixel(*v) for v in patch["boundary"]], outline=orange, width=3)
    for r in sections:
        if r["changed"]:
            x, y = pixel(r["e_m"], r["n_m"])
            d.rectangle((x-6, y-6, x+6, y+6), fill="#713d9a")
    for row in samples:
        x, y = pixel(row["e_m"], row["n_m"])
        color = (orange if row["role"] == "patch" else
                 green if row["role"] in ("gcp", "ground") else blue)
        if row["candidate"]:
            color = red
            text(x+11, y, row["id"], 18, color, 100)
        d.ellipse((x-7, y-7, x+7, y+7), color, "#ffffff", 2)
    for i, (name, color) in enumerate((("높이 대조", green), ("검사점·횡단", blue), ("보완 범위·점", orange),
                                       ("변경 측점", "#713d9a"), ("결측·이상", red))):
        text(84+210*i, 723, "●  "+name, 22, color)
    d.rounded_rectangle((33, 786, 1167, 1150), 16, "#ffffff")
    last = report["surfaces"][-4:]
    text(62, 828, last[0]["stage"]+"   /   검사점·횡단 표고차   ·   "+report["independence"], 27)
    for i, (key, title) in enumerate((("surface", "지표"), ("count", "유효 / 대상"), ("bias_m", "편향 (m)"),
                                     ("rmse_m", "RMSE (m)"), ("max_abs_m", "최대 절대차 (m)"),
                                     ("max_step_abs_m", "단차 오차 (m)"))):
        x = (64, 346, 516, 698, 912, 1135)[i]
        anchor = "rm" if i else "lm"
        text(x, 891, title, 22, muted, anchor=anchor)
        for j, row in enumerate(last):
            if key == "count":
                value = f"{row['valid']} / {row['targets']}"
            elif i == 0:
                value = row[key] + (" *" if row["review"] == "미검증" else "")
            else:
                value = f"{row[key]:.4f}" if row[key] is not None else "-"
            text(x, 945+j*50, value, anchor=anchor)
    text(46, 1185, "* 미검증    /    표고차 = 지형 - 실측    /    정확도 및 보완측량 생략 승인은 별도 검토", 22, muted)
    image.save(folder / "ground.png")
