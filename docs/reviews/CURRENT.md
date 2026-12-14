# KPG 작업계획 · [GitHub 이슈 #26](https://github.com/swkang87/kpg/issues/26) · KPG111-v1.1

[계획 전문](KPG111-v1.1/README.md) · [RP 적용 원칙](../rp_workflow.md) · [검토 지형](../terrain_link.md) · [단지 계산](../design_site.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/26#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG111-v1.1-Claude&body=%2326%20KPG111-v1.1%20391bb35%0A) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/391bb35fa31b770a16799e00dfe040e30adbb103/docs/reviews/CURRENT.md)

[111~120차 단지 종단·횡단 위치 연결 원안 #25](https://github.com/swkang87/kpg/issues/25) · [101~110차 단지 블록 수정과 횡단·토적표 대조 #24](https://github.com/swkang87/kpg/issues/24) · [91~100차 계획과 공종별 도서 연결 #23](https://github.com/swkang87/kpg/issues/23) · [86~90차 변경 도서 대조 #22](https://github.com/swkang87/kpg/issues/22) · [81~85차 표준횡단 구간 적용 #21](https://github.com/swkang87/kpg/issues/21) · [76~80차 재검산 #20](https://github.com/swkang87/kpg/issues/20) · [원선과 수정선 대조 #19](https://github.com/swkang87/kpg/issues/19) · [발췌 검산에서 원 단면 복귀 #18](https://github.com/swkang87/kpg/issues/18) · [엑셀로 토공량 조정 #17](https://github.com/swkang87/kpg/issues/17) · [토공량조정 연속 입력 #16](https://github.com/swkang87/kpg/issues/16) · [공종별 토적표와 횡단도 검산 #15](https://github.com/swkang87/kpg/issues/15) · [기존 도서 재개방 #14](https://github.com/swkang87/kpg/issues/14) · [도로 편집과 도서 검산 #13](https://github.com/swkang87/kpg/issues/13) · [RP 수동 조정 #12](https://github.com/swkang87/kpg/issues/12) · [RP 사무실 확인 #11](https://github.com/swkang87/kpg/issues/11) · [Matic 실기 #10](https://github.com/swkang87/kpg/issues/10) · [직원 단지 과업 #8](https://github.com/swkang87/kpg/issues/8)

## KPG111-v1.1 · 111~120차 RP 숙련자의 첫 작업과 점군 기반 종횡단

[기준판 0.110.0 · 391bb35](https://github.com/swkang87/kpg/commit/391bb35fa31b770a16799e00dfe040e30adbb103) · [이전 안건 #25](https://github.com/swkang87/kpg/issues/25) · [RP 작업 순서 #11](https://github.com/swkang87/kpg/issues/11) · [수동 조정 #12](https://github.com/swkang87/kpg/issues/12)

**RP를 쓰던 직원이 KPG를 처음 열어도 별도 교육 없이 종횡단을 만들고 수정한 뒤 토적표와 도면까지 출력하는 것이 목표입니다.** 이미 처리한 점군은 같은 작업에서 지면 자료로 활용합니다. 평면도에 표고가 드문 구간에서 지반을 더 잘 표현할 수 있는지 실측으로 확인합니다.

## 이전 계획에서 바뀐 부분

[1.0 계획과 110차 검증 결과](https://github.com/swkang87/kpg/blob/391bb35fa31b770a16799e00dfe040e30adbb103/docs/reviews/KPG111-v1.0/README.md)를 보존합니다. 단지 위치 연동과 검토서에 앞서 도로 한 건에서 직원이 평소 쓰는 순서와 점군 지면 연결을 확인합니다. 단지의 동일 측점 구별, 종단 교차점과 횡단의 대응, 검토도 작성은 후반부에 이어갑니다. 기존 계산 결과와 사내 RP의 일치 여부, 직원의 첫 작업, 실제 점군의 정확도는 별도 확인 대상입니다.

## 작업 순서

| 차수 | 작업 | 확인할 결과 |
|---|---|---|
| 111 | RP 설치판에서 도로 한 건의 작업 순서와 KPG 메뉴 대조 | 자주 쓰는 메뉴의 위치·명칭·단축키·기본값·복귀 화면을 기록합니다. 설명서 근거와 실기 확인을 구분합니다. |
| 112 | 직원이 익숙한 메뉴에서 자동 종횡단 입력 시작 | 이미 선택한 도면, 선형, 진행 방향, 측점과 간격을 이어 씁니다. 같은 기능을 별도 화면에 중복해서 만들지 않습니다. |
| 113 | 같은 과업의 검토된 점군 지면 연결 | 현황도에서 시설물과 경계를 읽고 검토된 지면에서 지반선을 구합니다. 지면 출처, 단위와 표고 기준을 보여 줍니다. 이미 처리한 자료는 다시 찾거나 분류할 필요가 없어야 합니다. |
| 114 | 측구와 단차가 있는 횡단 확인 | 지면점·보간선·보완 실측점을 구분합니다. 포장과 측구 경계를 넘겨 평탄하게 만들거나 가려진 바닥을 추정해 확정하지 않습니다. |
| 115 | 횡단을 고치고 재계산 | 선택한 단면, 직전·직후, 수동 0과 삭제 후 복원, 앞뒤 구간량을 확인합니다. 실제 RP가 유지하는 값과 다른 부분을 기록합니다. |
| 116 | 동일한 조건으로 원인 구분 | 같은 지반에서 RP와 KPG 계산을 대조하고, 별도로 같은 계산기에서 지면 입력만 바꿔 실측과 대조합니다. |
| 117 | 도로와 단지에서 같은 위치로 이동 | 평면·종단·횡단·토적표를 연결합니다. 단지에서는 도심 종단과 실제로 만나는 횡거리를 사용합니다. |
| 118 | 검토도와 도서 출력 | 원판·변경판을 같은 위치에서 비교합니다. 선택 횡단과 위치도·종단을 묶고 전체 엑셀과 DXF로 연결합니다. |
| 119 | 한글 경로로 이동 후 다시 열기 | 두 판과 원자료가 보존되고 같은 단면에서 이어지는지 Windows 실행판에서 확인합니다. |
| 120 | RP 숙련자 첫 작업 관찰 | 절차 설명 없이 성과품까지 완성하는지 봅니다. 처음 막힌 조작부터 고치고 재시도는 별도로 기록합니다. |

## 확인 기준

- **직원 사용성** — 소규모 과업과 필요한 성과품만 알려 줍니다. 외부 안내 없이 정확한 결과를 출력했는지, 도움이나 재입력이 어디서 필요했는지, 대기 제외 작업시간을 [기록지](https://github.com/swkang87/kpg/blob/391bb35fa31b770a16799e00dfe040e30adbb103/docs/road_mass_time.csv)에 남깁니다. 실제 직원이 참여하지 않으면 자동 시험 결과와 현장 미확인을 구분합니다.
- **RP 재현** — 같은 지반·선형·계획·공제 조건으로 측선, 사면 끝과 소단, 단면적과 구간량, 수정 후 복귀를 확인합니다. 수량이 같아도 선이 다르면 도면 확인을 남깁니다. 미확인 기본값은 설치판에서 확인할 때까지 보류합니다.
- **점군의 효과** — 같은 현장, 같은 시기, 같은 측선에서 현황도 기반 지반과 점군 기반 지반을 각각 독립 실측 횡단과 비교합니다. 보완에 쓴 점은 채점에서 뺍니다. 공통 폭의 표고 오차, 원자료별 결측 폭, 경계석 상하단·측구 바닥 위치와 단차, 절·성토 차이를 포장·나지·초지·수풀별로 봅니다. 지면이 관측되지 않으면 보완 위치를 알립니다. 과업 허용값은 임의로 정하지 않습니다.

## 합성 시험과 제외 범위

[기존 100 m 지형 시험](https://github.com/swkang87/kpg/blob/391bb35fa31b770a16799e00dfe040e30adbb103/docs/terrain_link.md)에서 40 m와 50 m의 단면이 온전해도 양측 확장 구간 안에 2㎡가 비면 해당 구간과 전체량은 미산정으로 유지합니다. 유효 구간 절토 소계는 135㎥입니다. [두 블록 예제](https://github.com/swkang87/kpg/blob/391bb35fa31b770a16799e00dfe040e30adbb103/docs/design_site.md)의 20 m에서 B1 종단의 횡거리는 −12 m, B2는 +11.5 m입니다. 변경 후 B1 절토고 0.894 m와 B2 성토고 1.178 m, 종단이 지나지 않는 삼각형 모서리 시험 등 이전 안건의 수치 기준은 유지합니다.

산출물은 메뉴 대응표, 기존 설계 화면에서 이어지는 지면 선택과 단면 확인, 위치가 연결된 검토도, 실습 사본과 첫 작업 기록입니다. 신규 사진측량 엔진, 전용 파일 완전 호환, 옹벽 구조 설계, 실측 생략 자동 판정은 이번 범위에서 제외합니다. 실제 도면·측량값·직원 기록은 사내에 보관합니다.
