"""ODX가 실제로 알린 시작 단계, 구간별 경과 시간과 보수적인 남은 시간 안내."""
from collections import deque
from dataclasses import dataclass
from math import ceil
import re
import time


STAGES = ("사진 준비", "사진 정렬 · 보정", "점군 생성", "정사사진 생성", "결과 검증")
# 순서와 예상 비중은 별개다. 경과 시간 추정에만 쓰는 상대 가중치이며 실제 처리율이 아니다.
STEPS = (
    ("prepare", 0, "사진 복사·확인", 0),
    ("dataset", 0, "사진 정보", 0),
    ("opensfm", 1, "사진 정렬·보정", 20),
    ("openmvs", 2, "밀집 점군", 50),
    ("odm_filterpoints", 2, "점군 필터", 2),
    ("odm_meshing", 2, "표면 생성", 10),
    ("mvs_texturing", 2, "표면 색상", 10),
    ("odm_georeferencing", 2, "좌표 적용", 2),
    ("odm_dem", 2, "표고 처리", 1),
    ("odm_orthophoto", 3, "정사사진", 2),
    ("odm_report", 3, "처리 보고서", 2),
    ("odm_postprocess", 3, "마무리", 0),
    ("verify", 4, "점군·정사사진 확인", 1),
)
_INDEX = {s[0]: i for i, s in enumerate(STEPS)}


def _step(message):
    if message == "점군 및 정사사진 확인":
        return _INDEX["verify"]
    match = re.search(r"\bRunning (\w+) stage\b", message)
    return _INDEX.get(match[1]) if match else None


def current_stage(message):
    step = _step(message)
    return STEPS[step][1] if step is not None else None


def duration(seconds):
    minutes, sec = divmod(ceil(seconds), 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{sec:02d}"


@dataclass(frozen=True)
class Update:
    start: float
    step: int
    entered: float
    estimate: float | None

    def display(self, now):
        elapsed = duration(max(0, now - self.start))
        label = STEPS[self.step][2]
        text = f"단계 {self.step + 1}/{len(STEPS)}   {label}   ·   경과 {elapsed}"
        if self.estimate is None:
            return text + "   ·   예상 시간 산정 대기"
        remaining = self.estimate - (now - self.entered)
        if remaining <= 0:
            return text + "   ·   예상 초과, 다음 단계에서 갱신"
        return text + "   ·   남은 시간 약 " + duration(remaining)


def diagnosis(error, lines):
    """단정 대신 원문과 별도로 우선 점검할 항목을 안내한다."""
    text = (str(error) + "\n" + "\n".join(lines)).lower()
    rules = (
        (("no space left", "disk full", "디스크 공간", "not enough space"),
         "결과 경로와 Docker의 가상 디스크에 남은 공간을 확인하세요."),
        (("out of memory", "cannot allocate memory", "bad_alloc", "종료 코드 137", "oomkilled"),
         "메모리 부족이나 강제 종료 가능성이 있습니다. Docker 메모리와 종료 기록을 확인하세요."),
        (("mounts denied", "mount denied", "is not shared", "permission denied", "access is denied"),
         "Docker의 작업 폴더 공유 설정과 해당 폴더 쓰기 권한을 확인하세요."),
        (("cannot connect", "docker daemon", "dockerdesktoplinuxengine", "docker를 찾지"),
         "Docker Desktop을 실행한 뒤 Linux 컨테이너 연결을 확인하세요."),
        (("manifest unknown", "pull access denied", "tls handshake timeout"),
         "ODX 이미지 내려받기 권한과 네트워크 연결을 확인하세요."),
        (("정렬되고", "no reconstruction", "not enough matches", "not enough images", "failed to reconstruct"),
         "사진 품질 점검으로 흐림·중복을 살피고 촬영 간격과 정렬 누락을 확인하세요."),
        (("바뀌", "달라", "변경", "일치하지", "다릅니다"),
         "원본과 저장한 자료를 대조하세요. 자료를 교체했다면 다시 열고 비교시험 입력을 재검증하세요."),
        (("gcp", "기준점", "마킹"), "기준점 이름과 사진별 픽셀 위치, 좌표계와 표고 기준을 대조하세요."),
    )
    for tokens, action in rules:
        if any(token in text for token in tokens):
            return action
    return "처리 로그의 첫 오류와 실행 폴더의 process.log를 확인하세요."


class Monitor:
    def __init__(self, started, publish=None):
        self.start = started
        self.publish = publish
        self.step = 0
        self.rows = [{"step": "prepare", "start_s": 0.}]
        self.tail = deque(maxlen=40)
        self.align = None
        if publish:
            publish(Update(self.start, 0, self.start, None))

    def observe(self, message):
        self.tail.append(message[-1024:])
        step = _step(message)
        if step is None or step <= self.step:
            return False
        now = time.monotonic()
        elapsed = round(now - self.start, 3)
        self.rows[-1]["duration_s"] = round(elapsed - self.rows[-1]["start_s"], 3)
        self.step = step
        estimate = None
        if step == _INDEX["opensfm"]:
            self.align = now
        elif self.align is not None and now > self.align:
            share = sum(item[3] for item in STEPS[:step])
            estimate = round((now - self.align) * (100 - share) / share, 3)
        self.rows.append(dict(step=STEPS[step][0], start_s=elapsed, estimated_remaining_s=estimate))
        if self.publish:
            self.publish(Update(self.start, step, now, estimate))
        return True

    def finish(self, elapsed):
        self.rows[-1]["duration_s"] = round(elapsed - self.rows[-1]["start_s"], 3)
