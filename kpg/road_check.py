"""이미 발행한 폴더와 외부 CAD 재개본을 읽기 전용으로 대조한다."""
from collections import Counter
import csv
from dataclasses import asdict, dataclass
import json
from math import dist, fsum, isclose, isfinite, radians
from pathlib import Path

import ezdxf

from .design_task import _file, _verify_inputs
from .report import sha256
from .road_plot import KINDS, Options
from . import road_detail_items as items
from .road_publication import BASE_FIELDS, FIELDS, SHEET_FIELDS, inspect_plot, project_key, stem, totals


def unit(code):
    return {0: "미지정", 4: "mm", 6: "m"}.get(code, f"기타({code})")


def insert_factors(code):
    """사용자 배율 1로 삽입할 때 mm 도면과 m 도면의 자동 변환값."""
    return {4: (1., .001), 6: (1000., 1.)}.get(code)


def _sheet_marks(doc):
    # RP 합성 원도에는 도곽선이 없었다. 제목·축척·측점의 정렬점과 중심선을 함께 대조한다.
    titles, scales, stations, centers = [], [], [], []
    if any(doc.header.get("$INSBASE", (0, 0, 0))):
        return None
    for e in doc.modelspace():
        d = e.dxf
        if e.dxftype() == "LINE" and d.layer == "중심선":
            centers.append(tuple(sorted((_numbers(d.start), _numbers(d.end)))))
        if e.dxftype() != "TEXT":
            continue
        text = d.text.strip()
        if d.layer == "표제목문자" and text == "횡단면도":
            group = titles
        elif d.layer == "표제목문자" and text.startswith(("SCALE", "H:", "V:")):
            group = scales
        elif d.layer == "표내용문자" and "+" in text:
            group = stations
        else:
            continue
        group.append((text, _numbers(e.get_placement()[1]), d.halign, d.valign, d.rotation))
    if not titles or not scales or not stations or len(stations) != len(centers):
        return None
    return tuple(sorted(items) for items in (titles, scales, stations, centers))


def insertion_note(plot, reference):
    """외부 도면은 읽기만 한다. 설계 좌표와 출력 단위는 바꾸지 않는다."""
    doc = _read(Path(reference))
    factors = insert_factors(doc.units)
    if not factors:
        return f"외부 DXF 단위 {unit(doc.units)} · 자동 배율 미확인. 원도의 단위를 확인하세요."
    mm, m = factors
    note = f"외부 DXF ({unit(doc.units)})    mm 대상 {mm:g}배    m 대상 {m:g}배"
    marks = _sheet_marks(plot.doc)
    if plot.kind != "횡단면도" or plot.doc.units != 4 or not marks or marks != _sheet_marks(doc):
        return note + "\n원점·제목·축척·측점·중심선 일치 미확인. 대조용 입력 배율을 제안하지 않습니다."
    return (note + f"\n기준점 일치 · 같은 원점에 겹쳐 볼 때만 KPG 1, 외부 DXF {1/mm:g} 입력"
            "\n합성 횡단면도 비교용입니다. 실좌표·인쇄에는 적용하지 마세요.")


def _read(path):
    if path.suffix.lower() != ".dxf":
        raise ValueError("DXF 사본을 선택하세요.")
    try:
        return ezdxf.readfile(_file(path))
    except (ezdxf.DXFError, UnicodeError, IndexError, AttributeError, TypeError) as exc:
        raise ValueError(f"{path.name} DXF를 읽을 수 없습니다.") from exc


def _numbers(values):
    return tuple(round(float(x), 7) for x in values)


def _shape(e):
    d = e.dxf
    kind = e.dxftype()
    if kind == "LINE":
        return _numbers(d.start) + _numbers(d.end)
    if kind == "LWPOLYLINE":
        return (tuple(_numbers(p) for p in e), e.closed, round(d.elevation, 7), round(d.const_width, 7))
    if kind in ("CIRCLE", "ARC"):
        angles = (d.start_angle % 360, d.end_angle % 360) if kind == "ARC" else ()
        return _numbers(d.center) + _numbers((d.radius, *angles))
    if kind == "TEXT":
        pos = d.align_point if (d.halign or d.valign) and d.hasattr("align_point") else d.insert
        return (d.text, _numbers(pos), d.halign, d.valign, d.style.lower(),
                round(d.height, 6), round(d.width, 6), round(d.rotation % 360, 6))
    raise ValueError(f"{kind} 객체는 비교를 지원하지 않습니다.")


