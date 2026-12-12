# 대용량 점군 표시와 원본 조회

마우스로 돌리거나 이동하고 휠로 확대하는 동안 최대 9만 점을 표시합니다. 같은 표본을 연속해서 쓰며 조작이 멈추면 120 ms 뒤에 원래 표시 밀도로 돌아갑니다. 큰 점군에서는 마지막 조작 약 150 ms 뒤에 현재 화면에 맞는 표본을 백그라운드에서 조회합니다. 정지 화면은 최대 45만 점입니다. 화면에서 점을 고르면 표본에 빠진 점도 원본 색인에서 찾습니다.

## 바뀐 동작

- 영역 조회 하나에 파일 하나를 열고 작업 스레드마다 파일 위치를 따로 관리합니다. 표본을 확장할 때 먼저 읽은 구간을 다시 디코딩하지 않습니다. 마지막 부분 블록까지 CRC 검사를 유지합니다.
- 열린 색인마다 검사를 통과한 원시 바이트를 최근 사용 순서로 최대 32 MiB까지 보관합니다. 이 값은 프로그램 전체의 메모리 상한이 아닙니다. 파일 상태가 바뀌면 이전 바이트를 재사용하지 않습니다. 점군 색인 형식과 원본 해시 절차는 그대로입니다.
- 화면에 완전히 들어오는 페이지는 좌표를 점별로 다시 투영하지 않습니다. 일부만 걸친 페이지에서 표시할 점이 적으면 작은 결과만 남기고 큰 임시 배열을 해제합니다.
- 클릭 위치나 평면 좌표와 가까운 페이지부터 검사합니다. 이미 찾은 점보다 멀다는 것이 확실한 페이지는 건너뜁니다. 같은 거리일 수 있으면 모두 검사해 앞쪽 점, 그다음 원본 번호가 작은 점을 선택합니다.

## 합성 자료 측정

Linux Qt 오프스크린 CPU에서 같은 400만 점 컬러 LAS와 1200 × 800 화면을 썼습니다. 각 배율의 첫 조회를 제외한 5회 중앙값, 원본 선택 11회 중앙값, 회전 중 동기 화면 그리기 18회 중앙값입니다. 단위는 ms입니다.

| 동작 | 기존 | 변경 후 |
| --- | ---: | ---: |
| 전체 화면, 45만 점 | 106.73 | 22.63 |
| 경계에 걸친 화면, 135만 점 검사·45만 점 표시 | 288.77 | 110.34 |
| 확대 화면, 23,375점 표시 | 15.89 | 10.79 |
| 확대 화면 중앙의 원본 선택 | 4.08 | 2.90 |
| 회전 중 한 프레임 그리기 | 28.68 | 13.32 |

세 화면의 표시 원본 번호 배열 해시는 기존과 같았고 선택 결과는 모두 원본 2,001,001번째 점이었습니다. 첫 조회에는 캐시를 채우는 비용이 있습니다. 이 실행에서 전체 화면 첫 조회는 99.41 ms에서 172.05 ms로 늘었습니다. 회전 수치에는 마우스 입력, 최초 표본 준비, 정지 후 재조회 시간이 포함되지 않습니다. Windows 그래픽 카드와 현장 파일에서는 따로 측정해야 합니다.

## 재현

아래 코드를 저장소 밖의 임시 파일에 저장하고 저장소 루트에서 데스크톱 의존성이 설치된 Python으로 실행합니다. PowerShell에서는 `Get-Content -Raw -Encoding UTF8 .\speed.py | python -` 형태로 실행하면 됩니다. 합성 파일과 색인은 임시 폴더에서 만듭니다.

```python
import os
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from kpg.cloud_index import open_index
from kpg.cloud_query import Camera, visible, pick
from kpg.cloud_view import Cloud, CloudView
from tools.cloud_benchmark import generate

os.environ["QT_QPA_PLATFORM"] = "offscreen"
app = QApplication([])
with TemporaryDirectory() as folder:
    source = Path(folder) / "grid.las"
    generate(source, 2000)
    index = open_index(source, cache_dir=Path(folder) / "cache")
    center = np.array([200100.013, 600100.037, 17])
    for scale in (3.8, 6.8, 64):
        camera = Camera(center, np.diag([1, -1, 1]), (600, 400), scale, 1200, 800)
        times = []
        for i in range(6):
            start = perf_counter()
            result = visible(index, camera, 450000)
            times.append((perf_counter() - start) * 1000)
        print(scale, len(result.points), sha256(result.points.ids.tobytes()).hexdigest(),
              times[0], median(times[1:]))
    times = []
    for i in range(11):
        start = perf_counter()
        hit = pick(index, camera, 600, 400)
        times.append((perf_counter() - start) * 1000)
    print("pick", hit.id + 1, median(times))
    view = CloudView()
    view.resize(1200, 800)
    view.set_cloud(Cloud(index.count, index.overview.xyz, index.crs, index.overview.rgb, index))
    view.show()
    app.processEvents()
    times = []
    for i in range(18):
        view._yaw += .05
        view._drag = QPointF(300, 200)
        view.view_changed.emit()
        start = perf_counter()
        view.repaint()
        times.append((perf_counter() - start) * 1000)
    print("drag", view.rendered_count, median(times))
    view.close()
```

기본 회귀 검사는 `python -m pytest -q tests/test_cloud_speed.py`입니다. 실행 시간에 합격선을 두지 않고 중복 블록 읽기, 동시 조회와 퇴출, 캐시 손상, 임시 메모리 해제, 조작 표본에 없는 원본 선택을 확인합니다.
