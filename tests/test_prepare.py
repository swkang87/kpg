"""현장 설정에서 검증된 입력과 미리보기까지. 모두 합성 자료다."""
import json
from pathlib import Path
from threading import Event

import pytest

from conftest import csv_rows
from kpg.config import InputError
from kpg.engine import Cancelled, verified_photos
from kpg.prepare import prepare
from kpg.report import sha256


def test_prepare_matches_cli_and_keeps_previous_runs(site):
    site.cfg["photos"]["recursive"] = True
    sub = site.photos / "하위 폴더"
    sub.mkdir()
    (site.photos / "나.jpeg").rename(sub / "나.jpeg")
    cfg = site.save()
    originals = {f: sha256(f) for f in site.base.rglob("*") if f.is_file()}
    output = site.base / "비교 입력"
    messages = []
    verified = prepare(cfg, output, log=messages.append)
    record = json.loads((verified / "ab_manifest.json").read_text(encoding="utf-8"))
    assert verified.parent == site.base / "결과 폴더" / "verify-ab"
    assert record["counts"] == dict(photos=2, observations=3, gcp=1, check=1)
    assert any(line.startswith("경고 [few_gcps]") for line in messages)
    for side in ("A", "B"):
        images = verified_photos(verified, side)
        assert images.parent.parent.parent == output
        assert {p.name for p in images.iterdir()} == {"가.JPG", "나.jpeg"}
        assert sha256(images / "나.jpeg") == originals[sub / "나.jpeg"]
        for name, digest in record["files"].items():
            assert sha256(images.parent / name) == digest
    gcp = Path(record["gcp_run"])
    previews = csv_rows(gcp / "preview_index.csv")
    assert len(previews) == 3
    assert all((gcp / row["file"]).is_file() for row in previews)
    again = prepare(cfg, output)
    assert verified_photos(again, "A") != verified_photos(verified, "A")
    assert {f: sha256(f) for f in originals} == originals


@pytest.mark.parametrize("bad", ["원본 사진/안", "결과 폴더", "결과 폴더/안", ".", "측량.csv"])
def test_output_overlap_stops_before_creating_files(site, bad):
    with pytest.raises(InputError, match="겹칩니다"):
        prepare(site.save(), site.base / bad)
    assert not (site.base / "결과 폴더").exists()


def test_cancel_copy_keeps_other_runs(site):
    output = site.base / "준비"
    output.mkdir()
    other = output / "이전"
    other.mkdir()
    cancel = Event()

    def log(message):
        if "프로젝트로 복사" in message:
            cancel.set()

    with pytest.raises(Cancelled):
        prepare(site.save(), output, log=log, cancel=cancel)
    assert list(output.iterdir()) == [other]
    assert not list(site.base.rglob("ab_manifest.json"))


def test_invalid_marks_report_and_no_incomplete_projects(site):
    site.marks("가.JPG,기준A,999,50,0.5")
    output = site.base / "준비"
    messages = []
    with pytest.raises(InputError, match="pixel_bounds"):
        prepare(site.save(), output, log=messages.append)
    assert any("오류 [pixel_bounds]" in message for message in messages)
    assert list(site.base.rglob("gcp_check.csv"))
    assert not list(site.base.rglob("ab_manifest.json"))
    assert not list(output.iterdir())


def test_selection_cannot_copy_from_outside_the_source(site):
    output = site.base / "준비"
    source = site.base / "외부.jpg"
    source.write_bytes(b"keep")

    def log(message):
        if "프로젝트로 복사" in message:
            selection = next(site.base.rglob("selected_photos.txt"))
            selection.write_text("../외부.jpg\n", encoding="utf-8")

    with pytest.raises(InputError, match="선정 목록"):
        prepare(site.save(), output, log=log)
    assert source.read_bytes() == b"keep"
    assert not list(output.iterdir())


def test_marks_edited_after_gcp_stage_invalidates_verification(site):
    def log(message):
        if "verify-ab 실행 폴더" in message:
            site.marks("가.JPG,기준A,13,45,0.5")

    with pytest.raises(InputError, match="입력이 변경"):
        prepare(site.save(), site.base / "준비", log=log)
    assert not list(site.base.rglob("ab_manifest.json"))
