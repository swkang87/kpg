"""합성 JPG만으로 사진 검토의 판정, 파일 증거, 재개와 원본 보호를 확인한다."""
from concurrent.futures import CancelledError
import csv
from hashlib import sha256
import json
import shutil

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
import pytest

from kpg import batch, delivery, photo_quality, photo_quality_view
from kpg.config import InputError
from kpg.evidence import fingerprint, verify_result
from kpg.field_tasks import execute


def _run(source, *, cancel=None, **options):
    return execute("photo-quality", source.parent/"결과", inputs={"source": source}, options=options, cancel=cancel)


def _table(path):
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _texture():
    noise = np.random.default_rng(4715).integers(50, 210, (360, 480), dtype=np.uint8)
    image = Image.fromarray(noise).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.rectangle((52, 56, 98, 150), fill="#f9a333")
    draw.ellipse((170, 60, 250, 160), fill="#954ea2")
    draw.rectangle((290, 45, 385, 80), fill="#a1c4d9")
    draw.line((90, 320, 300, 120, 475, 110), fill="white", width=8)
    return image, noise


@pytest.fixture
def source(tmp_path):
    folder = tmp_path/"비행 원본"
    folder.mkdir()
    _texture()[0].save(folder/"01.JPG", quality=96)
    return folder


def test_signals_and_privacy(source):
    image, noise = _texture()
    shutil.copyfile(source/"01.JPG", source/"02 복사본.jpeg")
    image.save(source/"03.jpg", quality=80)
    image.filter(ImageFilter.GaussianBlur(4)).save(source/"04.jpg", quality=95)
    motion = np.mean([np.roll(noise, shift, axis=1) for shift in range(25)], axis=0)
    Image.fromarray(motion.astype("u1")).save(source/"05.jpg", quality=98)
    Image.new("L", (400, 300), 0).save(source/"06.jpg")
    Image.new("L", (400, 300), 255).save(source/"07.jpg")
    (source/"=SUM(1,2).jpg").write_bytes(b"broken")
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    folder = _run(source)
    stats = verify_result(folder)["summary"]
    assert stats["photos"] == 8 and stats["candidates"] == 7
    assert stats["unreadable"] == stats["duplicates"] == 1
    assert stats["motion"] == stats["dark"] == stats["bright"] == 1
    assert stats["similar"] >= 1 and stats["blurry"] >= 1
    stats["assessment"].encode("cp949")
    rows = _table(folder/"photo_quality.csv")
    assert _table(folder/"photo_review.csv") == rows[1:]
    assert rows[0]["reasons"] == "" and rows[0]["status"] == "신호 없음"
    assert rows[1]["duplicate_of"] == "1" and not rows[1]["similar_to"]
    assert rows[2]["similar_to"] == "1" and not rows[2]["duplicate_of"]
    assert int(rows[2]["hash_distance"]) <= 6 and float(rows[2]["thumbnail_mae"]) <= 10
    assert "흐림" in rows[3]["reasons"] and float(rows[3]["focus"]) < 40
    assert "흔들림" in rows[4]["reasons"] and float(rows[4]["motion_ratio"]) >= 5
    assert float(rows[5]["shadow_pct"]) == float(rows[6]["highlight_pct"]) == 100
    assert not rows[6]["similar_to"]  # 검정과 흰색은 구조가 같아도 유사 사진이 아니다.
    assert rows[7]["image"] == "'=SUM(1,2).jpg" and rows[7]["error"] and not rows[7]["focus"]
    evidence = json.loads((folder/"photo_evidence.json").read_text(encoding="utf-8"))
    expected = {k: sha256(v).hexdigest() for k, v in before.items()}
    assert evidence["images"] == expected and stats["source_sha256"] == fingerprint(expected)
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before
    for name in ("photo_quality.png", "photo_review.png"):
        with Image.open(folder/name) as png:
            assert png.width == 1200 and png.height >= 1000 and not png.getexif()
            png.load()
    for include in (True, False):
        assert delivery.plan([folder], include_data=include) == ["01-photo-quality/photo_quality.png"]


def test_custom_thresholds_and_fallback_font(source, monkeypatch):
    monkeypatch.setattr(photo_quality_view, "_korean_font", lambda: None)
    first = _run(source)
    assert not _table(first/"photo_review.csv")
    assert verify_result(first)["summary"]["candidates"] == 0
    second = _run(source, focus=1_000_000, dark=150)
    reasons = _table(second/"photo_review.csv")[0]["reasons"]
    assert "흐림" in reasons and "노출 부족" in reasons
    assert first != second and verify_result(first)["summary"]["candidates"] == 0


def test_saturation_without_mean_exposure_failure(source):
    image = Image.new("L", (300, 300), 125)
    ImageDraw.Draw(image).rectangle((0, 0, 75, 299), fill="white")
    image.save(source/"02.JPG", quality=98)
    row = _table(_run(source)/"photo_quality.csv")[1]
    assert 45 < float(row["brightness"]) < 210 and "노출 과다" in row["reasons"]
    assert "노출 과다" not in _table(_run(source, clip=50)/"photo_quality.csv")[1]["reasons"]


