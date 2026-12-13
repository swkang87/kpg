"""보관자 전용 대장. 외부 권한 분리와 접수증 별도 보존은 운영자가 담당한다."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from . import trial_receipts
from .design_road import _fields, _label, _positive
from .evidence import fingerprint, regular


def _event(stream, parent, number, action, data):
    return dict(stream=stream, parent=parent, number=number, action=action,
                received=datetime.now(timezone.utc).isoformat(), data=data)


class Registry:
    def __init__(self, db):
        self.db = db
        self.events = []
        for number, payload, digest in db.execute("SELECT * FROM journal ORDER BY seq"):
            row = json.loads(payload)
            if (number != len(self.events)+1 or row["number"] != number or
                    row["parent"] != self.head or fingerprint(row) != digest):
                raise ValueError("보관 대장 접수 순번 또는 지문 불일치")
            self.events.append(dict(row, sha256=digest))

    @property
    def head(self):
        return self.events[-1]["sha256"] if self.events else None

    @property
    def config(self):
        return self.events[0]["data"]

    def add(self, stream, action, data):
        event = _event(stream, self.head, len(self.events)+1, action, data)
        digest = fingerprint(event)
        self.db.execute("INSERT INTO journal VALUES (?,?,?)",
                        (event["number"], json.dumps(event, ensure_ascii=False, allow_nan=False), digest))
        event["sha256"] = digest
        self.events.append(event)
        return event

    def records(self, stream):
        return [e for e in self.events if e["stream"] == stream]

    def bundle(self, source):
        return self.add(uuid4().hex, "bundle", dict(source=_label(source, "관측 출처")))

    def latest(self, bundle):
        rows = self.records(bundle)
        if not rows or rows[0]["action"] != "bundle":
            raise ValueError("보관자가 발급한 관측 묶음 ID가 필요합니다")
        return rows[-1] if len(rows) > 1 else None

    def accept(self, bundle, history, context, proofs):
        """사본의 부모와 대장 최신 접수를 같은 쓰기 트랜잭션 안에서 검사한다."""
        if not history:
            raise ValueError("독립 접수에는 최초 관측 ID와 observation_history가 필요합니다")
        _, previous, record = history
        last = self.latest(bundle)
        if record["reference"] != [self.config["horizontal_crs"], self.config["vertical_datum"]]:
            raise ValueError("보관 대장과 평면·표고 기준이 달라 독립 접수를 보류합니다")
        seq = len(previous)+1
        if last:
            latest = last["data"]
            if latest["observation"]["sha256"] == record["sha256"] and seq == latest["sequence"]:
                if latest["context"] != context or latest["remeasurements"] != proofs:
                    raise ValueError("동일 이력의 지형 또는 검토 조건이 다릅니다")
                return last
        if (seq != (last["data"]["sequence"]+1 if last else 1) or
                record["parent"] != (last["data"]["observation"]["sha256"] if last else None)):
            raise ValueError("관측 이력 분기 또는 누락. 보관 대장 최신 순번·지문을 확인하세요")
        from .trial_controls import cross_check
        cross_check(self, context, record["rows"])
        _duplicates(self, bundle, record, proofs)
        return self.add(bundle, "observation", dict(sequence=seq, observation=record,
                                                    context=context, remeasurements=proofs))

    def verify(self, bundle, sequence, digest):
        last = self.latest(bundle)
        if (not last or last["data"]["sequence"] != sequence or
                last["data"]["observation"]["sha256"] != digest):
            raise ValueError("보관 대장 최신 접수본과 다릅니다. 독립성 미확인")
        return last


def _duplicates(registry, bundle, record, proofs):
    from scipy.spatial import cKDTree

    if not isinstance(proofs, dict):
        raise ValueError("재관측 증빙은 새 관측 ID별로 입력하세요")
    existing = {}
    raw = set()
    for event in registry.events:
        if event["action"] == "observation":
            for point in event["data"]["observation"]["rows"]:
                existing[event["stream"], point["observation_id"].casefold()] = point
            raw.update(p["raw_sha256"] for p in event["data"]["remeasurements"].values())
    points = list(existing.values())
    rows = record["rows"]
    combined = points + rows
    xy = [r["xyz"][:2] for r in combined]
    tree = cKDTree(xy)
    limit = registry.config
    suspects, used = [], set()
    for i, point in enumerate(rows, len(points)):
        name = point["observation_id"]
        if point["pending"]:
            raise ValueError("미확인 재관측은 접수할 수 없습니다")
        same = existing.get((bundle, name.casefold()))
        if same:
            if any(point[k] != same[k] for k in ("xyz", "role", "purpose")):
                raise ValueError(f"{name} 관측 역할·좌표가 바뀌었습니다")
            continue
        hits = tree.query_ball_point(xy[i], limit["horizontal_m"] + 1e-10)
        near = [j for j in hits if j < i and abs(combined[j]["xyz"][2] - point["xyz"][2])
                <= limit["height_m"] + 1e-10]
        if not near:
            continue
        if name not in proofs:
            suspects.append(name)
            continue
        proof = proofs[name]
        _fields(proof, "observed_at instrument operator raw_sha256 reason reviewer")
        for key, value in proof.items():
            _label(value, key)
        if datetime.fromisoformat(proof["observed_at"]).utcoffset() is None:
            raise ValueError("재관측 시각에는 시간대가 필요합니다")
        digest = proof["raw_sha256"]
        if (len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
                or digest in raw or proof["reviewer"] == proof["operator"]):
            raise ValueError("재관측 원시 기록 지문 또는 별도 검토자 확인이 필요합니다")
        raw.add(digest)
        used.add(name)
    if suspects:
        raise ValueError(f"동일 관측 의심 {len(suspects)}건, 접수 보류 " + ", ".join(suspects[:10]))
    if proofs.keys() != used:
        raise ValueError("대상과 일치하지 않는 재관측 증빙입니다")


@contextmanager
def transaction(path, *, create=False):
    path = Path(path)
    if create:
        path.touch(mode=0o600, exist_ok=False)
    regular(path)
    try:
        db = sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if create:
                    db.execute("CREATE TABLE journal(seq INTEGER PRIMARY KEY, payload TEXT, digest TEXT UNIQUE)")
                registry = Registry(db)
                if not create and (not registry.events or registry.events[0]["action"] != "init"):
                    raise ValueError("보관 대장의 최초 등록이 없습니다")
                count = len(registry.events)
                if count:
                    trial_receipts.check(registry)
                if count and "custody" in registry.config:
                    current = str(path.resolve())
                    last = next((e["data"]["location"] for e in reversed(registry.events)
                                 if e["action"] in ("init", "relocate")), None)
                    if last != current:
                        trial_receipts.locations(path, registry.config["custody"])
                        registry.add("registry", "relocate", dict(location=current, previous=last))
                yield registry
                trial_receipts.publish(registry, count)
        finally:
            db.close()
    except sqlite3.Error as exc:
        raise ValueError("보관 대장 형식·사용 권한·잠금 상태를 확인하세요") from exc


def initialize(path, cfg):
    _fields(cfg, "keeper horizontal_crs vertical_datum length_unit horizontal_m height_m", "custody")
    if "custody" in cfg:
        cfg = dict(cfg, custody=trial_receipts.locations(path, cfg["custody"]))
    from .design_ground import _known
    for key in ("keeper", "horizontal_crs", "vertical_datum"):
        if not _known(_label(cfg[key], key)):
            raise ValueError("보관자 및 좌표·표고 기준을 명시하세요")
    if cfg["length_unit"] != "m":
        raise ValueError("보관 대장은 m 단위만 지원합니다")
    for key in ("horizontal_m", "height_m"):
        _positive(cfg[key], key)
    with transaction(path, create=True) as registry:
        return registry.add("registry", "init", dict(id=uuid4().hex, location=str(Path(path).resolve()), **cfg))
