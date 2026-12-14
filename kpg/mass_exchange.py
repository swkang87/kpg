"""KPG 한 노선·한 공종 편집용 엑셀. 발행 도서의 검산용 토적표는 입력으로 쓰지 않는다."""
from io import BytesIO
from math import isfinite
from pathlib import Path
from zipfile import ZipFile, BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from xlsxwriter import Workbook
from xlsxwriter.exceptions import XlsxWriterException

from designcore.revisions import fingerprint
from designcore.road_materials import ITEMS
from .design_task import _digest, _file, _publish
from .mass_adjust import FACE

SHEET = "토공량조정"
TITLE = "KPG-면적/1"
HELP = "수정할 행만 입력하세요. 빈칸은 그대로 유지  /  숫자 0은 수동 0  /  수동값을 지우려면 자동 복원 열에서 복원 선택"
HEAD = ("측점 ID", "누가거리 m", "구분", "공종", "산출 ㎡", "자동 ㎡", "수동 ㎡", "채택 ㎡", "새 면적 ㎡", "자동 복원")


def _fixed(row, key):
    return (row["station_id"], row["station_m"], FACE[row["face"]], ITEMS[key],
            *(row[k].get(key) for k in ("raw_m2", "auto_m2", "manual_m2", "area_m2")))


def _header(data, rows, key):
    stamp = fingerprint([TITLE, data, key, [_fixed(r, key) for r in rows]])
    return (TITLE, data["alignment_id"], ITEMS[key], stamp)


def export(output, data, rows, key):
    def build(folder):
        name = f"{SHEET}-{ITEMS[key]}.xlsx"
        with Workbook(str(folder/name), {"strings_to_formulas": False, "strings_to_urls": False}) as book:
            s = book.add_worksheet(SHEET)
            s.freeze_panes(3, 3)
            s.set_landscape()
            s.fit_to_pages(1, 0)
            s.repeat_rows(0, 2)
            s.hide_gridlines(2)
            s.set_column(0, 9, 14)
            s.set_column(0, 1, 18)
            s.set_column(4, 9, 19)
            s.set_default_row(21)
            head = book.add_format(dict(bg_color="#18384A", font_color="#FFFFFF", bold=True, valign="vcenter"))
            change = book.add_format(dict(bg_color="#017666", font_color="#FFFFFF", bold=True, valign="vcenter"))
            hint = book.add_format(dict(bg_color="#DDF4ED", font_color="#114D47", valign="vcenter"))
            def cell(color, edit=False):
                return book.add_format(dict(num_format="0.00######", bg_color=color,
                                       font_color="#065E93" if edit else "#18384A", locked=not edit,
                                       bottom=1, bottom_color="#CFDDE2", align="center", valign="vcenter"))
            fixed = [cell("#FFFFFF"), cell("#F2F6F8")]
            blue = cell("#E6F5FE", True)
            a, b, c, d = _header(data, rows, key)
            s.write_row(0, 0, (a, b, c), head)
            s.merge_range(0, 3, 0, 9, d, head)
            s.merge_range(1, 0, 1, 9, HELP, hint)
            s.write_row(2, 0, HEAD[:8], head)
            s.write_row(2, 8, HEAD[8:], change)
            for n, row in enumerate(rows, 3):
                s.write_row(n, 0, _fixed(row, key), fixed[n%2])
                for j in (8, 9):
                    s.write_blank(n, j, None, blue)
            s.data_validation(3, 8, len(rows)+2, 8, dict(validate="decimal", criteria=">=", value=0))
            s.data_validation(3, 9, len(rows)+2, 9, dict(validate="list", source=["복원"]))
            s.autofilter(2, 0, len(rows)+2, 9)
            s.protect("", dict(autofilter=True))
        return name
    try:
        folder, name = _publish(output, "road-excel", build)
    except XlsxWriterException as exc:
        raise ValueError("엑셀 사본 저장 위치와 사용 권한을 확인하세요.") from exc
    return folder/name


def _same(value, expected):
    # 엑셀의 숫자 저장 자릿수 차이는 허용한다. 적용에는 원래 계산값만 사용한다.
    if type(expected) in (int, float):
        return type(value) in (int, float) and format(value, ".13g") == format(expected, ".13g")
    return value == expected


def _parse(sheet, data, rows):
    changes = {}
    key = None
    last = 0
    sheet.reset_dimensions()
    for n, cells in enumerate(sheet.iter_rows(), 1):
        if n > len(rows)+3:
            if any(c.value is not None for c in cells):
                raise ValueError(f"A{n} 추가 행입니다. 같은 판에서 다시 내보내세요.")
            continue
        last = n
        for j, cell in enumerate(cells, 1):
            if cell.value is not None and (cell.data_type in ("e", "f") or j > len(HEAD)):
                raise ValueError(f"{get_column_letter(j)}{n} 수식·오류 또는 추가 열을 확인하세요.")
        values = [c.value for c in cells[:10]] + [None]*max(0, 10-len(cells))
        if n == 1:
            key = next((k for k, name in ITEMS.items() if name == values[2]), None)
            if key is None:
                raise ValueError("C1 공종을 확인하세요. KPG 편집용 사본을 여세요.")
            expected = _header(data, rows, key)
        elif n <= 3:
            expected = (HELP,) if n == 2 else HEAD
        else:
            expected = _fixed(rows[n-4], key)
        for j in range(10 if n <= 3 else 8):
            if not _same(values[j], expected[j] if j < len(expected) else None):
                raise ValueError(f"{get_column_letter(j+1)}{n} 계산판·공종 또는 고정 열과 측점 순서가 다릅니다.")
        if n <= 3:
            continue
        area, clear = values[8:]
        if clear not in (None, "복원"):
            raise ValueError(f"J{n}에는 복원만 선택하거나 빈칸으로 두세요.")
        if area is None and clear is None:
            continue
        if area is not None:
            if clear:
                raise ValueError(f"I{n}과 J{n} 중 한 칸만 입력하세요.")
            if type(area) not in (int, float) or not isfinite(area) or area < 0:
                raise ValueError(f"I{n} 수동 면적은 0 이상의 숫자로 입력하세요.")
        if rows[n-4]["manual_m2"].get(key) != area:
            changes[n-4] = {key: area}
    if last < len(rows)+3:
        raise ValueError(f"A{last+1} 이후 측점이 없습니다.")
    return key, changes


def read(path, data, rows):
    path = _file(Path(path))
    if path.suffix.casefold() != ".xlsx" or path.stat().st_size > 16*1024**2:
        raise ValueError("16 MB 이내의 편집용 xlsx 사본을 선택하세요.")
    raw = path.read_bytes()
    try:
        with ZipFile(BytesIO(raw)) as z:
            if sum(x.file_size for x in z.infolist()) > 64*1024**2:
                raise ValueError("편집용 사본의 크기를 확인하세요.")
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            if book.sheetnames != [SHEET]:
                raise ValueError("토공량조정 편집용 사본 하나를 선택하세요.")
            key, changes = _parse(book[SHEET], data, rows)
        finally:
            book.close()
    except (BadZipFile, KeyError, TypeError, SyntaxError, RuntimeError, OverflowError, IndexError) as exc:
        raise ValueError("엑셀 파일을 열 수 없습니다. KPG에서 내보낸 사본을 확인하세요.") from exc
    return key, changes, {path: _digest(raw)}
