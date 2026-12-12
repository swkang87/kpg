"""세계 좌표 원점에 맞춘 LAS/LAZ 타일. 원본의 정수 점 레코드를 순서대로 옮긴다."""
from pathlib import Path
from decimal import Decimal
import shutil
from tempfile import TemporaryDirectory

import laspy
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import InputError
from .field_tasks import _check
from .report import write_csv
from .terrain import _crs

MAX_TILES = 4096
BACKEND = laspy.LazBackend.Lazrs


def _partition(reader, work, size, chunk, cancel):
    h = reader.header
    bounds = np.array([h.mins, h.maxs])
    if (not h.point_count or not np.isfinite([h.scales, h.offsets, *bounds]).all()
            or (h.scales <= 0).any() or (h.maxs < h.mins).any()):
        raise InputError("점군의 점 수, 좌표 범위와 저장 단위를 확인하세요")
    if (h.point_format.id in (4, 5, 9, 10) or h.start_of_waveform_data_packet_record
            or any(v.user_id.lower() == "copc" for v in h.vlrs) or h.number_of_evlrs):
        raise InputError("파형, COPC, EVLR이 있는 자료는 일반 LAS/LAZ로 변환해 주세요")
    # 좌표 변환에서 생기는 경계 오차만 보정한다. 저장된 한 눈금도 구분할 수 없으면 중단한다.
    tol = 8 * np.spacing(np.maximum(1., np.maximum(np.abs(h.offsets), np.abs(bounds).max(axis=0))))
    if (tol >= h.scales / 2).any() or max(tol[:2]) >= size * .001:
        raise InputError("좌표 크기에 비해 저장 눈금 또는 타일 폭이 너무 작습니다")
    low, high = np.floor((bounds[:, :2] + tol[:2]) / size).astype(np.int64)
    width, height = (high - low + 1).tolist()
    if width * height > 2**63-1 or max(width, height) > 10_000_000:
        raise InputError("좌표 범위를 확인하고 타일 폭을 늘리세요")
    required = h.point_count * h.point_format.size
    if shutil.disk_usage(work).free < required:
        raise InputError(f"임시 저장 공간이 부족합니다. 최소 {required:,}바이트가 필요합니다")

    if sum(map(int, h.number_of_points_by_return)) > h.point_count:
        raise InputError("머리글의 반사 차수별 점 수 합계가 전체 점 수보다 큽니다")
    minimum, maximum = np.full(3, np.inf), np.full(3, -np.inf)
    total = 0
    counts = {}
    for points in reader.chunk_iterator(chunk):
        _check(cancel)
        if not len(points):
            continue
        xyz = np.array([points.x, points.y, points.z])
        minimum = np.minimum(minimum, xyz.min(axis=1))
        maximum = np.maximum(maximum, xyz.max(axis=1))
        if (not np.isfinite(xyz).all() or (minimum < h.mins - tol).any() or (maximum > h.maxs + tol).any()):
            raise InputError("머리글을 벗어난 점군 좌표가 있습니다")
        x, y = np.floor((xyz[:2] + tol[:2, None]) / size).astype(np.int64) - low[:, None]
        if x.min() < 0 or y.min() < 0 or x.max() >= width or y.max() >= height:
            raise InputError("타일 경계와 점 좌표가 맞지 않습니다")
        # 북서쪽부터 번호를 매기고 타일 안에서는 원본 순서를 보존한다.
        keys = (height - 1 - y) * width + x
        order = keys.argsort(kind="stable")
        keys = keys[order]
        limits = np.r_[0, np.flatnonzero(keys[1:] != keys[:-1]) + 1, len(keys)]
        raw = points.array.view(np.uint8).reshape(len(points), -1)[order]
        for a, b in zip(limits[:-1], limits[1:]):
            _check(cancel)
            key = int(keys[a])
            counts[key] = counts.get(key, 0) + int(b-a)
            if len(counts) > MAX_TILES:
                raise InputError(f"빈 곳을 제외한 타일이 {MAX_TILES:,}개를 넘습니다. 타일 폭을 늘리세요")
            with (work / str(key)).open("ab") as f:
                f.write(memoryview(raw[a:b]))
        total += len(points)
    if total != h.point_count:
        raise InputError(f"점군이 잘렸습니다. 머리글 {h.point_count:,}점, 실제 {total:,}점")
    if (minimum > h.mins + tol).any() or (maximum < h.maxs - tol).any():
        raise InputError("실제 점군의 최소·최대 좌표가 머리글과 다릅니다")
    return counts, width, height, int(low[0]), int(high[1])


