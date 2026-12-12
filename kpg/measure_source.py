"""측량 계산은 화면 표본과 관계없이 원본 좌표를 포함하는 색인 구역을 전부 읽는다."""
from concurrent.futures import CancelledError

import numpy as np

from .config import InputError


def check_index(index, cancel=None):
    if cancel is not None and cancel.is_set():
        raise CancelledError
    if index is None or not index.crs or index.crs == "미지정":
        raise InputError("미터 단위의 투영 좌표계가 기록된 LAS/LAZ가 필요합니다")
    index.check_source()


def batches(index, low, high, *, ground=False, cancel=None):
    """닫힌 XY 사각형에 속하는 원본 좌표를 페이지 단위로 보낸다. 지면은 LAS 분류 2다."""
    check_index(index, cancel)
    if type(ground) is not bool:
        raise InputError("지면 분류 조건을 확인하세요")
    try:
        limits = np.asarray((low, high), dtype=np.float64)
    except (ValueError, TypeError, OverflowError) as exc:
        raise InputError("측량 영역의 평면 범위를 확인하세요") from exc
    if limits.shape != (2, 2) or not np.isfinite(limits).all() or (limits[0] > limits[1]).any():
        raise InputError("측량 영역의 평면 범위를 확인하세요")
    low, high = limits
    overlap = (index.bounds[:, 0, :2] <= high) & (index.bounds[:, 1, :2] >= low)
    for i in np.flatnonzero(overlap.all(axis=1)):
        if cancel is not None and cancel.is_set():
            raise CancelledError
        page = index.read(int(i))
        xy = page.xyz[:, :2]
        keep = ((xy >= low) & (xy <= high)).all(axis=1)
        if ground:
            keep &= page.classification == 2
        if keep.any():
            yield page.xyz[keep]
    check_index(index, cancel)
