# KPG 작업계획 · [GitHub 이슈 #6](https://github.com/swkang87/kpg/issues/6) · KPG54-v1.0

[54차 작업계획 1쪽](KPG54-v1.0/plan.pdf) · [이슈 본문 사본](KPG54-v1.0/README.md) · [직원용 시작 안내 1쪽](KPG53-v1.0/staff.pdf) · [현황에서 시작하는 순서](../start53.md)

[53차 검토 반영 #5](https://github.com/swkang87/kpg/issues/5#issuecomment-7670047656) · [53차 원안 고정 링크](https://github.com/swkang87/kpg/blob/9af037cd3039786a51439f64e092a9069ccd49ce/docs/reviews/CURRENT.md) · [의견 남기기](https://github.com/swkang87/kpg/issues/6#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG54-v1.0-Claude&body=%236%20KPG54-v1.0%20cd2d141%0A)

## 54-1 진행 상황

[Claude 의견](https://github.com/swkang87/kpg/issues/6#issuecomment-7670247663) · [직원용 첫 과업 안내 한 장](KPG54-v1.0/office.pdf) · [점군에서 설계까지 예행연습과 54-2 순서](KPG54-v1.0/office.md)

0.53.0의 화면으로 합성 경사지와 ㄱ자 분할 예제를 확인했습니다. 실제 직원의 첫 과업은 대기 중입니다. 작업자가 막힌 단계가 확인되면 그 항목부터 개선합니다.

## 53차 결과와 남은 일

- [0.53.0 개발판](https://github.com/swkang87/kpg/tree/cd2d1418f195a0a3afe6a3c7446758fac7249786)에서 단지·도로를 시작하고 계획을 바꿔 종횡단 DXF와 토적표까지 저장할 수 있습니다. 내장 합성 단지의 계획고를 29.50 m에서 30.25 m로 바꿨을 때 절토 1,200 ㎥에서 성토 600 ㎥로 바뀌었습니다.
- 로컬 pytest 3,251건이 통과했습니다. 비공개 회귀 12건을 포함합니다. [Windows 압축판](https://github.com/swkang87/kpg/actions/runs/49094496064)은 한글 경로에서 합성 예제 계산과 저장·이동 시험을 통과했습니다. [공개 환경별 검사](https://github.com/swkang87/kpg/actions/runs/49094496170)
- 실제 과업에 쓰기 전 직원의 단독 작업, 사무실 Excel·ZWCAD에서 도면 편집과 출력 축척, 과업 기준 및 독립 현장 대조가 남았습니다. 구형 원표 설정과 계정·백업 확인은 사내에서 진행합니다. 실자료와 시간 기록은 공개하지 않습니다.

## 다음 계획 전문

**KPG54-v1.0 · 54차 작업계획 공유**
기준판 [0.53.0 · cd2d141](https://github.com/swkang87/kpg/commit/cd2d1418f195a0a3afe6a3c7446758fac7249786) · [53차 직원 작업 순서](https://github.com/swkang87/kpg/blob/cd2d1418f195a0a3afe6a3c7446758fac7249786/docs/start53.md) · [53차 검토 회신](https://github.com/swkang87/kpg/issues/5#issuecomment-7669709638)

[계획서 PDF](https://github.com/swkang87/kpg/blob/phase1-review-fixes/docs/reviews/KPG54-v1.0/plan.pdf) · [직원용 시작 안내 1쪽](https://github.com/swkang87/kpg/blob/phase1-review-fixes/docs/reviews/KPG53-v1.0/staff.pdf)

이번 글은 다음 작업 방향을 공유합니다. 정기 검토를 요청하지 않습니다. 53차에서 화면으로 새 작업을 시작하는 길을 열었고, 실제 직원의 작업 시간은 아직 측정 전입니다.

직원 한 명이 실장 도움 없이 단지 한 건을 열고 종횡단, 계획, 토적표와 도면까지 저장합니다. 그 과정에서 가장 오래 걸린 작업을 먼저 줄입니다.

## 54-1 · 실제로 멈추는 곳 찾기

한 장 안내와 내장 예제로 조작을 익힌 뒤 2,000~5,000 ㎡ 안팎의 과거 단지 또는 작은 실제 과업을 진행합니다. 같은 입력과 같은 산출물로 기존 RP·수작업과 시간을 비교합니다.

| 작업 | 기록할 내용 | 확인할 결과 |
|---|---|---|
| 입력과 첫 계산 | 현황·지형, 경계, 기선 선택 | 단면 위치와 지반선 |
| 계획 수정과 저장 | 계획고 변경, 다시 한 입력 | 수정한 단면과 토적표 |
| 성과품 확인 | 엑셀·CAD에서 열기, 도움 횟수 | 도면과 표가 같은 판인지 |

`work_time.csv`의 두 시간은 대기를 포함합니다. 중단 시간과 외부 작업 시간은 따로 적습니다. 실제 파일과 기록은 사내에만 둡니다.

## 54-2 · 막힌 작업 하나부터 고치기

실패한 단계가 있으면 그 문제를 먼저 고칩니다. 반복 선택에 시간이 들면 자주 쓰는 도면 레이어와 간격을 다시 선택할 수 있게 합니다. 현장별 좌표계·표고·계획고·철거 승인은 새로 확인합니다.

## 54-3 · 결과를 찾기 쉽도록 정리하기

파일을 찾거나 복사하는 시간이 길면 저장한 판에서 엑셀·종단·횡단을 한 번에 모아 여는 기능을 우선합니다. 같은 예제로 기능 적용 전후의 조작 횟수와 수량을 비교합니다.

**완료 기준**

직원이 도움 없이 한 건을 마치고, 개선 전후 시간과 다시 입력한 횟수를 남깁니다. 원표와 다른 수량은 차이만 기록합니다. 과업 승인과 시간 단축 여부는 실측 결과로 판단합니다.

계정·복원 기능 확대와 범용 양식 인식은 보류합니다. 수량·단면·지형 계산이 바뀌거나 사무실 배포 직전일 때만 별도 검토를 요청합니다.

검토가 필요한 경우 Claude와 함께 직원의 어느 단계가 빨라지는지, 생략할 수 있는 일은 무엇인지 확인합니다. 공개 이슈에는 합성 예제와 익명화한 사용 의견만 남깁니다.
