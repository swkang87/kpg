"""발행한 공종별 도서에서 선택 단면만 다시 배치한다. 생략한 구간은 연결하지 않는다."""
from dataclasses import dataclass
from math import isfinite, remainder
from pathlib import Path

from designcore.project import parse_json
from . import design_sheets, mass_drawings, sheet_template
from .design_task import _file, _publish, _verify_inputs
from .report import sha256, write_csv
from .road_link import outside


@dataclass(frozen=True)
class SelectionLink:
    """발췌 단면 번호에서 검증한 원 도서의 측점으로 돌아간다."""
    path: Path
    digest: str
    drawing_id: str
    source_digest: str
    stations: dict

    def verify(self, edition):
        stamp = _file(self.path.with_name("sheets.sha256"))
        if (edition.digest != self.source_digest or sha256(_file(self.path)) != self.digest
                or stamp.stat().st_size > 80 or stamp.read_text(encoding="ascii").strip() != self.digest):
            raise ValueError("도서 또는 발췌 기록이 바뀌었습니다. 발췌 폴더를 다시 여세요.")


def _reference(station):
    return dict(source_id=station["sheet_id"], page=station["section_page"],
                label=station["sheet_label"], station_id=station["station_id"],
                face=station["face"], station_m=station["station_m"])


def link(edition, folder):
    """발행 당시 JSON과 원 도서로만 연결한다. 표시용 CSV와 발췌 순번은 검색 키로 쓰지 않는다."""
    path = _file(folder/"sheets.json")
    digest = sha256(path)
    data = design_sheets._read(path, _file(folder/"sheets.sha256"))
    original = edition.read()
    source = data.get("selection")
    if (not isinstance(source, dict) or "basis" not in original
            or source.get("source_sha256") != edition.digest
            or source.get("source_drawing") != original["section_id"]
            or data.get("source_sha256") != original["snapshot_sha256"]
            or data.get("revision") != original["revision"] or data["id"] == original["section_id"]):
        raise ValueError("현재 도서에서 선택 출력한 발췌본이 아닙니다. 원 도서를 다시 확인하세요.")
    refs = source.get("stations")
    if not isinstance(refs, list) or len(refs) != len(data["sections"]):
        raise ValueError("발췌 기록과 원 단면 대응 개수가 다릅니다.")
    stations = original["stations"]
    indices = {s["sheet_id"]: i for i, s in enumerate(stations)}
    if len(indices) != len(stations):
        raise ValueError("원 도서의 단면 번호가 중복됩니다.")
    matched = {}
    last = -2
    for entry, ref in zip(data["sections"], refs, strict=True):
        key = ref.get("source_id") if isinstance(ref, dict) else None
        i = indices.get(key) if isinstance(key, str) else None
        if i is None or i <= last:
            raise ValueError("발췌 기록의 원 단면 번호 또는 순서가 다릅니다.")
        station = stations[i]
        length = station["length_m"] if i == last+1 else None
        if (ref != _reference(station) or entry["length_m"] != length
                or any(entry.get(k) != ref[k] for k in ("station_id", "station_m", "face", "label"))):
            raise ValueError(f'{entry["id"]}의 원 측점, 직전·직후 또는 앞 구간이 다릅니다.')
        matched[entry["id"]] = station
        last = i
    result = SelectionLink(path, digest, data["id"], edition.digest, matched)
    result.verify(edition)
    return result


def interval_ids(stations, step):
    if not isfinite(step) or step < 0:
        raise ValueError("0 이상의 측점 간격을 입력하세요.")
    start = stations[0]["station_m"]
    return {r["sheet_id"] for r in stations if not step or
            abs(remainder(r["station_m"]-start, step)) <= min(1e-6, step/1000)}


def _subset(rows, stations, ids):
    if (not ids or len(set(ids)) != len(ids)
            or not set(ids) <= {r["sheet_id"] for r in stations}):
        raise ValueError("현재 도서에서 중복 없이 출력할 측점을 지정하세요.")
    selected = set(ids)
    parts, mapping = [], []
    run = 0
    last = -2
    for i, (row, station) in enumerate(zip(rows, stations, strict=True)):
        if station["sheet_id"] not in selected:
            continue
        item = dict(row, ledger=row["ledger"].copy())
        if last+1 != i:
            run += 1
            item.update(length_m=None, cut_m3=None, fill_m3=None)
            # 앞 측선이 없는 구간은 도형과 채택량 모두 검산 대상에서 제외한다.
            item["ledger"].update(length_m=None, cut_m3=None, fill_m3=None, volume_m3=None,
                                  deduction=None, deducted=None)
        item["selection_run"] = f"발췌 {run}"
        parts.append(item)
        mapping.append(_reference(station))
        last = i
    return parts, mapping


def publish(edition, ids, output):
    base = edition.path.parent
    outside(output, base)
    original = edition.read()
    if "basis" not in original:
        raise ValueError("공종별 도서를 먼저 작성하세요.")
    source = base/"input/project.json"
    project = parse_json(source.read_text(encoding="utf-8"))
    doc, _, result, revision, _ = mass_drawings.prepare(source, project)
    stations = original["stations"]
    if (revision != original["revision"] or len(stations) != len(result["sections"])
            or any(mass_drawings.local_digest(row) != s["fingerprint"]
                   or row["volume_m3"] != s["ledger"]["volume_m3"]
                   or row["cumulative_m3"] != s["cumulative_m3"]
                   for row, s in zip(result["sections"], stations))):
        raise ValueError("원 도서와 재계산 수량 또는 단면이 다릅니다. 도서를 다시 확인하세요.")
    cfg = sheet_template.load(base/"sections/template.json")
    cfg["title"] = "선택 횡단면도"
    rows, mapping = _subset(result["rows"], stations, ids)
    result.update(rows=rows, cut_m3=None, fill_m3=None, selection=dict(
        source_sha256=edition.digest, source_drawing=original["section_id"], stations=mapping))

    def build(folder):
        data = design_sheets.write(folder, doc, project, result, revision, cfg, original["snapshot_sha256"])
        write_csv(folder/"selection.csv", ["원 단면", "원 도면", "측점", "발췌 단면", "발췌 도면", "앞 구간"], (
            {"원 단면":s["source_id"], "원 도면":s["page"], "측점":s["label"], "발췌 단면":entry["id"],
             "발췌 도면":entry["sheet"], "앞 구간":"제외" if entry["length_m"] is None else "유지"}
            for s, entry in zip(mapping, data["sections"], strict=True)))
        _verify_inputs(doc.tracked)
        edition.read()
        return data

    return _publish(output, "road-selection", build)
