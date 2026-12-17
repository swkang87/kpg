"""횡단 인출문자와 표의 예상 범위를 도면 좌표로 확인한다."""
from math import cos, radians, sin


def check_section(pos, entities, bounds, table):
    x, y, width, height = bounds
    notes = set()
    if table and (pos["foot"] < y or pos["foot"]+66 > y+height or
                  pos["center_x"]-54 < x or pos["center_x"]+54 > x+width):
        notes.add("표가 배치 칸을 벗어남")
    labels = []
    for e in entities:
        if e.dxftype() != "TEXT":
            continue
        d = e.dxf
        cx, cy = d.insert.x, d.insert.y
        angle = radians(d.rotation)
        w = sum(1 if ord(c) > 127 else .61 for c in d.text)*d.height*d.width
        if d.valign == 0 and d.halign in (0, 2):
            # 왼쪽/오른쪽 기준선 정렬은 기준점에서 회전한 문자 상자의 중심으로 옮긴다.
            origin = d.align_point if d.halign == 2 else d.insert
            half = -w/2 if d.halign == 2 else w/2
            cx = origin.x + half*cos(angle) - d.height/2*sin(angle)
            cy = origin.y + half*sin(angle) + d.height/2*cos(angle)
        dx = (w*abs(cos(angle))+d.height*abs(sin(angle)))/2
        dy = (w*abs(sin(angle))+d.height*abs(cos(angle)))/2
        if cx-dx < x or cx+dx > x+width or cy-dy < y or cy+dy > y+height:
            notes.add("문자가 배치 칸을 벗어날 수 있음")
        if d.width < .55:
            notes.add("문자 폭이 55% 미만으로 압축됨")
        if d.layer == "인출문자":
            labels.append((cx-dx, cx+dx, cy-dy, cy+dy))
        if d.layer == "표내용문자" and d.text == pos["label"] and w > 68:
            notes.add("측점명이 표제 칸을 넘을 수 있음")
    right = []
    for left, end, bottom, top in sorted(labels):
        right = [r for r in right if r[0] > left]
        if any(low < top and high > bottom for _, low, high in right):
            notes.add("지반고 인출문자 겹침 가능")
            break
        right.append((end, bottom, top))
    return dict(page=pos["page"], label=pos["label"], notes=sorted(notes))
