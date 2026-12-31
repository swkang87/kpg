"""관보 표준 토적표. 계산 명세를 받아 원본값과 검산 가능한 Excel 수식을 함께 쓴다."""

from importlib.resources import files
from itertools import groupby
import json
from math import ceil, fsum
from unicodedata import east_asian_width

from xlsxwriter import Workbook
from xlsxwriter.utility import xl_col_to_name

from designcore.ledger import MEASURES
from .design_workbook import _FACE, _text

_SOURCE = {v: k for k, v in MEASURES.items()}
_MATERIAL = {"soil": "토사", "ripping": "리핑암", "blasting": "발파암"}
_DEFAULT = ("cut_m3", "fill_m3", "excavation_m3", "backfill_m3", "clearing_m2")
_CLASS = ("soil_m3", "ripping_m3", "blasting_m3", "subgrade_m3", "embankment_m3")
_TRENCH = ("excavation_m3", "excavation_soil_m3", "excavation_ripping_m3",
           "excavation_blasting_m3", "backfill_m3", "sand_m3")
_STRIP = ("removal_m3", "topsoil_m3", "clearing_m2")
_STATUS = {"added": "추가", "removed": "삭제", "changed": "변경", "affected": "영향", "unchanged": "유지"}
_UNIT = "㎥"


def _width(s):
    return sum(2 if east_asian_width(c) in "FW" else 1 for c in str(s))


def _unit(key):
    return "㎡" if key.endswith("_m2") else _UNIT


def _qty(policy, expression):
    op = {"round": "ROUND", "truncate": "TRUNC", "none": None}[policy["rounding"]]
    return f"{op}({expression},{policy['digits']})" if op else expression


def _sum(policy, ref):
    digits = policy.get("total_digits")
    return ref if digits is None else f"ROUND({ref},{digits})"


def _label(policy):
    text = {"round": "반올림", "truncate": "절사", "none": "원정밀도"}[policy["rounding"]]
    if policy["rounding"] != "none":
        text = f"소수 {policy['digits']}자리 "+text
    total = policy.get("total_digits")
    return "구간 "+text+"   /   합계 "+("원정밀도" if total is None else f"소수 {total}자리 반올림")