def _objects(doc):
    result = Counter()

    def signature(e):
        d = e.dxf
        layer = doc.layers.get(d.layer)
        style = (e.dxftype(), d.layer, layer.color, layer.dxf.linetype.lower(),
                 d.color, d.linetype.lower(), round(d.ltscale, 7))
        if e.dxftype() != "INSERT":
            return style + (_shape(e),)
        block = e.block()
        if (block is None or d.layer not in ("곡선정보심볼", "IP심볼", "주보조측점심볼") or e.attribs or e.mcount != 1
                or any(child.dxftype() not in ("LINE", "CIRCLE", "TEXT") for child in block)):
            raise ValueError("이 INSERT 객체는 비교를 지원하지 않습니다.")
        return style + (d.name, _numbers(d.insert), _numbers(block.block.dxf.base_point),
                        _numbers(d.extrusion), _numbers((d.rotation % 360, d.xscale, d.yscale, d.zscale)),
                        tuple(sorted(signature(child) for child in block)))

    for e in doc.modelspace():
        result[signature(e)] += 1
    if not result:
        raise ValueError("모형 공간이 비어 있습니다.")
    return result


def _length(doc):
    # 양쪽의 가장 긴 직선 구간을 별도로 측정한다. 단위 추정 근거로 쓰지 않는다.
    longest = 0.
    for e in doc.modelspace():
        if e.dxftype() == "LINE":
            longest = max(longest, dist(e.dxf.start, e.dxf.end))
        elif e.dxftype() == "LWPOLYLINE":
            points = list(e.get_points("xyb"))
            if points and e.closed:
                points.append(points[0])
            for a, b in zip(points, points[1:]):
                if not a[2]:
                    longest = max(longest, dist(a[:2], b[:2]))
    return f"{longest:.6f}".rstrip("0").rstrip(".") if longest else "없음"


def _plan_lines(doc):
    """모형 공간의 분할점이 같은 선분을 비교한다. 레이어별 용도와 중복을 구분한다."""
    edges = {}
    axis = []
    for entity in doc.modelspace().query("LINE ARC LWPOLYLINE"):
        layer = entity.dxf.layer.casefold()
        pieces = entity.virtual_entities() if entity.dxftype() == "LWPOLYLINE" else (entity,)
        for e in pieces:
            if e.dxftype() == "LINE":
                a, b = e.dxf.start, e.dxf.end
                length, mid = dist(a, b), None
            else:
                start = e.dxf.start_angle
                angle = (e.dxf.end_angle-start) % 360
                if not angle:
                    raise ValueError("평면도 원호의 시작·끝 각도를 확인하세요.")
                a, b = e.start_point, e.end_point
                length = radians(angle)*e.dxf.radius
                # 같은 양 끝을 잇는 다른 쪽 원호와 직선을 구별한다.
                mid = _numbers(next(e.vertices([start+angle/2])))
            if not isfinite(length):
                raise ValueError("평면도 선분 길이를 확인하세요.")
            if not length:
                continue
            if layer == "선형중심선":
                axis.append(length)
            key = (*sorted((_numbers(a), _numbers(b))), mid)
            edges.setdefault(key, Counter())[layer] += 1
    same = sum(counts.total()-len(counts) for counts in edges.values())
    shared = sum(len(counts) > 1 for counts in edges.values())
    length = f"{fsum(axis):.6f}" if axis else "미확인"
    return length, same, shared


