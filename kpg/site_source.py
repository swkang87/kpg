"""검수용 원표의 지정 셀만 읽는다. Excel 수식 실행이나 외부 링크 갱신은 하지 않는다."""
from collections import defaultdict
from contextlib import ExitStack
from math import isfinite
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from .design_road import _fields, _label


def layout(blocks):
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("최소 한 블록의 열을 연결하세요")
    targets = defaultdict(set)
    keys = set()
    size = 0
    for b in blocks:
        _fields(b, "sheet line item first last station area length volume", "face reverse")
        sheet = _label(b["sheet"], "시트")
        key = (_label(b["line"], "블록"), b["item"])
        if b["item"] not in ("cut", "fill") or key in keys or type(b.get("reverse", False)) is not bool:
            raise ValueError("같은 블록과 공종의 중복 또는 방향 오류")
        keys.add(key)
        start, stop = b["first"], b["last"]
        if not (type(start) is type(stop) is int and 1 <= start < stop <= 1_048_576):
            raise ValueError("블록 시작·마지막 행을 확인하세요")
        size += stop-start+1
        if size > 100_000:
            raise ValueError("검토할 합계 행 수를 10만 이내로 나누세요")
        columns = [b[k] for k in ("station", "face", "area", "length", "volume") if k in b]
        if any(not isinstance(c, str) or not c.isalpha() or c.upper() != c or
               column_index_from_string(c) > 16384 for c in columns) or len(set(columns)) != len(columns):
            raise ValueError("중복 없는 엑셀 열 문자(A, B, AA 등)를 지정하세요")
        for col in columns:
            targets[sheet].update((n, column_index_from_string(col)) for n in range(start, stop+1))
    return targets


def _cell(source, value, position):
    formula = source.value if source.data_type == "f" else None
    funcs, pattern, error = [], None, ""
    if formula is not None:
        try:
            if not isinstance(formula, str):
                raise ValueError
            tokens = Tokenizer(formula).items
            funcs = sorted({t.value[:-1].upper() for t in tokens if t.type == "FUNC" and t.subtype == "OPEN"})
            pattern = Translator(formula, origin=position).translate_formula("ZZ100000")
        except (ValueError, TypeError, IndexError, TranslatorError, TokenizerError):
            formula, error = str(getattr(formula, "text", formula)), "수식 구조 미확인"
    v = value.value
    if value.data_type == "e" or type(v) not in (str, int, float, type(None)) or (
            isinstance(v, float) and not isfinite(v)):
        v, error = None, "오류 셀 또는 지원하지 않는 형식"
    if formula and v is None:
        error = "수식 저장값 없음"
    return dict(value=v, formula=formula, functions=funcs, pattern=pattern, error=error)


def extract(path, targets):
    with ZipFile(path) as archive:
        if (len(archive.infolist()) > 1500 or sum(e.file_size for e in archive.infolist()) > 96*1024**2
                or any(n.lower().endswith("vbaproject.bin") for n in archive.namelist())):
            raise ValueError("매크로 없는 96 MiB 이내의 압축 해제 원표를 사용하세요")
    cells = {}
    with ExitStack() as stack:
        books = []
        for cached in (False, True):
            wb = load_workbook(path, read_only=True, data_only=cached, keep_links=False)
            stack.callback(wb.close)
            books.append(wb)
        flags = books[0].calculation
        settings = {k: getattr(flags, k, None) for k in ("calcMode", "fullPrecision", "iterate")}
        notes = []
        if settings["calcMode"] == "manual":
            notes.append("수동 계산")
        if settings["fullPrecision"] is False:
            notes.append("표시 정밀도 계산")
        if settings["iterate"]:
            notes.append("반복 계산")
        settings["notes"] = notes
        for name, wanted in targets.items():
            if name not in books[0].sheetnames:
                raise ValueError(f"검토 시트가 없습니다. {name}")
            first, last = min(wanted)[0], max(wanted)[0]
            maxcol = max(c for _, c in wanted)
            if (last-first+1)*maxcol > 3_000_000:
                raise ValueError("시트의 검토 범위를 나누세요")
            streams = [b[name].iter_rows(min_row=first, max_row=last, max_col=maxcol) for b in books]
            for n, pair in enumerate(zip(*streams, strict=True), first):
                for c, (raw, val) in enumerate(zip(*pair, strict=True), 1):
                    if (n, c) in wanted:
                        pos = get_column_letter(c)+str(n)
                        cells[f"{name}!{pos}"] = _cell(raw, val, pos)
    return settings, cells


def exceptions(block, cells):
    """같은 형태의 양쪽 수식 사이에 다른 수식·상수가 있는 행만 개별 보류한다."""
    changed = set()
    for key in ("area", "length", "volume"):
        prefix = block["sheet"]+"!"+block[key]
        for n in range(block["first"]+1, block["last"]):
            prev, cur, following = (cells.get(prefix+str(i), {}).get("pattern") for i in (n-1, n, n+1))
            if prev and prev == following and prev != cur:
                changed.add(prefix+str(n))
    return changed
