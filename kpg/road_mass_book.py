"""공종 계산이 확정한 숫자를 검산용 수식과 함께 출력한다. 수동 변경은 설계판에 저장한다."""
from xlsxwriter import Workbook

from designcore.road_materials import ITEMS
from designcore.road_mass import CUT

_FACES = {"single": "일반", "before": "직전", "after": "직후"}


def write(path, result, drawings=None):
    rows, data = result["sections"], result["input"]
    total, = result["summaries"]
    policy = data["policy"]
    state = "시산 · 확인 필요" if result["issues"] else "검토용"
    with Workbook(str(path), {"strings_to_formulas": False, "strings_to_urls": False}) as book:
        def fmt(**opts):
            return book.add_format(dict(font_name="맑은 고딕", font_size=10, valign="vcenter",
                                        bottom=1, bottom_color="#DDE7EA", font_color="#193446") | opts)

        title = fmt(font_size=15, bold=True, font_color="white", bg_color="#16364A", indent=1)
        sub = fmt(font_color="#07584E", bg_color="#E8F5F3", indent=1, text_wrap=True)
        head = fmt(font_color="white", bg_color="#12746F", align="center", bold=True, text_wrap=True)
        caption = fmt(bold=True, bg_color="#E6F0F5", text_wrap=True)
        note = fmt(text_wrap=True)
        warn = fmt(font_color="#8D4202", bg_color="#FFF1D6", text_wrap=True)
        num = "#,##0.000###;[Red]-#,##0.000###;0.000"
        values = [fmt(bg_color=c, num_format=num) for c in ("#FFFFFF", "#F1F7F9")]
        marked = fmt(bg_color="#FFF0CC", bold=True, num_format=num, font_color="#814000")

        def page(name, name2, help_text, headers, widths, freeze=2):
            s = book.add_worksheet(name)
            n = len(headers)
            s.hide_gridlines(2)
            s.set_paper(9)
            s.set_landscape()
            s.fit_to_pages(1, 0)
            s.repeat_rows(0, 2)
            s.set_margins(.25, .25, .45, .45)
            s.set_footer(f"&LKPG  /  {state}&C&P / &N&R기준 미검토")
            s.set_tab_color("#147B73" if name != "검토" else "#D18428")
            s.freeze_panes(3, freeze)
            s.set_default_row(22)
            for i, size in enumerate(widths):
                s.set_column(i, i, size)
            s.set_row(0, 34)
            s.merge_range(0, 0, 0, n-1, f"{name2}     /     {state}     ·     {data['name']}", title)
            s.set_row(1, 33)
            s.merge_range(1, 0, 1, n-1, help_text, sub)
            s.set_row(2, 36)
            s.write_row(2, 0, headers, head)
            return s

        summary = page("요약", "01    공종별 토량", "도로 기준 미검토    /    "+result["review_notice"],
                       ["공종", "공제 후 원수량\n㎥", "환산계수", "환산 수량\n㎥", "유용\n환산 ㎥",
                        "구외 반출\n환산 ㎥", "흐트러짐 L", "유용 운반\n느슨한 ㎥", "반출 운반\n느슨한 ㎥"],
                       [18, 21, 14, 21, 20, 20, 15, 21, 21], 1)
        base = ["누가거리\nm", "구분"]
        area = page("단면적", "02    단면적 채택 이력    (㎡)", "자동은 반올림 후 값입니다. 빈칸은 자동, 수동 0은 0을 채택합니다. 변경은 KPG에서 저장한 뒤 다시 계산하세요.",
                    base + ["표준횡단"]+[v+"\n"+a for v in ITEMS.values() for a in ("자동", "수동", "채택")]+["변경 근거"],
                    [14, 9, 15]+[12]*15+[29])
        vol = page("구간 토량", "03    양단면 평균과 공제    (㎥)", "앞 단면에서 이 단면까지 계산합니다. 공제 열은 성토량에 이미 반영했습니다. 기존 포장 철거량은 폐기물로 따로 기록합니다.",
                   base+["거리\nm"]+[v+"\n㎡" for v in ITEMS.values()]+[v+"\n㎥" for v in ITEMS.values()]+
                   ["노상 공제\n㎥", "노체 공제\n㎥", "철거 별도\n㎥", "순토량\n환산계수 미적용"],
                   [14,9,13]+[13]*5+[16]*5+[13]*3+[19])
        balance = page("환산 누계", "04    환산 · 구간 내 유용 · 누계    (㎥)",
                       "구간별 환산 후 합산합니다. 유용량은 해당 구간 내에서 절토 구성비로 배분합니다. 요약은 전체 노선에서 다시 배분합니다.",
                       base+[v for v in ITEMS.values()]+[ITEMS[k]+"\n유용" for k in CUT]+
                       [ITEMS[k]+"\n남음" for k in CUT]+["부족", "누가 토량"], [14,9]+[16]*12+[20])
        audit = page("검토", "05    단면별 검토 · 공제 내역",
                     f"적용 범위 {data['ground_state']}    /    {data['horizontal_crs']}    /    {data['vertical_datum']}    /    검토 사항 {len(result['issues'])}건",
                     base+["지반고 m", "계획고 m", "층따기 ㎡", "철거 ㎡", "공제 대상 · 근거", "확인 사항"], [15,9,15,15,14,14,49,46])
        for i, r in enumerate(rows, 3):
            n = i+1
            f = values[i % 2]
            for s in (area, vol, balance, audit):
                s.write_number(i, 0, r["station_m"], f)
                s.write_string(i, 1, _FACES[r["face"]], f)
            area.write_string(i, 2, r["template"], f)
            area.write(i, 18, r["note"], note)
            if r["note"]:
                area.set_row(i, 48)
            vol.write_number(i, 2, r["length_m"], f)
            d = r["deducted"]
            for j, k in enumerate(("subgrade", "embankment")):
                val = d["amount_m3"] if d and d["target"] == k else 0.
                vol.write_number(i, 13+j, val, marked if val else f)
            for j, k in enumerate(ITEMS):
                a, b, c = "DGJMP"[j], "EHKNQ"[j], "FILOR"[j]
                area.write_number(i, 3+3*j, r["auto_m2"][k], f)
                manual = r["manual_m2"].get(k)
                area.write(i, 4+3*j, manual, marked if manual is not None else f)
                val = r["area_m2"][k]
                adopted = f"{b}{n}"
                if k == "soil" and policy.get("soil_manual_digits") == 1:
                    adopted = f"ROUND({adopted},1)"
                area.write_formula(i, 5+3*j, f"=IF(ISNUMBER({b}{n}),{adopted},{a}{n})", f, val)
                vol.write_formula(i, 3+j, f"='단면적'!{c}{n}", f, val)
                x = "DEFGH"[j]
                minus = f"-{'NO'[j-3]}{n}" if j >= 3 else ""
                formula = f"=({x}{n-1}+{x}{n})*C{n}/2{minus}" if i > 3 else "=0"
                vol.write_formula(i, 8+j, formula, f, r["volume_m3"][k])
            vol.write_number(i, 15, r["waste_m3"], f)
            vol.write_formula(i, 16, f"=SUM(I{n}:K{n})-SUM(L{n}:M{n})", f, r["cut_m3"]-r["fill_m3"])
            if r["converted_m3"] is not None:
                balance.write_row(i, 2, [*r["converted_m3"].values(), *r["used_m3"].values(),
                                         *r["surplus_m3"].values(), r["borrow_m3"]], f)
                prior = f"O{n-1}+" if i > 3 else ""
                balance.write_formula(i, 14, f"={prior}SUM(C{n}:E{n})-SUM(F{n}:G{n})", f, r["cumulative_m3"])
            else:
                balance.write(i, 2, "미검토", warn)
            audit.write_row(i, 2, [r["ground_z_m"], r["design_z_m"], r["step_m2"], r["waste_m2"]], f)
            if d:
                parts = [ITEMS[d["target"]]+" / "+d["evidence"]]
                parts.extend(f"{v['id']}  {v['deduction_m3']:.6f} ㎥  {v['source']}" for v in d["pipes"]+d["extras"])
                audit.write_string(i, 6, "\n".join(parts), note)
                audit.set_row(i, min(400, 23*len(parts)))
            if r["warnings"]:
                audit.write(i, 7, " / ".join(r["warnings"]), warn)
                audit.set_row(i, max(45, min(400, 23*len(parts))) if d else 45)
        end = len(rows)+3
        for i, (k, name) in enumerate(ITEMS.items(), 3):
            f = values[i % 2]
            summary.write(i, 0, name, caption)
            column = "IJKLM"[i-3]
            summary.write_formula(i, 1, f"=SUM('구간 토량'!{column}4:{column}{end})", f, total["volume_m3"][k])
            sources = (policy.get("factors"), total["converted_m3"], total.get("reuse_m3"), total.get("surplus_m3"),
                       policy.get("loose_factors"), total["reuse_loose_m3"], total["haul_m3"])
            for j, source in enumerate(sources, 2):
                if j < 4 or k in CUT:
                    summary.write(i, j, source[k] if source else "미검토", f if source else warn)
        for i, (key, text, formula) in enumerate((
                ("cut_m3", "절토", "=SUM(B4:B6)"), ("fill_m3", "성토", "=SUM(B7:B8)"),
                ("net_m3", "순토량(환산계수 미적용)", "=B10-B11"),
                ("deduction_m3", "성토 공제 합계", f"=SUM('구간 토량'!N4:O{end})"),
                ("waste_m3", "철거 별도", f"=SUM('구간 토량'!P4:P{end})"),
                ("cumulative_m3", "환산 누계", f"='환산 누계'!O{end}"),
                ("borrow_m3", "환산 부족", None)), 9):
            summary.set_row(i, 36)
            summary.write(i, 0, text, caption)
            if total.get(key) is None:
                summary.write(i, 1, "미검토", warn)
            elif formula:
                summary.write_formula(i, 1, formula, marked if key == "net_m3" else values[0], total[key])
            else:
                summary.write_number(i, 1, total[key], values[0])
        def digits(key):
            n = policy[key]
            return "원정밀도" if n is None else f"소수 {n}자리"
        messages = [
            f"단면 {len(rows)}개   /   면적 {digits('area_digits')}   /   환산 {digits('converted_digits')}   /   5 이상 올림",
            "관로와 구조물은 구간 성토에서 한 번만 뺍니다. 철거 후 지반을 사용한 구간에서 철거량을 다시 빼지 마세요.",
            "전량 유용 가능 가정입니다. 재료 적합성과 운반 거리, 반입처는 별도 검토하세요.",
            "엑셀은 검산용입니다. 환산과 유용은 계산 당시의 값입니다. 입력 사본에서 고친 뒤 KPG에서 다시 계산하세요.",
            "입력 판 지문 SHA-256   " + result["project_sha256"]]
        if policy.get("soil_manual_digits") == 1:
            messages.append("토사절토 수동 면적은 입력 원값을 남기고 소수 첫째 자리로 반올림해 채택했습니다.")
        for i, text in enumerate(messages, 17):
            summary.merge_range(i, 0, i, 8, text, sub)

        if drawings:
            from .road_drawing_changes import _pages
            index = page("도면 찾기", "06    도면 찾기    /    " + drawings["revision"],
                         drawings["basis"] + "   ·   대조 번호 " + drawings["section_id"][:10].upper(),
                         ["단면", "측점", "표준횡단", "수록 장", "도형 절토\n㎡", "도형 성토\n㎡",
                          "채택 절토\n㎡", "채택 성토\n㎡", "수동 · 확인 사항"],
                         [10, 22, 14, 38, 15, 15, 15, 15, 36])
            for i, r in enumerate(drawings["stations"], 3):
                d = r["ledger"]
                flags = [f"{ITEMS[k]} {v:g}㎡" for k, v in d["manual_m2"].items()] + d["warnings"]
                f = values[i % 2]
                index.write_row(i, 0, [r["sheet_id"], r["sheet_label"], d["template"], _pages(r),
                                        d["geometry_cut_m2"], d["geometry_fill_m2"], r["cut_m2"], r["fill_m2"]], f)
                index.write(i, 8, " / ".join(flags), warn if flags else f)
                if flags:
                    index.set_row(i, 42)
                area.write_url(i, 0, f"internal:'도면 찾기'!A{i+1}", f, str(r["station_m"]))
                area.write_number(i, 0, r["station_m"], f)
