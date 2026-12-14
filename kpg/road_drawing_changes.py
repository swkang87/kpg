"""이전 도서의 지문을 대조하고 물리 단면과 그 단면에서 끝나는 구간을 비교한다."""
from hashlib import sha256 as digest
from math import isfinite
from pathlib import Path
import re

from designcore.project import parse_json
from .design_task import _file
from .report import sha256
from .mass_forms import CHANGE_FILE, change_book


_FACE = {"before": 0, "single": 1, "after": 2}
_REQUIRED = {"road_sheets.json", "plan_world.dxf", "stations.csv",
             "plan/plan.dxf", "plan/plan.pdf", "profile/profile.dxf", "profile/profile.pdf",
             "sections/sheets.dxf", "sections/sheets.pdf"}
_DIRECT = {"station_m": "측점 위치", "e_m": "동좌표", "n_m": "북좌표", "ground_z_m": "지반고",
           "design_z_m": "계획고"}
_INTERVAL = {"length_m": "구간 거리", "cut_m3": "구간 절토량", "fill_m3": "구간 성토량"}


def _read(path, *, reopen=False):
    """원본 폴더에 추가한 메모는 무시하되 발행한 파일은 사본으로 대체할 수 없다."""
    path = _file(Path(path))
    checks = _file(path.with_name("road_sheets.sha256"))
    if path.name != "road_sheets.json" or path.stat().st_size > 64 * 1024**2 or checks.stat().st_size > 1024**2:
        raise ValueError("이전 발행 폴더의 road_sheets.json과 지문 목록 크기를 확인하세요")
    seen = set()
    raw = None
    for line in checks.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ((?:(?:plan|profile|sections|input)/)?[\w-][\w.-]*)", line)
        if not match or match[2] in seen:
            raise ValueError("이전 도서의 지문 목록 경로 또는 중복 항목을 확인하세요")
        expected, name = match.groups()
        seen.add(name)
        item = path.parent / name
        if not item.is_file() or item.resolve() != item:
            raise ValueError(f"이전 도서 원본 파일이 없거나 링크입니다. {name}")
        if item == path:
            raw = path.read_bytes()
            actual = digest(raw).hexdigest()
        else:
            actual = sha256(item)
        if actual != expected:
            raise ValueError(f"이전 도서의 지문이 다릅니다. 발행 당시 원본을 선택하세요. {name}")
    if raw is None or not _REQUIRED <= seen:
        raise ValueError("이전 도서의 필수 파일 지문이 누락되었습니다")
    data = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("format") != "KPG-road-drawings/1":
        raise ValueError("이전 도서의 발행 형식을 확인하세요")
    if data.get("comparison_file") and (data["comparison_file"] != CHANGE_FILE or CHANGE_FILE not in seen):
        raise ValueError("설계변경 계산서의 원본 지문이 누락되었습니다.")
    if (reopen or "basis" in data) and not {"sections/sheets.json", "sections/sheets.sha256"} <= seen:
        raise ValueError("기존 도서의 sections/sheets.json과 sheets.sha256이 필요합니다")
    if "basis" in data and not {"earthwork.xlsx", "cumulative.csv", "input/project.json",
                                "template.json", "sections/template.json"} <= seen:
        raise ValueError("공종별 원판의 토적표 또는 도면 기록 지문이 누락되었습니다")
    if "basis" in data:
        source = path.parent/"input/project.json"
        if sha256(source) != data.get("snapshot_sha256"):
            raise ValueError("도서에 보관한 입력 사본이 다릅니다")
        project = parse_json(source.read_text(encoding="utf-8"))
        for key in ("terrain", "alignment"):
            name = project[key].get("path")
            if name is not None and (not name.startswith(key+".") or "input/"+name not in seen
                                     or sha256(source.parent/name) != project[key]["sha256"]):
                raise ValueError("도서에 보관한 원자료의 지문을 확인하세요")
        sections = parse_json((path.parent/"sections/sheets.json").read_text(encoding="utf-8"))
        if sections["id"] != data.get("section_id") or sections["source_sha256"] != data["source_sha256"]:
            raise ValueError("도서와 횡단면도의 대조 번호 또는 입력 지문이 다릅니다")
    for kind in ("plan", "profile", "section"):
        for page in data[kind+"_pages"]:
            name = "sections/"+page if kind == "section" else kind+"/"+page["preview"]
            if name not in seen:
                raise ValueError(f"이전 도서의 미리보기 지문이 누락되었습니다. {name}")
    return data


def _index(data):
    """장 번호와 발행 시 임시 번호는 단면의 식별자에 넣지 않는다."""
    rows = {}
    start = None
    for row in data["stations"]:
        key = row["station_id"], row["face"]
        paired = bool(start and start["face"] == "before")
        if (key in rows or not isinstance(key[0], str) or not key[0] or key[1] not in _FACE
                or not isfinite(row["station_m"]) or paired != (key[1] == "after")
                or paired and (start["station_id"] != key[0] or start["station_m"] != row["station_m"])
                or start and not paired and start["station_m"] >= row["station_m"]
                or not re.fullmatch("[0-9a-f]{64}", row["fingerprint"])):
            raise ValueError("도서의 측점 ID와 전후 구분, 순서, 단면 지문을 확인하세요")
        rows[key] = row, start
        start = row
    if not rows or start["face"] == "before":
        raise ValueError("비교할 도면의 단면이 누락되었습니다")
    return rows


def _pages(row):
    plan = ", ".join(p.removeprefix("plan_") for p in row["plan_pages"])
    profile = ", ".join(p.removeprefix("profile_") for p in row["profile_pages"])
    section = row["section_page"].removeprefix("sheet-").removesuffix(".png")
    return f"평면 {plan} · 종단 {profile} · 횡단 {section}"


