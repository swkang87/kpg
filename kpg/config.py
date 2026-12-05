from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path

import yaml


class InputError(ValueError):
    pass


def decoded(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        if encoding == "utf-8-sig" and not raw.startswith(b"\xef\xbb\xbf"):
            continue
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise InputError(f"입력 인코딩을 판별할 수 없습니다: {path}")


def required(mapping, key):
    value = mapping.get(key)
    if value is None or isinstance(value, str) and not value.strip():
        raise InputError(f"필수 설정값이 비었습니다: {key}")
    return value


def string(value, label):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{label}: 비어 있지 않은 문자열이 필요합니다")
    return value


def layer_name(value, label):
    """CAD 레이어 이름. YAML에서 따옴표 없이 쓴 1, 2 같은 이름은 정수로 읽히므로 글자로 바꿔 받는다."""
    if type(value) is int:
        value = str(value)
    string(value, label)
    if set('<>/\\":;?*|=`,') & set(value) or len(value) > 255 or value != value.strip():
        raise InputError(f"{label}: 레이어 이름으로 쓸 수 없습니다: {value!r}")
    return value


def choice(value, allowed, label):
    if value not in allowed:
        raise InputError(f"{label}: {', '.join(allowed)} 중 하나를 지정하세요 (입력 {value!r})")
    return value


def boolean(value, label):
    if type(value) is not bool:
        raise InputError(f"{label}: true 또는 false가 필요합니다")
    return value


def number(value, label):
    try:
        result = Decimal(str(value))
        if result.is_finite() and math.isfinite(float(result)) and (result.is_zero() or float(result) != 0):
            return result
    except (InvalidOperation, ValueError, OverflowError):
        pass
    raise InputError(f"{label}: 유한한 숫자가 필요합니다 (입력 {value!r})")


def positive(value, label):
    result = float(number(value, label))
    if result <= 0:
        raise InputError(f"{label}: 양수가 필요합니다")
    return result


@dataclass
class Config:
    path: Path
    raw: str
    encoding: str
    data: dict

    @classmethod
    def load(cls, path):
        path = path.resolve()
        raw, encoding = decoded(path)
        data = yaml.safe_load(raw)
        if not isinstance(data, dict):
            raise InputError("설정 파일 최상위는 YAML 매핑이어야 합니다")
        return cls(path, raw, encoding, data)

    def section(self, key):
        result = self.data.get(key, {})
        if not isinstance(result, dict):
            raise InputError(f"{key}: YAML 매핑이 필요합니다")
        return result

    def resolve(self, value):
        return (self.path.parent / string(value, "경로")).resolve()

    def file(self, section, key):
        return self.resolve(required(self.section(section), key))


def safe_output(cfg, command, selection, processing):
    out = cfg.file("project", "output_dir")
    # Check even optional, unused input paths for overlap, without reading their contents.
    inputs = [cfg.path]
    for section, key in (("photos", "dir"), ("survey", "file"), ("marks", "file"),
                         ("height", "geoid_grid_file")):
        group = cfg.data.get(section)
        if isinstance(group, dict) and isinstance(group.get(key), str) and group[key].strip():
            inputs.append(cfg.resolve(group[key]))
    if processing is not None:
        inputs.append(processing)
    for source in inputs:
        if out.is_relative_to(source) or source.is_relative_to(out):
            raise InputError(f"출력과 입력 경로가 겹칩니다: {out} / {source}")
    # A previous run may live under out. Never create a new run inside that previous run.
    if selection and (out / command).resolve().is_relative_to(selection):
        raise InputError(f"출력이 이전 선정 결과 경로와 겹칩니다: {selection}")
    if (out / command).is_symlink() or (out / command).resolve().parent != out:
        raise InputError(f"명령 출력 폴더가 다른 위치를 가리킵니다: {out / command}")
    return out