class _Ledger:
    def __init__(self, book, report):
        self.book = book
        self.r = report
        self.p = report["project"]
        self.policy = self.p["policy"]
        self.rows, self.totals = report["rows"], report["totals"]
        self.theme = t = json.loads(files("designcore").joinpath("resources/ledger.json").read_bytes())
        self.labels = t["labels"]
        self.refs = {}
        self.widths = {}
        self.section_count = sum(s["distance_m"] is not None for s in self.rows)
        self.length = fsum(s["distance_m"] or 0 for s in self.rows)
        self.span = fsum(group[-1]["station_m"]-group[0]["station_m"]
                         for _, rows in groupby(self.rows, lambda s: s["alignment_id"]) for group in [list(rows)])
        self.routes = len({s["alignment_id"] for s in self.rows})
        self.f = {}

        def style(key, bg="white", fg="ink", align="center", size=10, bold=False, **kw):
            self.f[key] = book.add_format(dict(font_name=t["font"], font_size=size, font_color=t.get(fg, fg),
                bg_color=t.get(bg, bg), align=align, valign="vcenter", bold=bold, bottom=1, bottom_color=t["edge"],
                **kw))

        style("title", "ink", "white", "left", 15, True, indent=1, text_wrap=True)
        style("tag", "teal", "white", size=10, bold=True, text_wrap=True)
        style("hold", "review", "cut", size=10, bold=True, text_wrap=True)
        style("sub", "paper", "muted", "left", 9, indent=1, text_wrap=True)
        style("note", "paper", "muted", "left", 9, text_wrap=True)
        style("alert", "review", "cut", "left", 9, text_wrap=True)
        style("text", align="left", text_wrap=True)
        style("label", "paper", "ink", "left", 10, True, text_wrap=True)
        style("id", "paper", size=9, bold=True, text_wrap=True)
        style("mid", size=9, text_wrap=True)
        style("unit", "#E5EFF0", "muted", size=9, bold=True)
        style("block", "ink", "white", "left", 11, True, indent=1)
        style("check", "#E3F3EF", "teal", size=9, bold=True)
        style("blank", "review", "cut", size=9, bold=True)
        style("missing", "paper", "muted")
        style("sum", "#D3EAE7", "ink", bold=True)
        for name in ("teal", "cut", "fill", "muted"):
            style(name, name, "white", size=10, bold=True, text_wrap=True)
        for key, bg, fg in (("val", "white", "ink"), ("data", "#F2F7FB", "fill"),
                            ("total", "#D3EAE7", "ink"), ("delta", "paper", "teal")):
            for d in range(7):
                code = "#,##0"+("."+"0"*d if d else "")
                style(key+str(d), bg, fg, "right", 10, key in ("total", "delta"),
                      num_format=code+";[Red]-"+code+";"+code, shrink=True)
        style("small", "white", "ink", "right", num_format="0.0000E+00", shrink=True)
        self.precision = max(2, self.policy["digits"])
        self.show_digits = self.policy.get("total_digits")
        if self.show_digits is None:
            self.show_digits = self.precision
        self.summary = self.sheet("총괄표", [25, 9, 16, 16, 17, 17, 36], "공종별 수량 총괄",
                                  "구간합과 합계 반올림 결과를 구별합니다. 세부 공종은 본체 수량에 다시 더하지 않습니다.")

    def sheet(self, name, widths, title, note, *, freeze=3, fixed=1, color="teal"):
        s = self.book.add_worksheet(name)
        self.widths[s] = widths
        s.hide_gridlines(2)
        s.set_landscape()
        s.set_paper(9)
        s.fit_to_pages(1, 0)
        s.center_horizontally()
        s.set_margins(.24, .24, .28, .4)
        s.repeat_rows(0, freeze-1)
        s.freeze_panes(freeze, fixed)
        s.set_tab_color(self.theme[color])
        s.set_footer("&L관보   /   "+self.theme["name"]+" "+self.theme["edition"]+"     ·     &A&R&P    /    &N", {"margin": .16})
        for c, width in enumerate(widths):
            s.set_column(c, c, width)
        s.set_row(0, 31)
        end = len(widths)-1
        tag = end if widths[-1]>=20 else end-1
        # 외부 입력은 모든 셀에서 명시적으로 문자로 기록한다.
        def heading(field):
            text = " ".join(self.p[field].split())
            return text if len(text) <= 90 else text[:87] + "..."
        self.merge(s, 0, 0, tag-1, f"{title}     /     {heading('name')}", "title")
        review = self.r["status"] == "review"
        self.merge(s, 0, tag, end, self.p["revision"]+("   검토 필요" if review else "   산출"), "hold" if review else "tag")
        line = ("도로" if self.p["kind"]=="road" else "단지")+"   ·   "+heading("project_id")+"     |     "+note
        from .terrain_link import UNVERIFIED
        if UNVERIFIED in self.p.get("source_issues", ()):
            line = UNVERIFIED + "   |   " + line
        if flagged := sum(bool(r.get("ground_note")) for r in self.rows):
            line = f"지반 확인 {flagged}단면 (비고와 검산표)   |   " + line
        if any(r.get("interval_hold") for r in self.rows):
            line = "부분 산정 · 전체 수량 아님   |   " + line
        self.merge(s, 1, 0, end, line, "sub")
        s.set_row(1, max(24, 15*ceil(_width(line)/(sum(widths)*.86))))
        s.set_row(0, max(31, 21*ceil(_width(title+heading("name")+"     /     ")/(sum(widths[:tag])*.63)),
                         16*ceil((_width(self.p["revision"])+14)/sum(widths[tag:]))))
        return s

    def merge(self, s, r, c, end, label, style, bottom=None):
        if end>c or bottom is not None:
            s.merge_range(r, c, bottom or r, end, "", self.f[style])
        _text(s, r, c, str(label), self.f[style])

    def row(self, s, r, values, style="mid"):
        if r >= 1_048_576:
            raise ValueError("토적표가 엑셀 행 한도를 넘습니다. 노선을 분리하세요")
        lines = 1
        for i, (cell, width) in enumerate(zip(values, self.widths[s], strict=True)):
            value, key = cell if isinstance(cell, tuple) else (cell, style)
            if value is None:
                s.write_blank(r, i, None, self.f[key])
                continue
            if isinstance(value, (float, int)):
                self.num(s, r, i, value)
            else:
                _text(s, r, i, str(value), self.f[key])
                lines = max(lines, sum(max(1, ceil(_width(part)/max(1, width-1))) for part in str(value).splitlines()))
        s.set_row(r, min(405, max(21, 14*lines+4)))

    def num(self, s, r, c, value, formula=None, *, style="val", digits=None):
        if value is None:
            s.write_blank(r, c, None, self.f["blank"])
            return
        d = self.precision if digits is None else digits
        fmt = self.f["small" if value and abs(value)<.5*10**-d else style+str(d)]
        if formula:
            s.write_formula(r, c, "="+formula, fmt, value)
        else:
            s.write_number(r, c, value, fmt)

    def section(self, s, r, title, style="block"):
        self.merge(s, r, 0, len(self.widths[s])-1, title, style)
        s.set_row(r, max(22, 16*ceil(_width(title)/(sum(self.widths[s])*.85))))

    def pairs(self, name, keys, note, color="teal"):
        # 한 장에 5개 공종. 비적용 공종은 다른 열로 중복 계상하지 않는다.
        keys = [k for k in keys if k in self.totals]
        count = max(1, len(keys))
        widths = list(self.theme["pair_widths"][:3+2*count])+[13]
        widths = [w*139/sum(widths) for w in widths]
        s = self.sheet(name, widths, name, note, freeze=4, fixed=3, color=color)
        last = len(widths)-1
        for col, label in enumerate(("측점", "누가거리\n(m)", "거리\n(m)")):
            self.merge(s, 2, col, col, label, "muted", 3)
        self.merge(s, 2, last, last, "비고", "muted", 3)
        s.set_row(2, 23)
        s.set_row(3, 20)
        if not keys:
            self.merge(s, 2, 3, last-1, "적용 공종 없음", "muted", 3)
            self.section(s, 4, "이 판에는 해당 단면 수량이 없습니다. 미적용과 공제량 0을 구분합니다.", "sub")
            return
        refs = {}
        for j, key in enumerate(keys):
            c = 3+2*j
            band = ("cut" if key in _CLASS[:3] or key in ("cut_m3","removal_m3") else "fill"
                    if key in ("fill_m3","backfill_m3",*_CLASS[3:]) else "teal")
            self.merge(s, 2, c, c+1, self.labels[key], band)
            for col, title in enumerate(("폭 (m)", "면적 (㎡)") if key=="clearing_m2"
                                       else ("단면 (㎡)", "수량 (㎥)"), c):
                _text(s, 3, col, title, self.f["unit"])
            refs[key] = (xl_col_to_name(c), xl_col_to_name(c+1))
        for i, data in enumerate(self.rows, 4):
            n = i+1
            first = data["distance_m"] is None
            station = data["station_id"]
            if self.routes > 1:
                station = data["alignment_id"]+" / "+station
            s.set_row(i, min(405, max(18, 14*ceil(_width(station)/(widths[0]-1))+4)))
            _text(s, i, 0, station, self.f["id"])
            self.num(s, i, 1, data["station_m"], digits=3)
            if first:
                s.write_blank(i, 2, None, self.f["missing"])
            else:
                self.num(s, i, 2, data["distance_m"], digits=3)
            for j, (key,(a,b)) in enumerate(refs.items()):
                c = 3+2*j
                field = _SOURCE[key]
                addr = self.refs.get(key)
                link = f"'{addr[0]}'!{addr[1]}{n}" if addr else None
                self.num(s, i, c, data[field], f'IF(ISNUMBER({link}),{link},"")' if link else None,
                         style="val" if link else "data", digits=max(3,self.precision))
                if first:
                    s.write_blank(i, c+1, None, self.f["missing"])
                    continue
                if data.get("interval_hold"):
                    # 양 끝 단면이 있어도 엑셀이 다시 계산해 빠진 구간을 채우지 못하게 문자로 남긴다.
                    _text(s, i, c+1, "빠짐", self.f["hold"])
                    continue
                expr = _qty(self.policy, f"({a}{n-1}+{a}{n})*C{n}/2")
                guarded = f'IF(COUNT({a}{n-1}:{a}{n},C{n})=3,{expr},"")'
                self.num(s, i, c+1, data["amounts"][key], guarded)
            tag = _FACE[data["face"]] if data["face"]!="single" else "시점" if first else ""
            if any(data[_SOURCE[k]] is None for k in keys):
                tag = (tag+" 미확인").strip()
            hold = "미확인" in tag
            for flag in ("앞 구간 빠짐" if data.get("interval_hold") else "", data.get("ground_note", "")):
                if flag:
                    tag, hold = (tag+"\n"+flag).strip(), True
            _text(s, i, last, tag, self.f["hold" if hold else "unit" if tag else "mid"])
            if data.get("interval_hold") or data.get("ground_note"):
                lines = sum(ceil(_width(part)/max(1, widths[last]-1)) for part in tag.splitlines())
                s.set_row(i, min(405, max(21, 14*lines+4)))
        end = 4+len(self.rows)
        for r, label in ((end, "구간 합계"), (end+1, "표기 합계")):
            s.set_row(r, 22)
            self.merge(s, r, 0, 1, label, "sum")
            self.num(s, r, 2, self.length, f'SUM(C5:C{end})', style="total", digits=3)
            _text(s, r, last, "원량" if r==end else "적용값", self.f["sum"])
            for j,(key,(a,b)) in enumerate(refs.items()):
                c = 3+2*j
                s.merge_range(r, c, r, c+1, "", self.f["sum"])
                value = self.totals[key] if r==end else self.r["display_totals"][key]
                if value is None:
                    _text(s, r, c, "미산정", self.f["hold"])
                else:
                    expr = (f'IF(COUNT({b}5:{b}{end})={self.section_count},SUM({b}5:{b}{end}),"")'
                            if r==end else f'IF(ISNUMBER({a}{r}),{_sum(self.policy,a+str(r))},"")')
                    self.num(s, r, c, value, expr, style="total",
                             digits=self.precision if r==end else self.show_digits)
                self.refs.setdefault(key, (name, a, b))
        self.section(s, end+2, "파란 숫자는 단면 입력값입니다. 회색은 시점, 살구색 공란은 미확인입니다. 수량은 직전 행에서 해당 측점까지의 구간값입니다.", "sub")
        if len(self.rows)>20:
            s.set_h_pagebreaks(list(range(24, end, 20)))

    def ref(self, key, display=False):
        name, col, _ = self.refs[key]
        return f"'{name}'!{col}{5+len(self.rows)+int(display)}"

    def totals_page(self):
        s = self.summary
        old = self.r["changes"]
        self.row(s, 2, ["공종", "단위", "구간합", "표기 합계", "이전 구간합", "증감", "산출 근거"], "teal")
        i = 3
        for key in self.labels:
            if key not in self.totals:
                continue
            value = self.totals[key]
            display = self.r["display_totals"][key]
            title = self.labels[key]
            if key=="net_m3":
                raw = "C4-C5"
                rounded = "D4-D5"
                note = "흙깎기 − 흙쌓기"
            else:
                raw, rounded = self.ref(key), self.ref(key, True)
                note = self.refs[key][0]
                if key=="removal_m3":
                    note = "폐기물 별도 계상"
                if key=="backfill_m3":
                    note = "입력 단면 기준 · 공제 별도"
            self.row(s, i, [(title, "label"), _unit(key), None, None, None, None,
                            (note if value is not None else "미산정 · 검산표 확인", "note" if value is not None else "alert")])
            if value is None:
                _text(s, i, 2, "미산정", self.f["hold"])
                _text(s, i, 3, "미산정", self.f["hold"])
            else:
                for col, ref, amount in ((2, raw, value), (3, rounded, display)):
                    ok = f"COUNT({ref[0]}4:{ref[0]}5)=2" if key=="net_m3" else f"ISNUMBER({ref})"
                    self.num(s, i, col, amount, f'IF({ok},{ref},"")', style="total" if col==3 else "val",
                             digits=self.show_digits if col==3 else self.precision)
            if old:
                before, delta = old["before_totals"].get(key),old["totals"].get(key)
                self.num(s, i, 4, before, digits=max(self.precision,3))
                self.num(s, i, 5, delta, f'IF(COUNT(C{i+1},E{i+1})=2,C{i+1}-E{i+1},"")', style="delta",digits=max(self.precision,3))
            i += 1
        if "backfill_m3" in self.totals:
            net = self.r["backfill_m3"]
            self.row(s,i,[("공제 후 되메우기","label"),"㎥",None,None,None,None,
                          ("관로 공제" if net is not None else "공제 근거 확인","note" if net is not None else "alert")])
            if net is not None:
                self.num(s,i,2,net,'IF(ISNUMBER(\'관로 공제\'!F4),\'관로 공제\'!F4,"")', digits=4)
                self.num(s,i,3,net,f'IF(ISNUMBER(C{i+1}),C{i+1},"")', style="total",digits=4)
                if old:
                    item = next(x for x in old["settlement"] if x["key"]=="backfill_m3")
                    self.num(s,i,4,item["before"],digits=4)
                    self.num(s,i,5,item["delta"],digits=4,style="delta")
            else:
                _text(s,i,3,"미산정",self.f["hold"])
            i += 1
        self.section(s, i, _label(self.policy)+"   /   공제 후 물량은 별도 원량     ·     "+("증감 = 현재 − 이전" if old else "최초판으로 이전 수량과 증감은 공란입니다."),"sub")
        held = fsum(r["distance_m"] for r in self.rows if r.get("interval_hold"))
        reach = f"산정 거리 {self.length-held:,.3f} m"
        if held:
            reach += f" (전체 {self.length:,.3f} m 중 {held:,.3f} m 빠짐)"
        self.section(s, i+1, f"노선·블록 {self.routes}개     /     단면 {len(self.rows)}개     /     {reach}     /     검토 사항 {len(self.r['issues'])}건     ·     검산표에서 계산 근거를 확인하세요.")

    def flow(self):
        s = self.sheet("토공유동표", [16,12,12,12,14,14,14,14,14,14], "재료별 토공유동표",
                       "단위 ㎥   ·   폐아스콘 제외 후 본체와 터파기의 중복량을 한 번만 뺍니다. 재료 간 상계는 하지 않습니다.")
        data = self.r["balance"]
        self.row(s, 2, ["재료", "본체 절토", "터파기", "중첩", "발생량", "재사용 가능", "C", "L", "되메우기\n다짐", "기타 성토\n다짐"], "teal")
        if not data:
            self.section(s, 3, "미검토    /    재료 분류·철거 후 지반·중복량·공제 후 배분을 확인하세요. 토공 수급을 산정하지 않았습니다.", "alert")
            return
        kinds = data["materials"]
        end = len(kinds)+3
        for j, m in enumerate(kinds, 3):
            n = j+1
            s.set_row(j,21)
            _text(s,j,0,_MATERIAL[m["material_class"]],self.f["label"])
            for c,key in enumerate(("cut_m3","excavation_m3","overlap_m3","generated_bank_m3","reusable_bank_m3",
                                    "C","L","backfill_m3","other_fill_m3"),1):
                ref = None
                if c in (1,2):
                    total_key = ("" if c==1 else "excavation_")+m["material_class"]+"_m3"
                    if total_key in self.refs:
                        target = self.ref(total_key)
                        ref = f'IF(ISNUMBER({target}),{target},"")'
                if c==4:
                    ref = f'IF(COUNT(B{n}:D{n})=3,B{n}+C{n}-D{n},"")'
                self.num(s,j,c,m[key],ref,style="data" if ref is None else "val",digits=4 if key in ("C","L") else 3)
        def total(first,fields):
            i = first+len(kinds)
            s.set_row(i,22)
            _text(s,i,0,"합계",self.f["sum"])
            for c,field in enumerate(fields,1):
                if field is None:
                    continue
                letter = xl_col_to_name(c)
                ref = f"{letter}{first+1}:{letter}{i}"
                self.num(s,i,c,data["totals"][field],f'IF(COUNT({ref})={len(kinds)},SUM({ref}),"")',style="total",digits=3)
        total(3,["cut_m3","excavation_m3","overlap_m3","generated_bank_m3","reusable_bank_m3",None,None,"backfill_m3","other_fill_m3"])
        self.section(s,end+2,"토공 수급    /    자연상태와 운반 시 느슨한 상태를 구별합니다.")
        self.row(s,end+3,["재료","발생량\n자연","필요량\n자연","재사용\n자연","잉여\n자연","반입\n자연","잉여\n느슨한","반입\n느슨한","중첩 구분","정산 상태"],"teal")
        for j,m in enumerate(kinds):
            i = end+4+j
            n, a = i+1, 4+j
            s.set_row(i,21)
            _text(s,i,0,_MATERIAL[m["material_class"]],self.f["label"])
            for c,(field,test,expr) in enumerate((
                    ("generated_bank_m3",f"ISNUMBER(E{a})",f"E{a}"),
                    ("required_bank_m3",f"AND(COUNT(I{a}:J{a})=2,G{a}>0)",f"(I{a}+J{a})/G{a}"),
                    ("reuse_bank_m3",f"COUNT(C{n},F{a},B{n})=3",f"MIN(C{n},F{a})"),
                    ("surplus_bank_m3",f"COUNT(B{n},D{n})=2",f"B{n}-D{n}"),
                    ("import_bank_m3",f"COUNT(C{n},D{n})=2",f"C{n}-D{n}"),
                    ("surplus_loose_m3",f"AND(ISNUMBER(E{n}),H{a}>0)",f"E{n}*H{a}"),
                    ("import_loose_m3",f"AND(ISNUMBER(F{n}),H{a}>0)",f"F{n}*H{a}")),1):
                self.num(s,i,c,m[field],f'IF({test},{expr},"")',digits=3)
            label = {"partial":"일부 중첩", "included":"본체 포함","separate":"별도"}.get(m["overlap"],"미확인")
            _text(s,i,8,label,self.f["mid"])
            _text(s,i,9,m["status"],self.f["check" if m["status"]=="계산" else "hold"])
        fields = ["generated_bank_m3","required_bank_m3","reuse_bank_m3","surplus_bank_m3",
                  "import_bank_m3","surplus_loose_m3","import_loose_m3"]
        total(end+4,fields)
        self.section(s,end+5+len(kinds),"발생량 = 절토 + 터파기 − 중첩     /     필요량 = (되메우기 + 기타 성토) ÷ C     /     느슨한 체적 = 자연상태 체적 × L","sub")
        self.section(s,end+6+len(kinds),"재사용량은 사용 가능한 재료와 필요량 중 작은 값입니다. 잉여에는 재사용할 수 없는 물량이 포함됩니다.","sub")

    def pipes(self):
        s = self.sheet("관로 공제", [20,17,15,15,15,17,41], "되메우기 공제",
                       "단위 m, ㎥   ·   두 방식은 대안입니다. 선택한 방식의 수량만 공제합니다.")
        pipe = self.r["pipe"]
        self.row(s,2,["항목","공제 전","단면 공제","실연장 공제","적용 공제","공제 후","선택 근거"],"teal")
        spec = self.p.get("pipe") or {}
        clear = self.p.get("no_pipe_evidence")
        method = (pipe or {}).get("method")
        title = {"section":"단면 점유","length":"실연장"}.get(method,"공제 없음" if clear else "미선정")
        self.row(s,3,[(title,"label"),None,None,None,None,None,(spec.get("evidence") or clear or "공제 범위 미확인","note")])
        base = self.ref("backfill_m3")
        self.num(s,3,1,self.totals["backfill_m3"],f'IF(ISNUMBER({base}),{base},"")',digits=3)
        if pipe:
            for c,mode in ((2,"section"),(3,"length")):
                self.num(s,3,c,pipe[mode+"_deduction_m3"],digits=4)
            self.num(s,3,4,pipe["deduction_m3"],"C4" if method=="section" else "D4", digits=4)
        elif clear:
            self.num(s,3,4,0)
        self.num(s,3,5,self.r["backfill_m3"],'IF(COUNT(B4,E4)=2,B4-E4,"")',style="total",digits=4)
        if not pipe:
            self.section(s,5,clear or "검토 필요    /    원단면 수량의 공제 여부와 공제 대상을 먼저 확인하세요.","sub" if clear else "alert")
            return
        self.section(s,5,"관별 실연장과 별도 공제 명세    /    관 외경과 시종점, 제외 길이를 확인하세요.")
        self.row(s,6,["대상","종류","외경 (m)","실연장 (m)","제외 (m)","공제량 (㎥)","근거"],"teal")
        i = 7
        for obj in pipe["pipes"]+pipe["extras"]:
            label = {"foundation":"기초","sand":"모래","manhole":"맨홀","structure":"구조물","other":"기타"}.get(obj.get("kind"),"관체")
            self.row(s,i,[obj["id"],label,obj.get("outer_diameter_m"),obj.get("actual_length_m"),
                          obj.get("excluded_length_m"),None,(obj.get("source") or "미확인","note")])
            value = f"PI()*(C{i+1}/2)^2*(D{i+1}-E{i+1})" if "outer_diameter_m" in obj else None
            self.num(s,i,5,obj["deduction_m3"],value,digits=4)
            i += 1
        if i>7 and pipe["length_deduction_m3"] is not None:
            self.num(s,3,3,pipe["length_deduction_m3"],f'IF(COUNT(F8:F{i})={i-7},SUM(F8:F{i}),"")',digits=4)
        if pipe["sections"]:
            self.section(s,i,"단면 공제    /    되메우기 경계 안의 중첩을 한 번만 공제합니다.")
            self.row(s,i+1,["측점 (m)","구분","거리 (m)","공제 전 (㎡)","공제 (㎡)","구간 공제 (㎥)","단면 근거"],"teal")
            for j,r in enumerate(pipe["sections"],i+2):
                self.row(s,j,[r["station_m"],_FACE[r["face"]],r["distance_m"],r["gross_m2"],r["deduction_m2"],
                              r["deduction_m3"],(r.get("source") or "미확인","note")])

    def audit(self):
        s = self.sheet("검산표",[25,10,20,20,18,14,32],"산술 검산과 보류 사유",
                       "KPG 산출값과 Excel 수식을 대조합니다. 계산 일치는 원표의 적정성이나 측량 정확도를 보증하지 않습니다.")
        self.row(s,2,["검사 항목","단위","KPG 기준값","엑셀 계산","차이","판정","검산 기준"],"teal")
        end = len(self.rows)+4
        checks = [("산정 거리","m",self.span,f"SUM('토적표'!C5:C{end})","노선별 종점 − 시점 합")]
        for key in self.labels:
            if key not in self.totals or key=="net_m3":
                continue
            checks.append((self.labels[key],_unit(key),self.totals[key],
                           self.ref(key) if key in self.refs else None,"구간 수량 합계"))
        if self.r["backfill_m3"] is not None and "backfill_m3" in self.totals:
            checks.append(("공제 후 되메우기","㎥",self.r["backfill_m3"],"'관로 공제'!F4","관로 등 적용 공제 후"))
        for i,(title,unit,amount,ref,note) in enumerate(checks,3):
            n = i+1
            self.row(s,i,[(title,"label"),unit,None,None,None,None,(note,"note")])
            if amount is None:
                _text(s,i,5,"보류",self.f["hold"])
                continue
            self.num(s,i,2,amount,digits=5)
            self.num(s,i,3,amount if i!=3 else self.length,f'IF(ISNUMBER({ref}),{ref},"")',digits=5)
            diff = self.length-amount if i==3 else 0.
            self.num(s,i,4,diff,f'IF(COUNT(C{n}:D{n})=2,D{n}-C{n},"")',digits=5)
            s.write_formula(i,5,f'=IF(ISNUMBER(E{n}),IF(ABS(E{n})<0.000001,"일치","확인"),"보류")',
                            self.f["check"],"일치" if abs(diff)<.000001 else "확인")
        i = len(checks)+3
        s.conditional_format(3,5,i-1,5,{"type":"cell","criteria":"!=","value":'"일치"',"format":self.f["hold"]})
        self.section(s,i,"검토 기록    /    단위별 차이 절댓값 0.000001 미만은 산술 일치로 표시합니다. 과업 허용오차와 구별하세요.")
        for i,note in enumerate(self.r["issues"],i+1):
            for key,source in _SOURCE.items():
                note = note.replace(source,self.labels[key]).replace(key,self.labels[key])
            note = note.replace("/single "," / 일반 ").replace("/before "," / 직전 ").replace("/after "," / 직후 ")
            self.section(s,i,note,"alert")
        if not self.r["issues"]:
            self.section(s,i+1,"입력 단계의 보류 사항이 없습니다. 내용을 수정할 때는 project.json을 새 판으로 저장한 뒤 다시 계산하세요.","sub")

    def settings(self):
        s = self.sheet("설계조건",[21,22,94],"산정 기준과 판본","적용 기준, 과업지시와 환산 근거를 발행 당시 상태로 보존합니다.")
        self.row(s,2,["분류","항목","값 또는 근거"],"teal")
        p, q = self.p, self.policy
        entries = [("서식","관보 기본 양식",self.theme["name"]+" "+self.theme["edition"]),
                   ("과업","판번호",p["revision"]),("과업","변경 사유",p.get("change_note") or "해당 없음"),
                   ("좌표","평면",p["horizontal_crs"]),("좌표","표고",p["vertical_datum"]),
                   ("기준","적용 기준",q.get("standard")),("기준","판본",q.get("edition")),
                   ("기준","과업 조건",q.get("contract")),("기준","검토자",q.get("reviewer")),
                   ("수량","계산 방식","양단면평균법     /     "+_label(q)),
                   ("수량","기존 포장","철거 후 지반 사용 · 아스콘 별도 계상" if q["ground_state"]=="post_demo" else None),
                   ("수량","메모",q.get("note") or "해당 없음"),
                   ("기록","KPG 버전",self.r["version"]),("기록","입력 SHA-256",self.r["input_sha256"]),
                   ("기록","이전 결과 SHA-256",self.r["previous_sha256"] or "해당 없음"),
                   ("기록","결과 내용 지문",self.r["result_sha256"])]
        for field, title in (("name", "과업명"), ("project_id", "과업 ID")):
            if len(p[field]) > 90 or not p[field].isprintable():
                entries.append(("과업", title, p[field]))
        for i,(group,label,value) in enumerate(entries,3):
            self.row(s,i,[(group,"id"),label,(value or "미검토","text" if value else "alert")])
        s = self.sheet("측점 근거",[18,16,10,14,14,14,14,43],"측점별 설계 근거",
                       "횡단 경계의 직전·직후 단면을 각각 보존합니다. 표고 공란은 입력 미제공입니다.", fixed=3)
        self.row(s,2,["노선·블록","측점","구분","누가 (m)","거리 (m)","지반고 (m)","계획고 (m)","자료 근거"],"teal")
        for i,m in enumerate(self.rows,3):
            self.row(s,i,[m["alignment_id"],m["station_id"],_FACE[m["face"]],None,None,None,None,(m["source"],"note")])
            for col,key in enumerate(("station_m","distance_m","ground_z_m","design_z_m"),3):
                if m.get(key) is not None:
                    self.num(s,i,col,m[key],digits=3)

    def changes(self, change):
        s = self.sheet("변경 비교",[22,13,14,15,15,15,45],"설계 변경 비교",
                       f'{change["before_revision"]} → {self.p["revision"]}    /    증감은 현재 수량에서 이전 수량을 뺀 값입니다.')
        self.row(s,2,["공종","단위","구분","이전","현재","증감","비교 기준"],"teal")
        i = 3
        def pair(name,unit,before,after,delta,note,category):
            nonlocal i
            self.row(s,i,[(name,"label"),unit,category,None,None,None,(note,"note")])
            self.num(s,i,3,before,digits=3)
            self.num(s,i,4,after,digits=3)
            self.num(s,i,5,delta,f'IF(COUNT(D{i+1}:E{i+1})=2,E{i+1}-D{i+1},"")',style="delta",digits=3)
            i += 1
        for key,delta in change["totals"].items():
            pair(self.labels[key],_unit(key),change["before_totals"].get(key),self.totals.get(key),delta,
                 "구간합 기준" if delta is not None else "비교 범위 또는 미산정 확인","토적표")
        for r in change["settlement"]:
            pair(r["label"],"㎥",r["before"],r["after"],r["delta"],"공제·환산 기준 확인","수급")
        for note in [self.p.get("change_note"),*change["reasons"],*change["issues"]]:
            if note:
                self.section(s,i,note,"sub")
                i += 1
        self.section(s,i,"재검토할 단면 및 영향 구간    /    해당 측점으로 들어오는 구간의 물량입니다.")
        self.row(s,i+1,["노선·측점","구분","상태","절토 Δ (㎥)","성토 Δ (㎥)","누가 (m)","변경 항목"],"teal")
        i += 2
        for r in change["rows"]:
            if not r["stale"]:
                continue
            self.row(s,i,[r["alignment_id"]+" / "+r["station_id"],_FACE[r["face"]],(_STATUS[r["status"]],"hold"),
                          r["delta"].get("cut_m3"),r["delta"].get("fill_m3"),r["station_m"],(", ".join(r["reasons"]),"text")])
            i += 1

    def render(self):
        # 전 구간 결측이어도 해당 공종을 다른 공종으로 대체하지 않는다.
        keys = [key for key in _DEFAULT if key in self.totals]
        self.pairs("토적표",keys,_label(self.policy)+"   ·   벌개제근은 폭과 거리로 면적을 산정합니다.")
        if any(k in self.totals for k in _CLASS):
            self.pairs("재료별 토적표",_CLASS,"절토의 재료 구분과 성토의 노상·노체를 구별합니다. 공종을 중복 합산하지 마세요.","cut")
        # 재료별 터파기 3종과 되메우기·모래가 모두 있으면 중복되는 총 터파기는 본표에만 둔다.
        trench = _TRENCH[1:] if all(key in self.totals for key in _TRENCH) else _TRENCH
        self.pairs("터파기 및 되메우기", trench,
                   "되메우기는 입력 단면 기준입니다. 관로 공제 시트에서 적용 수량과 근거를 확인하세요.", "fill")
        if "backfill_m3" in self.totals:
            self.pipes()
        self.flow()
        self.pairs("철거 수량표",_STRIP,"기존 포장은 폐기물로 별도 계상합니다. 철거 후 지반의 토공량에서 다시 빼지 않습니다.","cut")
        self.totals_page()
        self.audit()
        self.settings()
        if self.r["changes"]:
            self.changes(self.r["changes"])


def write(path, report):
    opts = {"strings_to_formulas": False, "strings_to_urls": False}
    with path.open("xb") as stream, Workbook(stream, opts) as book:
        _Ledger(book, report).render()
        if "site_review" in report:
            from .site_review_book import append
            append(book, report["site_review"])
