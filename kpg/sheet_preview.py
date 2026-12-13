"""발행할 횡단 DXF를 다시 읽어 같은 종이 좌표로 벡터 PDF와 장별 PNG를 만든다."""
from math import isfinite
from pathlib import Path

from ezdxf.addons import iterdxf
from ezdxf.enums import TextEntityAlignment
from ezdxf.lldxf.const import DXFError

from . import civil_render, sheet_template
from .civil_sheets_layout import MAX_PAGES, Page
from .config import InputError
from .sheet_drawing import PAGE_GAP


_ALIGN = {TextEntityAlignment.MIDDLE_LEFT: 0, TextEntityAlignment.MIDDLE_CENTER: .5,
          TextEntityAlignment.MIDDLE_RIGHT: 1}


def _element(entity):
    """출력기가 생성하는 원시 도형만 취급한다. 곡선을 임의의 직선으로 바꾸지 않는다."""
    kind, d = entity.dxftype(), entity.dxf
    if kind == "LINE":
        return [(p.x, p.y) for p in (d.start, d.end)], None
    if kind == "LWPOLYLINE" and len(entity) >= 2 and not entity.has_arc:
        points = entity.get_points("xy")
        if entity.closed:
            points.append(points[0])
        return points, None
    if kind == "TEXT" and d.rotation == 0:
        align, point, _ = entity.get_placement()
        if align in _ALIGN:
            return [(point.x, point.y)], (d.height, d.text, d.width, _ALIGN[align])
    raise InputError(f"횡단면도 인쇄에서 지원하지 않는 도형 또는 배치입니다. {kind}")


def _pages(path, cfg, count):
    """모형 공간에서 왼쪽부터 장별로 연속 기록한 DXF를 한 장씩 읽는다."""
    width, height = sheet_template.dimensions(cfg)
    stride = width + PAGE_GAP
    roles = {v["name"]: k for k, v in cfg["layers"].items()}
    page = None
    number = 0
    for entity in iterdxf.modelspace(path, errors="strict"):
        layer = roles.get(entity.dxf.layer)
        if not layer:
            raise InputError("횡단면도 인쇄 서식에 없는 레이어가 있습니다")
        points, text = _element(entity)
        if not all(isfinite(x) and isfinite(y) for x, y in points):
            raise InputError("횡단면도에 올바르지 않은 도면 좌표가 있습니다")
        index = int(points[0][0] // stride)
        if index == number:
            if number >= count:
                raise InputError("발행 기록보다 횡단면도 장수가 많습니다")
            if page:
                yield page
            number += 1
            page = Page(f"sheet-{number:03}", width, height)
        if not page or index != number - 1:
            raise InputError("횡단면도에 누락되거나 순서가 다른 도면이 있습니다")
        left = index * stride
        if text:
            if len(page.texts) >= 10000:
                raise InputError("횡단면도 한 장의 문자가 1만 항목을 넘습니다")
            x, y = points[0]
            page.texts.append((layer, x-left, y, *text))
        else:
            page.line(layer, *((x-left, y) for x, y in points))
    if number != count:
        raise InputError("발행 기록과 횡단면도 장수가 일치하지 않습니다")
    yield page


def render(folder: Path, manifest: dict) -> None:
    path = folder / "sheets.dxf"
    cfg = sheet_template.validate(manifest["template"])
    count = manifest["pages"]
    if type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise InputError(f"인쇄할 횡단면도는 1~{MAX_PAGES}장이어야 합니다")
    if not path.is_file() or path.is_symlink():
        raise InputError("인쇄할 횡단면도 DXF 파일을 확인하세요")
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size-128))
        if not stream.read().rstrip().endswith(b"EOF"):
            raise InputError("횡단면도 DXF 파일이 끝까지 저장되지 않았습니다")
    weights = {role: spec["lineweight"] for role, spec in cfg["layers"].items()}

    def pages():
        for page in _pages(path, cfg, count):
            # 색칠할 폐합 영역을 먼저 그려 지반·토공선과 치수를 가리지 않게 한다.
            page.lines.sort(key=lambda line: line[0] not in ("cut", "fill"))
            yield page

    try:
        result = civil_render.render(pages(), folder, section_weights=weights)
    except (DXFError, UnicodeError) as exc:
        raise InputError("횡단면도 DXF의 도형과 문자 인코딩을 확인하세요") from exc
    if result["print_warnings"]:
        manifest["issues"].append(f"인쇄 여백과 문자 배치 확인 {result['print_warnings']}건 (print_check.csv)")
        manifest["status"] = "review"
