"""정리 원표의 입력값과 수식 캐시를 분리해서 읽고 검산 결과를 값으로만 저장한다."""
from contextlib import closing
import csv
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from math import isfinite
import re
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from .report import write_csv

COLUMNS = ("alignment_id", "station_m", "face", "item", "scope", "area_m2", "length_m",
           "volume_m3", "source_cell")
OPTIONAL = ("source_station_m", "formula_length_m", "source_sha256", "rounding", "note")
_NUMBERS = ("station_m", "area_m2", "length_m", "volume_m3", "source_station_m", "formula_length_m")
_LIMIT = 100_000
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _xlsx(raw):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        with ZipFile(BytesIO(raw)) as book:
            if len(book.infolist()) > 1000 or sum(f.file_size for f in book.infolist()) > 96*1024**2:
                raise ValueError("정리 XLSX의 압축 해제 크기가 너무 큽니다. 한 표로 나누세요")
            if any(f.filename.lower().endswith("vbaproject.bin") for f in book.infolist()):
                raise ValueError("매크로가 없는 XLSX로 정리하세요")
        # 저장된 셀만 열며, 외부 연결 갱신이나 수식 실행은 하지 않는다.
        def load(values):
            return closing(load_workbook(BytesIO(raw), read_only=True, data_only=values, keep_links=False))

        with load(False) as expressions, load(True) as cached:
            if len(expressions.sheetnames) != 1 or len(expressions.worksheets) != 1:
                raise ValueError("XLSX는 검산할 표 하나만 있는 통합문서로 정리하세요")
            a, b = expressions.worksheets[0], cached.worksheets[0]
            for sheet in (a, b):
                sheet.reset_dimensions()  # 저장 시 잘못된 dimension을 신뢰하지 않는다.
            for n, pair in enumerate(zip(a.iter_rows(), b.iter_rows(), strict=True), 1):
                if n > _LIMIT + 1:
                    raise ValueError("정리 XLSX는 10만 행까지 지원합니다")
                values, formulas = [], {}
                for i, (cell, value) in enumerate(zip(*pair, strict=True)):
                    if cell.data_type == "f":
                        if not isinstance(cell.value, str):
                            raise ValueError(f"{a.title}!{cell.coordinate} 배열 수식은 일반 값으로 정리하세요")
                        formulas[i] = cell.value
                    values.append(value.value)
                yield n, a.title, values, formulas
    except (BadZipFile, InvalidFileException, ParseError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError("정리 XLSX 형식과 암호화 여부를 확인하세요") from exc


def _csv(raw):
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        for row in reader:
            yield reader.line_num, "", row, {}
    except (csv.Error, UnicodeError) as exc:
        raise ValueError("정리 CSV는 쉼표로 구분한 UTF-8 형식이어야 합니다") from exc


def _text(value, where):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 1024 or _CONTROL.search(value) or value != value.strip():
        raise ValueError(f"{where} 값은 앞뒤 공백이 없는 1024자 이내 문자로 정리하세요")
    return value


def _number(value):
    if value is None or value == "":
        return None
    if isinstance(value, str) and len(value) <= 128 and re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
        result = float(value)
        if result == 0 and Decimal(value):
            raise ValueError
    elif type(value) in (int, float):
        result = float(value)
    else:
        raise ValueError
    if not isfinite(result):
        raise ValueError
    return result


def read_reference(suffix, raw):
    if suffix.lower() not in (".xlsx", ".csv"):
        raise ValueError("정리한 원표 CSV 또는 XLSX를 선택하세요")
    excel = suffix.lower() == ".xlsx"
    source = _xlsx(raw) if excel else _csv(raw)
    _, sheet, fields, formulas = next(source, (0, "", [], {}))
    if (formulas or not all(isinstance(f, str) for f in fields) or len(fields) != len(set(fields))
            or not set(COLUMNS) <= set(fields) <= set(COLUMNS + OPTIONAL)):
        raise ValueError("정리 원표의 필수 열과 중복·미지원 열을 확인하세요. " + ", ".join(COLUMNS))
    evidence, rows = [], []
    for n, _, values, formulas in source:
        if len(rows) >= _LIMIT:
            raise ValueError("정리 원표는 10만 행까지 지원합니다")
        if excel and len(values) < len(fields):
            values.extend([None] * (len(fields)-len(values)))
        if len(values) != len(fields) or not formulas and all(v in ("", None) for v in values):
            raise ValueError(f"정리 원표 {n}행이 비었거나 열 수가 다릅니다")
        row = dict(reference_row=n, issues=[])
        for i, (field, value) in enumerate(zip(fields, values)):
            where = f"정리 원표 {n}행 {field}"
            if i in formulas:
                cell = f"{chr(65+i)}{n}"
                if field not in _NUMBERS or field in ("station_m", "source_station_m"):
                    raise ValueError(f"{where} 식별 및 근거 칸은 직접 기입하세요")
                evidence.append(dict(sheet=sheet, cell=cell, field=field, formula=formulas[i],
                                     cached=str(value) if value is not None else None))
                if value is None or value == "":
                    row["issues"].append(f"{cell} 수식 캐시 없음")
            if field in _NUMBERS:
                try:
                    number = _number(value)
                    if number is not None and number < 0 and field != "source_station_m":
                        raise ValueError
                except (ValueError, InvalidOperation, OverflowError):
                    row["issues"].append(f"{field} 수치 오류({str(value)[:80]})")
                    number = None
                row[field] = number
            else:
                row[field] = _text(value, where)
        if not row["alignment_id"] or not row["item"]:
            raise ValueError(f"정리 원표 {n}행의 노선과 공종을 명시하세요")
        if row["face"] not in ("single", "before", "after", "total"):
            raise ValueError(f"정리 원표 {n}행의 face는 single, before, after 또는 total입니다")
        if row["scope"] != "same":
            row["issues"].append("공종 경계 다름" if row["scope"] == "different" else "공종 경계 미확인")
        if not row["source_cell"]:
            row["issues"].append("원표 시트·셀 근거 없음")
        if row.get("source_sha256") and not re.fullmatch(r"[a-fA-F0-9]{64}", row["source_sha256"]):
            row["issues"].append("원본 지문 형식 오류")
        rows.append(row)
    if not rows:
        raise ValueError("정리 원표에 검산할 행이 없습니다")
    return rows, evidence, sheet, fields


def _safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _csv_report(path, fields, rows):
    safe = ({key: _safe(r.get(key)) for key in fields} for r in rows)
    write_csv(path, fields, safe)


_COMMON = {"alignment_id": "노선 / 블록", "item": "공종 코드", "item_name": "공종"}
_DETAIL = {**_COMMON, "station_m": "누가거리 (m)", "face": "전후", "issue": "보류 사유",
           "reference_row": "정리표 행", "source_cell": "원표 근거", "kpg_row": "KPG 단면 번호",
           "scope": "공종 경계", "reference_area_m2": "원표 단면적 (㎡)", "kpg_area_m2": "KPG 단면적 (㎡)",
           "delta_area_m2": "면적 차 (㎡)", "area_pct": "면적 차율 (%)", "start_m": "앞 측점 (m)",
           "reference_length_m": "원표 거리 (m)", "kpg_length_m": "KPG 거리 (m)",
           "delta_length_m": "거리 차 (m)", "reference_volume_m3": "원표 구간량 (㎥)",
           "recalculated_m3": "기입 거리 역산 (㎥)", "residual_m3": "역산 - 원표 (㎥)",
           "formula_length_m": "수식 거리 (m)", "formula_volume_m3": "수식 거리 역산 (㎥)",
           "kpg_volume_m3": "KPG 구간량 (㎥)", "delta_volume_m3": "구간 차 (㎥)",
           "volume_pct": "구간 차율 (%)", "note": "대조 메모"}
_TOTALS = {**_COMMON, "issue": "보류 사유", "intervals": "전체 구간 수", "compared": "대조 구간 수",
           "compared_length_m": "대조 연장 (m)", "entered_total_m3": "원표 기입 합계 (㎥)",
           "reference_volume_m3": "원표 구간 합 (㎥)", "recalculated_m3": "독립 역산 합 (㎥)",
           "kpg_volume_m3": "KPG 합계 (㎥)", "delta_volume_m3": "합계 차 (㎥)",
           "volume_pct": "합계 차율 (%)", "delta_sum_m3": "구간 차 합 (㎥)",
           "residual_m3": "합계 차 - 구간 차 합 (㎥)", "absolute_sum_m3": "구간 차 절댓값 합 (㎥)",
           "partial_reference_m3": "대조 구간 원표 (㎥)", "partial_kpg_m3": "대조 구간 KPG (㎥)"}


def write_reports(folder, record):
    from xlsxwriter import Workbook

    _csv_report(folder / "audit.csv", tuple(_DETAIL), record["rows"])
    _csv_report(folder / "totals.csv", tuple(_TOTALS), record["totals"])
    options = dict(constant_memory=True, strings_to_urls=False, strings_to_formulas=False,
                   tmpdir=str(folder))
    with Workbook(folder / "audit.xlsx", options) as book:
        def style(**attrs):
            return book.add_format(dict(font_name="맑은 고딕", font_size=10, valign="vcenter") | attrs)

        title = style(bg_color="#16364C", font_color="white", bold=True, font_size=13)
        head = style(bg_color="#235765", font_color="white", bold=True, text_wrap=True, align="center")
        text = style(text_wrap=True)
        value = style(num_format="#,##0.000######")
        alert = style(bg_color="#FFF0DC", font_color="#91461A", text_wrap=True)

        def sheet(name, columns, rows, freeze=2):
            ws = book.add_worksheet(name)
            ws.hide_gridlines(2)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.freeze_panes(2, freeze)
            ws.repeat_rows(0, 1)
            ws.set_row(0, 28)
            ws.set_row(1, 42)
            ws.merge_range(0, 0, 0, len(columns)-1, f"KPG   /   {name}   /   검토용 · 자동 판정 없음", title)
            for j, (key, label) in enumerate(columns.items()):
                width = {"issue": 42, "note": 42, "formula": 50, "source_cell": 28, "value": 95,
                         "source_sha256": 37}.get(key, 16)
                ws.set_column(j, j, width)
                ws.write_string(1, j, label, head)
            for n, row in enumerate(rows, 2):
                ws.set_row(n, 41 if name == "실행 근거" or row.get("issue") else 29)
                for j, key in enumerate(columns):
                    v = row.get(key)
                    if type(v) in (int, float):
                        ws.write_number(n, j, v, value)
                    elif v is not None:
                        ws.write_string(n, j, str(v), alert if key == "issue" and v else text)
            if rows:
                ws.autofilter(1, 0, len(rows)+1, len(columns)-1)

        meta = [{"key": key, "value": val} for key, val in record["inputs"].items()]
        meta.extend({"key": "검토 사항", "value": v} for v in record["notices"])
        sheet("실행 근거", dict(key="항목", value="내용"), meta, 1)
        sheet("공종별 합계", _TOTALS, record["totals"])
        sheet("구간 대조", _DETAIL, record["rows"], 5)
        fields = {k: k for k in record["reference_fields"]}
        sheet("정리 원표", dict(reference_row="정리표 행", **fields), record["reference_rows"])
        sheet("수식 캐시", dict(sheet="시트", cell="셀", field="필드", formula="원표 수식 문자",
                              cached="저장값"), record["formulas"])
