"""Bind a geo selection, original JPGs and the flat engine images directory."""
import csv
from dataclasses import dataclass
import io
import json

from .config import InputError, number
from .report import sha256


def reference(cfg):
    survey = cfg.section("survey")
    return {key: survey.get(key) for key in ("height_type", "vertical_reference", "geoid_model_name")}


def geo_names(text, header):
    lines = text.splitlines()
    if not lines or lines[0] != header:
        raise InputError(f"geo.txt 헤더 불일치 (기대 {header})")
    names = set()
    for row, line in enumerate(lines[1:], 2):
        fields = line.split()
        if len(fields) != 9 or fields[4:7] != ["nan"] * 3 or fields[0].startswith("#"):
            raise InputError(f"geo.txt {row}행의 9열 또는 자세 결측 표기 오류")
        for i in (1, 2, 3, 7, 8):
            value = number(fields[i], f"geo.txt {row}행 {i+1}열")
            if i >= 7 and value <= 0:
                raise InputError(f"geo.txt {row}행 정확도는 양수여야 합니다")
        if fields[0] in names:
            raise InputError(f"geo.txt 사진명 중복: {fields[0]}")
        names.add(fields[0])
    if not names:
        raise InputError("geo.txt의 사진이 0장입니다")
    return names


def same_names(actual, expected, label):
    if actual != expected:
        raise InputError(f"{label}: 누락 {sorted(expected - actual)}, 잔여 {sorted(actual - expected)}")


SELECTION_FILES = ("geo.txt", "selected_photos.txt", "excluded_photos.txt", "geo_detail.csv")
# Windows 탐색기 등이 사진 폴더에 몰래 만드는 파일. 폴더 대조가 실패하는 흔한 원인이다.
JUNK = {"thumbs.db", "desktop.ini", ".ds_store"}


def junk_hint(names):
    junk = sorted(n for n in names if n.casefold() in JUNK)
    if junk:
        return (f" — {', '.join(junk)}는 Windows 탐색기의 미리보기·폴더 설정이 자동으로 만든 파일일 수 있습니다. "
                "삭제한 뒤 다시 실행하세요")
    return ""


def write_manifest(cfg, run, stage, header, mode):
    files = {name: sha256((run.path if name in ("geo_detail.csv", "excluded_photos.txt") else stage) / name)
             for name in SELECTION_FILES}
    data = dict(version=1, horizontal=header, height_mode=mode, survey=reference(cfg), files=files)
    (stage / "selection.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")
    run.note(f"선정 목록 SHA256={files['selected_photos.txt']} geo.txt SHA256={files['geo.txt']}")


@dataclass
class Selection:
    names: set
    reasons: dict
    geo_hash: str
    mode: str

    @classmethod
    def load(cls, folder, processing, cfg, run, photos, header):
        if (folder is None) != (processing is None):
            raise InputError("--selection과 --processing-dir를 함께 지정해야 합니다")
        if folder is None:
            return None
        manifest = json.loads(run.read(folder / "selection.json"))
        if not isinstance(manifest, dict) or manifest.get("version") != 1:
            raise InputError("이전에 성공한 make-geo의 선정 기록이 필요합니다")
        if manifest.get("horizontal") != header or manifest.get("survey") != reference(cfg):
            raise InputError("선정 시점과 현재의 측량 수평·수직 기준이 다릅니다")
        hashes = manifest.get("files")
        if not isinstance(hashes, dict) or set(hashes) != set(SELECTION_FILES):
            raise InputError("선정 기록의 산출물 목록 오류")
        for name in SELECTION_FILES:
            if run.digest(folder / name) != hashes[name]:
                raise InputError(f"선정 이후 파일 내용이 바뀌었습니다: {name}")
        lines = run.read(folder / "selected_photos.txt").splitlines()
        selected = set(lines)
        if not lines or len(selected) != len(lines) or "" in selected:
            raise InputError("선정 사진 목록이 비었거나 중복·빈 행이 있습니다")
        same_names(geo_names(run.read(folder / "geo.txt"), header), selected, "geo와 선정 목록 불일치")
        details = list(csv.DictReader(io.StringIO(run.read(folder / "geo_detail.csv"), newline="")))
        if any(not {"image", "included", "sha256", "reason"} <= d.keys() for d in details):
            raise InputError("geo_detail.csv 선정 열이 없습니다")
        indexed = {d["image"]: d for d in details}
        if len(indexed) != len(details) or any(d["included"] not in ("yes", "no") for d in details):
            raise InputError("상세표에 사진명 중복 또는 미결정 사진이 있습니다")
        same_names({d["image"] for d in details if d["included"] == "yes"}, selected, "상세표 포함 목록 불일치")
        same_names(set(indexed), {p["image"] for p in photos}, "선정 당시 원본 사진과 불일치")
        for p in photos:
            if run.digest(p["path"]) != indexed[p["image"]]["sha256"]:
                run.error("original_changed", "선정 이후 원본 내용이 바뀌었습니다", image=p["image"])
        run.track(processing)
        if not processing.is_dir():
            raise InputError(f"실제 처리 사진 폴더가 아닙니다: {processing}")
        staged = {p.name: p for p in processing.iterdir()}
        same_names(set(staged), selected, "실제 처리 폴더와 선정 목록 불일치" + junk_hint(set(staged) - selected))
        for name, path in staged.items():
            if not path.is_file() or run.digest(path) != indexed[name]["sha256"]:
                run.error("stage_changed", "실제 처리용 사진과 선정 원본의 내용이 다릅니다", image=name)
        run.note(f"선정 근거 {folder}  실제 처리 폴더 {processing}")
        run.note(f"선정 목록 SHA256={hashes['selected_photos.txt']} geo.txt SHA256={hashes['geo.txt']}")
        return cls(selected, {d["image"]: d["reason"] for d in details if d["included"] == "no"},
                   hashes["geo.txt"], manifest.get("height_mode"))
