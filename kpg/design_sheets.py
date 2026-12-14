"""횡단 도면 세트 발행과 편집된 DXF 사본의 읽기 전용 검산."""
from math import isfinite
from pathlib import Path
import re
from uuid import uuid4

from designcore.project import parse_json

from . import __version__, sheet_template
from .civil_sheets_layout import MAX_PAGES
from .design_document import Document, rows_of
from .design_task import _file, _publish, _save, _verify_inputs
from .report import sha256, write_csv
from .sheet_drawing import FACES, PAGE_GAP, draw
from .sheet_readback import audit


_FORMAT = "KPG-section-sheets/1"
_MAX_BYTES = 64 * 1024 * 1024
_STATUS = {"same": "일치", "changed": "변경", "hold": "보류"}


def _input(source):
    if source.name.lower() == "history.json":
        from .design_history import restore_history
        doc, state, record, _, report = restore_history(source)
        return doc, state, record, report["revision"]
    doc = Document(source)
    return doc, doc.initial, doc.baseline, doc.initial.project["revision"]


def _quantity_check(result, entries):
    """기존 구간 길이는 그대로 둔다. 인접한 두 단면의 재적분이 가능할 때만 구간량을 대조한다."""
    previous = {}
    for row, base in zip(result["rows"], entries, strict=True):
        block = base["block_id"]
        first = previous.get(block)
        length = base["length_m"]
        row.update(length_m=length, block_id=block, face=base["face"], station_m=base["station_m"])
        if "ledger" in base:
            row["ledger"] = base["ledger"]
            for key in ("cut_m2", "fill_m2", "cut_m3", "fill_m3"):
                row["adopted_"+key] = base["ledger"][key]
        for kind in ("cut", "fill"):
            key = kind + "_m3"
            area = kind + "_m2"
            amount = None
            if first and length is not None and first[area] is not None and row[area] is not None:
                amount = (first[area] + row[area]) * length / 2
                if not isfinite(amount):
                    raise ValueError("재검산한 구간량이 계산 범위를 벗어났습니다")
            original = base[key]
            row["base_"+key] = original
            row[key] = amount
            row["delta_"+key] = amount-original if original is not None and amount is not None else None
        if length is None:
            row["interval_status"] = "start"
        elif row["delta_cut_m3"] is None or row["delta_fill_m3"] is None:
            row["interval_status"] = "hold"
        elif any(abs(row[key]) > 1e-6 for key in ("delta_cut_m3", "delta_fill_m3")):
            row["interval_status"] = "changed"
        else:
            row["interval_status"] = "same"
        previous[block] = row


def _verify_roundtrip(manifest, drawing):
    result = audit(manifest, drawing)
    entries = manifest["sections"]
    _quantity_check(result, entries)
    for base, row in zip(entries, result["rows"], strict=True):
        if base["issue"]:
            continue
        if row["status"] != "same":
            raise ValueError(f'{row["label"]} 발행 DXF 재검산 실패. {row["issue"]}')
        if row["interval_status"] == "changed":
            raise ValueError(f'{row["label"]} 구간량이 원판과 다릅니다')
    if result["unassigned_handles"]:
        raise ValueError("발행 DXF에 단면을 식별할 수 없는 객체가 있습니다")


def run(source: Path, output: Path, template: Path | None = None):
    source = _file(Path(source))
    inputs = {source: sha256(source)}
    if template is not None:
        template = _file(Path(template))
        inputs[template] = sha256(template)
    cfg = sheet_template.load(template)
    doc, state, record, revision = _input(source)

    def build(folder):
        manifest = write(folder, doc, state.project, record, revision, cfg, inputs[source])
        _verify_inputs(inputs)
        return manifest

    return _publish(output, "design-sheets", build)


