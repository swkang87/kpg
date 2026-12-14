"""토공량조정 결과를 엑셀로 출력한다. 계산판의 면적·구간량·누계를 사용한다."""
from contextlib import contextmanager
from math import fsum

from xlsxwriter import Workbook
from xlsxwriter.exceptions import XlsxWriterException

from designcore.road_materials import ITEMS

OPTIONS = {"strings_to_formulas": False, "strings_to_urls": False}
CHANGE_FILE = "design-change.xlsx"


@contextmanager
def workbook(path):
    try:
        with Workbook(str(path), OPTIONS) as book:
            yield book
    except XlsxWriterException as exc:
        raise ValueError("엑셀 출력 경로와 파일 사용 상태를 확인하세요.") from exc


def _sheet(book, title, heading, notice, headers, widths):
    s = book.add_worksheet(title)
    s.set_landscape()
    s.set_paper(9)
    s.set_default_row(22)
    s.set_row(0, 31)
    s.set_row(1, 32)
    s.set_row(2, 28)
    s.fit_to_pages(1, 0)
    s.set_margins(.28, .28, .45, .45)
    s.repeat_rows(0, 2)
    s.freeze_panes(3, 1)
    s.hide_gridlines(2)
    s.set_footer("&LKPG    검토용&C&P / &N&R기준 미검토")
    for j, w in enumerate(widths):
        s.set_column(j, j, w)
    def style(bg, fg, size):
        return book.add_format(dict(font_name="맑은 고딕", bold=True, font_size=size, valign="vcenter",
                                    text_wrap=True, bg_color=bg, font_color=fg, indent=1))
    s.merge_range(0, 0, 0, len(headers)-1, heading, style("#16364A", "#FFFFFF", 14))
    s.merge_range(1, 0, 1, len(headers)-1, notice, style("#E4F4F0", "#0C5D59", 10))
    s.write_row(2, 0, headers, style("#107069", "#FFFFFF", 10))
    return s


def _format(book, color, bg="#FFFFFF", digits=3):
    return book.add_format(dict(font_name="맑은 고딕", font_color=color, bg_color=bg, valign="vcenter",
                                font_size=10, bottom=1, bottom_color="#CFDFE3", align="center",
                                num_format="#,##0"+("."+"0"*digits if digits else ""), text_wrap=True))


def _difference(a, b):
    return b-a if a is not None and b is not None else None


def _amount(row, key, unit):
    return row["ledger"][unit][key] if row else None


def _total(book):
    rows = book["stations"]
    total = {k:fsum(r["ledger"]["volume_m3"][k] for r in rows) for k in ITEMS}
    total.update(cut=book["cut_m3"], fill=book["fill_m3"], balance=rows[-1]["cumulative_m3"])
    return total


