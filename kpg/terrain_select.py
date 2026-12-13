"""선택한 지형의 출처·시점과 원판을 남기고 새 도로 또는 단지 입력 사본을 만든다."""

from datetime import datetime, timezone
from pathlib import Path
import shutil

from . import terrain_link, evidence
from .design_document import Document
from .design_task import _file, _publish, _save, _verify_inputs
from .report import sha256


def select(source, stage, reviewer, reason):
    source = Path(source)
    folder = source if source.is_dir() else None
    path = _file(folder / terrain_link.FILE if folder else source)
    spec = dict(
        kind="tin_link",
        path=str(path),
        sha256=sha256(path),
        stage=stage,
        reviewer=reviewer,
        reason=reason,
        selected_at=datetime.now(timezone.utc).isoformat(),
    )
    _, mesh, _ = terrain_link.read(path, spec)
    if folder:
        if (folder / "task.json").exists():
            evidence.verify_result(folder)
        for name in ("nodes.csv", "faces.csv", "constraints.csv"):
            if sha256(_file(folder / name)) != mesh.link["tables"].get(name):
                raise ValueError(f"원본 삼각망 표 지문 불일치 · {name}")
    return spec


def attach(project, source, output, *, stage, reviewer, reason):
    doc = Document(_file(Path(project)))
    spec = select(source, stage, reviewer, reason)

    def write(folder):
        original, old = doc._write_sources(folder / "original", doc.initial, doc.baseline)
        draft, data = doc._write_sources(folder / "input", doc.initial, doc.baseline)
        dst = draft.parent / terrain_link.FILE
        previous = draft.parent / data["terrain"]["path"]
        if previous != dst:
            previous.unlink()
        shutil.copyfile(spec["path"], dst)
        data.update(
            terrain=dict(spec, path=dst.name),
            revision="TIN-" + evidence.fingerprint([doc.tracked[doc.source], spec["sha256"], stage])[:16],
        )
        if not doc.site:
            data.update(base_revision=old["revision"], scenario_role="alternative", change_note=reason)
        _save(draft, data)
        check = Document(draft)
        _verify_inputs(doc.tracked)
        _verify_inputs(check.tracked)

        def quantities(obj):
            return {k: obj.baseline.get(k) for k in ("cut_m3", "fill_m3", "quantity_complete")}

        record = dict(
            format="KPG-terrain-selection/1",
            source_sha256=doc.tracked[doc.source],
            original="original/" + original.name,
            design="input/" + draft.name,
            selection=data["terrain"],
            before=quantities(doc),
            after=quantities(check),
            previous_source=terrain_link.describe(doc.terrain),
            terrain=terrain_link.describe(check.terrain),
        )
        _save(folder / "selection.json", record)
        return record

    return _publish(output, "design-terrain", write)


def command(args):
    folder, report = attach(
        args.project, args.source, args.output, stage=args.stage, reviewer=args.reviewer, reason=args.reason
    )
    print(f"지형 연결 사본  {folder / report['design']}")
    print(f"유효 면적 {report['terrain']['area_m2']:.6f} ㎡")
    if not report["after"]["quantity_complete"]:
        print("결측·사면 미교차 검토 필요 · 토공량 미산정")
        return 3
    return 0


def resolve_input(spec, root):
    if "terrain" in spec:
        item = spec["terrain"]
        if (
            not isinstance(item, dict)
            or item.get("kind") != "tin_link"
            or not isinstance(item.get("path"), str)
        ):
            raise ValueError("계획 지형 파일과 tin_link 형식을 확인하세요")
        spec["terrain"] = dict(item, path=str(_file(root / item["path"])))
        if "section" not in spec or "road" in spec:
            raise ValueError("지형을 지정한 계획에는 단면 설정이 필요합니다")
    return spec


def portable(folder, spec):
    if "terrain" not in spec or spec["terrain"].get("kind") != "tin_link":
        return spec
    item = spec["terrain"]
    target = folder / terrain_link.FILE
    if not target.exists():
        shutil.copyfile(item["path"], target)
    if sha256(target) != item["sha256"]:
        raise ValueError("설계 지형 사본의 SHA-256이 다릅니다")
    return dict(spec, terrain=dict(item, path=target.name))


def load_cached(road, tracked, cache):
    from .design_road import _terrain

    item = road["terrain"]
    path = _file(Path(item["path"]))
    if sha256(path) != item.get("sha256"):
        raise ValueError("선택한 지형의 SHA-256이 다릅니다")
    tracked[path] = item["sha256"]
    key = (
        "tin_link",
        evidence.fingerprint(item),
        road["horizontal_crs"],
        road["vertical_datum"],
    )
    if key not in cache:
        cache[key] = _terrain(path, item, road)
    return cache[key]
