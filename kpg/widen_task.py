"""확장 대안의 검토 사본, 재검산, 검토한 판의 도서 생성을 분리한다."""

from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from designcore.project import parse_json
from designcore.revisions import fingerprint
from . import __version__, terrain_select, terrain_span
from .design_document import Document
from .design_road import _label
from .design_task import _file, _publish, _save, _verify_inputs
from .plan_base import BaseMap
from .plan_layout import axis_document
from .plan_output import combine, tables
from .report import sha256
from .widen_map import inventory
from .widen_run import calculate


def _read(path, limit):
    path = _file(Path(path))
    if path.stat().st_size > limit * 1024**2:
        raise ValueError(f"확장 입력 크기는 {limit} MiB 이내로 나누세요")
    data = parse_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("확장 설정 또는 결과를 확인하세요")
    return data


def verify(path):
    path = _file(Path(path))
    if path.name != "comparison.json":
        raise ValueError("이전 실행 폴더의 comparison.json이 필요합니다")
    folder = path.parent
    manifest = _file(folder / "files.json")
    files = _read(manifest, 16)
    if (
        not {
            "comparison.json",
            "comparison.xlsx",
            "comparison.png",
            "comparison.pdf",
            "base.dxf",
            "widen.json",
        }
        <= files.keys()
    ):
        raise ValueError("발행 지문 필수 파일이 누락됐습니다")
    for name, digest in files.items():
        p = folder / name
        if (
            p.resolve() != p
            or not p.is_relative_to(folder)
            or not p.is_file()
            or p.relative_to(folder).as_posix() != name
            or sha256(p) != digest
        ):
            raise ValueError(f"발행 파일 누락 또는 지문 불일치 · {name}")
    expected = _file(folder / "files.sha256").read_text(encoding="ascii").strip()
    if sha256(manifest) != expected:
        raise ValueError("발행 지문 목록 불일치")
    result = _read(path, 256)
    if result.get("format") != "KPG-widen-result/1" or result.get("source_sha256") != files["base.dxf"]:
        raise ValueError("확장 검토 판 또는 원도 지문을 확인하세요")
    return result


def _draw(folder, base, spec, result):
    from .plan_image import render

    folder.mkdir()
    data = result.layout
    shutil.copyfile(base.path, folder / "base.dxf")
    if sha256(folder / "base.dxf") != base.digest:
        raise ValueError("현황도 사본 지문 불일치")
    axis_document(data.axis).saveas(folder / "axis.dxf")
    if data.road is not None:
        road = terrain_select.portable(folder, deepcopy(data.road))
        for key in ("alignment", "terrain"):
            road[key]["sha256"] = sha256(folder / road[key]["path"])
        _save(folder / "road.json", road)
        recalc = Document(folder / "road.json").baseline
        for row, other in zip(data.rows, recalc["sections"], strict=True):
            if any(other[k] != row[k] for k in other):
                raise ValueError("확장 도로의 단면과 전체 재계산 결과가 다릅니다")
    terrain_span.write(folder, {}, data.rows)
    names = combine(folder, result)
    tables(folder, result)
    render(folder / "preview.png", base, spec, result, names)


def _issue(folder, report, previous, label, reviewer):
    from . import design_ledger, road_sheets

    if not previous or previous["input_sha256"] != report["input_sha256"]:
        raise ValueError("입력이 바뀌었습니다. 검토 사본을 다시 계산한 뒤 선택하세요")
    item = report["options"].get(label)
    if (
        not item
        or item["blockers"]
        or item["changes"]["stale"]
        or previous["options"][label]["digest"] != item["digest"]
        or previous["options"][label]["blockers"]
    ):
        raise ValueError("검토한 대안의 근거와 보류 목록을 다시 확인하세요")
    if item["totals"].get("cut_m3") is None:
        raise ValueError("지형과 종횡단이 완전한 판만 도서를 생성할 수 있습니다")
    _label(reviewer, "검토자")
    path = folder / label / "road.json"
    drawings, sheets = road_sheets.run(path, folder / "drawings")
    ledger, quantities = design_ledger.run(path, folder / "ledger")
    if (
        sheets["source_sha256"] != sha256(path)
        or quantities["input_sha256"] != sha256(path)
        or item["revision"] != sheets["revision"]
        or item["revision"] != quantities["project"]["revision"]
    ):
        raise ValueError("도서와 토적표의 설계판이 다릅니다")
    for key in ("cut_m3", "fill_m3"):
        if (
            abs(item["totals"][key] - sheets[key]) > 1e-6
            or abs(item["totals"][key] - quantities["totals"][key]) > 1e-6
        ):
            raise ValueError("대안 비교와 도서·토적표의 수량이 다릅니다")
    item["approvals"] = {
        k: dict(reviewer=reviewer, revision=item["revision"], section_sha256=v["digest"])
        for k, v in item["sections"].items()
    }
    if "coverage" in item:
        item["edge_approvals"] = {
            k: dict(reviewer=reviewer, revision=item["revision"], edge_sha256=v)
            for k, v in item["edges"].items()
        }
    report["selected"] = dict(
        option=label,
        reviewer=reviewer,
        revision=item["revision"],
        source_sha256=sha256(path),
        status="검토용 도서 · 현장 승인 대기",
        drawings=drawings.relative_to(folder).as_posix(),
        ledger=ledger.relative_to(folder).as_posix(),
        issues=sheets["issues"] + quantities["issues"],
    )


