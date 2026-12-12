"""원본과 촬영 순서를 건드리지 않는 JPG/MPO 사전 검토."""
from hashlib import sha256
from io import BytesIO
import json
from math import hypot
from pathlib import Path

import numpy as np
from PIL import Image

from .cloud_index import hash_file
from .config import InputError
from .evidence import fingerprint, verify_result
from .field_tasks import _check, _stamp
from .report import write_csv

MAX_FILES = 20_000
MAX_BYTES = 128 * 1024**2
MAX_PIXELS = 64_000_000
FLAGS = {"unreadable": "읽기 실패", "blurry": "흐림", "motion": "흔들림 의심",
         "dark": "노출 부족", "bright": "노출 과다", "duplicates": "동일 파일", "similar": "유사 사진"}
FIELDS = ("number", "image", "status", "reasons", "format", "width", "height", "focus", "motion_ratio",
          "brightness", "shadow_pct", "highlight_pct", "duplicate_of", "similar_to",
          "hash_distance", "thumbnail_mae", "error", "sha256")


def photo_files(source: Path, *, cancel=None):
    """공백이 든 복사본 등 ODX용 이름으로 바꾸기 전인 자료도 검사한다."""
    source = Path(source)
    if source.is_symlink() or not source.is_dir():
        raise InputError("링크가 아닌 원본 사진 폴더를 선택하세요")
    paths = []
    names = set()
    for path in source.iterdir():
        _check(cancel)
        if path.suffix.lower() not in (".jpg", ".jpeg"):
            continue
        if path.is_symlink() or not path.is_file() or not path.name.isprintable():
            raise InputError(f"일반 사진 파일과 이름을 확인하세요. {path.name!r}")
        if path.name.casefold() in names:
            raise InputError(f"Windows에서 중복되는 사진 이름입니다. {path.name}")
        names.add(path.name.casefold())
        paths.append(path)
        if len(paths) > MAX_FILES:
            raise InputError(f"한 번에 사진 {MAX_FILES:,}장까지 점검할 수 있습니다")
    if not paths:
        raise InputError("폴더 바로 아래에 JPG 또는 JPEG 사진이 없습니다")
    return sorted(paths, key=lambda p: p.name.casefold())


def _contents(path, cancel):
    # 해시를 구한 바로 그 바이트에서 본 영상을 읽는다. 압축 원본은 한 장씩만 보관한다.
    stream = BytesIO()
    digest = sha256()
    with path.open("rb") as src:
        while True:
            _check(cancel)
            block = src.read(1024**2)
            if not block:
                return stream, digest.hexdigest()
            if stream.tell() + len(block) > MAX_BYTES:
                raise InputError(f"사진 한 장이 128 MiB를 넘습니다. {path.name}")
            digest.update(block)
            stream.write(block)


def _snapshot(source, cancel):
    return {p: _stamp(p) for p in photo_files(source, cancel=cancel)}


def _source_digest(source, cancel, initial=None):
    paths = _snapshot(source, cancel)
    if initial is not None and paths != initial:
        raise InputError("분석 중 사진 목록 또는 내용이 변경됐습니다. 원본을 확인하세요")
    digest = fingerprint({p.name: hash_file(p, cancel) for p in paths})
    if paths != _snapshot(source, cancel):
        raise InputError("원본 대조 중 사진이 변경됐습니다. 다시 확인하세요")
    return digest


def verify_source(source, folder, *, cancel=None):
    """이동한 원본도 파일명과 내용이 같은지 대조한다. 경로는 사용자가 직접 지정한다."""
    record = verify_result(folder, cancel)
    if (record["command"] != "photo-quality"
            or _source_digest(source, cancel) != record["summary"].get("source_sha256")):
        raise InputError("사진 품질 점검 당시와 원본 사진 목록 또는 내용이 다릅니다")


