"""설계 원본의 구조·역할 검사. 외부 스키마나 네트워크를 사용하지 않는다."""
import json
import math
from importlib.resources import files

from jsonschema import Draft202012Validator


def resource(name):
    data = files("designcore").joinpath(name).read_text(encoding="utf-8")
    return json.loads(data)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"설계 JSON에 같은 항목이 두 번 있습니다. {key}")
        result[key] = value
    return result


def _number(text):
    value = float(text)
    if not math.isfinite(value) or value == 0 and any(c in "123456789" for c in text.lower().split("e")[0]):
        raise ValueError(f"설계 JSON에서 수치 범위를 벗어났습니다. {text}")
    return value


def _check_strings(value):
    if isinstance(value, str):
        if any(ord(c) < 32 and c not in "\n\r\t" or 0xd800 <= ord(c) <= 0xdfff or
               ord(c) in (0xfffe, 0xffff) for c in value):
            raise ValueError("설계 JSON에서 사용할 수 없는 문자를 확인하세요")
    elif isinstance(value, list):
        for item in value:
            _check_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            _check_strings(item)
    elif isinstance(value, int) and abs(value) > 2**53 - 1:
        raise ValueError("설계 JSON에서 정확히 표현할 수 없는 정수입니다")


def parse_project(text: str) -> dict:
    """원본을 손대지 않고 필요한 기본 설정을 채운다."""
    try:
        data = json.loads(text.removeprefix("\ufeff"), object_pairs_hook=_unique,
                          parse_float=_number, parse_constant=_number)
        _check_strings(data)
    except json.JSONDecodeError as error:
        raise ValueError(f"설계 JSON {error.lineno}행 {error.colno}열을 확인하세요") from error
    except RecursionError as error:
        raise ValueError("설계 JSON의 중첩이 너무 깊습니다") from error
    validator = Draft202012Validator(resource("schema/design-v1.schema.json"))
    error = next(validator.iter_errors(data), None)
    if error:
        reason = {
            "contains": "계산용 fieldbook 야장이 하나 필요합니다",
            "maxContains": "계산용 fieldbook 야장은 하나만 지정하세요",
            "required": f"필수 항목 {error.message.split()[0]} 누락",
            "additionalProperties": f"허용하지 않은 항목 {error.message}",
            "enum": f"허용값 {error.validator_value}",
            "const": f"필요한 값 {error.validator_value}",
        }.get(error.validator, f"형식 또는 범위 오류 ({error.validator})")
        raise ValueError(f"설계 입력 {error.json_path} - {reason}")
    policy = data.setdefault("quantity_policy", {})
    policy.setdefault("transition_mode", "warn_and_suggest")
    policy.setdefault("distance_basis", "station_m")
    policy.setdefault("area_basis", "earthwork")
    policy.setdefault("rounding", "none")
    for field, key in (("sources", "source_id"), ("standards", "standard_id")):
        items = data.setdefault(field, [])
        if len({x[key] for x in items}) != len(items):
            raise ValueError(f"설계 입력의 {key} 값이 중복됩니다")
    for spec in data.get("geometry_checks", []):
        if "standard_id" in spec and not any(x["standard_id"] == spec["standard_id"] for x in data["standards"]):
            raise ValueError(f"연결한 기준이 없습니다. {spec['standard_id']}")
    return data