def test_malformed_images_are_reported_without_inventing_values(source):
    (source/"01.JPG").write_bytes((source/"01.JPG").read_bytes()[:1024])
    Image.new("RGB", (12, 10)).save(source/"02.jpg", "PNG")
    Image.new("L", (1, 1)).save(source/"03.jpg")
    out = _run(source)
    assert verify_result(out)["summary"]["unreadable"] == 3
    assert all(row["error"] and not row["brightness"] for row in _table(out/"photo_review.csv"))


@pytest.mark.parametrize("options", [{"dark": 85, "bright": 85}, {"clip": 0}, {"similar": 4.5},
                                     {"focus": float("nan")}, {"motion": 1}])
def test_invalid_settings(source, options):
    with pytest.raises(InputError):
        _run(source, **options)


def test_input_folder_and_links(source, tmp_path):
    with pytest.raises(InputError):
        execute("photo-quality", source/"성과", inputs={"source": source}, options={})
    empty = tmp_path/"빈 폴더"
    empty.mkdir()
    (empty/"파일.txt").write_bytes(b"other")
    with pytest.raises(InputError, match="JPG"):
        _run(empty)
    try:
        (source/"link.jpg").symlink_to(source/"01.JPG")
    except OSError:
        pytest.skip("이 환경에서는 링크를 만들 수 없음")
    with pytest.raises(InputError):
        _run(source)


def test_cancel_and_source_changed_during_analysis(source, monkeypatch):
    class Stop:
        count = 0

        def is_set(self):
            self.count += 1
            return self.count > 10

    with pytest.raises(CancelledError):
        _run(source, cancel=Stop())
    assert not list((source.parent/"결과").iterdir())

    def change(*args):
        (source/"01.JPG").write_bytes(b"changed")

    monkeypatch.setattr(photo_quality_view, "render", change)
    with pytest.raises(InputError, match="변경"):
        _run(source)
    assert not list((source.parent/"결과").iterdir())


def test_batch_reuse_and_verify(source, tmp_path):
    output = tmp_path/"대기열"
    jobs = [dict(command="photo-quality", name="품질", inputs={"source": str(source)}, options={})]
    first = batch.run_batch(jobs, output)
    item = batch.read_batch(first)["items"][0]
    assert item["status"] == "success"
    folder = output.parent/item["result"]
    photo_quality.verify_source(source, folder)
    (source/"메모.txt").write_text("아무 메모", encoding="utf-8")
    second = batch.run_batch(jobs, output, resume=first)
    assert batch.read_batch(second)["items"][0]["status"] == "reused"
    Image.new("L", (64, 64), 33).save(source/"01.JPG")
    with pytest.raises(InputError, match="다릅니다"):
        photo_quality.verify_source(source, folder)
    third = batch.run_batch(jobs, output, resume=second)
    assert batch.read_batch(third)["items"][0]["status"] == "success"
    (folder/"photo_quality.csv").write_bytes(b"changed")
    with pytest.raises(InputError, match="성과품"):
        verify_result(folder)


def test_mpo_primary_image_only(source):
    Image.init()
    if "MPO" not in Image.SAVE_ALL:
        pytest.skip("이 Pillow 버전은 MPO 저장 미지원")
    first = Image.new("RGB", (420, 280), "white")
    preview = Image.new("RGB", (72, 40), "black")
    first.save(source/"01.JPG", format="MPO", save_all=True, append_images=[preview])
    row, = _table(_run(source)/"photo_quality.csv")
    assert row["format"] == "MPO" and row["width"] == "420" and row["height"] == "280"
    assert float(row["brightness"]) > 250 and "노출 과다" in row["reasons"]


def test_nonadjacent_similarity_threshold_and_color_guard():
    from kpg.photo_quality import _match

    pixels = np.zeros((32, 32, 3), dtype=np.int16)
    signature = 0b000011, pixels
    previous = [(1, 0, pixels), (2, 0b001111, pixels+100)]
    assert _match(previous, signature, 1, None) == {}
    assert _match(previous, signature, 2, None)["similar_to"] == 1
    assert _match(previous[1:], signature, 2, None) == {}


def test_cli_help_and_execution(source, tmp_path, capsys):
    from kpg.__main__ import main

    with pytest.raises(SystemExit) as help_exit:
        main(["photo-quality", "--help"])
    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    assert "--clip" in help_text and "--similar" in help_text
    help_text.encode("cp949")
    output = tmp_path/"명령행"
    assert main(["photo-quality", "--source", str(source), "--output", str(output), "--dark", "150"]) == 0
    folder, = output.iterdir()
    assert verify_result(folder)["summary"]["dark"] == 1


def test_same_size_byte_change_with_restored_mtime(source, monkeypatch):
    import os

    def change(*args):
        path = source/"01.JPG"
        stamp = path.stat()
        data = bytearray(path.read_bytes())
        data[-10] ^= 1
        path.write_bytes(data)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    monkeypatch.setattr(photo_quality_view, "render", change)
    with pytest.raises(InputError, match="변경"):
        _run(source)
    assert not list((source.parent/"결과").iterdir())


def test_limits(source, monkeypatch):
    monkeypatch.setattr(photo_quality, "MAX_BYTES", 20)
    with pytest.raises(InputError, match="MiB"):
        _run(source)
    monkeypatch.setattr(photo_quality, "MAX_FILES", 1)
    shutil.copyfile(source/"01.JPG", source/"02.JPG")
    with pytest.raises(InputError, match="장까지"):
        _run(source)