def compare_pair(original, reopened):
    """삽입 단위와 좌표·속성 차이를 따로 보고한다. 길이를 환산하지 않는다."""
    a, b = _read(Path(original)), _read(Path(reopened))
    status = "유지" if a.units == b.units and a.units in (4, 6) else "확인 필요"
    lines = [f"삽입 단위 {unit(a.units)} → {unit(b.units)} ({status})    ·    "
             f"최장 직선 구간 {_length(a)} → {_length(b)} (도면 수치)    ·    자동 환산 안 함"]
    if any(e.dxf.layer == "선형중심선" for doc in (a, b) for e in doc.modelspace()):
        x, y = _plan_lines(a), _plan_lines(b)
        lines.append(f"선형중심선 길이 합 {x[0]} → {y[0]}    ·    같은 도면층 중복 {x[1]} → {y[1]}    ·    "
                     f"다른 도면층 공통 {x[2]} → {y[2]} (직선·원호·경량 폴리선의 동일 구간)")
    try:
        before, after = _objects(a), _objects(b)
    except ValueError as exc:
        lines.append(f"전체 객체 대조 보류 · {exc} 블록 내부는 제외합니다.")
    else:
        lines.append(f"원객체 {before.total()}개 중 불일치 {(before-after).total()}개    ·    "
                     f"추가 또는 변경 {(after-before).total()}개")
    return "\n".join(lines)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("발행 기록에 중복 항목이 있습니다.")
    return data


@dataclass
class Checked:
    folder: Path
    report: dict
    same: bool
    rows: list
    details: list


def _check_table(folder, table, drawings, source, expected):
    files = table["files"]
    name, book = "도면측점표.csv", "전구간토적표.xlsx"
    if set(files)-{items.FILE} not in ({name}, {name, book}) or table["basis"] not in drawings:
        raise ValueError("측점표와 토적표 파일 구성을 확인하세요.")
    for filename, digest in files.items():
        if sha256(_file(folder/filename)) != digest:
            raise ValueError(f"{filename} 파일이 변경됐습니다.")
    if expected is not None:
        if items.FILE in files:
            with (folder/items.FILE).open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if (tuple(reader.fieldnames or ()) != items.FIELDS or not source.detail_table
                        or list(reader) != source.detail_table):
                    raise ValueError("공종별 토적표의 측점·수량·합계가 다릅니다.")
        elif source.detail_table and drawings.get("횡단면도", {}).get("layout") == 15:
            raise ValueError("공종별 토적표가 누락됐습니다.")
    with (folder/name).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        columns = tuple(reader.fieldnames or ())
        if columns not in (BASE_FIELDS, BASE_FIELDS + SHEET_FIELDS, FIELDS):
            raise ValueError("측점표 열 구성이 다릅니다.")
    included = [r["측점"] for r in rows if r["도면 포함"] == "포함"]
    if (not rows or table["rows"] != len(rows) or len(included) != table["included"]
            or len({r["측점"] for r in rows}) != len(rows)
            or any(None in r or None in r.values() or r["도면 포함"] not in ("포함", "제외") for r in rows)):
        raise ValueError("누락·중복 측점 또는 도면 포함 범위를 확인하세요.")
    if columns != BASE_FIELDS:
        positions = drawings[table["basis"]]["positions"] if table["basis"] == "횡단면도" else []
        by_label = {p["label"]: p for p in positions}
        keys = ("page", "drawing_number", "left_gap_mm", "column", "level")
        fields = columns[len(BASE_FIELDS):]
        for row in rows:
            pos = by_label.get(row["측점"], {})
            if (any(row[field] != str(pos.get(key, "")) for field, key in zip(fields, keys))
                    or positions and bool(pos) != (row["도면 포함"] == "포함")):
                raise ValueError("도면의 쪽·번호·표시 간격 또는 줄·단이 측점표와 다릅니다.")
    if expected is not None:
        if (rows != [{k: "" if row[k] is None else str(row[k]) for k in columns} for row in expected]
                or table["totals"] != totals(source.rows) or table["review"] != source.review):
            raise ValueError("현재 판과 측점표 또는 검토 내역이 다릅니다.")
        digest = source.tracked[source.ledger] if source.ledger else None
        if files.get(book) != digest:
            raise ValueError("현재 판의 엑셀과 다릅니다.")
    for r in rows:
        if not r["측점"] or not r[FIELDS[1]] or any(v and not isfinite(float(v))
                                                for v in (r[k] for k in BASE_FIELDS[1:-1])):
            raise ValueError("측점표의 숫자를 확인하세요.")
    for field, key in zip(FIELDS[6:8], ("cut_m3", "fill_m3")):
        total = fsum(float(r[field]) for r in rows if r[field])
        if not isclose(total, table["totals"][key], abs_tol=1e-7, rel_tol=0):
            raise ValueError("측점표와 발행 기록의 전 구간 수량이 다릅니다.")
    return rows


