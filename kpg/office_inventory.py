"""사용자가 고른 제품 폴더에서 파일명과 크기만 모아 실기 관찰표를 만든다."""
from collections import Counter
import os
from pathlib import Path
import re
import stat

from .design_task import _publish
from .office_report import choices, export, table
from .tin_mesh import check


STEPS = {
    "Matic": (
        ("사진 추가", "사진 입력", "사진 수·위치·제외 사유", "사진"),
        ("기준점·검사점 불러오기", "측량표 · make-gcp", "좌표계·표고 기준·점 용도", "관측표"),
        ("여러 사진에서 점 찍기", "마킹 파일 연계 · 직접 마킹은 대기", "사진 선택·확대·반복 마킹·내보내기", "관측표"),
        ("보정", "ODX A/B 처리", "사용 점·제외 사진·검사점 잔차", "보고서"),
        ("점군 확인", "3D 점군", "색·분류·점 밀도·LAS 내보내기", "점군"),
        ("지면 모델", "지형 모델과 등고선", "지면 분류·해상도·빈 칸", "래스터"),
        ("정사사진 내보내기", "정사사진", "픽셀 크기·출력 범위·좌표계", "래스터"),
    ),
    "RP": (
        ("현황도 열기", "단지·도로 설계", "도면 단위·레이어·블록 선택", "도면"),
        ("지형 만들기", "삼각망", "표고점·지형 경계·단차 처리", "지형"),
        ("평면선형과 측점", "현황도 위 도로 계획 → 자동 종횡단 입력", "시종점·진행 방향·측점 간격·지면 선택", "도면"),
        ("종단 계획", "도로·단지 설계 편집", "계획고·기울기·변화점 편집", "도면"),
        ("횡단 작성·수정", "도로 종횡단 및 토공량", "표준횡단·전후 단면·수정 재계산", "도면"),
        ("포장 철거 공제", "기존 포장과 철거 검토", "아스콘 두께·존치 폭·폐기물 분리", "수량표"),
        ("토공량과 토적표", "관보 표준 토적표", "공종·구간 거리·절사와 합계", "수량표"),
        ("도면 출력", "도로 설계도서", "도곽·축척·해칭·출력 순서", "도면"),
    ),
}
TYPES = {kind: suffixes.split() for kind, suffixes in (
    ("사진", "jpg jpeg dng"), ("점군", "las laz ply e57"), ("도면", "dwg dxf dwt"),
    ("래스터", "tif tiff tfw"), ("지형", "xml tin kpgtin obj"), ("수량표", "xls xlsx xlt xltx"),
    ("관측표", "csv txt xyz"), ("보고서", "pdf html htm"), ("도움말", "chm hlp"),
    ("프로젝트·설정", "p4m p4d rp ini json yaml yml cfg"), ("실행 구성", "exe dll arx msi"),
    ("소스 후보", "py lsp cs cpp c h pas vb bas dpr"), ("서식", "ctb stb shx lin pat"))}
KIND = {suffix: kind for kind, suffixes in TYPES.items() for suffix in suffixes}
PRIVATE = re.compile(r"credential|password|passwd|token|secret|serial|activation|private|api[_-]?key|계정|암호|인증|비밀|일련번호", re.I)


