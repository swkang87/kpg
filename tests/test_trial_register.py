"""50-1A~F 및 50-5D. 사본 분기, 재등록, 보완 영향권을 합성 지형으로 시험한다."""
import csv
import json
from pathlib import Path
import shutil
import sqlite3

import pytest

from kpg import design_ground, tin, trial_register as journal
from kpg.ground_influence import _group
from kpg.report import write_csv
from kpg.terrain_select import select

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1]/"examples/design"


def _read(p):
    return json.loads(p.read_bytes())


@pytest.fixture
def setup(tmp_path):
    root = tmp_path/"입력"
    shutil.copytree(EXAMPLE, root)
    reg = tmp_path/"보관 대장.db"
    opts = _read(root/"trial_registry.json")
    opts["horizontal_crs"] = "EPSG:5187"
    journal.initialize(reg, opts)
    with journal.transaction(reg) as book:
        bundle = book.bundle("합성 1")["stream"]
    terrain = root/"terrain"
    terrain.mkdir()
    site = _read(root/"site.json")
    site["horizontal_crs"] = opts["horizontal_crs"]
    tin.build(root/"site_points.csv", terrain, datum=site["vertical_datum"], max_edge=15, max_slope=70)
    site["terrain"] = select(terrain, "pre_demo", "담당자", "합성 검산")
    (root/"site.json").write_text(json.dumps(site))
    spec = _read(root/"ground.json")
    spec["survey"]["horizontal_crs"] = site["horizontal_crs"]
    spec["patches"][0]["reason"] = "합성 보완"
    spec["policy"]["gcp_radius_m"] = 40
    survey = root/"ground_survey.csv"
    with survey.open(encoding="utf-8-sig") as f:
        points = [dict(r, observation_id="ID-"+r["id"]) for r in csv.DictReader(f)]

    def run(folder, rows=points, group=bundle, proofs=None):
        write_csv(survey, list(rows[0]), rows)
        spec["observation_history"] = dict(path=folder, initialize=not (root/folder).exists())
        (root/"ground.json").write_text(json.dumps(spec))
        return design_ground.run(root/"ground.json", tmp_path, registry=reg if group else None,
                                 bundle=group, proofs=proofs)[1]

    return reg, root, bundle, points, run


def test_latest_receipt_moving_and_forks(setup):
    reg, root, bundle, points, run = setup
    for _ in range(3):
        r = run("원판")
    assert r["receipt"]["sequence"] == 3 and r["independence"] == "독립 검증 후보"
    for folder in ("X", "Y", "사본"):
        shutil.copytree(root/"원판", root/folder)
    new = dict(points[0], id="G07", observation_id="새점", e_m="17.001", n_m="7", z_m="50.031")
    x = run("X", [*points, new])
    repeat = run("사본", [*points, new])
    assert repeat["receipt"] == x["receipt"]
    with pytest.raises(ValueError, match="분기"):
        run("Y", [*points, dict(new, role="check")])
    with pytest.raises(ValueError, match="분기"):
        run("빈 폴더")
    assert not (root/"Y/00000004.json").exists()
    with journal.transaction(reg) as book:
        assert len(book.records(bundle)) == 5
        with pytest.raises(ValueError, match="미확인"):
            book.verify(bundle, 3, r["observation_sha256"])
        book.verify(bundle, 4, x["observation_sha256"])
    (root/"X").rename(root/"이동")
    assert run("이동")["receipt"]["sequence"] == 5
    with pytest.raises(ValueError, match="최초 관측 ID"):
        run("이동", [dict(points[0], role="check"), *points[1:]])
    with pytest.raises(ValueError, match="분기"):
        run("사본", [*points, new])


def test_cross_bundle_rounding_and_review(setup):
    reg, root, bundle, points, run = setup
    extra = dict(points[0], id="G07", observation_id="G07", e_m="17.001", n_m="7", z_m="50.031")
    run("공통", [*points, extra])
    changed = dict(extra, role="check", observation_id="G99", id="G99", e_m="17")
    with pytest.raises(ValueError, match="동일 관측 의심 1건"):
        run("공통", [changed, *reversed(points)])
    with journal.transaction(reg) as book:
        second = book.bundle("별도 자료")["stream"]
    for value in ["17", "17.001"]:
        with pytest.raises(ValueError, match="동일 관측 의심"):
            run("새 대장", [dict(changed, e_m=value), *points], second)
    assert not (root/"새 대장").exists()
    draft = run("참고용", [changed, *points], None)
    assert draft["independence"] == "독립성 미확인"
    assert not sum(r["independent_outside"] for r in draft["influence"])
    with pytest.raises(ValueError, match="필수"):
        run("공통", [changed, *points], proofs={"G99": {"reviewer": "A"}})
    proof = dict(reviewer="확인자", operator="측량자", instrument="합성", observed_at="2026-12-10T17:30:00+09:00",
                 reason="별도 원시 기록 대조", raw_sha256="c"*64)
    result = run("공통", [changed, *points], proofs={"G99": proof})
    assert result["receipt"]["sequence"] == 2


