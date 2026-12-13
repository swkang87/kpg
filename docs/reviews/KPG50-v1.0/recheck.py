"""KPG 0.49.0의 검토 반례. 현상 재현용이며 제품의 합격 시험과 구분한다."""
import csv
import json
from pathlib import Path
from shutil import copytree
from subprocess import check_output
import sys
from tempfile import TemporaryDirectory

import ezdxf
import shapely

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from kpg import design_ground, design_ledger, design_sheets, road_sheets, terrain_link, tin
from kpg.design_document import Document
from kpg.plan_base import BaseMap
from kpg.report import write_csv
from kpg.terrain_select import select
from kpg.terrain_span import SurfaceIndex
from kpg.widen_sample import sample_terrain

EXAMPLE = ROOT / "examples" / "design"


def fork(root):
    dest = root / "terrain"
    dest.mkdir()
    design = json.loads((EXAMPLE / "site.json").read_text("utf-8-sig"))
    spec = json.loads((EXAMPLE / "ground.json").read_text("utf-8-sig"))
    design["horizontal_crs"] = spec["survey"]["horizontal_crs"] = "EPSG:5187"
    tin.build(EXAMPLE / "site_points.csv", dest, datum=design["vertical_datum"], max_edge=15, max_slope=70)
    design["terrain"] = select(dest, "pre_demo", "합성", "분기 전 지형")
    (root / "site.json").write_text(json.dumps(design), encoding="utf-8")
    assert terrain_link.read(dest / terrain_link.FILE)[1].link["grid"] is None
    with (EXAMPLE / "ground_survey.csv").open(encoding="utf-8-sig") as f:
        rows = [dict(row, observation_id="OBS-" + row["id"]) for row in csv.DictReader(f)]
    patch = next(r for r in rows if r["role"] == "patch")
    points = [r for r in rows if r != patch]
    new = dict(points[0], role="gcp", id="G07", observation_id="OBS-G07", e_m="17", n_m="7", z_m="50.031")
    edits = spec.pop("patches")
    edits[0]["reason"] = "합성 초지 보완"

    def run(name, group, *, apply=False):
        spec["patches"] = edits if apply else []
        spec["observation_history"] = dict(path=name, initialize=not (root / name).exists())
        project = root / "ground.json"
        project.write_text(json.dumps(spec), encoding="utf-8")
        write_csv(root / "ground_survey.csv", list(group[0]), group)
        return design_ground.run(project, root)[1]

    for _ in range(3):
        first = run("common", points)
    for name in ("X", "Y", "control"):
        copytree(root / "common", root / name)
    # S01은 현재 삼각망의 절점이므로 기존 위치 검사가 이력 검사와 별개로 작동한다.
    try:
        run("control", [*points, dict(patch, role="check", target_id="")])
    except ValueError as exc:
        assert "지형 절점과 같습니다" in str(exc)
        print("50-1E 대조", exc)
    else:
        raise AssertionError("지형 절점이 검사점으로 허용됨")
    x = run("X", [*points, new, patch], apply=True)
    y = run("Y", [*points, dict(new, role="check"), patch], apply=True)
    records = [json.loads((root / name / "00000004.json").read_bytes()) for name in ("X", "Y")]
    assert records[0]["parent"] == records[1]["parent"] == first["observation_sha256"]
    assert records[0]["sha256"] != records[1]["sha256"]
    for branch, report in (("X", x), ("Y", y)):
        n = next(s["valid"] for s in report["surfaces"]
                 if s["surface"] == "포장" and s["stage"] == "지면 분류 후")
        print("50-1E", branch, "4번", report["status"], "입력 사본", report["transfer_ready"], "포장 유효점", n)
        assert report["transfer_ready"] and n == (3 if branch == "X" else 4)
    print("50-1E 3번 부모 지문 동일, 4번 지문 상이")