def _edges(gray, cancel):
    # 원래 해상도에서 고르게 고른 9개 구역. 물이나 하늘이 일부 섞여도 질감을 찾는다.
    w, h = gray.size
    parts = 3 if min(w, h) >= 24 else 1
    dx, dy = min(w//parts, 384), min(h//parts, 384)
    variances = []
    xx = yy = xy = 0.
    for i in range(parts):
        for j in range(parts):
            _check(cancel)
            x = ((2*i+1)*w//parts-dx)//2
            y = ((2*j+1)*h//parts-dy)//2
            p = np.asarray(gray.crop((x, y, x+dx, y+dy)), dtype=np.float32)
            left, right = p[1:-1, :-2], p[1:-1, 2:]
            top, bottom = p[:-2, 1:-1], p[2:, 1:-1]
            lap = top + bottom + left + right - 4*p[1:-1, 1:-1]
            variances.append(float(lap.var(dtype=np.float64)))
            gx, gy = right-left, bottom-top
            xx += float((gx*gx).mean())
            yy += float((gy*gy).mean())
            xy += float((gx*gy).mean())
    # 기울기 구조 텐서 고윳값 비율. 평탄부의 미세한 양자화 잡음은 1로 완화한다.
    delta = hypot(xx-yy, 2*xy)
    base = 2*len(variances)
    return float(np.percentile(variances, 75)), (xx+yy+delta+base)/(xx+yy-delta+base)


# 32픽셀 1차원 DCT의 첫 여덟 계수. DC를 제외하고 63비트 지문을 만든다.
_DCT = np.cos(np.arange(8)[:, None] * (np.arange(32)+.5) * np.pi / 32)
_DCT[0] /= np.sqrt(2)


def _measure(stream, cancel):
    try:
        with Image.open(stream, formats=("JPEG",)) as photo:
            if photo.format not in ("JPEG", "MPO"):
                return {"error": "JPG 또는 MPO 형식이 아님"}, None
            w, h = photo.size
            if min(w, h) < 8 or w*h > MAX_PIXELS:
                return dict(width=w, height=h, error="지원 해상도 범위 밖"), None
            # M4E의 MPO는 첫 프레임이 본 영상이다. 회전·축소 없이 분석한다.
            photo.load()
            _check(cancel)
            gray = photo.convert("L")
            hist = np.asarray(gray.histogram(), dtype=np.float64)
            focus, ratio = _edges(gray, cancel)
            row = dict(format=photo.format, width=w, height=h, focus=focus, motion_ratio=ratio,
                       brightness=float(hist @ np.arange(256))/(w*h),
                       shadow_pct=float(hist[:11].sum())*100/(w*h),
                       highlight_pct=float(hist[245:].sum())*100/(w*h))
            thumb = photo.resize((32, 32), Image.Resampling.LANCZOS, reducing_gap=3).convert("RGB")
            freq = (_DCT @ np.asarray(thumb.convert("L")) @ _DCT.T).ravel()[1:]
            code = int.from_bytes(np.packbits(freq > np.median(freq)).tobytes(), "big")
            return row, (code, np.asarray(thumb, dtype=np.int16))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return {"error": "형식 불일치 또는 손상된 사진"}, None


def _match(previous, signature, threshold, cancel):
    """앞에서 일치하는 첫 대표 사진만 기록한다. 모든 사진 쌍의 행렬을 만들지 않는다."""
    code, thumb = signature
    for i, (number, other, pixels) in enumerate(previous):
        if i % 1024 == 0:
            _check(cancel)
        distance = (code ^ other).bit_count()
        if distance <= threshold:
            mae = float(np.abs(thumb-pixels).mean())
            if mae <= 10:
                return dict(similar_to=number, hash_distance=distance, thumbnail_mae=mae)
    return {}


def _flags(row, focus, motion, dark, bright, clip):
    if row.get("error"):
        return ["unreadable"]
    flags = []
    if row["focus"] < focus:
        flags.append("blurry")
    if row["motion_ratio"] >= motion:
        flags.append("motion")
    if row["brightness"] < dark or row["shadow_pct"] >= clip:
        flags.append("dark")
    if row["brightness"] > bright or row["highlight_pct"] >= clip:
        flags.append("bright")
    return flags


def _csv_row(row):
    # Excel에서 파일명이 수식으로 실행되지 않도록 텍스트로 표시한다.
    name = row["image"]
    out = {k: row.get(k) for k in FIELDS}
    for key, value in out.items():
        if isinstance(value, float):
            out[key] = round(value, 6)
    if name.lstrip().startswith(("=", "+", "-", "@", "'")):
        out["image"] = "'" + name
    return out


def build(source: Path, folder: Path, *, focus=40., motion=5., dark=45., bright=210.,
          clip=20., similar=6, cancel=None):
    from .photo_quality_view import render

    _check(cancel)
    if not dark < bright:
        raise InputError("최소 평균 밝기는 최대 평균 밝기보다 낮아야 합니다")
    if folder.resolve().is_relative_to(source.resolve()):
        raise InputError("사진 폴더 밖에 별도 결과 폴더를 지정하세요")
    initial = _snapshot(source, cancel)
    paths = list(initial)
    images, seen, previous, rows = {}, {}, [], []
    counts = dict.fromkeys(FLAGS, 0)
    for number, path in enumerate(paths, 1):
        _check(cancel)
        stream, digest = _contents(path, cancel)
        with stream:
            images[path.name] = digest
            original = seen.get(digest)
            if original:
                measurements = original[1]
                related = {"duplicate_of": original[0]}
            else:
                measurements, signature = _measure(stream, cancel)
                related = {}
                if signature is not None:
                    related = _match(previous, signature, similar, cancel)
                    previous.append((number, *signature))
                seen[digest] = number, measurements
        flags = _flags(measurements, focus, motion, dark, bright, clip)
        if original:
            flags.append("duplicates")
        elif related:
            flags.append("similar")
        for flag in flags:
            counts[flag] += 1
        rows.append(dict(number=number, image=path.name, sha256=digest, flags=flags,
                         status="검토" if flags else "신호 없음",
                         reasons=" / ".join(FLAGS[f] for f in flags), **measurements, **related))
    previous.clear()
    review = [r for r in rows if r["flags"]]
    summary = dict(photos=len(rows), candidates=len(review), **counts, source_sha256=fingerprint(images),
                   preview="photo_quality.png",
                   assessment=f"전체 {len(rows):,}장 · 검토 후보 {len(review):,}장 · 읽기 실패 {counts['unreadable']:,}장")
    _check(cancel)
    render(folder, paths, rows, review, summary, FLAGS, cancel)
    write_csv(folder/"photo_quality.csv", FIELDS, map(_csv_row, rows))
    write_csv(folder/"photo_review.csv", FIELDS, map(_csv_row, review))
    (folder/"photo_evidence.json").write_text(json.dumps(dict(format="KPG-photo-quality-1", images=images),
                                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if _source_digest(source, cancel, initial) != summary["source_sha256"]:
        raise InputError("분석 중 사진 목록 또는 내용이 변경됐습니다. 원본을 확인하세요")
    return summary