def write(folder, doc, project, record, revision, cfg, source_sha256):
    """단독 발행과 도로 설계도서 일괄 발행에서 같은 계산판과 검산 절차를 쓴다."""
    from .sheet_preview import render

    manifest = dict(format=_FORMAT, id=uuid4().hex, version=__version__, template=cfg,
                    terrain_review=record.get("terrain_review"),
                    name=project["name"], revision=revision, kind="site" if doc.site else "road",
                    source_sha256=source_sha256, input_sha256=sorted(doc.tracked.values()),
                    status="calculated", issues=[], cut_m3=record["cut_m3"], fill_m3=record["fill_m3"])
    if "basis" in record:
        manifest.update(basis=record["basis"], issues=list(record["issues"]))
    if "selection" in record:
        manifest["selection"] = record["selection"]
    _save(folder / "template.json", cfg)
    drawing = folder / "sheets.dxf"
    draw(drawing, rows_of(record), manifest)
    _verify_roundtrip(manifest, drawing)
    render(folder, manifest)
    if manifest["issues"]:
        manifest["status"] = "review"
    manifest["drawing_sha256"] = sha256(drawing)
    path = folder / "sheets.json"
    _save(path, manifest)
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("검산용 도면 기록이 64 MiB를 넘습니다. 범위를 나눠 주세요")
    (folder / "sheets.sha256").write_text(sha256(path)+"\n", encoding="ascii", newline="\n")
    _verify_inputs(doc.tracked)
    return manifest


def _numeric(value):
    return type(value) in (int, float) and isfinite(value)


def _validate(data):
    """편집한 DXF를 검사할 때 기준판 이외의 설계 원본을 다시 열지 않는다."""
    if (not isinstance(data, dict) or data.get("format") != _FORMAT
            or not re.fullmatch("[0-9a-f]{32}", data["id"])
            or not re.fullmatch("[0-9a-f]{64}", data["drawing_sha256"])
            or type(data["pages"]) is not int or not 1 <= data["pages"] <= MAX_PAGES
            or not isinstance(data["sections"], list) or not data["sections"]):
        raise ValueError("횡단면도 발행 기록의 형식과 판본을 확인하세요")
    w, h = sheet_template.dimensions(sheet_template.validate(data["template"]))
    page = 0
    last = {}
    for index, row in enumerate(data["sections"], 1):
        n = row["sheet"]
        if (row["id"] != f"S{index:04d}" or type(n) is not int or not 1 <= n <= data["pages"]
                or n not in (page, page+1) or row["face"] not in FACES
                or not isinstance(row["block_id"], str) or not isinstance(row["issue"], str)
                or not isinstance(row["label"], str) or not row["label"]
                or not isinstance(row["entities"], dict) or not isinstance(row["vertices"], dict)
                or not isinstance(row["texts"], dict) or len(row["origin"]) != 2
                or not all(map(_numeric, [row["station_m"], row["datum_m"], *row["origin"], *row["bbox"]]))):
            raise ValueError("작도 기록의 장 번호, 단면 번호와 좌표를 확인하세요")
        page = n
        left, bottom, right, top = row["bbox"]
        start = (n-1)*(w+PAGE_GAP)
        if not start <= left < right <= start+w or not 0 <= bottom < top <= h:
            raise ValueError("기준 단면 영역이 지정한 용지를 벗어납니다")
        block, length = row["block_id"], row["length_m"]
        if block in last:
            if not _numeric(length) or length < 0 or last[block] > row["station_m"]:
                raise ValueError("기준 단면 순서와 구간 거리를 확인하세요")
        elif length is not None:
            raise ValueError("첫 단면의 구간 거리를 확인하세요")
        last[block] = row["station_m"]
        for key in ("cut_m2", "fill_m2", "cut_m3", "fill_m3"):
            if row[key] is not None and (not _numeric(row[key]) or row[key] < 0):
                raise ValueError("작도 기준 수량을 확인하세요")
    if page != data["pages"]:
        raise ValueError("발행 기록과 단면의 장수가 다릅니다")


