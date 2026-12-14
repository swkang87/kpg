# KPG 작업계획 · [GitHub 이슈 #22](https://github.com/swkang87/kpg/issues/22) · KPG86-v1.0

[계획 전문](KPG86-v1.0/README.md) · [공종별 도서 실습](../road_mass_drawings.md) · [공종별 계산](../road_mass.md) · [도로 편집과 검산](../road_review.md) · [RP 적용 원칙](../rp_workflow.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/22#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG86-v1.0-Claude&body=%2322%20KPG86-v1.0%20468a491%0A) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/docs/reviews/CURRENT.md)

[81~85차 표준횡단 구간 적용 #21](https://github.com/swkang87/kpg/issues/21) · [76~80차 재검산 #20](https://github.com/swkang87/kpg/issues/20) · [원선과 수정선 대조 #19](https://github.com/swkang87/kpg/issues/19) · [발췌 검산에서 원 단면 복귀 #18](https://github.com/swkang87/kpg/issues/18) · [엑셀로 토공량 조정 #17](https://github.com/swkang87/kpg/issues/17) · [토공량조정 연속 입력 #16](https://github.com/swkang87/kpg/issues/16) · [공종별 토적표와 횡단도 검산 #15](https://github.com/swkang87/kpg/issues/15) · [기존 도서 재개방 #14](https://github.com/swkang87/kpg/issues/14) · [도로 편집과 도서 검산 #13](https://github.com/swkang87/kpg/issues/13) · [RP 수동 조정 #12](https://github.com/swkang87/kpg/issues/12) · [RP 사무실 확인 #11](https://github.com/swkang87/kpg/issues/11) · [Matic 실기 #10](https://github.com/swkang87/kpg/issues/10) · [직원 단지 과업 #8](https://github.com/swkang87/kpg/issues/8)

## KPG86-v1.0 · 86~90차 변경 횡단의 작도와 토공량을 한 화면에서 대조하기

기준판은 [KPG 0.85.0 · 468a491](https://github.com/swkang87/kpg/commit/468a491d8137adb2a1a5c1636c191be25ad1db1e)입니다. 이번 주에는 PIX4D 분석에 앞서 직원이 RP에서 해 오던 도로·단지 설계와 도서 확인 시간을 줄이는 일을 우선합니다. 이번 묶음의 목표는 직원 한 명이 도면과 토적표를 따로 찾아다니지 않고 변경 원인을 설명하고 검토용 도서를 출력하는 것입니다.

## 81~85차 결과와 남은 일

[구간 적용 계획 #21](https://github.com/swkang87/kpg/issues/21)에 따라 토적표에서 시작·끝과 직전·직후를 고르고 표준횡단의 바꿀 치수만 입력합니다. 적용 전 대상과 수동 면적·공제·구조물을 보고 전체 수량을 계산합니다. 저장하면 변경 사유와 비교표를 남기고 원래 단면으로 돌아옵니다. [직원용 실습](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/docs/road_mass_drawings.md) · [합성 시험](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/tests/test_mass_range.py)

- 설계 아스콘 12 cm를 15 cm로 바꾼 두 단면과 뒤 연결 구간을 확인했습니다. 두 도서를 다시 풀어 24개 단면을 재계산하고 각 판의 발행 DXF를 검산했습니다. 원도서 29개 파일은 동일했습니다. 이전 판의 사유와 노상 수동 0㎡를 유지했습니다. 0.80.0에서 두 단면을 따로 편집한 결과와 0.85.0에서 한 번에 적용한 결과가 12개 단면의 수량과 노선 합계에서 일치했습니다.
- 로컬 공개 시험 3,453건, 별도로 실행한 비공개 회귀 12건, 소스 ZIP의 편집·도서 관련 시험 85건이 통과했습니다. Ubuntu와 Windows의 Python 3.11·3.13에서도 각각 공개 시험 3,453건이 통과했습니다. Windows 한글 경로에서 압축 해제 후 구간 적용·비교표·재계산을 확인했습니다. [자동 시험](https://github.com/swkang87/kpg/actions/runs/49276467716) · [Windows 압축판](https://github.com/swkang87/kpg/actions/runs/49276467723)
- 사내 RP의 실제 출력, ZWCAD에서 문자·레이어·축척 확인, 독립 과업의 물량과 직원 작업시간은 아직 확인하지 못했습니다. [RP 작업 순서 #11](https://github.com/swkang87/kpg/issues/11)과 [수동값 #12](https://github.com/swkang87/kpg/issues/12)에 관련 의견을 계속 모읍니다. 원도와 작업 기록은 사내에 둡니다.

## 기존 기능에서 이어갈 부분

현재 [단면 비교표](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/kpg/mass_review_page.py)에 이미 이전 토공선과 변경 토공선, 현재 공종별 채택량, 앞뒤 구간이 있습니다. [당초·변경 엑셀](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/kpg/mass_forms.py)도 공종별 수량을 대조합니다. 그런데 40 m 직후의 경우 중앙선에서 두 선이 3 cm 차이 나도 노상 채택량이 두 판 모두 0㎡입니다. 60 m에서는 두 선이 같고 구간량만 바뀝니다. 직원 입장에서 원인이 다른 두 경우를 곧바로 구분할 수 있어야 합니다.

[이전 판 연결 코드](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/kpg/road_drawing_changes.py)는 이전 토공선과 합계만 단면에 남깁니다. 새 도서에는 대조 가능한 직전 판의 공종별 산출·자동·수동·채택값과 사유를 필요한 만큼만 함께 기록합니다. 직전 판의 직전 판까지 계속 복제하지 않습니다. 기존 도서는 있는 정보로 계속 열고, 누락된 이전 상세값은 미확인으로 표시합니다.

| 차수 | 직원이 할 일 | 구현과 완료 조건 |
|---|---|---|
| 86 | 당초·변경 중 한 단면 고르기 | 기존 도서의 변경표에서 측점과 직전·직후를 유지한 채 토적표 상세와 횡단 장을 오갑니다. 잘못된 판이나 위치가 다른 측선은 연결하지 않습니다. 앞 단면이 다르면 구간 증감은 비웁니다. |
| 87 | 두 토공선의 차이 읽기 | 기존 비교 그림에 변경부 확대와 같은 횡거리의 전후 표고·차이를 표시합니다. 좌우 범위가 다르면 외삽하지 않습니다. 수직벽은 표고 범위를 보입니다. 확대 표시와 도면 출력 축척을 구분합니다. |
| 88 | 수량이 달라진 이유 찾기 | 자동 면적이 달라졌어도 수동값이 우선한 경우, 반올림, 앞 단면 변경, 공제, 누계 변화를 나란히 확인합니다. 증감의 근거가 없으면 원인을 추정하지 않습니다. |
| 89 | RP에서 보던 횡단과 대조하기 | 같은 측선의 토공선·지반선·구조물과 수량표를 비교하고 기존 서식 설정에서 선·문자·치수 배치를 맞춥니다. RP 출력 견본이 없는 항목은 현장 확인으로 남깁니다. 기존 도곽을 건드리지 않고 검토용 대조표에서만 강조합니다. |
| 90 | 변경과 구간 영향을 묶어 출력하기 | 변경표에서 선택한 단면을 도서 순서로 묶어 검토용 PDF를 만듭니다. 40 m 직후·50 m·60 m가 한 번씩 나오고 원판과 변경판의 DXF·엑셀이 보존되어야 합니다. 한글 경로에 푼 Windows 실행판에서 다시 확인합니다. |

## 합성 시험에서 직원이 답할 질문

0.85.0 실습의 40 m 직후와 50 m에만 아스콘 0.15 m를 적용합니다. 기존 포장 폐기물은 두 판 모두 24㎥입니다. 원본 지형과 계획고는 바뀌지 않습니다.

| 위치 | 토공선 중앙 표고 | 면적과 구간의 해석 |
|---|---|---|
| 40 m 직전 | 변경 없음 | 앞 구간 성토 43.95㎥ 유지. 직전~직후 연장 0 m |
| 40 m 직후 | 99.60 → 99.57 m | 노상 자동 1.66 → 1.38㎡. 수동 0㎡ 유지로 채택 면적 증감 없음 |
| 50 m | 99.60 → 99.57 m | 절토 산출 4.105325 → 4.402325㎡. 채택 4.11 → 4.40㎡. 앞 구간 절토 20.55 → 22.00㎥ |
| 60 m | 변경 없음 | 전체 절토 면적 10.39㎡ 유지. 앞 구간 절토 72.50 → 73.95㎥. 이 중 토사만 보면 69.70 → 71.15㎥ |
| 종점 | 변경 없음 | 노선 절토 1,250.10 → 1,253.00㎥. 환산 누계 668.25 → 670.92㎥ |

양단면평균법에 따라 0.29㎡ × 10 m ÷ 2 = 1.45㎥가 두 구간에 각각 반영됩니다. 60 m에서 토사만 읽으면 총절토량과 다릅니다. 공종과 합계의 단위와 포함 범위를 함께 보여 줍니다. 이 값들은 합성 시험값입니다.

## 실무 확인과 범위

[RP 적용 원칙](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/docs/rp_workflow.md)에 따라 직원이 쓰는 메뉴와 작도 관행은 같은 입력으로 확인한 뒤 반영합니다. 필요한 자료는 동일 측점의 RP 출력 한 장과 토적표, 수동 보정 전후 화면, ZWCAD에서 출력한 가로·세로 길이입니다. 같은 작업에서의 측점 재입력 횟수와 대기 제외 시간을 [기록지](https://github.com/swkang87/kpg/blob/468a491d8137adb2a1a5c1636c191be25ad1db1e/docs/road_mass_time.csv)에 적습니다. 산출물은 기존 화면을 확장한 전후 대조, 검토용 PDF, 실습 도서와 한 장 안내입니다.

계산식·반올림 규칙 변경, CAD 편집의 자동 채택, 범용 RP 파일 판독, PIX4D 분석은 제외합니다. 이후 91~100차는 현황도에서 계획 도서까지의 연결, 101~110차는 단지·옹벽·사면과 실제 과업 확인을 후보로 둡니다.