def _linked(info):
    return (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _scan(root, product, cancel):
    todo, rows, skipped = [root], [], Counter()
    seen = 0
    while todo:
        check(cancel)
        with os.scandir(todo.pop()) as entries:
            for item in entries:
                seen += 1
                if seen > 50000:
                    raise ValueError("항목이 5만 개를 넘습니다. 제품 또는 예제 폴더를 더 좁게 선택하세요")
                check(cancel)
                name = item.name
                info = item.stat(follow_symlinks=False)
                if (_linked(info) or not name.isprintable() or name.startswith((".", "~"))
                        or PRIVATE.search(name) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN):
                    skipped["비공개 후보·링크·숨김"] += 1
                    continue
                path = Path(item.path)
                if stat.S_ISDIR(info.st_mode):
                    if name.casefold() in {"cache", "logs", "temp", "licenses", "keys", "auth"}:
                        skipped["제외 폴더"] += 1
                    else:
                        todo.append(path)
                    continue
                ext = path.suffix.lower()[1:]
                if ext in {"lic", "key", "pem", "pfx", "dat", "log", "db", "p12"} or not stat.S_ISREG(info.st_mode):
                    skipped["제외 파일"] += 1
                    continue
                kind = KIND.get(ext)
                if path.stem.lower() in ("license", "licence", "notice", "copying", "third_party_notices", "eula"):
                    kind = "이용 조건 확인"
                if not kind:
                    skipped["기타 형식"] += 1
                    continue
                rows.append(dict(product=product, kind=kind, path=path.relative_to(root).as_posix(),
                                 suffix=ext, bytes=info.st_size))
    return sorted(rows, key=lambda r: (r["kind"], r["path"])), dict(skipped)


def inventory(output, matic=None, rp=None, cancel=None, progress=None):
    roots = {}
    for name, value in (("Matic", matic), ("RP", rp)):
        if value is None:
            continue
        path = Path(value)
        root = path.resolve()
        if not path.is_dir() or _linked(path.lstat()) or root == root.parent or root == Path.home().resolve():
            raise ValueError("제품 또는 예제의 일반 폴더를 선택하세요")
        if Path(output).resolve().is_relative_to(root):
            raise ValueError("결과는 조사 폴더 밖에 저장하세요")
        if any(root.is_relative_to(p) or p.is_relative_to(root) for p in roots.values()):
            raise ValueError("두 제품의 조사 폴더가 겹칩니다")
        roots[name] = root

    def build(folder):
        files, steps, skipped = [], [], {}
        for product, items in STEPS.items():
            rows = []
            if product in roots:
                if progress:
                    progress(product+" 폴더의 파일 이름과 크기 확인 중")
                rows, skipped[product] = _scan(roots[product], product, cancel)
                files.extend(rows)
            counts = Counter(r["kind"] for r in rows)
            for seq, (step, kpg, observe, kind) in enumerate(items, 1):
                steps.append(dict(product=product, order=seq, step=step, kpg=kpg, observe=observe,
                                  kind=kind, candidates=counts[kind] if product in roots else None))
        record = dict(format="KPG-office-inventory/1", scanned=list(roots), skipped=skipped, steps=steps, files=files)

        def render(book):
            sheet = table(book, "작업 대응", "제품|순서|작업 가설|KPG에서 대조할 곳|관찰할 항목|자료 종류|형식 후보 수|실제 메뉴·단축키|기본값·조작|소요 분|근거 파일·화면|상태|우선순위",
                          ((*r.values(), "", "", None, "", "미확인", "") for r in steps), editable=range(7, 13))
            choices(sheet, "L", ["미확인", "동작 확인", "차이 있음", "추가 확인", "사용 안 함"])
            choices(sheet, "M", ["매일", "가끔", "보류"])
            table(book, "실행 환경", "제품|목록 조사|제품 버전|CAD 버전|예제·과업 구분|이용 조건 확인|비고",
                  ((p, "선택" if p in roots else "미선택", "", "", "", "", "") for p in STEPS), editable=range(2, 7))
            table(book, "자료 목록", "제품|분류|조사 폴더 기준 상대 경로|확장자|크기 (byte)",
                  (r.values() for r in files), cancel=cancel)
            first = table(book, "첫 과업", "과업 코드|방식|작업|시작 시각|종료 시각|대기 분|실작업 분|도움 횟수|재선택 횟수|측점 재입력|처음 막힌 조작|출력 누락·차이|결과",
                          ([None, method, title]+[None]*10
                           for method in ("RP", "KPG 첫 시도", "KPG 재시도")
                           for title, *_ in STEPS["RP"]), editable=(0, 3, 4, 5, *range(7, 13)))
            choices(first, "M", ["미확인", "직접 완료", "도움 후 완료", "미완료"])
            for n in range(2, first.max_row+1):
                first.cell(n, 7).value = (f'=IF(AND(COUNT(D{n}:F{n})=3,E{n}>=D{n},F{n}>=0,'
                                          f'ROUND((E{n}-D{n})*1440,6)>=F{n}),ROUND((E{n}-D{n})*1440-F{n},3),"")')
                for c in (4, 5):
                    first.cell(n, c).number_format = "yyyy-mm-dd hh:mm:ss"
            checks = table(book, "도서 실기", "과업 코드|구분|검토 항목|판·측점·면|공종·단위|원표 또는 기대값|실제값|확인 결과|근거",
                           ([None, kind, task, None, None, None, None, "미확인", None]
                            for kind in ("도로", "단지")
                            for task in ("측선 위치·방향", "사면 끝·소단·측구", "수동 0·삭제·복원", "앞뒤 구간과 누계",
                                         "철거 공제·폐기물 분리", "엑셀·도면 단면 번호", "한글·해칭 수정 후 재열기",
                                         "출력 가로 길이 mm", "출력 세로 길이 mm")), editable=(0, *range(3, 9)))
            choices(checks, "H", ["미확인", "일치", "차이 있음", "해당 없음"])
            table(book, "독립 시험", "구분|관찰 조건|과업 코드|확인 기록|근거",
                  ([name, rule, None, None, None] for name, rule in (
                      ("현장", "조정에 쓰지 않은 신규 과업을 사용"),
                      ("역할", "입력자와 원표 보관자를 분리"),
                      ("허용값", "대조 전에 담당자가 기준과 근거를 기록"),
                      ("첫 과업", "자료와 필요한 성과품만 제공하고 재시도 전까지 조작 안내 보류"),
                      ("제출", "원표 공개 전 KPG 입력·산출물 지문과 제출 시각 기록"),
                      ("동일 지반", "측선·계획·공제·절사 조건을 고정하고 RP와 비교"),
                      ("지반선", "동시기 지형과 독립 횡단을 사용하고 보완점 제외"),
                      ("CAD", "직접 편집·재저장·출력 길이를 확인"))), editable=(2, 3, 4))
            table(book, "읽는 법", "구분|내용", [
                ("노란 칸", "실제 화면과 결과를 보면서 입력하세요. 첫 시트의 순서는 관찰을 위한 초안입니다."),
                ("형식 후보 수", "같은 종류 파일 수입니다. 메뉴 제공 여부나 수량 일치, 사용 권한을 뜻하지 않습니다."),
                ("첫 과업", "관찰자만 기록합니다. 날짜와 시각, 대기 분을 모두 입력하세요. 대기가 없으면 0입니다. 실작업 분은 자동 계산합니다."),
                ("보관", "목록에 현장명과 파일명이 포함될 수 있습니다. 사내에 보관하세요."),
                *((p, f"{kind} {count}개 생략") for p, counts in skipped.items() for kind, count in counts.items())])
        return export(folder, "inventory", record, render, cancel)
    return _publish(output, "inventory", build)