def _classify(a, b, left, right, layout):
    direct = [label for key, label in _DIRECT.items() if a[key] != b[key]]
    if not direct and a["fingerprint"] != b["fingerprint"]:
        direct.append("횡단 형상 또는 공종")
    interval = []
    # 미산정으로 0 m 수량 칸이 빈칸이 되어도 맞은편 단면에 영향을 전파하지 않는다.
    if a["length_m"] or b["length_m"]:
        interval = [label for key, label in _INTERVAL.items() if a[key] != b[key]]
        if not left or not right or (left["station_id"], left["face"]) != (right["station_id"], right["face"]):
            interval.append("구간 시작 단면")
        elif left["fingerprint"] != right["fingerprint"]:
            interval.append("직전 단면")
        if a["interval_fingerprint"] != b["interval_fingerprint"]:
            interval.append("구간 선형·수량 조건" if "ledger" in a else "구간 선형")
    display = ["도면 서식"] if layout else []
    if _pages(a) != _pages(b):
        display.append("수록 장")
    status = "변경" if direct else "구간 영향" if interval else "배치 변경"
    return status, direct + interval + display


def _numbers(a, b, left, right):
    # 측점 하나가 추가되면 기존 한 구간과 신규 두 구간은 서로 다른 범위다.
    same_span = left and right and (left["station_id"], left["face"]) == (right["station_id"], right["face"])
    values = {}
    for field in ("design_z_m", "ground_z_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3"):
        before, after = (a or {}).get(field), (b or {}).get(field)
        values["before_"+field], values["after_"+field] = before, after
        matched = same_span or not field.endswith("_m3")
        if a and b and "ledger" in b:
            # 공종별 도서의 판 대조는 엑셀과 같은 물리 측선·구간에서만 허용한다.
            matched = bool(b.get("previous")) and (not field.endswith("_m3") or b["previous"]["cut_m3"] is not None)
        values["delta_"+field] = after-before if matched and None not in (before, after) else None
    return values


def _changes(old, new, layout):
    def order(key):
        row, _ = new.get(key) or old[key]
        return row["station_m"], _FACE[key[1]], key[0]

    for key in sorted(old.keys() | new.keys(), key=order):
        a, left = old.get(key, (None, None))
        b, right = new.get(key, (None, None))
        pages = _pages(b or a)
        if not a:
            status, reasons = "추가", ["새 단면"]
        elif not b:
            status, reasons = "삭제", ["이전 판에만 있는 단면"]
        else:
            status, reasons = _classify(a, b, left, right, layout)
            if not reasons:
                continue
            if _pages(a) != pages:
                pages = _pages(a)+" -> "+pages
        yield dict(sheet_id=b["sheet_id"] if b else "", sheet_label=(b or a)["sheet_label"],
                   status=status, reason=", ".join(reasons), pages=pages, **_numbers(a, b, left, right))


def compare(previous: Path, manifest: dict, *, folder=None) -> list[dict]:
    """차이가 있는 단면만 반환한다. 변경 구간의 수량은 종점 행에 귀속한다."""
    try:
        before = _read(previous)
        if not before["project_id"] or before["project_id"] != manifest["project_id"]:
            raise ValueError("같은 과업명, 노선, 평면 좌표계와 표고 기준의 도서를 선택하세요")
        layout = before["layout_sha256"] != manifest["layout_sha256"]
        if before.get("basis") != manifest.get("basis"):
            raise ValueError("같은 계산 방식의 이전 도서를 선택하세요")
        old, new = _index(before), _index(manifest)
        if "basis" in manifest:
            manifest["previous_revision"] = before["revision"]
            if "section_style" in before:
                manifest["previous_style"] = before["section_style"]
            for key in old.keys() & new.keys():
                (a, left), (b, right) = old[key], new[key]
                if a["station_m"] == b["station_m"]:
                    fields = ("e_m", "n_m", "direction", "axis_station_m")
                    if all(a[k] == b[k] for k in fields):
                        b["previous"] = {k: a[k] for k in ("design", "cut_m2", "fill_m2", "cut_m3", "fill_m3",
                                                         "length_m", "cumulative_m3")}
                        # 당초 상세는 한 판만 보관한다. 과거 판의 previous를 재귀로 복제하지 않는다.
                        old_data = b["previous"]
                        for name in ("ground", "stripped", "events"):
                            if name in a:
                                old_data[name] = a[name]
                        old_data["ledger"] = {k: a["ledger"][k] for k in (
                            "raw_m2", "auto_m2", "manual_m2", "area_m2", "note", "geometry_cut_m2",
                            "geometry_fill_m2", "waste_m2", "template") if k in a["ledger"]}
                        if not (left and right and all(left[k] == right[k] for k in
                                ("station_id", "face", "station_m", *fields)) and a["length_m"] == b["length_m"]):
                            old_data.update(cut_m3=None, fill_m3=None)
                        else:
                            old_data["ledger"].update(volume_m3=a["ledger"]["volume_m3"],
                                                      deducted=a["ledger"]["deducted"])
                        prior = a["cumulative_m3"]
                        b["previous_cumulative_m3"] = prior
                        if prior is not None and b["cumulative_m3"] is not None:
                            b["delta_cumulative_m3"] = b["cumulative_m3"] - prior
            if folder is not None:
                change_book(folder/CHANGE_FILE, before, manifest, old, new)
                manifest["comparison_file"] = CHANGE_FILE
        return list(_changes(old, new, layout))
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("이전 도서의 필수 항목과 측점 기록을 확인하세요") from exc