def _write_tile(path, raw, count, header, chunk, cancel):
    dtype = header.point_format.dtype()
    if raw.stat().st_size != count * dtype.itemsize:
        raise InputError("분할 중 임시 파일 크기가 달라졌습니다")
    with raw.open("rb") as data, laspy.open(path, mode="w", header=header, laz_backend=BACKEND) as out:
        for i in range(0, count, chunk):
            _check(cancel)
            items = np.fromfile(data, dtype, min(count-i, chunk))
            out.write_points(laspy.PackedPointRecord(items, header.point_format))
    with laspy.open(path) as tile:
        h = tile.header
        if (h.point_count != count or h.point_format != header.point_format
                or not np.array_equal(h.scales, header.scales) or not np.array_equal(h.offsets, header.offsets)):
            raise InputError(f"타일 머리글이 일치하지 않습니다. {path.name}")
        return float(h.mins[2]), float(h.maxs[2])


def _preview(path, rows, width, height, total, size):
    from .cad_preview import _korean_font
    face = _korean_font()
    fonts = {n: (ImageFont.truetype(face[0], n, index=face[1]) if face else ImageFont.load_default(size=n))
             for n in (18, 22, 32)}
    image = Image.new("RGB", (1200, 850), "#f4f8fa")
    d = ImageDraw.Draw(image)
    def text(x, y, msg, n=22, color="#1d3947", anchor="lm"):
        d.text((x, y), msg, font=fonts[n], anchor=anchor, fill=color)

    text(38, 51, "KPG   /   " + ("점군 타일 배치도" if face else "Point cloud tiles"), 32)
    text(1160, 52, f"{len(rows):,} tiles    /    {size:g} m    /    {total:,} pts", anchor="rm")
    d.rectangle((36, 98, 1164, 755), fill="#dfe8ec")
    scale = min(1090 / width, 620 / height)
    x0, y0 = 600 - width * scale / 2, 426 - height * scale / 2
    peak = max(r["points"] for r in rows)
    for i, row in enumerate(rows, 1):
        x, y = x0 + row["column"] * scale, y0 + row["row"] * scale
        light = round(100 * (1 - row["points"] / peak))
        d.rectangle((x, y, x + scale, y + scale), fill=(21+light, 109+light, 113+light),
                    outline="white" if scale >= 6 else None)
        if scale >= 80:
            text(x+scale/2, y+scale/2, f"T{i:04}", 18, "white", "mm")
    text(65, 130, "N", 22, "#143d48")
    text(36, 802, "북쪽이 위입니다. 진한 칸일수록 점이 많습니다. 번호와 좌표는 tiles.csv에서 확인하세요."
         if face else "North up. Darker cells have more points. See tiles.csv for coordinates.", 22)
    image.save(path)


def build(source: Path, folder: Path, *, size=100., chunk=200000, encoding="laz", cancel=None):
    try:
        return _build(source, folder, size, chunk, encoding, cancel)
    except (laspy.errors.LaspyException, EOFError, OverflowError) as exc:
        raise InputError(f"LAS/LAZ 파일을 확인하세요. {exc}") from exc


def _build(source, folder, size, chunk, encoding, cancel):
    _check(cancel)
    if (type(size) not in (int, float) or not 0.1 <= size <= 100000 or type(chunk) is not int
            or not 1000 <= chunk <= 500000 or encoding not in ("las", "laz")):
        raise InputError("타일 폭, 한 번에 읽을 점 수 또는 파일 형식을 확인하세요")
    rows = []
    with TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        with laspy.open(source, laz_backend=BACKEND, read_evlrs=False) as reader:
            h = reader.header
            crs = _crs(h).to_string()
            if (not h.are_points_compressed and not h.number_of_evlrs
                    and source.stat().st_size != h.offset_to_point_data + h.point_count * h.point_format.size):
                raise InputError("비압축 LAS 파일 길이가 머리글의 점 수와 일치하지 않습니다")
            counts, width, height, west, north = _partition(reader, work, size, chunk, cancel)
        spacing = Decimal(str(size))
        for i, (key, count) in enumerate(sorted(counts.items()), 1):
            _check(cancel)
            name = f"T{i:04}.{encoding}"
            raw = work / str(key)
            zmin, zmax = _write_tile(folder / name, raw, count, h, chunk, cancel)
            raw.unlink()
            row, col = divmod(key, width)
            e, n = west + col, north - row
            rows.append(dict(file=name, points=count, column=col, row=row, west=e*spacing, south=n*spacing,
                             east=(e+1)*spacing, north=(n+1)*spacing, min_z=zmin, max_z=zmax))
    _check(cancel)
    total = sum(counts.values())
    write_csv(folder / "tiles.csv", list(rows[0]), rows)
    _preview(folder / "tiles.png", rows, width, height, total, size)
    return dict(crs=crs, points=total, tiles=len(rows), largest=max(counts.values()), preview="tiles.png",
                assessment=f"원본 {total:,}점 · 타일 {len(rows):,}개 · 최대 {max(counts.values()):,}점/타일")
