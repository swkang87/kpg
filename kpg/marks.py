import csv
from decimal import localcontext
import io
import ntpath

from .config import InputError, boolean, choice, number


class Names:
    def __init__(self, cfg):
        group = cfg.section("names")
        self.trim = choice(group.get("point_whitespace", "strip"), ("strip", "remove", "preserve"), "point_whitespace")
        self.point_case = boolean(group.get("point_case_sensitive", True), "point_case_sensitive")
        self.image_case = boolean(group.get("image_case_sensitive", True), "image_case_sensitive")
        self.basename = boolean(group.get("strip_image_path", True), "strip_image_path")

    def point(self, name):
        if self.trim == "strip":
            name = name.strip()
        elif self.trim == "remove":
            name = "".join(name.split())
        if not name:
            raise InputError("점명이 비었습니다")
        return name if self.point_case else name.casefold()

    def image(self, name):
        if self.basename:
            name = ntpath.basename(name)
        return name if self.image_case else name.casefold()


def delimiter_for(text, setting):
    options = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}
    if setting != "auto":
        if not isinstance(setting, str):
            raise InputError("delimiter는 auto 또는 구분 문자여야 합니다")
        delimiter = options.get(setting, setting)
        if len(delimiter) != 1 or delimiter in '\r\n"':
            raise InputError(f"지원하지 않는 구분자: {setting!r}")
        return delimiter
    sample = text[:65536]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
    except csv.Error:
        # One short/broken row should not hide errors in the other rows.
        first = next((line for line in sample.splitlines() if line.strip()), "")
        possible = [d for d in ",\t;|" if len(next(csv.reader([first], delimiter=d))) > 1]
        if len(possible) != 1:
            raise InputError("구분자 자동 판별 실패. delimiter를 직접 지정하세요")
        return possible[0]


def table(cfg, run, section, defaults, default_header):
    group = cfg.section(section)
    path = cfg.file(section, "file")
    text = run.read(path)
    if not text.strip():
        raise InputError(f"자료 행이 없습니다: {path}")
    delimiter = delimiter_for(text, group.get("delimiter", "auto"))
    header = boolean(group.get("has_header", default_header), section + ".has_header")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    rows = (row for row in reader if any(c.strip() for c in row))
    headings = next(rows, []) if header else []
    columns = group.get("columns", defaults)
    if not isinstance(columns, dict):
        raise InputError(f"{section}.columns는 열 매핑이어야 합니다")
    indices = {}
    for key in defaults:
        col = columns.get(key)
        if type(col) is int and col >= 1:
            index = col - 1
        elif header and isinstance(col, str) and headings.count(col) == 1:
            index = headings.index(col)
        else:
            raise InputError(f"{section}.columns.{key}: 고유 머리글 또는 1부터 시작하는 열 번호가 필요합니다 ({col!r})")
        if index in indices.values():
            raise InputError(f"{section}.columns.{key}: 같은 열의 중복 지정")
        indices[key] = index
    if header:
        width = len(headings)
    else:
        preset_width = 5 if section == "marks" and columns == MARK_COLUMNS else None
        width = group.get("field_count", preset_width)
    if width is not None and (type(width) is not int or width <= max(indices.values())):
        raise InputError(f"{section}: 지정한 열 번호와 자료 열 수가 맞지 않습니다")
    run.note(f"{section}: 구분자={delimiter!r}, 머리글={header}, 열={indices} (내부 색인 0부터)")
    for row in rows:
        if width is not None and len(row) != width:
            run.error("row_width", f"기대 {width}열, 실제 {len(row)}열. 구분자와 열 설정을 확인하세요",
                      source=str(path), row=reader.line_num)
            continue
        if max(indices.values()) >= len(row):
            run.error("short_row", "지정한 열보다 자료 열 수가 적습니다", source=str(path), row=reader.line_num)
            continue
        yield reader.line_num, {key: row[i] for key, i in indices.items()}


MARK_COLUMNS = dict(image=1, point=2, px=3, py=4, accuracy_px=5)


def offset_pixel(value, offset):
    if not offset:
        return value
    with localcontext() as context:
        scale = min(value.as_tuple().exponent, offset.as_tuple().exponent)
        context.prec = max(value.adjusted(), offset.adjusted()) - scale + 2
        return value + offset


def marks(cfg, run):
    group = cfg.section("marks")
    dx = number(group.get("pixel_offset_x", 0), "pixel_offset_x")
    dy = number(group.get("pixel_offset_y", 0), "pixel_offset_y")
    for row_no, raw in table(cfg, run, "marks", MARK_COLUMNS, False):
        where = dict(source="marks", row=row_no, **raw)
        try:
            x = number(raw["px"], "픽셀 x")
            y = number(raw["py"], "픽셀 y")
            number(raw["accuracy_px"], "마킹 정확도")
            yield where, offset_pixel(x, dx), offset_pixel(y, dy)
        except InputError as exc:
            run.error("mark_number", exc, **where)
