"""도면의 측점과 저장판의 토적표를 함께 검증하고 새 폴더에 발행한다."""
import csv
import hashlib
import json
from math import fsum, isclose
import ntpath
from shutil import copyfile

from .design_task import _verify_inputs
from .report import sha256, write_csv
from . import road_detail_items as items

BASE_FIELDS = ("측점", "누가거리(m)", "지반고(m)", "계획고(m)", "절토(㎡)", "성토(㎡)",
          "앞 구간 절토(㎥)", "앞 구간 성토(㎥)", "토사 계산(㎡)", "토사 채택(㎡)",
          "앞 구간 토사(㎥)", "보조선(개)", "도면 포함")
SHEET_FIELDS = ("쪽", "도면번호", "좌측 표시 간격(mm)")
CELL_FIELDS = ("세로줄", "단")
FIELDS = BASE_FIELDS + SHEET_FIELDS + CELL_FIELDS


def project_key(source):
    """판번호가 바뀌어도 유지해야 하는 과업·노선과 좌표 기준."""
    fields = ("name", "alignment_id", "horizontal_crs", "vertical_datum", "length_unit")
    identity = {k: source.project.get(k) for k in fields}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def stem(value):
    value = value.strip()
    if value.casefold().endswith(".dxf"):
        value = value[:-4]
    if hasattr(ntpath, "isreserved"):
        reserved = ntpath.isreserved(value)
    else:
        from pathlib import PureWindowsPath
        reserved = PureWindowsPath(value).is_reserved()
    if (not value or value.endswith((" ", ".")) or len(value) > 100 or
            any(c in '<>:"/\\|?*' or ord(c) < 32 for c in value) or reserved):
        raise ValueError("폴더나 예약 문자를 제외한 새 도면 이름을 지정하세요.")
    return value


def ledger(source):
    """검증한 설계 저장판에서만 원래 엑셀과 검토 사유를 가져온다."""
    if source.path.name.lower() != "history.json":
        return None, []
    root = source.path.parent
    files = json.loads(source.path.read_text(encoding="utf-8-sig"))["files"]
    if "output/ledger.xlsx" not in files:
        return None, ["저장판 토적표 엑셀 없음"]
    for name in ("output/ledger.xlsx", "output/ledger.json"):
        if name not in files:
            raise ValueError("저장판 토적표 내역이 없습니다.")
        source.tracked[root/name] = files[name]
    _verify_inputs(source.tracked)
    from .editor_ledger import _quantities, _workbook
    try:
        result = json.loads((root/"output/ledger.json").read_text(encoding="utf-8-sig"))
        if result["project"]["revision"] != source.revision:
            raise ValueError("토적표와 도면의 판번호가 다릅니다.")
        _quantities(result, dict(rows=source.rows, **totals(source.rows)))
        for row, printed in zip(source.rows, result["rows"], strict=True):
            for key in ("ground_z_m", "design_z_m", "cut_m2", "fill_m2"):
                if not isclose(printed[key], row[key], rel_tol=0, abs_tol=1e-7):
                    raise ValueError("토적표와 도면의 표고 또는 단면적이 다릅니다.")
        _workbook(root/"output/ledger.xlsx", result)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("저장판 토적표의 형식을 확인하세요.") from exc
    return root/"output/ledger.xlsx", result["issues"]


def check_stations(rows):
    keys = [(r["station_m"], r["face"]) for r in rows]
    if not rows or len(set(keys)) != len(keys):
        raise ValueError("빈 도면 또는 중복 측점이 있습니다. 직전·직후 구분을 확인하세요.")
    if any(a[0] > b[0] for a, b in zip(keys, keys[1:])):
        raise ValueError("측점 순서를 확인하세요.")
    return keys


def inspect_plot(source, plot, cfg):
    keys = check_stations(source.rows)
    used = set()
    for pos in plot.positions:
        key = pos["station"], pos.get("face")
        if key in used and plot.kind != "종단면도":
            raise ValueError("도면에 중복 측점이 있습니다.")
        used.add(key)
    # 종단은 같은 측점의 직전·직후를 하나로 그리고 분할 경계점은 두 쪽에 표시한다.
    if plot.kind == "종단면도":
        used = {key for key in keys if (key[0], None) in used}
    last = len(keys)-1 if cfg.last is None else cfg.last
    expected = set(keys[cfg.first:last+1])
    if cfg.selection is not None:
        selected = [keys[i] for i in cfg.selection]
        if [(pos["station"], pos["face"]) for pos in plot.positions] != selected:
            raise ValueError("임의 횡단면 배치 순서가 다릅니다.")
        expected = set(selected)
    if plot.kind == "횡단면도" and cfg.interval:
        def match(s):
            n = (s-keys[cfg.first][0])/cfg.interval
            return abs(n-round(n)) < 1e-7 or s == keys[last][0]
        expected = {k for k in expected if match(k[0])}
    if expected != used:
        raise ValueError("도면 측점과 지정한 출력 범위가 다릅니다.")
    records = []
    pages = {(p["station"], p["face"]): p for p in plot.positions} if plot.kind == "횡단면도" else {}
    rows = source.detail_rows if plot.layout == 15 else source.rows
    for key, r in zip(keys, rows):
        pos = pages.get(key, {})
        numbers = (r["sheet_label"], r["station_m"], r["ground_z_m"], r["design_z_m"],
                   r["cut_m2"], r["fill_m2"], r["cut_m3"], r["fill_m3"],
                   r.get("auto_m2", {}).get("soil"), r.get("area_m2", {}).get("soil"),
                   r.get("volume_m3", {}).get("soil") if r["length_m"] else None,
                   len(r.get("cad_lines", ())), "포함" if key in used else "제외",
                   pos.get("page"), pos.get("drawing_number"), pos.get("left_gap_mm"),
                   pos.get("column"), pos.get("level"))
        records.append(dict(zip(FIELDS, numbers, strict=True)))
    return records


def totals(rows):
    # 간격 출력에서도 수량은 저장판의 기존 구간을 합산한다.
    return {key: fsum(r[key] for r in rows if r[key] is not None) for key in ("cut_m3", "fill_m3")}


def attach_table(target, source, plot, records):
    table = target/"도면측점표.csv"
    write_csv(table, FIELDS, records)
    with table.open(encoding="utf-8-sig", newline="") as stream:
        saved = list(csv.DictReader(stream))
    if saved != [{k: "" if v is None else str(v) for k, v in r.items()} for r in records]:
        raise ValueError("도면 측점표 재판독에 실패했습니다.")
    parts = {table.name: sha256(table)}
    if source.detail_table:
        extra = target/items.FILE
        write_csv(extra, items.FIELDS, source.detail_table)
        with extra.open(encoding="utf-8-sig", newline="") as stream:
            if list(csv.DictReader(stream)) != source.detail_table:
                raise ValueError("공종별 토적표 재판독에 실패했습니다.")
        parts[items.FILE] = sha256(extra)
    if source.ledger is not None:
        dest = target/"전구간토적표.xlsx"
        copyfile(source.ledger, dest)
        if sha256(dest) != source.tracked[source.ledger]:
            raise ValueError("저장판 토적표 사본이 다릅니다.")
        parts[dest.name] = source.tracked[source.ledger]
    return dict(files=parts, rows=len(records), basis=plot.kind, totals=totals(source.rows),
                included=sum(r["도면 포함"] == "포함" for r in records),
                review=source.review, scope="저장판 전체 구간 · 수량은 기존 앞 구간 기준")
