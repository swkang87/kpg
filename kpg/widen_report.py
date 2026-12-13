"""확장 검토의 공통 원정밀도 값을 검토표와 휴대폰용 요약으로 출력한다."""

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import xlsxwriter

from .cad_preview import _korean_font

TITLES = {"A": "양측", "B": "좌측", "C": "우측", "D": "구간별", "E": "수동 이동"}
METRICS = {
    "existing_m2": "기존 포장 (㎡)",
    "plan_m2": "계획 평면 (㎡)",
    "axis_m2": "중심선 적산 (㎡)",
    "added_m2": "추가 포장 (㎡)",
    "removal_station_m3": "철거 측점 적산 (㎥)",
    "removal_axis_m3": "철거 분할 적산 (㎥)",
    "removal_plan_m3": "철거 평면 기준 (㎥)",
    "building_m2": "건물 저촉 (㎡)",
    "wall_m": "담장 내부 (m)",
    "contact_m": "담장 공선 (m)",
    "parcel_m2": "필지 중첩 (㎡)",
    "parcel_added_m2": "확장부 필지 (㎡)",
    "cut_m3": "절토 (㎥)",
    "fill_m3": "성토 (㎥)",
}


def _metrics(opts):
    if not any("coverage" in a for a in opts.values()):
        return METRICS
    return dict(
        METRICS,
        missing_m2="지형 결측 (㎡)",
        missing_length_m="보류 연장 (m)",
        subtotal_cut_m3="산정 구간 절토 (㎥)",
        subtotal_fill_m3="산정 구간 성토 (㎥)",
    )


def workbook(path, report):
    with xlsxwriter.Workbook(path, {"strings_to_formulas": False, "strings_to_urls": False}) as book:
        title = book.add_format(
            dict(bg_color="#153348", font_color="white", font_size=13, bold=True, valign="vcenter")
        )
        heading = book.add_format(dict(bg_color="#06685F", font_color="white", bold=True, valign="vcenter"))
        cells = [
            book.add_format(dict(bg_color=c, num_format="#,##0.000000", valign="vcenter"))
            for c in ("#F0F6F9", "#FFFFFF")
        ]

        def sheet(name, headers, rows):
            tab = book.add_worksheet(name)
            tab.set_landscape()
            tab.fit_to_pages(1, 0)
            tab.repeat_rows(0, 2)
            tab.hide_gridlines(2)
            tab.freeze_panes(3, 1)
            tab.set_row(0, 32)
            tab.merge_range(
                0,
                0,
                0,
                len(headers) - 1,
                f"KPG    /    {name}     ·     {report['name']}     /     {report['input_sha256'][:12]}",
                title,
            )
            tab.merge_range(
                1,
                0,
                1,
                len(headers) - 1,
                "검토용   |   빈칸은 미산정 또는 미지정입니다. 도로구역·보상·법령 적합성은 미검토입니다.",
                cells[0],
            )
            tab.write_row(2, 0, headers, heading)
            tab.set_row(2, 24)
            for col, h in enumerate(headers):
                tab.set_column(
                    col, col, 72 if h in ("확인 사항", "근거 지문", "보정 사유") else max(14, len(h) * 2 + 5)
                )
            count = 0
            for count, row in enumerate(rows, 1):
                if count > 1048572:
                    raise ValueError("검산표의 행 수가 엑셀 제한을 넘습니다. 구간을 나누세요")
                tab.write_row(count + 2, 0, row, cells[count % 2])
                tab.set_row(count + 2, 20)
            if count:
                tab.autofilter(2, 0, count + 2, len(headers) - 1)

        opts = report["options"]
        sheet(
            "대안 비교",
            ["비교 항목", *(k + " " + TITLES[k] for k in opts)],
            [
                ["판", *[a["revision"] for a in opts.values()]],
                ["상태", *[a["state"] for a in opts.values()]],
                *[
                    [text, *(a["totals"].get(key) for a in opts.values())]
                    for key, text in _metrics(opts).items()
                ],
            ],
        )
        if any("coverage" in a for a in opts.values()):
            sheet(
                "지형 검토",
                [
                    "안",
                    "측량 시점",
                    "지형 지문",
                    "시점 (m)",
                    "종점 (m)",
                    "필요 면적 (㎡)",
                    "결측 (㎡)",
                    "확인 사항",
                    "지형 적분 변화 (㎥)",
                    "구간 지문",
                ],
                (
                    [
                        key,
                        "철거 전" if item["terrain"]["stage"] == "pre_demo" else "철거 후",
                        item["terrain"]["sha256"],
                        row["start_m"],
                        row["end_m"],
                        row.get("required_m2"),
                        row["missing_m2"],
                        row["reason"] or ("경계 접촉" if row.get("boundary_contact") else ""),
                        row.get("terrain_delta_m3"),
                        row["terrain_sha256"],
                    ]
                    for key, item in opts.items()
                    for row in item.get("coverage", {}).get("intervals", [])
                ),
            )
        sheet(
            "폭과 철거",
            [
                "안",
                "측점 (m)",
                "관측 좌 (m)",
                "관측 우 (m)",
                "적용 좌 (m)",
                "적용 우 (m)",
                "계획 좌 (m)",
                "계획 우 (m)",
                "좌 배분율",
                "철거 횡거리 (m)",
                "원도 핸들",
                "보정 사유",
                "근거 지문",
                "확인 사항",
            ],
            (
                [
                    k,
                    *[
                        w.get(f)
                        for f in (
                            "station_m",
                            "observed_left_m",
                            "observed_right_m",
                            "left_m",
                            "right_m",
                            "plan_left_m",
                            "plan_right_m",
                            "q",
                        )
                    ],
                    str(w.get("ranges", "")),
                    " ".join(w.get("handles", [])),
                    w.get("correction", {}).get("reason"),
                    w.get("source_sha256"),
                    w.get("issue"),
                ]
                for k, a in opts.items()
                for w in a["widths"]
            ),
        )
        fields = {
            "start_m": "시점 (m)",
            "end_m": "종점 (m)",
            "left_rate": "좌 변화율 (m/m)",
            "right_rate": "우 변화율 (m/m)",
            "axis_m2": "중심선 (㎡)",
            "plan_m2": "평면 (㎡)",
            "added_m2": "확장 (㎡)",
            "removal_station_m2": "측점 철거 (㎡)",
            "removal_axis_m2": "분할 철거 (㎡)",
            "removal_plan_m2": "평면 철거 (㎡)",
        }
        sheet(
            "구간",
            ["안", *fields.values()],
            ([k, *[seg[v] for v in fields]] for k, a in opts.items() for seg in a["segments"]),
        )
        sheet(
            "객체별 저촉",
            ["안", "역할", "핸들", "중첩 (㎡)", "추가 중첩 (㎡)", "내부 (m)", "경계 공선 (m)", "접촉"],
            (
                [
                    k,
                    *[
                        d.get(v)
                        for v in ("role", "handle", "area_m2", "added_m2", "inside_m", "edge_m", "touch")
                    ],
                ]
                for k, a in opts.items()
                for d in a["details"]
            ),
        )
        sheet(
            "확인 목록",
            ["안", "구분", "확인 사항", "근거 지문"],
            (
                [k, reason, n, a["digest"]]
                for k, a in opts.items()
                for reason, items in [
                    ("보류", a["blockers"]),
                    ("참고", a["notes"]),
                    ("철거 교차 후보", [f"{v:.9f} m" for v in a["transitions_m"]]),
                    *((kind, change["stale"]) for kind, change in a["changes"].items() if kind != "stale"),
                ]
                for n in items
            ),
        )
        sheet(
            "레이어",
            ["레이어", "객체 수", "폐합 수", "3D 또는 Z", "후보", "확인 사항", "근거 지문"],
            (
                [
                    n,
                    v["count"],
                    v["closed"],
                    v["with_z"],
                    ", ".join(v["suggestions"]),
                    " / ".join(v["issues"]),
                    v["sha256"],
                ]
                for n, v in report["layers"].items()
            ),
        )