def change_book(path, before, current, old, new):
    """검은색 당초와 적색 변경을 나란히 둔다. 구간 경계가 다르면 차를 비운다."""
    order = {"before":0, "single":1, "after":2}
    def position(key):
        row, _ = new.get(key) or old[key]
        return row["station_m"], order[key[1]]
    keys = sorted(old.keys() | new.keys(), key=position)
    left, right = _total(before), _total(current)
    with workbook(path) as book:
        old_fmt, new_fmt = _format(book, "#000000"), _format(book, "#BC2533", "#FFF4F2")
        normal, delta = _format(book, "#193849"), _format(book, "#006962", "#EAF6F3")
        formats = [normal, old_fmt, new_fmt, delta]
        title = f"{current['alignment_id']}    당초 {before['revision']}    /    변경 {current['revision']}"
        s = _sheet(book, "증감 집계", "설계변경 토공량    ·    "+title,
                   "당초는 흑색, 변경은 적색입니다. 증감은 변경에서 당초를 뺀 값입니다. 면적은 각 공종 시트에서 확인하세요.",
                   ("공종","당초 ㎥","변경 ㎥","증감 ㎥","집계 기준"), (21,20,20,20,39))
        names = dict(ITEMS, cut="절토", fill="성토", balance="환산 누계")
        for i, (k, name) in enumerate(names.items(), 3):
            a, b = left[k], right[k]
            for j, value in enumerate((name, a, b, _difference(a,b))):
                s.write(i, j, "미검토" if value is None else value, formats[j])
            s.write(i, 4, "각 판의 종점" if k == "balance" else "각 판의 전 구간 합계", normal)
        s.write(12, 0, "발행 시 확인", normal)
        s.merge_range(12, 1, 12, 4, f"당초 {len(before['issues'])}건   /   변경 {len(current['issues'])}건    ·    각 판의 검토 사항을 확인하세요.", normal)
        for k, name in ITEMS.items():
            sheet = _sheet(book, name, name+"    /    "+title,
                           "앞 구간 물량은 종점에 표시합니다. 위치나 구간 시작점이 다르면 해당 증감을 비웁니다. * 표시는 수동 면적입니다.",
                           ("측점","구분","당초 ㎡","변경 ㎡","증감 ㎡","당초 ㎥","변경 ㎥","증감 ㎥","변경판 사유"),
                           (21,17,14,14,14,15,15,15,30))
            for n, key in enumerate(keys, 3):
                a = old[key][0] if key in old else None
                b = new[key][0] if key in new else None
                matched = b.get("previous") if b and a else None
                joint = matched and matched["cut_m3"] is not None
                tag = ("추가" if not a else "삭제" if not b else "위치 변경" if not matched
                       else "구간 변경" if not joint and (a["length_m"] or b["length_m"]) else "")
                sheet.write(n, 0, (b or a)["sheet_label"], normal)
                flags = ["당초*" if a and k in a["ledger"]["manual_m2"] else "",
                         "변경*" if b and k in b["ledger"]["manual_m2"] else ""]
                sheet.write(n, 1, " ".join(filter(None, [tag, *flags])), normal)
                for col, field, compare in ((2, "area_m2", matched), (5, "volume_m3", joint)):
                    x, y = _amount(a,k,field), _amount(b,k,field)
                    sheet.write(n, col, x, old_fmt)
                    sheet.write(n, col+1, y, new_fmt)
                    sheet.write(n, col+2, _difference(x,y) if compare else None, delta)
                if b:
                    note = b["ledger"]["note"]
                    if len(note) > 13:
                        sheet.set_row(n, 18*((len(note)+12)//13))
                    sheet.write(n, 8, note, normal)
            sheet.autofilter(2, 0, len(keys)+2, 8)
        s = _sheet(book, "누계 비교", "환산 누계    /    "+title,
                   "같은 측선까지의 누계를 비교합니다. 미검토는 환산값 없음, 빈칸은 대응 측선 없음입니다.",
                   ("측점", "당초 ㎥", "변경 ㎥", "증감 ㎥", "변경판 횡단"), (27,21,21,21,35))
        for n, key in enumerate(keys, 3):
            a = old[key][0] if key in old else None
            b = new[key][0] if key in new else None
            s.write(n, 0, (b or a)["sheet_label"], normal)
            for j, row in enumerate((a,b), 1):
                if row:
                    v = row["cumulative_m3"]
                    s.write(n, j, "미검토" if v is None else v, formats[j])
            if b:
                s.write(n, 4, b["section_page"], normal)
                if b.get("previous"):
                    value = b["delta_cumulative_m3"]
                    s.write(n, 3, "미검토" if value is None else value, delta)


FORM = "KPG-mass-form/1"


def standard():
    return dict(format=FORM, title="토공량 계산서", digits=3,
                groups=[dict(label=name, items=[k]) for k, name in ITEMS.items()])


def validate(form):
    from designcore.road_mass import CUT
    from .design_road import _label
    if (not isinstance(form, dict) or form.keys() != {"format","title","digits","groups"}
            or form["format"] != FORM or type(form["digits"]) is not int or not 0 <= form["digits"] <= 6
            or not isinstance(form["groups"], list) or not 1 <= len(form["groups"]) <= len(ITEMS)):
        raise ValueError("서식 판본, 표시 자릿수(0~6)와 한 개 이상의 출력 항목을 확인하세요.")
    if len(_label(form["title"], "계산서 제목")) > 32:
        raise ValueError("계산서 제목은 32자 이내로 입력하세요.")
    used, names = set(), set()
    for group in form["groups"]:
        if not isinstance(group, dict) or group.keys() != {"label","items"}:
            raise ValueError("계산서 항목 이름과 공종을 확인하세요.")
        name = _label(group["label"], "항목 이름")
        if len(name) > 12 or name in names:
            raise ValueError("항목 이름은 중복 없이 12자 이내로 입력하세요.")
        names.add(name)
        keys = group["items"]
        if not isinstance(keys, list) or not keys or not all(isinstance(k,str) and k in ITEMS for k in keys):
            raise ValueError(f"{name}에 포함할 공종을 확인하세요.")
        if len(set(keys)) != len(keys) or used.intersection(keys):
            raise ValueError(f"{name}에 이미 선택한 공종이 있습니다.")
        if len({k in CUT for k in keys}) != 1:
            raise ValueError(f"{name}에 절토와 성토를 함께 합산할 수 없습니다.")
        used.update(keys)
    return form


def load_form(path):
    from .design_task import _file
    from designcore.project import parse_json
    with _file(path).open("rb") as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError("계산서 서식은 64 KiB 이하여야 합니다.")
    return validate(parse_json(raw.decode("utf-8-sig")))


def group_value(row, group, field):
    return fsum(row[field][key] for key in group["items"])


def summary(rows, form):
    return [(group["label"], " + ".join(ITEMS[k] for k in group["items"]),
             fsum(group_value(r, group, "volume_m3") for r in rows)) for group in validate(form)["groups"]]


def write_form(path, result, form, revision):
    from xlsxwriter.utility import xl_col_to_name
    from .mass_adjust import caption
    rows = result["sections"]
    totals = summary(rows, form)
    groups = form["groups"]
    selected = {k for group in groups for k in group["items"]}
    omitted = ", ".join(v for k,v in ITEMS.items() if k not in selected) or "없음"
    hint = ("시산 · 확인 필요" if result["issues"] else "검토용") + f"    /    제외 공종    {omitted}"
    with workbook(path) as book:
        base = _format(book, "#183447", digits=form["digits"])
        shade = _format(book, "#183447", "#F1F6F8", form["digits"])
        highlight = _format(book, "#904100", "#FFF1D9", form["digits"])
        total = _format(book, "#006962", "#EAF6F3", form["digits"])
        s = _sheet(book, "토공량 집계표", form["title"]+"   /   "+revision, hint,
                   ("출력 항목", "포함 공종", "구간 합계 ㎥", "수동 단면 수"), (25,42,25,19))
        for n in (11,12):
            s.set_row(n, 52)
        s.write(11,0,"노선",shade)
        s.merge_range(11,1,11,3,result["input"]["alignment_id"],base)
        s.write(12,0,"과업",shade)
        s.merge_range(12,1,12,3,result["input"]["name"],base)
        s.set_row(13, 38)
        s.merge_range(13,0,13,3,"표시 자릿수만 바꿉니다. 구간별 공제 후 체적의 합계이며 철거와 환산 누계는 원 토적표에서 확인하세요.",shade)
        s.set_row(14, 35)
        s.merge_range(14,0,14,3,f"계산 시 확인 사항 {len(result['issues'])}건    ·    설계기준 미검토    ·    색칠한 수량은 수동 면적 또는 그 영향 구간입니다.",highlight)
        heads = ["측점", "거리 m"]
        for name, _, _ in totals:
            heads.extend([name+" ㎡", name+" ㎥"])
        table = _sheet(book, "측점별 계산서", form["title"]+"    ·    "+revision,
                       hint+"    /    앞 구간량은 종점 행에 표시합니다. 공제와 환산 조건은 토적표를 참조하세요.",
                       heads, [23,13]+[18,18]*len(groups))
        table.set_row(2, 42)
        for i,row in enumerate(rows):
            style = shade if i%2 else base
            table.write_row(i+3, 0, (caption(row), row["length_m"]), style)
            for j, group in enumerate(groups):
                marked = any(row["manual_m2"].get(k) is not None for k in group["items"])
                prior = i and row["length_m"] and any(rows[i-1]["manual_m2"].get(k) is not None for k in group["items"])
                table.write(i+3, 2+2*j, group_value(row, group, "area_m2"), highlight if marked else style)
                table.write(i+3, 3+2*j, group_value(row, group, "volume_m3"), highlight if row["length_m"] and (marked or prior) else style)
        end = len(rows)+3
        table.write(end, 0, "합계", total)
        table.autofilter(2,0,end-1,len(heads)-1)
        for j,(name, items, number) in enumerate(totals):
            col = xl_col_to_name(3+2*j)
            table.write_formula(end, 3+2*j, f"=SUM({col}4:{col}{end})", total, number)
            s.write_row(j+3, 0, (name, items), base)
            s.write_formula(j+3, 2, f"='측점별 계산서'!{col}{end+1}", total, number)
            manual = sum(any(r["manual_m2"].get(k) is not None for k in groups[j]["items"]) for r in rows)
            s.write_string(j+3, 3, str(manual), shade)


def publish(view, form, *, template_only=False):
    from .design_task import _publish, _save
    from .road_link import outside
    validate(form)
    view.verify_source()
    output = view.saved_folder.parent
    outside(output, view.saved_folder, view.edition.path.parent if view.edition else None)
    def build(folder):
        _save(folder/"mass-form.json", form)
        if not template_only:
            write_form(folder/"quantities.xlsx", view.record, form, view.saved_report["revision"])
        view.verify_source()
    return _publish(output, "road-form", build)[0]
