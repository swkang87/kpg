"""외부 공유용 요약과 사진이 들어 있는 내부 검토용 시트를 따로 그린다."""
from PIL import Image, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError
from .field_tasks import _check
from .photo_quality import _contents

INK, MUTED, TEAL = "#132e41", "#486577", "#00776c"
ORANGE, RED = "#b5561e", "#bd3f47"
ENGLISH = {"unreadable": "Unreadable", "blurry": "Soft detail", "motion": "Directional blur",
           "dark": "Underexposure", "bright": "Overexposure", "duplicates": "Exact copy", "similar": "Similar"}


def _sheet(height, face):
    image = Image.new("RGB", (1200, height), "#f3f6f9")
    draw = ImageDraw.Draw(image)
    fonts = {}

    def text(x, y, value, size=24, color=INK, anchor="lm"):
        if size not in fonts:
            fonts[size] = (ImageFont.truetype(face[0], size, index=face[1]) if face else
                           ImageFont.load_default(size=size))
        draw.text((x, y), value, font=fonts[size], anchor=anchor, fill=color)

    draw.rectangle((0, 0, 1199, 11), fill=TEAL)
    return image, draw, text


def _summary(folder, rows, s, labels, face):
    image, draw, text = _sheet(1100, face)
    text(50, 63, "KPG   /   PHOTO QUALITY", 24, TEAL)
    text(1150, 63, "원본 유지   /   자동 제외 없음" if face else "Originals retained   /   No filtering", 22, MUTED, "rm")
    text(50, 129, "처리 전 사진 품질 점검" if face else "Photo quality review", 40)
    draw.rounded_rectangle((48, 187, 1152, 347), 16, INK)
    for i, (name, n) in enumerate((("전체 사진" if face else "Photos", s["photos"]),
                                   ("검토 후보" if face else "Review", s["candidates"]),
                                   ("신호 없음" if face else "Unflagged", s["photos"]-s["candidates"]))):
        x = 88+i*365
        if i:
            draw.line((x-36, 218, x-36, 315), "#3d5667", 2)
        text(x, 229, name, 23, "#c6d9e5")
        text(x, 288, f"{n:,}", 44, "#ffbc73" if i == 1 and n else "white")
    text(51, 402, "점검 항목" if face else "Signal", 23, MUTED)
    text(778, 402, "사진 수" if face else "Photos", 23, MUTED, "rm")
    text(1147, 402, "해당 사진 번호 (첫 3장)" if face else "First three IDs", 23, MUTED, "rm")
    for i, (flag, title) in enumerate(labels.items()):
        y, n = 472+i*72, s[flag]
        color = RED if flag == "unreadable" else ORANGE if i <= 4 else TEAL
        draw.line((50, y-36, 1150, y-36), "#d4dfe6", 2)
        text(51, y, title, 26)
        draw.rounded_rectangle((286, y-9, 672, y+9), 9, "#dce5ec")
        if n:
            draw.rounded_rectangle((286, y-9, 286+max(4, round(386*n/s["photos"])), y+9), 9, color)
        text(778, y, f"{n:,}", 26, color if n else MUTED, "rm")
        examples = [r["number"] for r in rows if flag in r["flags"]][:3]
        text(1147, y, "   ".join(f"#{v}" for v in examples) or "-", 23, MUTED, "rm")
    draw.line((50, 944, 1150, 944), "#cfdae1", 2)
    text(50, 987, "한 장이 여러 항목에 집계될 수 있습니다. 동일·유사 사진은 앞선 비교 사진을 제외한 수입니다."
         if face else "Flags can overlap. Duplicate and similar counts exclude the first matching reference.", 21, MUTED)
    text(50, 1040, "번호는 photo_quality.csv와 같습니다. 제외하기 전에 원본 선명도와 촬영 중복도를 확인하세요."
         if face else "See photo_quality.csv for IDs. Check full-size images and overlap before excluding any photos.", 21, MUTED)
    image.save(folder/"photo_quality.png")


def _sample(image, path, row, x, y, cancel):
    stream, digest = _contents(path, cancel)
    with stream:
        if digest != row["sha256"]:
            raise InputError("검토 시트를 만드는 중 사진이 바뀌었습니다")
        with Image.open(stream, formats=("JPEG",)) as photo:
            w, h = photo.size
            left, top = max(0, (w-196)//2), max(0, (h-196)//2)
            crop = photo.crop((left, top, min(w, left+196), min(h, top+196))).convert("RGB")
            photo.thumbnail((294, 196), Image.Resampling.LANCZOS)
            small = photo.convert("RGB")
            image.paste(small, (x+(294-small.width)//2, y+(196-small.height)//2))
            image.paste(crop, (x+310+(196-crop.width)//2, y+(196-crop.height)//2))


def render(folder, paths, rows, review, summary, flags, cancel):
    face = _korean_font()
    labels = flags if face else ENGLISH
    _summary(folder, rows, summary, labels, face)
    selected = (review or rows)[:6]
    height = 211 + 385*((len(selected)+1)//2) + 66
    image, draw, text = _sheet(height, face)
    text(48, 59, "KPG   /   PHOTO REVIEW", 24, TEAL)
    text(1152, 59, "내부 검토용   /   사진 포함" if face else "Internal use   /   Contains images", 22, RED, "rm")
    title = (("검토 후보" if face else "Flagged images") if review else
             ("검토 후보 없음 · 참고 사진" if face else "No flags · Samples"))
    text(48, 113, f"{title}    {len(selected):,} / {len(review or rows):,}", 34)
    text(48, 166, "파일명 순서로 최대 6장입니다. 왼쪽은 전체 사진, 오른쪽은 중앙부 원본 196픽셀입니다."
         if face else "First six in filename order. Left: overview. Right: 196 px crop from the original center.", 22, MUTED)
    for i, row in enumerate(selected):
        _check(cancel)
        x, y = 48 + 564*(i%2), 206 + 385*(i//2)
        draw.rounded_rectangle((x, y, x+540, y+360), 13, "white", "#d7e2e9", 2)
        text(x+18, y+37, f'#{row["number"]}', 26, TEAL)
        link = row.get("duplicate_of") or row.get("similar_to")
        if link:
            text(x+522, y+37, ("대조" if face else "Compare") + f"   #{link}", 22, MUTED, "rm")
        draw.rectangle((x+17, y+67, x+523, y+263), "#e4ebef")
        if row.get("error"):
            text(x+270, y+166, row["error"] if face else "Unavailable", 23, RED, "mm")
        else:
            _sample(image, paths[row["number"]-1], row, x+17, y+67, cancel)
            text(x+18, y+329, (f'선명도 {row["focus"]:,.1f}    밝기 {row["brightness"]:.1f}' if face else
                               f'Focus {row["focus"]:,.1f}    Luma {row["brightness"]:.1f}'), 20, MUTED)
        reasons = [labels[f] for f in row["flags"]]
        msg = " / ".join(reasons[:2]) + (f"   +{len(reasons)-2}" if len(reasons) > 2 else "")
        text(x+18, y+292, msg or ("신호 없음" if face else "Unflagged"), 22, ORANGE if reasons else TEAL)
    text(48, height-48, "전체 검토 항목과 비교할 사진 번호는 photo_review.csv에서 확인하세요."
         if face else "See photo_review.csv for the full review list and matching IDs.", 22, MUTED)
    image.save(folder/"photo_review.png")
