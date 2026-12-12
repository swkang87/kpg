"""폴더 위치와 무관하게 사진 파일명과 원본 바이트를 대조한다."""
from __future__ import annotations

from pathlib import Path
import re
from typing import TYPE_CHECKING

from .config import InputError
from .report import sha256

if TYPE_CHECKING:
    from .imagery import Photo


def validate_names(names):
    seen = set()
    for name in names:
        if (not isinstance(name, str) or Path(name).suffix.lower() not in (".jpg", ".jpeg")
                or name.startswith("#") or re.search(r'[\s\x00-\x1f\ufeff<>:"/\\|?*]', name)):
            raise InputError(f"ODX가 읽을 수 없는 사진명입니다: {name!r}")
        if name.casefold() in seen:
            raise InputError(f"Windows에서 중복되는 사진명입니다: {name}")
        seen.add(name.casefold())
    if not seen:
        raise InputError("사진 목록이 비었습니다")


def validate_identity(expected) -> None:
    """저장된 이름과 SHA-256 표기만 확인한다. 저장된 경로로 파일을 열지 않는다."""
    if not isinstance(expected, dict):
        raise InputError("원본 사진의 확인 기록이 올바르지 않습니다")
    validate_names(expected)
    for name, digest in expected.items():
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise InputError(f"사진 SHA-256 기록이 올바르지 않습니다: {name}")


def _digest(path):
    try:
        if path.is_symlink() or not path.is_file():
            raise InputError(f"일반 사진 파일이 필요합니다: {path}")
        return sha256(path)
    except OSError as exc:
        raise InputError(f"사진을 읽을 수 없습니다: {path} ({exc})") from exc


def make_identity(photos: list[Photo]) -> dict[str, str]:
    validate_names(photo.path.name for photo in photos)
    return {photo.path.name: _digest(photo.path) for photo in photos}


def check_names(paths, expected):
    actual = {path.name for path in paths}
    if len(actual) != len(paths) or actual != expected.keys():
        missing = sorted(expected.keys() - actual)
        extra = sorted(actual - expected.keys())
        raise InputError(f"저장한 사진 목록과 다릅니다. 누락 {missing}, 추가 {extra}")


def check_file(path, expected):
    if _digest(path) != expected[path.name].lower():
        raise InputError(f"저장한 원본과 사진 내용이 다릅니다: {path.name}")


def check_identity(photos: list[Photo], expected: dict[str, str]) -> None:
    validate_identity(expected)
    check_names([photo.path for photo in photos], expected)
    for photo in photos:
        check_file(photo.path, expected)
