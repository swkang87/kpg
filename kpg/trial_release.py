"""합성 입력을 개발 환경과 압축 해제 실행판에서 각각 재계산한다."""
import platform
import shutil
from math import isclose
from pathlib import Path

from . import __version__, design_ground, design_ledger, design_sheets, road_sheets
from .design_task import _save
from .evidence import read_record
from .report import sha256
from .terrain_link import UNVERIFIED
from .trial_rehearsal import rehearse


def warning_text(text, *, pdf=False):
    # Windows 한글 글꼴의 공백 글리프를 PDF 추출기가 U+0001로 반환하기도 한다.
    if pdf:
        text = text.replace("\x01", " ")
    return "".join(UNVERIFIED.split()) in "".join(text.split())


def _warning(path):
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True)
        try:
            return any(UNVERIFIED in str(v) for sheet in book for row in sheet.values for v in row if v)
        finally:
            book.close()
    if path.suffix == ".dxf":
        import ezdxf
        doc = ezdxf.readfile(path)
        text = "".join(e.plain_text() for e in doc.entitydb.values()
                       if e.is_alive and e.dxftype() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"))
    else:
        if not path.read_bytes().startswith(b"%PDF"):
            return False
        from pypdf import PdfReader
        text = "".join(page.extract_text() for page in PdfReader(path).pages)
    return warning_text(text, pdf=path.suffix == ".pdf")


def _output(folder):
    outputs = []
    for name, draw, count in (("road", road_sheets, 10), ("site", design_sheets, 4)):
        example = folder / f"{name}.json"
        ledger, _ = design_ledger.run(example, folder)
        sheets, _ = draw.run(example, folder)
        files = [f for d in (ledger, sheets) for f in sorted(d.rglob("*")) if f.suffix in (".xlsx", ".dxf", ".pdf")]
        if len(files) != count:
            raise ValueError("구판 경고 확인 대상 파일 수 오류")
        for file in files:
            outputs.append(dict(path=str(file.relative_to(folder)), sha256=sha256(file), warning=_warning(file)))
    return outputs


def verify(output, against=None):
    from uuid import uuid4
    src = Path(__file__).resolve().parents[1]
    base = (src.parent if src.name.lower() == "runtime" else src)/"examples/design"
    folder = Path(output).resolve()/("한글 경로 검산 "+uuid4().hex[:8])
    folder.mkdir(parents=True)
    _, trial = rehearse(folder, base)
    _, surface = design_ground.run(base/"ground.json", folder)
    grass = next(r for r in surface["influence"] if r["surface"] == "초지")
    if grass["outside"] != 0 or grass["inside"] != 3 or grass["review"] != "미검증":
        raise ValueError("초지 보완 영향권 확인 실패")
    for name in ("road.json", "road_points.csv", "road_alignment.json", "site.json", "site_points.csv"):
        shutil.copyfile(base/name, folder/name)
    warnings = _output(folder)
    numeric = [s["kpg_m3"] for s in trial["summaries"]]
    invariant = dict(version=__version__, assessment=[s["status"] for s in trial["summaries"]],
                     samples=trial["samples"], outside=grass["outside"], grass_review=grass["review"],
                     inputs={p.name: sha256(p) for p in sorted(base.iterdir())
                             if p.is_file() and (p.name.startswith("trial_") or p.name in
                                 {"road.json", "road_points.csv", "road_alignment.json", "site.json",
                                  "site_points.csv", "ground.json", "ground_survey.csv"})},
                     legacy=[Path(e["path"]).name for e in warnings])
    if against:
        original = read_record(Path(against))
        if (original.get("warnings_verified") is not True or original.get("invariant") != invariant or not all(isclose(x, y, rel_tol=0, abs_tol=1e-6)
                for x, y in zip(original["quantities_m3"], numeric, strict=True))):
            raise ValueError("개발판과 실행판 입력·수량·판정이 다릅니다")
    result = dict(invariant=invariant, quantities_m3=numeric, platform=platform.system(), outputs=warnings,
                  compared=bool(against), packaged=src.name.lower() == "runtime",
                  warnings_verified=all(w["warning"] is True for w in warnings), field_approved=False,
                  manual=["Excel 전체 재계산과 사본 재개방", "ZWCAD 해칭·미러·저장", "축척 1/500에서 50 m를 100 mm로 실측"])
    _save(folder/"verification.json", result)
    return folder, result
