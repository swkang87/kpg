"""OpenSfM tracks.csv의 연결점 관측으로 보정된 자세의 재투영 잔차를 다시 계산한다."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import islice
import math
import struct

import numpy as np

from .config import InputError
from .coverage_camera import check


FIELDS = ("image", "track", "observed_x_px", "observed_y_px", "projected_x_px", "projected_y_px",
          "dx_px", "dy_px", "residual_px", "review")
LENGTHS = struct.Struct("<HH")
OBSERVATION = struct.Struct("<Ifff4B")


def _exact(stream, size):
    raw = stream.read(size)
    if len(raw) != size:
        raise InputError("OpenSfM tracks.csv가 중간에 끊겼습니다")
    return raw


def _binary(stream):
    # ODX 3.8.7의 v102는 확장자가 CSV여도 바이너리다. 두 문자열 뒤에 관측 ID·위치·크기·색 등이 온다.
    while raw := stream.read(LENGTHS.size):
        if len(raw) != LENGTHS.size:
            raise InputError("tracks.csv에 불완전한 관측 길이가 있습니다")
        n, m = LENGTHS.unpack(raw)
        if not (0 < n <= 4096 and 0 < m <= 4096):
            raise InputError("tracks.csv 사진명이나 연결점 이름 길이가 잘못됐습니다")
        image = _exact(stream, n).decode("utf-8")
        track = _exact(stream, m).decode("utf-8")
        _, x, y, *_ = OBSERVATION.unpack(_exact(stream, OBSERVATION.size))
        yield image, track, x, y


def _text(stream):
    for line in stream:
        fields = line.decode("utf-8").rstrip("\r\n").split("\t")
        if len(fields) not in (9, 11):
            raise InputError("OpenSfM 텍스트 tracks.csv의 관측 열 구성을 확인하세요")
        yield fields[0], fields[1], float(fields[3]), float(fields[4])


@dataclass
class Totals:
    count: int = 0
    total: float = 0.
    squares: float = 0.
    peak: float = 0.
    flagged: int = 0
    under_4: int = 0
    sum_under_4: float = 0.

    def add(self, values, limit):
        self.count += len(values)
        self.total += float(values.sum())
        self.squares += float(values @ values)
        self.peak = max(self.peak, float(values.max()))
        self.flagged += int((values > limit).sum())
        below = values[values < 4.]
        self.under_4 += len(below)
        self.sum_under_4 += float(below.sum())

    def summary(self):
        n = self.count
        return dict(observations=n, mean_px=self.total/n if n else None,
                    rmse_px=math.sqrt(self.squares/n) if n else None,
                    max_px=self.peak if n else None, over_limit=self.flagged if n else None,
                    under_4=self.under_4,
                    mean_under_4_px=self.sum_under_4/self.under_4 if self.under_4 else None)


def residuals(path, points, models, totals, summary, limit, cancel):
    """순차로 읽고 한 사진의 관측을 묶어 같은 회전과 렌즈식으로 계산한다."""
    warnings = summary["warnings"]
    if not path.is_file():
        warnings.append("tracks.csv가 없어 연결점 재투영 잔차를 계산할 수 없습니다")
        return
    if not points or not models:
        warnings.append("복원된 연결점 또는 보정 카메라가 없어 재투영 잔차를 계산할 수 없습니다")
        return
    index = {pid: i for i, pid in enumerate(points)}
    ids = {image: i for i, image in enumerate(models)}
    seen = set()
    missing_point = missing_camera = invalid = 0
    all_rows = Totals()
    with path.open("rb") as fp:
        header = fp.readline(128).rstrip(b"\r\n")
        if header == b"OPENSFM_TRACKS_VERSION_v102":
            tracks = _binary(fp)
        elif header in (b"OPENSFM_TRACKS_VERSION_v1", b"OPENSFM_TRACKS_VERSION_v2"):
            tracks = _text(fp)
        else:
            warnings.append("지원하지 않는 tracks.csv 형식입니다. 재투영 잔차를 생략했습니다")
            return
        summary["tracks_format"] = header.decode("ascii")
        while group := list(islice(tracks, 16_384)):
            check(cancel)
            by_image = defaultdict(list)
            for image, pid, x, y in group:
                if not image or not pid or not pid.isprintable() or not math.isfinite(x) or not math.isfinite(y):
                    raise InputError("tracks.csv 연결점 이름과 관측 좌표를 확인하세요")
                if pid not in points:
                    missing_point += 1
                    continue
                if image not in models:
                    missing_camera += 1
                    continue
                key = index[pid]*len(ids) + ids[image]
                if key in seen:
                    raise InputError(f"한 사진에 같은 연결점 관측이 중복됐습니다. {image} / {pid}")
                seen.add(key)
                by_image[image].append((pid, x, y))
            for image, rows in by_image.items():
                check(cancel)
                model = models[image]
                xyz = np.asarray([points[pid]["coordinates"] for pid, _, _ in rows], dtype=float)
                if xyz.shape != (len(rows), 3) or not np.isfinite(xyz).all():
                    raise InputError("연결점 좌표를 확인하세요")
                px, py, good = model.pixels(xyz)
                invalid += int((~good).sum())
                if not good.any():
                    continue
                w, h = model.width, model.height
                ox, oy = np.asarray([(x, y) for _, x, y in rows]).T * max(w, h)
                ox += (w-1)/2
                oy += (h-1)/2
                dx, dy = px-ox, py-oy
                error = np.hypot(dx, dy)
                if (not np.isfinite(error[good]).all() or (np.abs(ox-(w-1)/2) > w/2+.001).any()
                        or (np.abs(oy-(h-1)/2) > h/2+.001).any()):
                    raise InputError(f"연결점의 관측 위치 또는 잔차를 확인하세요. {image}")
                totals[image].add(error[good], limit)
                all_rows.add(error[good], limit)
                for j in np.flatnonzero(good):
                    yield dict(image=image, track=rows[j][0], observed_x_px=ox[j], observed_y_px=oy[j],
                               projected_x_px=px[j], projected_y_px=py[j], dx_px=dx[j], dy_px=dy[j],
                               residual_px=error[j], review="기준 초과" if error[j] > limit else "")
    summary.update(all_rows.summary(), missing_point=missing_point, missing_camera=missing_camera, invalid=invalid)
    if missing_camera or invalid:
        warnings.append(f"카메라 미확인 {missing_camera}건, 유효 투영 불가 {invalid}건을 제외했습니다")
    if not all_rows.count:
        warnings.append("복원된 연결점과 짝이 맞는 관측이 없습니다")