def edges(root):
    sample_terrain(root, missing=False)
    mesh = terrain_link.read(root / "tin" / terrain_link.FILE)[1]
    xy = {tuple(p[:2]): i for i, p in enumerate(mesh.xyz)}

    def compare():
        index = SurfaceIndex(mesh)
        return {s: index.inspect(shapely.box(s, -3, s+10, 3))["terrain_sha256"]
                for s in range(0, 100, 10)}

    baseline = compare()
    for start, end, expect in [((42, 2), (44, 2), [40]), ((50, 0), (50, 2), [40, 50])]:
        a, b = xy[start], xy[end]
        key = tuple(sorted((a, b)))
        assert sum(a in tri and b in tri for tri in mesh.triangles) == 2 and key not in mesh.constraints
        mesh.constraints[key] = (1, 1, a, b)
        changed = [s for s, digest in compare().items() if baseline[s] != digest]
        del mesh.constraints[key]
        print("49-6C", start, end, "변경 구간 시작 측점", changed)
        assert changed == expect


def layers(root):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.layers.new("EXISTING")
    doc.layers.new("PLAN").freeze()
    doc.modelspace().add_line((0, 0), (10, 0), dxfattribs={"layer": "EXISTING"})
    doc.modelspace().add_line((0, 2), (10, 2), dxfattribs={"layer": "PLAN"})
    doc.layout().add_text("ANSWER", dxfattribs={"layer": "EXISTING"})
    path = root / "test.dxf"
    doc.saveas(path)
    base = BaseMap(path)
    answers = [e for e in base.doc.layout().query("TEXT") if e.dxf.text == "ANSWER"]
    assert "PLAN" in base.hidden and len(answers) == 1
    assert len(base.features) == 2 and not any(f.label == "ANSWER" for f in base.features)
    print("50-2C 동결 계획선 1건이 모형 목록에 포함, 배치 문자 1건은 사본에만 존재")


WARNING = "원본 유효면 미확인"


def has_warning(path):
    if path.suffix == ".xlsx":
        book = load_workbook(path, read_only=True)
        try:
            chunks = [v for sheet in book for row in sheet.values for v in row if isinstance(v, str)]
        finally:
            book.close()
    elif path.suffix == ".dxf":
        doc = ezdxf.readfile(path)
        chunks = [e.plain_text() for e in doc.entitydb.values()
                  if e.is_alive and e.dxftype() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF")]
    else:
        chunks = [check_output(["pdftotext", "-enc", "UTF-8", str(path), "-"]).decode("utf-8")]
    text = "".join("".join(chunks).split())
    assert text, f"{path.name}에서 텍스트를 꺼내지 못했습니다."
    return "".join(WARNING.split()) in text


def outputs(root):
    for name, draw, expected in [("road", road_sheets, [2, 5, 3]), ("site", design_sheets, [1, 2, 1])]:
        project = EXAMPLE / (name + ".json")
        editor = Document(project).baseline.get("terrain_review", {})
        assert (editor.get("status") == WARNING) == (name == "site")
        first, report = design_ledger.run(project, root)
        _, repeated = design_ledger.run(project, root)
        assert report["result_sha256"] == repeated["result_sha256"]
        source, = first.rglob(name + ".json")
        record = json.loads(source.read_bytes())
        assert record["quantity_complete"] and record["terrain_review"]["status"] == WARNING
        drawings, manifest = draw.run(project, root)
        counts = []
        for suffix in ["xlsx", "dxf", "pdf"]:
            files = [p for folder in (first, drawings) for p in folder.rglob("*." + suffix)]
            counts.append(len(files))
            assert not any(has_warning(p) for p in files)
        assert counts == expected
        print("49-1C", name, "경고 미검출 XLSX/DXF/PDF", counts,
              "토적표", report["status"], "도서", manifest["status"], "토적표 결과 지문 반복 일치")


if __name__ == "__main__":
    for test in (fork, edges, layers, outputs):
        with TemporaryDirectory() as directory:
            test(Path(directory))
