"""설계판 밖에 누적하는 관측 용도 이력. 실행 취소와 별개로 과거 사용을 대조한다."""

from collections import defaultdict
from pathlib import Path
import json

from . import evidence
from .design_road import _fields, _label
from .design_ground_stats import INDEPENDENT


def _purpose(role):
    return "독립" if role in INDEPENDENT else "보완" if role == "patch" else "높이"


def _load(folder):
    entries = []
    previous = None
    for i, path in enumerate(sorted(folder.glob("*.json")), 1):
        if path.name != f"{i:08}.json":
            raise ValueError("관측 이력 순번이 다릅니다. 누락된 원판을 확인하세요")
        item = evidence.read_record(path, 64 * 1024**2)
        digest = item.pop("sha256", None)
        if item.get("parent") != previous or digest != evidence.fingerprint(item):
            raise ValueError("관측 이력 지문 불일치")
        previous = digest
        entries.append(dict(item, sha256=digest))
    return entries


def index_history(folder, design, mesh, initialize=False):
    """검증 대장과 설계 화면이 동일한 이력 지문·좌표 기준을 사용한다."""
    if folder.is_symlink():
        raise ValueError("관측 이력 폴더의 바로가기를 사용할 수 없습니다")
    entries = _load(folder)
    if not entries and not initialize:
        raise ValueError("처음 등록할 때만 initialize를 지정하세요")
    coord = [design["horizontal_crs"], design["vertical_datum"]]
    seen = {}
    places = defaultdict(list)
    history = set()
    for entry in entries:
        if entry["reference"] != coord:
            raise ValueError("관측 이력의 좌표·표고 기준이 다릅니다")
        history.add(entry["sha256"])
        for r in entry["rows"]:
            seen[r["observation_id"].casefold()] = r
            places[tuple(r["xyz"][:2])].append(r)
    if mesh.link and any(rev.get("observations") not in history for rev in mesh.link["revisions"]):
        raise ValueError("이 지형의 보완 관측 이력이 누락되었습니다")
    return entries, coord, seen, places


def prepare(root, spec, points, source, design, mesh, hold):
    cfg = spec.get("observation_history")
    if cfg is None:
        if mesh.link:
            raise ValueError("연결 지형에는 설계판 밖의 observation_history를 지정하세요")
        return None
    _fields(cfg, "path", "initialize remeasurements")
    folder = root / Path(cfg["path"])
    if folder.is_symlink() or type(cfg.get("initialize", False)) is not bool:
        raise ValueError("관측 이력 폴더와 최초 등록 여부를 확인하세요")
    if not folder.is_dir() and not cfg.get("initialize"):
        raise ValueError("관측 사용 이력을 찾을 수 없습니다")
    entries, coord, seen, places = index_history(folder, design, mesh, cfg.get("initialize", False))
    decisions = cfg.get("remeasurements", {})
    if not isinstance(decisions, dict):
        raise ValueError("재관측 확인은 최초 관측 ID별로 입력하세요")
    active, rows = set(), []
    for name, p in points.items():
        uid = p["observation_id"]
        if not uid or uid.casefold() in active:
            raise ValueError("최초 관측 ID(observation_id)를 중복 없이 입력하세요")
        active.add(uid.casefold())
        xyz = [p[k] for k in ("e_m", "n_m", "z_m")]
        purpose = _purpose(p["role"])
        prior = seen.get(uid.casefold())
        if prior and (prior["purpose"] != purpose or prior["xyz"] != xyz):
            raise ValueError(f"{name} 최초 관측 ID의 용도 또는 좌표를 바꿀 수 없습니다")
        others = [r for r in places[tuple(xyz[:2])] if r["purpose"] != purpose]
        decision = decisions.get(uid)
        if others:
            if any(r["xyz"] == xyz for r in others):
                raise ValueError(f"{name} 동일 관측을 다시 사용할 수 없습니다")
            if decision is None:
                p["pending"] = True
                hold.append(f"{name} 같은 위치의 재관측 · 독립성 확인 전 사용 보류")
            else:
                _fields(decision, "reviewer reason")
                for key in decision:
                    _label(decision[key], "재관측 확인")
        rows.append(
            dict(
                observation_id=uid,
                source_id=name,
                source_line=p["source_line"],
                xyz=xyz,
                role=p["role"],
                purpose=purpose,
                decision=decision,
                pending=p.get("pending", False),
            )
        )
    record = dict(
        format="KPG-observations/1",
        parent=entries[-1]["sha256"] if entries else None,
        reference=coord,
        revision=design["revision"],
        source_sha256=source,
        rows=rows,
    )
    record["sha256"] = evidence.fingerprint(record)
    return folder, entries, record


def append(state):
    folder, entries, record = state
    folder.mkdir(exist_ok=True)
    if _load(folder) != entries:
        raise ValueError("작업 중 관측 이력이 변경되었습니다. 다시 계산하세요")
    path = folder / f"{len(entries) + 1:08}.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, allow_nan=False)
