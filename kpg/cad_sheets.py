"""기존 선형/횡단 엔진으로 사무실 도면, 측점별 검토표와 화면 미리보기를 만든다."""
from collections import defaultdict
from concurrent.futures import CancelledError
from dataclasses import asdict
from math import hypot, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

from .cad_preview import render
from .cloud_index import hash_file
from .config import Config, InputError, positive, string
from .report import Run, write_csv
from .sections import cross_sections
from .sheets import drawing_style


class _SheetRun(Run):
    def summary(self, message):
        self.note(message)


def _overlays(folder, probes, drawn, sections, tolerance, stats):
    """비교에는 CSV 반올림 전 높이를 쓴다. 비교 불가와 도면에 없는 점도 표에 남긴다."""
    visible = {sheet.section.name for sheet in drawn}
    overlays = defaultdict(list)
    errors, rows = [], []
    exceeded = 0
    for p in probes:
        dh = p.result.get("dh_m")
        station = p.section.name if p.section else ""
        if dh is None:
            layer, status = "KPG_NO_DH", "미산정"
        else:
            errors.append(dh)
            if tolerance is None:
                layer, status = "KPG_MEASURED", "기준 미지정"
            elif abs(dh) > tolerance:
                layer, status = "KPG_OVER", "초과"
                exceeded += 1
            else:
                layer, status = "KPG_MEASURED", "범위 내"
        if station in visible:
            overlays[station].append((p.offset, p.h, layer))
        rows.append(dict(point=p.name, station=station, offset_m=p.offset,
                         measured_h_m=p.h, cloud_h_m=p.result.get("cloud_h_m"), dh_m=dh,
                         tolerance_m=tolerance, review=status, sheet_layer=layer if station in visible else ""))
    if rows:
        write_csv(folder / "height_review.csv", tuple(rows[0]), rows)
    stats.update(stations=len(sections), drawn=len(drawn), measured=len(rows), compared=len(errors),
                 measured_on_sheet=sum(map(len, overlays.values())), missing=len(rows) - len(errors),
                 exceeded=exceeded if tolerance is not None and errors else None,
                 assessment="실측 자료 없음" if not rows else "비교 가능점 없음" if not errors
                 else "기준 미지정" if tolerance is None else f"초과 {exceeded}점",
                 rmse_m=hypot(*errors) / sqrt(len(errors)) if errors else None)
    return overlays


def build(source: Path, folder: Path, *, tolerance=None, interval=None, band=None,
          scale=None, per_sheet=None, cancel=None):
    """YAML에 있는 현장 좌표계·분류·양식을 유지하고, 입력한 항목만 이번 실행에 적용한다."""
    if tolerance is not None:
        tolerance = positive(tolerance, "높이 검토 기준")
    cfg = Config.load(source)
    cloud, measured = cfg.section("pointcloud"), cfg.section("measured")
    reference = None
    if "vertical_reference" in cloud or (measured.get("file") and "vertical_reference" in measured):
        reference = string(cloud.get("vertical_reference"), "점군 표고 기준").strip()
        if measured.get("file") and reference != string(measured.get("vertical_reference"), "실측 표고 기준").strip():
            raise InputError("점군과 실측의 표고 기준이 다릅니다. 높이를 같은 기준으로 맞춘 뒤 비교하세요")
    for group, key, value in (("sections", "interval_m", interval), ("sections", "band_m", band),
                              ("drawing", "section_scale", scale), ("drawing", "sections_per_sheet", per_sheet)):
        if value is not None:
            cfg.data[group] = dict(cfg.section(group), **{key: value})
    stats = dict(drawing=asdict(drawing_style(cfg)), sections=cfg.section("sections"), vertical_reference=reference,
                 crs=cfg.section("crs").get("horizontal", "EPSG:5187"))
    if any(folder.iterdir()):
        raise InputError("도면은 새 폴더에만 저장할 수 있습니다")

    def review(probes, drawn, sections):
        return _overlays(folder, probes, drawn, sections, tolerance, stats)

    with TemporaryDirectory(dir=folder) as temp:
        run = _SheetRun(Path(temp), "cad", cfg)
        if measured.get("file") and reference is None:
            run.warn("height_reference", "표고 기준이 기록되지 않았습니다. 점군과 실측의 높이 기준을 확인하세요")
        run.note(f"이번 실행에 반영한 횡단 설정 {stats['sections']}")
        run.note(f"도면 설정 {stats['drawing']}, 높이 검토 기준(m) {tolerance}")
        status = cross_sections(cfg, run, folder, None, review=review, cancel=cancel)
        if run.errors:
            raise InputError("\n".join(r["message"] for r in run.rows if r["level"] == "ERROR")[:2000])
        if cancel is not None and cancel.is_set():
            raise CancelledError
        (run.path / "section_summary.csv").rename(folder / "section_summary.csv")
        stats["previews"] = render(folder, cancel=cancel)
        for file in folder.glob("*.dxf"):
            if file.with_suffix(".png").name not in stats["previews"]:
                run.warn("cad_preview", f"{file.name} 미리보기를 작성하지 못했습니다. cad_preview.txt를 확인하세요")
        stats["warnings"] = len(run.rows)
        stats["input_files"] = [{"path": str(p), "sha256": hash_file(p, cancel)} for p in run.input_stats]
        run.verify_inputs()
        run.diagnostics()
        run.summary(f"성공: {status} (경고 {len(run.rows)}건)")
        for file in run.path.iterdir():
            file.rename(folder / file.name)
    return stats
