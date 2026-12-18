"""RP5 횡단면도 기본 토공표. 길이 공종을 면적이나 도로 폭으로 대신하지 않는다."""
from ezdxf.enums import TextEntityAlignment


def draw_table(p, row, cx, top, station):
    # 36 mm 단위로 표 세 묶음, 숫자 12 mm, 묶음 제목 9.6 mm.
    p.line("표주요선", (cx-54, top), (cx+54, top))
    for group, merged, dividers in (
            (0, (4, 7, 8, 9, 10), ((3, 5), (6, 11))),
            (1, (2, 4, 5, 7, 10), ((1, 8), (9, 11))),
            (2, (2, 3, 4, 7, 9, 10), ((1, 3), (3, 5), (6, 11)))):
        x = cx-54+36*group
        for n in range(1, 12):
            y = top-6*n
            p.line("표주요선", (x+(9.6 if n in merged else 0), y), (x+36, y))
        for a, b in dividers:
            p.line("표주요선", (x+9.6, top-6*a), (x+9.6, top-6*b))
        p.line("표주요선", (x+24, top-6), (x+24, top-66))
        p.line("표주요선", (x, top if not group else top-6), (x, top-66))
    p.line("표주요선", (cx+54, top), (cx+54, top-66))

    def title(x, y, text, width):
        p.text("표제목문자", (cx+x, top-6*y), text, 2.4, width=width)

    def value(x, y, text):
        p.text("표내용문자", (cx+x, top-6*y-1.5), text, 1.9,
               width=29 if y == .5 else 11, align=TextEntityAlignment.RIGHT)

    title(-16.5, .5, "STA.", 16)
    value(18.2, .5, station)
    # 같은 그룹의 큰 셀과 세부 항목을 구분한다.
    for group, labels, groups in (
            (0, ("지 반 고", "계 획 고", "답 구간", "답외 구간", "벌개제근",
                 "토 사", "리핑암", "편 절", "리퍼병행", "크로울러드릴"),
             ((3, 5, "표토", "제거"), (6, 11, "흙깎기"))),
            (1, ("브레이카", "미진동발파", "노 체", "노 상", "녹지대", "절토부",
                 "기존도로부", "측구 뚝쌓기", "줄 떼", "평 떼"),
             ((1, 3, "흙깎기"), (3, 6, "흙쌓기"), (6, 8, "노반", "준비공"), (9, 11, "비탈면", "보호공"))),
            (2, ("녹지대떼", "암절면보호공", "리핑암면고르기", "발파암면고르기",
                 "되메우기 및 다짐공", "노 체", "노 상", "침하토", "Sand Mat", "과재성토"),
             ((1, 5, "비탈면", "보호공"), (6, 8, "층따기"), (8, 11, "연약", "지반", "처리")))):
        x = -54+36*group
        narrow = set()
        for a, b, *lines in groups:
            narrow.update(range(a, b))
            for i, text in enumerate(lines):
                title(x+4.8, (a+b-len(lines)+1)/2+i, text, 9)
        for n, label in enumerate(labels, 1):
            if group == 1 and n == 10 and "cover_m" in row:
                label = "거적(절토)"
            title(x+(16.8 if n in narrow else 12), n+.5, label, 13.6 if n in narrow else 23)

    value(-18.2, 1.5, f'{row["ground_z_m"]:.2f}')
    value(-18.2, 2.5, f'{row["design_z_m"]:.2f}')
    for key, x, n in (("soil", -18.2, 6), ("ripping", -18.2, 7),
                      ("embankment", 17.8, 3), ("subgrade", 17.8, 4)):
        area = row.get("area_m2", {}).get(key)
        manual = row.get("manual_m2", {}).get(key)
        if area is None:
            value(x, n+.5, "미산정")
        elif area or manual is not None or (key == "soil" and row.get("hold_soil")):
            value(x, n+.5, str(float(area)))
    if "base_m" in row:
        value(17.8, 6.5, f'{row["base_m"]:.1f}')
        value(17.8, 10.5, f'{row["cover_m"]:.1f}')
    else:
        value(17.8, 6.5, "미산정")
