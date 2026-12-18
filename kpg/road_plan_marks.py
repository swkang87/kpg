"""계획평면도 주·보조 측점 기호와 도면 전용 주석 이동."""
from math import ceil, degrees, atan2, isfinite

from ezdxf.enums import TextEntityAlignment as Align
from ezdxf.math import Vec3


def draw_marks(plot, line, rows, cfg, caption):
    layer = "주보조측점심볼"
    for name in ("주측점", "보조측점", "추가측점"):
        block = plot.doc.blocks.new("1-"+name)
        block.add_line((0, .7), (0, -.7), dxfattribs={"layer": layer})
        if name == "주측점":
            block.add_circle((0, 0), .7, dxfattribs={"layer": layer})
        elif name == "추가측점":
            block.add_line((-.5, 0), (.5, 0), dxfattribs={"layer": layer})

    def symbol(name, x, y, angle):
        plot.space.add_blockref("1-"+name, (x, y), dxfattribs=dict(layer=layer, rotation=angle))

    # 체인 간격이 단면 간격과 달라도 선형을 직접 평가한다. 가상 단면이나 토량은 만들지 않는다.
    if cfg.chain:
        for a, b in zip(rows, rows[1:]):
            start, end = a["station_m"], b["station_m"]
            if end <= start:
                continue
            first = ceil(start/cfg.chain-1e-10)
            last = ceil(end/cfg.chain-1e-10)
            if last-first > 100000 or len(plot.space)+last-first > 500000:
                raise ValueError("체인표시간격을 늘리세요.")
            for i in range(first, last):
                ratio = max(0., min(1., (i*cfg.chain-start)/(end-start)))
                s, t = a["axis_station_m"], b["axis_station_m"]
                pos = line.at(s+(t-s)*ratio)
                angle = degrees(atan2(pos.tangent_n, pos.tangent_e)) % 360
                symbol("보조측점", pos.e_m, pos.n_m, angle)

    seen = set()
    for i, row in enumerate(rows):
        x, y = row["e_m"], row["n_m"]
        station = row["station_m"]
        if station in seen:
            continue
        seen.add(station)
        angle = degrees(atan2(row["right_e"], -row["right_n"])) % 360
        step = cfg.interval or 100
        if i in (0, len(rows)-1) or abs(station-round(station/step)*step) < 1e-6:
            name = "주측점"
        elif cfg.extra_marks and "추가" in row.get("kind", ""):
            name = "추가측점"
        else:
            continue
        symbol(name, x, y, angle)
        plot.text("측점문자", (x-.5*row["right_e"], y-.5*row["right_n"]), caption(row),
                  2, angle, align=Align.CENTER)
        plot.annotations[plot.space[-1]] = f"sta:{station}"


def apply_moves(plot, moves):
    if moves is None:
        return
    if not isinstance(moves, dict) or len(moves) > 100000:
        raise ValueError("계획평면도 이동 목록을 확인하세요.")
    for key, delta in moves.items():
        if (not isinstance(key, str) or not isinstance(delta, list) or len(delta) != 2
                or any(type(v) not in (float, int) or not isfinite(v) or abs(v) > 100000 for v in delta)):
            raise ValueError("계획평면도 주석 이동 거리를 확인하세요.")
    for entity, key in plot.annotations.items():
        if key not in moves:
            continue
        dx, dy = moves[key]
        if entity.dxftype() == "LINE":
            # 인출선의 접점은 선형에 고정한다.
            end = entity.dxf.end + Vec3(dx, dy)
            if end.isclose(entity.dxf.start, rel_tol=0, abs_tol=1e-7):
                raise ValueError("인출선 끝을 접점과 떨어뜨리세요.")
            entity.dxf.end = end
        else:
            entity.translate(dx, dy, 0)