def _read(path, digest):
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("작도 기록 파일은 64 MiB 이하여야 합니다")
    if digest.stat().st_size > 80 or digest.read_text(encoding="ascii").strip() != sha256(path):
        raise ValueError("작도 기록 지문이 일치하지 않습니다. 원본 sheets.json과 sheets.sha256을 확인하세요")
    data = parse_json(path.read_text(encoding="utf-8-sig"))
    try:
        _validate(data)
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("작도 기록의 필수 항목을 확인하세요") from exc
    return data


def _cell(value):
    # CSV는 엑셀 열람용이다. 원정밀도 값은 comparison.json에 보존한다.
    if isinstance(value, float):
        return round(value, 9) or 0
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value


def _csv(folder, result):
    columns = {"sheet": "장", "id": "단면 번호", "label": "측점", "status": "단면 판정",
               "interval_status": "구간 판정", "issue": "확인 사항",
               "length_m": "거리(m)"}
    for code, title in (("cut", "절토"), ("fill", "성토")):
        for suffix, unit in (("_m2", "㎡"), ("_m3", "㎥")):
            for prefix, label in (("base_", "원판"), ("", "재적분"), ("delta_", "증감")):
                columns[prefix+code+suffix] = f"{label} {title}({unit})"
            if suffix == "_m2":
                columns["boundary_"+code+suffix] = f"폐합 {title}({unit})"

    if "basis" in result:
        for code, title in (("cut", "절토"), ("fill", "성토")):
            for suffix, unit in (("_m2", "㎡"), ("_m3", "㎥")):
                for prefix in ("base_", "", "delta_"):
                    key = prefix+code+suffix
                    columns[key] = "도형 "+columns[key]
                columns["adopted_"+code+suffix] = f"원판 공종 채택 {title}({unit})"

    def records():
        for item in result["rows"]:
            row = {label: _cell(item[key]) for key, label in columns.items()}
            row["단면 판정"] = _STATUS[item["status"]]
            row["구간 판정"] = _STATUS.get(item["interval_status"], "시점")
            yield row
        if result["unassigned_handles"]:
            yield {"단면 판정": "보류", "확인 사항": "단면 미지정 객체 " + ", ".join(result["unassigned_handles"][:10])}
    write_csv(folder / "comparison.csv", list(columns.values()), records())


def check(manifest_path: Path, drawing: Path, output: Path, *, profiles=None):
    path, drawing = _file(Path(manifest_path)), _file(Path(drawing))
    digest = _file(path.with_name("sheets.sha256"))
    inputs = {item: sha256(item) for item in (path, digest, drawing)}
    data = _read(path, digest)

    def build(folder):
        result = audit(data, drawing, profiles=profiles)
        _quantity_check(result, data["sections"])
        if "basis" in data:
            result.update(basis=data["basis"], source_issues=data["issues"])
        if any(r["interval_status"] == "changed" for r in result["rows"]) and not result["issues"]:
            result["issues"].append("원판과 구간량이 달라진 측점을 확인하세요")
            result["status"] = "review"
        result.update(tolerance_m3=1e-6, version=__version__, manifest_id=data["id"], manifest_sha256=inputs[path],
                      drawing_sha256=inputs[drawing], original_sha256=data["drawing_sha256"])
        _csv(folder, result)
        _save(folder / "comparison.json", result)
        _verify_inputs(inputs)
        return result

    return _publish(output, "design-sheet-check", build)


def command(args):
    if args.command == "design-sheets":
        folder, data = run(args.project, args.output, args.template)
        print(f'횡단면도 {len(data["sections"])}단면  {data["pages"]}장')
    else:
        folder, data = check(args.manifest, args.drawing, args.output)
        rows = data["rows"]
        changed = sum(r["status"] == "changed" for r in rows)
        held = sum(r["status"] == "hold" for r in rows)
        print(f"DXF 검산 {len(rows)}단면  변경 {changed}  보류 {held}")
    from .terrain_link import notice
    if warning := notice(data.get("terrain_review")):
        print(warning)
    print(f'검토 사항 {len(data["issues"])}건   {folder}')
    return 3 if data["status"] == "review" else 0
