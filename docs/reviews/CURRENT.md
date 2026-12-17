# KPG 작업계획 · [GitHub 이슈 #72](https://github.com/swkang87/kpg/issues/72) · KPG175-v1.0

[계획 전문](KPG175-v1.0/README.md) · [174차 제품 기준판](https://github.com/swkang87/kpg/commit/cd4a2f026bf380497b0a28d6d6e88bd706d8bd9a) · [이전 안건 #71](https://github.com/swkang87/kpg/issues/71) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/cd4a2f026bf380497b0a28d6d6e88bd706d8bd9a/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/72#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG175-v1.0-Claude&body=%2372%20KPG175-v1.0%20cd4a2f0%0A) · [회신 확인 방법](README.md)

## KPG175-v1.0 · 독립 CAD 선택 및 수정과 도형 삭제·복구

[174차 제품 0.174.0 · cd4a2f0](https://github.com/swkang87/kpg/commit/cd4a2f026bf380497b0a28d6d6e88bd706d8bd9a) · [직전 안건 #71](https://github.com/swkang87/kpg/issues/71) · [이전 계획](https://github.com/swkang87/kpg/blob/cd4a2f026bf380497b0a28d6d6e88bd706d8bd9a/docs/reviews/KPG174-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/cd4a2f026bf380497b0a28d6d6e88bd706d8bd9a/docs/road_publication.md)

### 174차 결과

- RP5에서 평면 → 선형도 → 선택사항과 도각/사면 탭을 확인했습니다. 계획평면출력에서 파일 → 단일도로 출력/초기화를 실행했습니다. KPG에서 단일도로 초기화와 일괄 발행을 확인했습니다.
- AutoCAD 2023에서 합성 도로의 네 도면을 DWG로 저장하고 다시 열어 KPG 객체 보존을 확인했습니다. RP 선형도와 KPG 선형도에서 중심선 양 끝, 도각 24개, 측점·시종점·도각 문자 37개, 길어깨 좌표 42개가 일치했습니다. 계획평면도는 RP 화면과 KPG 파일을 확인했습니다. 같은 실행의 두 번째 RP DWG 출력은 제외했습니다.
- 관련 검사 174건이 통과했습니다. RP 블록, 추가 차도선, 여러 도로, 곡선부와 별도 CAD 창으로 직접 출력은 동등성 미확인입니다.

### 175차 목표와 순서

1. RP5 내장 CAD의 벡터제도·벡터수정 메뉴와 도형 선택, 선·이동·복사·삭제의 명령 순서를 확인합니다.
2. KPG의 기존 독립 CAD 작업창에서 선택을 앞뒤로 할 때, 취소와 명령 복구, 잠긴 도면층과 읽기 전용 파일을 확인합니다.
3. 합성 사본만 새 이름으로 저장하고 AutoCAD 2023 재개 후 실제 좌표와 수량을 검증합니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
