"""현황도 위 계획평면도 발행. 원도, 설계 입력 및 과거 발행물을 덮어쓰지 않는다."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from designcore.project import parse_json

from . import __version__
from .design_document import Document
from .design_task import _file, _publish, _save, _verify_inputs
from .plan_base import BaseMap
from .plan_layout import axis_document
from .plan_output import combine, tables
from .plan_review import review
from .report import sha256


def read(path):
    path = _file(Path(path))
    if path.stat().st_size > 4*1024**2:
        raise ValueError("현황도 설계 설정은 4 MiB 이하로 지정하세요")
    spec = parse_json(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(spec, dict) or spec.get("format") != "KPG-plan/1"
            or not isinstance(spec.get("base"), str) or not spec["base"].strip()):
        raise ValueError("현황 DXF 경로를 포함한 KPG-plan/1 설정이 필요합니다")
    base = BaseMap(path.parent/spec["base"], expected=spec.get("base_sha256"))
    if "road" in spec:
        if not isinstance(spec["road"], str) or not spec["road"]:
            raise ValueError("연결할 도로 설계 파일을 지정하세요")
        spec["road"] = str(_file(path.parent/spec["road"]))
    from .terrain_select import resolve_input
    return base, resolve_input(spec, path.parent)


def _save_inputs(folder, base, config, data):
    # 현황과 중심선은 별도 파일이다. 다시 열 때 계획 객체가 현황으로 재입력되지 않는다.
    shutil.copyfile(base.path, folder/"base.dxf")
    if sha256(folder/"base.dxf") != base.digest:
        raise ValueError("현황도 사본이 원본과 다릅니다")
    saved = dict(config, base="base.dxf", base_sha256=base.digest)
    if "road" in saved:
        saved["road_sha256"] = data.road_digest
    from .terrain_select import portable
    _save(folder/"plan.json", portable(folder, saved))
    if data.axis:
        axis_document(data.axis).saveas(folder/"axis.dxf")
    if data.road:
        project = portable(folder, data.road)
        for key in ("alignment", "terrain"):
            project[key]["sha256"] = sha256(folder/project[key]["path"])
        _save(folder/"road.json", project)
        recalculated = Document(folder/"road.json").baseline
        for row, new in zip(data.rows, recalculated["sections"], strict=True):
            if any(new[k] != row[k] for k in new):
                raise ValueError("저장한 도로 설계의 단면과 미리보기가 다릅니다")


def publish(base, spec, output, *, inputs=None, expected=None):
    from .plan_image import render
    base.verify()
    result = review(base, spec, Path.cwd())
    data = result.layout
    if expected and (result.conflicts != expected.conflicts or result.issues != expected.issues
                     or data.tracked != expected.layout.tracked or data.plan != expected.layout.plan
                     or data.rows != expected.layout.rows):
        raise ValueError("미리보기 후 설계가 바뀌었습니다. 다시 열어 확인하세요")

    def build(folder):
        _save_inputs(folder, base, spec, data)
        names = combine(folder, result)
        rows = tables(folder, result)
        render(folder/"preview.png", base, spec, result, names)
        status = "review" if result.issues or result.conflicts else "calculated"
        unique = len({r["handle"] for r in result.conflicts})
        report = dict(format="KPG-plan-result/1", version=__version__, status=status, name=spec["name"],
                      source_sha256=base.digest, horizontal_crs=spec["horizontal_crs"], length_unit="m",
                      mode="road" if data.revision else "plan", revision=data.revision or None,
                      review_layers=spec["roles"], layers=names, stations=rows, issues=result.issues,
                      conflicts=result.conflicts, object_count=unique, cut_m3=data.cut_m3, fill_m3=data.fill_m3)
        from .terrain_span import write
        write(folder, report, data.rows)
        _save(folder/"review.json", report)
        files = [f"{sha256(p)}  {p.name}\n" for p in sorted(folder.iterdir())]
        (folder/"plan.sha256").write_text("".join(files), encoding="ascii", newline="\n")
        _verify_inputs(data.tracked)
        _verify_inputs(inputs or {})
        return report

    return _publish(output, "design-plan", build)


def run(source, output):
    path = _file(Path(source))
    inputs = {path: sha256(path)}
    base, spec = read(path)
    return publish(base, spec, output, inputs=inputs)


def command(args):
    if args.example:
        from .plan_sample import sample
        with TemporaryDirectory() as folder:
            spec = sample(Path(folder))
            target, result = publish(BaseMap(Path(folder)/"base.dxf"), spec, args.output)
    else:
        target, result = run(args.project, args.output)
    print(f'현황도 위 도로 계획   측점 {len(result["stations"])}개   간섭 후보 {result["object_count"]}개 객체'
          f'   구간별 {len(result["conflicts"])}건   별도 확인 {len(result["issues"])}건')
    print(f'합성 도면   {target / "combined.dxf"}')
    return 3 if result["status"] == "review" else 0
