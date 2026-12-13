"""사무실 대조용 엑셀. 원자료와 설명 열은 항상 문자로 보존한다."""
from unicodedata import east_asian_width

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import __version__
from .design_task import _save
from .tin_mesh import check


def table(book, title, headings, rows, *, editable=(), cancel=None):
    sheet = book.create_sheet(title)
    titles = headings.split("|")
    widths = [12] * len(titles)
    sheet.append(titles)
    sheet.freeze_panes = "B2"
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:1"
    sheet.sheet_properties.tabColor = "118477"
    header = PatternFill("solid", fgColor="14354C")
    shade = PatternFill("solid", fgColor="EFF6F8")
    entry = PatternFill("solid", fgColor="FFF2C9")
    bold = Font(name="맑은 고딕", color="FFFFFF", bold=True, size=10)
    regular = Font(name="맑은 고딕", color="163545", size=10)
    align = Alignment(vertical="center", wrap_text=True)
    for n, row in enumerate(rows, 2):
        if n % 500 == 0:
            check(cancel)
        values = list(row)
        if len(values) != len(titles):
            raise ValueError(f"{title} 열 수를 확인하세요")
        sheet.append(values)
    for i, cells in enumerate(sheet.rows, 1):
        if i % 500 == 0:
            check(cancel)
        lines = 1
        for j, c in enumerate(cells):
            if isinstance(c.value, str):
                c.data_type = "s"
                width = sum(2 if east_asian_width(v) in "WF" else 1 for v in c.value)
                widths[j] = min(max(widths[j], width+4), 54)
                lines = max(lines, width//46+1)
            elif isinstance(c.value, float):
                c.number_format = '#,##0.000000'
                widths[j] = max(18, widths[j])
            c.font = bold if i == 1 else regular
            c.alignment = align
            if i == 1:
                c.fill = header
            elif j in editable:
                c.fill = entry
                widths[j] = max(22, widths[j])
            elif i % 2 == 0:
                c.fill = shade
        sheet.row_dimensions[i].height = min(210, 12 + 17 * lines)
    for j, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(j)].width = width
    sheet.auto_filter.ref = sheet.dimensions
    return sheet


def choices(sheet, column, labels):
    rule = DataValidation(type="list", formula1='"'+",".join(labels)+'"', allow_blank=True)
    rule.showErrorMessage = True
    sheet.add_data_validation(rule)
    rule.add(f"{column}2:{column}{sheet.max_row}")


def export(folder, name, record, render, cancel):
    check(cancel)
    book = Workbook()
    book.remove(book.active)
    render(book)
    check(cancel)
    book.save(folder / f"{name}.xlsx")
    record.update(kpg_version=__version__)
    _save(folder / f"{name}.json", record)
    check(cancel)
    return record