def check(folder, source):
    """같은 판이면 도면을 메모리에서 재작성해 발행한 좌표·표와 대조한다."""
    folder = Path(folder).resolve()
    _verify_inputs(source.tracked)
    manifest = _file(folder/"cad.json")
    report = json.loads(manifest.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    drawings = report["drawings"]
    if not drawings or not set(drawings) <= set(KINDS) or not isinstance(report["revision"], str):
        raise ValueError("도면 종류와 판번호를 확인하세요.")
    same = report["revision"] == source.revision and report["source_sha256"] == source.tracked[source.path]
    if same and "project_key" in report and report["project_key"] != project_key(source):
        raise ValueError("발행한 과업 또는 노선 기준이 다릅니다.")
    seen, details, expected = set(), [], None
    for kind, info in drawings.items():
        name = info["file"]
        if stem(name)+".dxf" != name or name.casefold() in seen:
            raise ValueError("중복되거나 올바르지 않은 도면 파일명입니다.")
        seen.add(name.casefold())
        path = _file(folder/name)
        if sha256(path) != info["sha256"]:
            raise ValueError(f"{name} 도면이 변경됐습니다.")
        doc = _read(path)
        cfg = Options(**info["options"])
        expected_options = asdict(cfg)
        if "rp_detail" not in info["options"]:
            expected_options.pop("rp_detail")
        if "detail_style" not in info["options"] and info.get("layout", 1) < 15:
            expected_options.pop("detail_style")
        if info.get("layout", 1) < 14:
            for key in ("plan_marks", "extra_marks", "plan_moves"):
                if key not in info["options"]:
                    expected_options.pop(key)
        if "ip_boxes" not in info["options"] and info.get("layout", 1) < 13:
            expected_options.pop("ip_boxes")
        if info.get("layout", 1) < 11:
            for key in ("plan_step", "shoulders", "grid_labels"):
                if key not in info["options"]:
                    expected_options.pop(key)
        if "rp_table" not in info["options"] and info.get("layout", 1) < 9:
            expected_options.pop("rp_table")
        if "wrap_last" not in info["options"] and info.get("layout", 1) < 8:
            expected_options.pop("wrap_last")
        if "column_counts" not in info["options"] and info.get("layout", 1) < 5:
            expected_options.pop("column_counts")
        if "selection" not in info["options"]:
            expected_options.pop("selection")
        if "rp_gap" not in info["options"]:
            expected_options.pop("rp_gap")
        if "rp_start" not in info["options"]:
            expected_options.pop("rp_start")
        numbering = {"number_mode", "manual_numbers", "number_offset"}
        if numbering.isdisjoint(info["options"]):
            for key in numbering:  # 150차 이전 발행판
                expected_options.pop(key)
        if (expected_options != info["options"] or doc.units != info["units"]
                or doc.units != (4 if kind in KINDS[:2] and info.get("layout") != 15 else 6)
                or len(doc.modelspace()) != info["entities"]
                or sorted({e.dxf.layer for e in doc.modelspace()}) != info["layers"]):
            raise ValueError(f"{kind}의 단위·객체·도면층·출력 설정을 확인하세요.")
        if same:
            layout = info.get("layout", 1)
            if layout not in range(1, 17) or (layout in (13, 14, 16) and kind != "계획평면도"):
                raise ValueError("지원하지 않는 도면 서식입니다.")
            plot = source.draw(kind, cfg, layout=layout)
            rows = inspect_plot(source, plot, cfg)
            if (plot.positions != info["positions"] or _objects(doc) != _objects(plot.doc)
                    or plot.issues != info["issues"]
                    or ("layout_checks" in info and plot.layout_checks != info["layout_checks"])):
                raise ValueError(f"{kind} 측점, 좌표 또는 도면 내용이 현재 판과 다릅니다.")
            if report.get("table", {}).get("basis") == kind:
                expected = rows
        scale = f"수평 1/{cfg.horizontal}   수직 1/{cfg.vertical}" if kind in KINDS[:2] else "동·북 실좌표"
        details.append((kind, name, unit(doc.units), scale, str(len(info["positions"])),
                        str(info["entities"]), _length(doc)))
    rows = []
    if "table" in report:
        rows = _check_table(folder, report["table"], drawings, source, expected)
        seen.update(s.casefold() for s in report["table"]["files"])
    extras = [f.name for f in folder.iterdir() if f.suffix.lower() in (".csv", ".xlsx", ".dxf")
              and f.name.casefold() not in seen]
    if extras:
        raise ValueError(f"발행 목록에 없는 도면 또는 표가 있습니다. {extras[0]}")
    _verify_inputs(source.tracked)
    return Checked(folder, report, same, rows, details)


def changes(previous, current):
    """승인 수량을 바꾸지 않고 두 발행판의 측점표 원문을 대조한다."""
    if not current.same or not previous.rows or not current.rows:
        raise ValueError("현재 저장판에서 두 발행판의 도면측점표가 필요합니다.")
    if previous.folder == current.folder:
        raise ValueError("다른 발행 폴더를 고르세요.")
    key = current.report.get("project_key")
    if not key or previous.report.get("project_key") != key:
        raise ValueError("과업·노선·좌표 기준이 다르거나 확인할 수 없습니다. 148차 이후 발행판을 선택하세요.")
    old, new = previous.report["table"], current.report["table"]
    if old["basis"] != new["basis"]:
        raise ValueError("도면 포함 여부의 기준 도면이 다릅니다.")
    left, right = ({r["측점"]: r for r in data.rows} for data in (previous, current))
    result = []
    if old["basis"] == "횡단면도":
        before, after = ({p["label"]: i for i, p in enumerate(
            data.report["drawings"]["횡단면도"]["positions"], 1)} for data in (previous, current))
        if before.keys() == after.keys():
            result.extend((label, "도면 배치", "배치 순서", str(before[label]), str(after[label]))
                          for label in after if before[label] != after[label])
        if before == after:
            def location(pos):
                x = pos["center_x"]-840*(pos["page"]-1)
                return f'{x:.3f}, {pos["foot"]:.3f}'
            old_pos, new_pos = (data.report["drawings"]["횡단면도"]["positions"]
                                for data in (previous, current))
            for a, b in zip(old_pos, new_pos, strict=True):
                if "column" in a and "column" in b:
                    x, y = (f'{r["column"]}줄 {r["level"]}단' for r in (a, b))
                    if x != y:
                        result.append((b["label"], "도면 배치", "세로줄·단", x, y))
                if location(a) != location(b):
                    result.append((b["label"], "도면 배치", "하단 중심(mm)", location(a), location(b)))
    def order(k):
        return float((left.get(k) or right[k])[FIELDS[1]]), k
    for label in sorted(left.keys() | right.keys(), key=order):
        if label not in left or label not in right:
            result.append((label, "측점", "추가" if label in right else "삭제", "", ""))
            continue
        a, b = left[label], right[label]
        if a[FIELDS[1]] != b[FIELDS[1]]:
            raise ValueError("같은 측점명에 서로 다른 누가거리가 있습니다.")
        for i, field in enumerate(BASE_FIELDS[2:], 2):
            if a[field] != b[field]:
                kind = "앞 구간" if i in (6, 7, 10) else "출력 범위" if i == 12 else "단면"
                result.append((label, kind, field, a[field] or "공란", b[field] or "공란"))
        if a["도면 포함"] == b["도면 포함"] == "포함":
            for field in SHEET_FIELDS:
                if field in a and field in b and a[field] != b[field]:
                    result.append((label, "도면 배치", field, a[field] or "없음", b[field] or "없음"))
    a, b = (Counter(s["review"]) for s in (old, new))
    for op, items in (("추가", b-a), ("이전만", a-b), ("유지", a&b)):
        result.extend(("전 구간", "검토 "+op, name, str(a[name]), str(b[name])) for name in items)
    return result
