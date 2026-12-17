"""이미 발행한 폴더와 외부 CAD 재개본을 읽기 전용으로 대조한다."""
from collections import Counter
import csv
from dataclasses import asdict, dataclass
import json
from math import dist
from pathlib import Path

import ezdxf

from .design_task import _file, _verify_inputs
from .report import sha256
from .road_plot import KINDS, Options
from .road_publication import FIELDS, inspect_plot, stem, totals


def unit(code):
    return {0: "미지정", 4: "mm", 6: "m"}.get(code, f"기타({code})")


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
    for e in doc.modelspace():
        d = e.dxf
        layer = doc.layers.get(d.layer)
        result[(e.dxftype(), d.layer, layer.color, layer.dxf.linetype.lower(),
                d.color, d.linetype.lower(), round(d.ltscale, 7), _shape(e))] += 1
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


def compare_pair(original, reopened):
    """삽입 단위와 좌표·속성 차이를 따로 보고한다. 길이를 환산하지 않는다."""
    a, b = _read(Path(original)), _read(Path(reopened))
    x, y = _objects(a), _objects(b)
    status = "유지" if a.units == b.units and a.units in (4, 6) else "확인 필요"
    return (f"삽입 단위 {unit(a.units)} → {unit(b.units)} ({status})    ·    "
            f"최장 직선 구간 {_length(a)} → {_length(b)} (도면 수치)\n"
            f"원객체 {x.total()}개 중 불일치 {(x-y).total()}개    ·    추가 또는 변경 {(y-x).total()}개"
            "    ·    자동 환산 안 함")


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
    if set(files) not in ({name}, {name, book}) or table["basis"] not in drawings:
        raise ValueError("측점표와 토적표 파일 구성을 확인하세요.")
    for filename, digest in files.items():
        if sha256(_file(folder/filename)) != digest:
            raise ValueError(f"{filename} 파일이 변경됐습니다.")
    with (folder/name).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("측점표 열 구성이 다릅니다.")
    included = [r["측점"] for r in rows if r["도면 포함"] == "포함"]
    if (not rows or table["rows"] != len(rows) or len(included) != table["included"]
            or len({r["측점"] for r in rows}) != len(rows)
            or any(None in r or None in r.values() or r["도면 포함"] not in ("포함", "제외") for r in rows)):
        raise ValueError("누락·중복 측점 또는 도면 포함 범위를 확인하세요.")
    if expected is not None:
        if (rows != [{k: "" if v is None else str(v) for k, v in row.items()} for row in expected]
                or table["totals"] != totals(source.rows) or table["review"] != source.review):
            raise ValueError("현재 판과 측점표 또는 검토 내역이 다릅니다.")
        digest = source.tracked[source.ledger] if source.ledger else None
        if files.get(book) != digest:
            raise ValueError("현재 판의 엑셀과 다릅니다.")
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
        if (asdict(cfg) != info["options"] or doc.units != info["units"]
                or doc.units != (4 if kind in KINDS[:2] else 6)
                or len(doc.modelspace()) != info["entities"]
                or sorted({e.dxf.layer for e in doc.modelspace()}) != info["layers"]):
            raise ValueError(f"{kind}의 단위·객체·도면층·출력 설정을 확인하세요.")
        if same:
            plot = source.draw(kind, cfg)
            rows = inspect_plot(source, plot, cfg)
            if (plot.positions != info["positions"] or _objects(doc) != _objects(plot.doc)
                    or plot.issues != info["issues"]):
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