def test_influence_and_common_points(setup):
    reg, root, bundle, points, run = setup
    report = run("원판")
    grass = next(r for r in report["influence"] if r["surface"] == "초지")
    assert (grass["inside"], grass["boundary"], grass["outside"]) == (3, 0, 0)
    assert grass["before"]["rmse_m"] == pytest.approx(0.0682544259859)
    assert grass["after"]["rmse_m"] == pytest.approx(0.01704894914)
    assert grass["review"] == "미검증" and not report["omission_approved"]
    assert grass["gcp_stats"]["valid"] == 3
    assert _group([33, 42], {33}) == "경계"
    assert _group([33, 42], {33, 42}) == "안"
    assert _group([33], {42}) == "밖"
    assert _group([], {42}) == "결측"
    assert report["terrain_context"]["grid_sha256"] is None
    assert len(report["terrain_context"]["faces_sha256"]) == 64


def test_registry_integrity_and_missing(setup):
    reg, root, bundle, points, run = setup
    with pytest.raises(FileExistsError):
        journal.initialize(reg, _read(EXAMPLE/"trial_registry.json"))
    with sqlite3.connect(reg) as db:
        db.execute("UPDATE journal SET digest='changed' WHERE seq=1")
    db.close()
    with pytest.raises(ValueError, match="지문"):
        run("공통")
    reg.unlink()
    with pytest.raises(FileNotFoundError):
        run("공통")
    assert not reg.exists()


def test_mock_independent_cycle_and_stale_receipt(setup):
    """공개 자료로 접수 절차만 연습한다. 계상값 자체는 별도 해석해 시험에서 검산한다."""
    from kpg import trial_protocol as protocol, design_site
    from kpg.design_audit_io import COLUMNS

    reg, root, bundle, points, run = setup
    # 절차 시험을 위한 보관자 역할. 이 임시 대장은 시험 종료 시 폐기한다.
    template = _read(root/"trial_protocol.json")
    first = dict(template, mode="reproduction")
    p = root/"holder.json"
    p.write_text(json.dumps(first))
    key = protocol.freeze(reg, p)["stream"]
    protocol.submit(reg, key, design_site.run(root/"trial_site.json", root)[0])
    protocol.unseal(reg, key, root)
    protocol.review_site(reg, key, "검토자", "합성 절차 시험")
    receipt = run("원본")["receipt"]
    ground = dict(bundle=bundle, sequence=receipt["sequence"], sha256=receipt["sha256"])
    folder, data = design_site.run(root/"site.json", root)
    scope, table, sections = {}, [], []
    for r in data["rows"]:
        line = r["block_id"]
        s, face, length = r["station_m"], r["face"], r["length_m"]
        width = 12 if line == "B1" else 13
        scope.setdefault(line, []).append(dict(station_m=s, face=face, extent=None if length is None else length*width))
        fields = ("station_m", "face", "e_m", "n_m", "right_e", "right_n", "ground", "design")
        sections.append(dict(line=line, **{k: r[k] for k in fields}))
        for item in ("cut", "fill"):
            table.append(dict(alignment_id=line, station_m=s, face=face, item=item, scope="same",
                              area_m2=r[item+"_m2"], length_m=length, volume_m3=r[item+"_m3"],
                              source_cell=f"합성 {len(table)+1}"))
    write_csv(root/"blind.csv", COLUMNS, table)
    coordinates = {k: data["input"][k] for k in ("length_unit", "horizontal_crs", "vertical_datum")}
    (root/"sections.json").write_text(json.dumps(dict(**coordinates, sections=sections)))
    spec = dict(template, field_id="절차 연습", design="site.json", mode="independent", adjusted=False,
                exposed=False, reference="blind.csv", sections="sections.json", observation=ground, scope=scope,
                section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01))
    p.write_text(json.dumps(spec))
    key = protocol.freeze(reg, p)["stream"]
    protocol.submit(reg, key, folder)
    _, result = protocol.unseal(reg, key, root)
    assert result["classification"] == "독립 시험 후보"
    assert not result["holds"] and not result["field_approved"]
    assert all(not r["holds"] for r in result["sections"])
    run("원본")
    with pytest.raises(ValueError, match="최신판"):
        protocol.unseal(reg, key, root)