def publish(base, spec, output, *, previous=None, expected=None, issue=None, reviewer=None, tracked=None):
    from .widen_report import summary, workbook

    tracked = dict(tracked or {})
    spec = terrain_select.resolve_input(dict(spec), base.path.parent)
    if "terrain" in spec:
        tracked[Path(spec["terrain"]["path"])] = spec["terrain"]["sha256"]
    old = None
    if previous:
        previous = _file(Path(previous))
        tracked[previous] = sha256(previous)
        old = verify(previous)
    report, views = calculate(base, spec, old)
    if expected is not None and fingerprint(expected) != fingerprint(report):
        raise ValueError("미리보기와 전체 재계산이 다릅니다. 다시 계산하세요")
    report.update(version=__version__, previous_sha256=tracked.get(previous))

    def build(folder):
        shutil.copyfile(base.path, folder / "base.dxf")
        if sha256(folder / "base.dxf") != base.digest:
            raise ValueError("원도 복사 중 지문 불일치")
        saved = dict(spec, base="base.dxf", base_sha256=spec.get("base_sha256", base.digest))
        _save(folder / "widen.json", terrain_select.portable(folder, saved))
        for k, result in views.items():
            _draw(folder / k, base, dict(spec, name=spec["name"] + " · " + k + "안"), result)
        if issue:
            _issue(folder, report, old, issue, reviewer)
        _save(folder / "comparison.json", report)
        workbook(folder / "comparison.xlsx", report)
        summary(folder, report)
        files = {
            p.relative_to(folder).as_posix(): sha256(p) for p in sorted(folder.rglob("*")) if p.is_file()
        }
        _save(folder / "files.json", files)
        (folder / "files.sha256").write_text(sha256(folder / "files.json") + "\n", encoding="ascii")
        verify(folder / "comparison.json")
        if previous:
            verify(previous)
        base.verify()
        _verify_inputs(tracked)
        return report

    return _publish(output, "design-widen", build)


def run(path, output, **kwargs):
    path = _file(Path(path))
    tracked = {path: sha256(path)}
    spec = _read(path, 16)
    if not isinstance(spec.get("base"), str):
        raise ValueError("base에 현황도 DXF 경로가 필요합니다")
    spec = terrain_select.resolve_input(spec, path.parent)
    return publish(BaseMap(path.parent / spec["base"]), spec, output, tracked=tracked, **kwargs)


def command(args):
    if args.verify:
        r = verify(args.verify)
        print("확장 검토 파일 지문 일치", r["input_sha256"])
        return 0
    if not args.output:
        raise ValueError("--output에 새 실행 폴더를 둘 위치를 지정하세요")
    if args.inspect:
        base = BaseMap(args.inspect)
        layers = inventory(base)

        def inspect(folder):
            _save(folder / "layers.json", dict(source_sha256=base.digest, layers=layers, unread=base.unread))
            base.verify()

        folder, _ = _publish(args.output, "inspect-layers", inspect)
        print("현황 레이어 후보와 객체 근거", folder / "layers.json")
        return 0
    if args.example or getattr(args, "terrain_example", False):
        from .widen_sample import sample_widen, sample_terrain

        if args.issue or args.previous:
            raise ValueError("기존 검토 폴더의 widen.json을 --project에 지정하세요")
        with TemporaryDirectory() as root:
            (sample_terrain if getattr(args, "terrain_example", False) else sample_widen)(Path(root))
            folder, report = run(Path(root) / "widen.json", args.output)
    else:
        folder, report = run(
            args.project, args.output, previous=args.previous, issue=args.issue, reviewer=args.reviewer
        )
    print("확장 대안 검토표", folder / "comparison.xlsx")
    for key, a in report["options"].items():
        print(f"{key}안  {a['state']}  측선 {len(a['widths'])}개  보류 {len(a['blockers'])}건")
    return 3 if any(a["blockers"] or a["changes"]["stale"] for a in report["options"].values()) else 0
