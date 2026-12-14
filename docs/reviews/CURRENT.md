# KPG 작업계획 · [GitHub 이슈 #21](https://github.com/swkang87/kpg/issues/21) · KPG81-v1.0

[계획 전문](KPG81-v1.0/README.md) · [공종별 도서 실습](../road_mass_drawings.md) · [공종별 계산](../road_mass.md) · [도로 편집과 검산](../road_review.md) · [RP 적용 원칙](../rp_workflow.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/21#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG81-v1.0-Claude&body=%2321%20KPG81-v1.0%209e6223e%0A) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/docs/reviews/CURRENT.md)

[76~80차 재검산 #20](https://github.com/swkang87/kpg/issues/20) · [원선과 수정선 대조 #19](https://github.com/swkang87/kpg/issues/19) · [발췌 검산에서 원 단면 복귀 #18](https://github.com/swkang87/kpg/issues/18) · [엑셀로 토공량 조정 #17](https://github.com/swkang87/kpg/issues/17) · [토공량조정 연속 입력 #16](https://github.com/swkang87/kpg/issues/16) · [공종별 토적표와 횡단도 검산 #15](https://github.com/swkang87/kpg/issues/15) · [기존 도서 재개방 #14](https://github.com/swkang87/kpg/issues/14) · [도로 편집과 도서 검산 #13](https://github.com/swkang87/kpg/issues/13) · [RP 수동 조정 #12](https://github.com/swkang87/kpg/issues/12) · [RP 사무실 확인 #11](https://github.com/swkang87/kpg/issues/11) · [Matic 실기 #10](https://github.com/swkang87/kpg/issues/10) · [직원 단지 과업 #8](https://github.com/swkang87/kpg/issues/8)

## KPG81-v1.0 · 81~85차 표준횡단을 구간에 한 번에 적용하고 변경 도서까지 확인하기

기준판은 [KPG 0.80.0 · 9e6223e](https://github.com/swkang87/kpg/commit/9e6223e42dae84ba3ff28c4dac04314080add3fc)입니다. 이번 주 목표는 PIX4D 분석에 들어가기 전에 사무실에서 쓰는 도로·단지 설계 흐름을 먼저 갖추는 것입니다. 우선 직원이 같은 폭과 포장 두께를 측점마다 다시 입력하는 작업을 줄입니다.

## 76~80차에서 확인한 내용

- [재검산 계획 #20](https://github.com/swkang87/kpg/issues/20)에 따라 같은 이름의 DXF를 덮어쓰고 F5를 누르면 같은 측점의 직전·직후와 비교 위치를 다시 찾습니다. Ctrl+F로 측점·발췌 번호·원 단면 번호를 찾고 F3와 Shift+F3로 변경·보류·구간 영향 행을 오갑니다. [직원용 조작 순서](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/docs/road_mass_drawings.md)
- 단면별로 원하는 선과 횡거리를 담아 도서 순서대로 A4 PDF와 PNG를 출력합니다. 다시 검산할 때 담은 목록은 비웁니다. 발행 원판이나 수동 채택량은 바뀌지 않습니다. 40 m 직후의 토공선 수정량을 2 cm에서 1 cm로 줄인 뒤 50 m 앞 구간의 성토량 차이가 −0.064375㎥에서 −0.0321875㎥로 바뀌는 것을 확인했습니다. 원판으로 복원하면 0㎥입니다.
- 개발 환경과 [Windows·Ubuntu의 Python 3.11과 3.13](https://github.com/swkang87/kpg/actions/runs/49268849860)에서 일반 시험이 각각 3,439건 통과했습니다. 사내 비공개 회귀 12건도 통과했습니다. Python 3.11 두 환경에 기존 행렬 곱셈 표기 관련 경고가 각각 450건 남았습니다. [Windows 실행판](https://github.com/swkang87/kpg/actions/runs/49268849839)은 한글 경로에서 사본 교체와 재검산, 검색, 두 단면 출력, 원 단면 편집 복귀를 확인했습니다. 0.70.0, 0.71.0, 0.75.0 발췌 실습 도면도 당시 검산표 각 행과 일치했습니다. 회사 ZWCAD 실기와 실제 직원의 작업시간 측정은 남았습니다.

## 다음에 줄일 조작

현재 [이 단면의 표준횡단](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/kpg/road_mass_dialog.py)은 한 단면만 고칩니다. [구간 수량 조정](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/kpg/mass_adjust.py)은 수동 면적을 다룹니다. 포장 두께가 바뀐 경우에는 표준횡단 자체를 바꿔야 합니다.

| 차수 | 직원이 할 일 | 구현과 검증 |
|---|---|---|
| 81 | 토적표에서 대상 구간 선택 | 기존 표준횡단 편집에서 범위를 지정합니다. 시작과 끝은 측점과 직전·직후를 함께 고릅니다. 단일 단면 기본 동작과 검색 위치를 유지합니다. |
| 82 | 바꿀 항목만 한 번 입력 | 포장·노상 두께와 좌우 차로·길어깨의 폭·경사를 선택해 바꿉니다. 입력하지 않은 값은 각 단면의 원래 값을 유지합니다. 구성이나 차로 순서가 다르면 일치하는 항목을 제시하고 불분명한 단면은 보류합니다. |
| 83 | 적용 전 대상 확인 | 변경 전후 치수와 수동 면적, 공제, 구조물 유무를 한 표에 표시합니다. 공유 서식은 원본을 고치지 않고 사본으로 적용합니다. 0㎡와 빈칸을 구별하고 기존 사유를 남깁니다. |
| 84 | 수량과 영향 범위 검토 | 기존 계산기로 사본 전체를 재계산해 단면적(㎡), 인접 구간량(㎥), 공종별 합계를 대조합니다. 선택 구간 밖의 첫 연결 구간과 후속 누계 변화를 따로 표시합니다. |
| 85 | 변경판을 저장하고 도서 확인 | 새 판의 토적표와 횡단도를 열고 변경 단면과 영향 구간을 확인합니다. 취소 시 원판과 기존 사유를 보존하고 저장 시 변경 사유와 적용 범위를 남깁니다. |

## 합성 인수 시험

[공종별 도로 예제](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/kpg/road_mass_example.py)의 40 m 직후에 노상 수동 0㎡와 사유를 둡니다. 40 m 직후와 50 m의 설계 아스콘 두께만 0.12 m에서 0.15 m로 바꿉니다. 기존 포장 철거 두께와 폐기물 산정 조건은 그대로 둡니다. 아래는 0.80.0에서 두 단면의 표준횡단 사본을 각각 만들어 계산한 비교값입니다.

| 확인 위치 | 변경 전 | 변경 후 |
|---|---:|---:|
| 40 m 직전의 앞 구간 성토량 | 43.95㎥ | 43.95㎥ |
| 40 m 직전과 직후 사이의 체적 | 0㎥ | 0㎥ |
| 50 m의 절토 면적 | 4.11㎡ | 4.40㎡ |
| 40 m 직후~50 m 절토량 | 20.55㎥ | 22.00㎥ |
| 50~60 m 절토량 | 72.50㎥ | 73.95㎥ |
| 노선 절토 합계 | 1,250.10㎥ | 1,253.00㎥ |

50 m의 차이 0.29㎡가 양쪽 10 m 구간에 각각 1.45㎥씩 반영됩니다. 60 m 단면 자체는 유지됩니다. 같은 표준횡단을 공유하는 다른 단면을 함께 바꾸지 않아야 합니다. 두께를 한 번 입력해 위 결과를 얻고 원판과 변경판을 각각 다시 열 수 있으면 통과입니다. 이 값은 합성 예제 확인용이며 과업 허용기준은 아닙니다.

## 사무실 확인과 범위

[RP 메뉴와 입력 순서 #11](https://github.com/swkang87/kpg/issues/11), [수동 조정값 #12](https://github.com/swkang87/kpg/issues/12)에서 실제 직원의 적용 구간 선택과 재계산 순서를 확인합니다. 반복 입력과 되돌아간 단계, 대기 제외 시간을 [기록지](https://github.com/swkang87/kpg/blob/9e6223e42dae84ba3ff28c4dac04314080add3fc/docs/road_mass_time.csv)에 적습니다. 실제 원도와 직원 기록은 사내에 보관합니다. 결과물은 구간 적용 화면, 전후 비교표, 합성 예제, Windows 실행판과 한 장 안내입니다. 산식 변경, 임의 지층 보간, 법령 일괄 판정, PIX4D 분석은 이번 묶음에서 제외합니다.

후속 작업 후보는 86~90차 RP 작도·수량 대조, 91~100차 현황도에서 계획과 도서까지 연결, 101~110차 단지·옹벽·사면과 현장 검증입니다. 이번 주에는 이 범위를 목표로 두고 실제 과업에서 막힌 순서에 따라 조정합니다. 설치판을 직접 확인하지 못한 메뉴와 현장 검증 전인 결과는 미확인으로 남깁니다.