def summary(folder: Path, report):
    """폰트가 없는 환경에서도 단위와 판별 숫자를 확인할 수 있다."""
    src = _korean_font()

    @lru_cache(None)
    def font(size):
        return ImageFont.truetype(src[0], size, index=src[1]) if src else ImageFont.load_default(size)

    ink, teal = "#17364B", "#076A61"
    extra = 76 * (len(_metrics(report["options"])) - len(METRICS))
    image = Image.new("RGB", (1660, 1700 + extra), "white")
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size=30, fill=ink, anchor="lm", bold=False):
        draw.text((x, y), str(value), font=font(size), fill=fill, anchor=anchor, stroke_width=int(bold))

    draw.rectangle((0, 0, 1660, 212), ink)
    text(
        64,
        58,
        "KPG     /     도로 확장 대안 비교" if src else "KPG     /     ROAD WIDENING",
        30,
        "#7CE1CF",
        bold=True,
    )
    text(1595, 58, report["input_sha256"][:12], 26, "#CAE5F0", "rm")
    text(64, 142, report["name"][:27] if src else "Alternative comparison", 50, "white", bold=True)
    text(1595, 143, "검토용" if src else "REVIEW", 32, "#FFC892", "rm")
    opts = report["options"]
    step = 1140 / len(opts)

    def center(i):
        return 460 + (i + 0.5) * step

    draw.rectangle((56, 260, 1604, 342), teal)
    text(80, 300, "계산 항목" if src else "Quantity", 29, "white", bold=True)
    for j, k in enumerate(opts):
        text(center(j), 300, k + "  " + TITLES[k] if src else k, 29, "white", "mm", True)
    for i, (key, title) in enumerate(_metrics(opts).items()):
        y = 386 + 76 * i
        if not i % 2:
            draw.rectangle((56, y - 38, 1604, y + 38), "#EDF5F7")
        text(80, y, title if src else key, 30 if src else 26)
        for j, a in enumerate(opts.values()):
            value = a["totals"].get(key)
            text(
                center(j),
                y,
                f"{value:,.3f}" if value is not None else "–",
                30,
                teal if i in (1, 7, 12, 13) else ink,
                "mm",
            )
    for j, a in enumerate(opts.values()):
        text(
            center(j),
            1464 + extra,
            a["state"] if src else ("HOLD" if a["blockers"] else "REVIEW"),
            29,
            "#AB4723" if a["blockers"] else teal,
            "mm",
            True,
        )
    text(80, 1464 + extra, "확인 상태" if src else "Status", 30, bold=True)
    draw.line((56, 1514 + extra, 1604, 1514 + extra), "#93B9BE", 2)
    if src:
        text(
            64,
            1560 + extra,
            "철거 측점 적산은 입력 측선만 사용합니다. 분할 적산은 철거 경계 교차점을 반영합니다.",
            27,
        )
        text(
            64,
            1616 + extra,
            "빈칸은 미산정 또는 미지정입니다. 필지 중첩은 예상 면적이며 보상·편입은 별도 검토합니다.",
            27,
        )
    else:
        text(
            64,
            1570 + extra,
            "XY only for parcel overlaps. A dash indicates no result. See comparison.xlsx for details.",
            26,
        )
    image.save(folder / "comparison.png")
    image.save(folder / "comparison.pdf", resolution=160, quality=94)
