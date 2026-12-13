"""51-1A~E, 50-1F·G. 대장과 다른 보관처의 파일을 따로 복구한다."""
from pathlib import Path
import shutil
import pytest

from kpg import trial_register, trial_receipts, trial_controls, trial_protocol
from kpg.design_task import _save
from kpg.evidence import read_record

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1]/"examples/design"


@pytest.fixture
def guarded(tmp_path):
    db = tmp_path/"db"
    entry = trial_register.initialize(db, read_record(EXAMPLE/"trial_registry.json"))
    with trial_register.transaction(db) as book:
        for i in range(4):
            book.bundle(str(i))
    a, b = [Path(entry["data"]["custody"][k])/entry["data"]["id"] for k in ("archive", "receipts")]
    return db, a, b


def test_rollback_missing_and_move(guarded):
    db, archive, tickets = guarded
    snap = shutil.copyfile(db, db.with_name("old"))
    with trial_register.transaction(db) as book:
        book.bundle("X")
    current = trial_receipts.inspect(db)
    with pytest.raises(ValueError, match="차이 1건"):
        with trial_register.transaction(snap) as book:
            book.bundle("Y")
    moved = db.rename(db.with_name("새 위치"))
    with trial_register.transaction(moved) as book:
        assert book.events[-1]["action"] == "relocate"
        trial_receipts.verify(book, current)
    assert trial_receipts.inspect(moved)["number"] == 7
    archive.rename(archive.with_name("없음"))
    with pytest.raises(ValueError, match="독립 대조 보류"):
        trial_receipts.inspect(moved)


def test_forked_same_sequence_and_holder_copy(guarded, tmp_path):
    db, archive, tickets = guarded
    snapshot = shutil.copyfile(db, tmp_path/"prior")
    with trial_register.transaction(db) as book:
        book.bundle("X")
    last = "000000006.json"
    x = shutil.copyfile(tickets/last, tmp_path/"X.json")
    shutil.copyfile(snapshot, db)
    # 보관 대장과 별도 기록만 함께 복구. 제출자 쪽 증거가 살아 있다.
    (archive/last).unlink()
    with pytest.raises(ValueError, match="되돌림"):
        trial_receipts.inspect(db)
    (tickets/last).unlink()
    with trial_register.transaction(db) as book:
        book.bundle("Y")
    assert trial_receipts.inspect(db)["number"] == read_record(x)["number"] == 6
    with pytest.raises(ValueError, match="접수증"):
        trial_receipts.inspect(db, [x])
    shutil.copyfile(x, tickets/last)
    with pytest.raises(ValueError, match="되돌림"):
        trial_protocol.unseal(db, "임의", tmp_path)
    assert not list(tmp_path.glob("design-trial-*"))


def test_control_rounding_and_axis(guarded):
    db, _, _ = guarded
    for mode, tol in (("truncate", .02), ("nearest", .005)):
        with pytest.raises(ValueError, match="반올림"):
            trial_controls._precision(dict(horizontal_m=tol, height_m=.01),
                                dict(method=mode, survey_m=[.01]*3, control_m=[.001]*3))
    with trial_register.transaction(db) as book:
        with pytest.raises(ValueError, match="조정 기록"):
            trial_controls.confirm(None)


def test_optional_archive_not_independent(tmp_path):
    db = tmp_path/"legacy.db"
    cfg = read_record(EXAMPLE/"trial_registry.json")
    cfg.pop("custody")
    trial_register.initialize(db, cfg)
    with pytest.raises(ValueError, match="별도 기록"):
        trial_receipts.inspect(db)
    with pytest.raises(ValueError, match="분리"):
        trial_register.initialize(tmp_path/"another", dict(cfg, custody=dict(archive="a", receipts="a/b")))


def test_odx_mapping_observations_and_checks(tmp_path):
    from kpg.report import sha256
    files = {n: tmp_path/n for n in ("manifest", "mapping", "marks", "survey")}
    files["survey"].write_text("A,B")
    files["marks"].write_text("EPSG:5187\n1 2 3 10 20 a.jpg P\n1 2 3 11 20 b.jpg P\n4 5 6 15 30 b.jpg CHK-C\n")
    files["mapping"].write_text("output,role\nP,gcp\nCHK-C,check\n")
    spec = dict(horizontal_crs="EPSG:5187", evidence={k: dict(sha256=sha256(files[k]))
                                                   for k in ("marks", "survey")})
    _save(files["manifest"], dict(horizontal=spec["horizontal_crs"], survey=spec["evidence"]["survey"],
                                    outputs={"gcp_list.txt": sha256(files["marks"])}))
    assert trial_controls._odx(files, spec) == {"P": [1, 2, 3]}
    files["mapping"].write_text("output,role\nP,gcp\nCHK-C,gcp\n")
    with pytest.raises(ValueError, match="검사점"):
        trial_controls._odx(files, spec)
