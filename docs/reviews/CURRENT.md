# KPG 작업계획 · [GitHub 이슈 #51](https://github.com/swkang87/kpg/issues/51) · KPG154-v1.0

[계획 전문](KPG154-v1.0/README.md) · [153차 제품 기준판](https://github.com/swkang87/kpg/commit/f38fd1bb98e753be402796b6cc3252479a63ded9) · [이전 안건 #50](https://github.com/swkang87/kpg/issues/50) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/f38fd1bb98e753be402796b6cc3252479a63ded9/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/51#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG154-v1.0-Claude&body=%2351%20KPG154-v1.0%20f38fd1b%0A) · [회신 확인 방법](README.md)

## KPG154-v1.0 · 임의 횡단면 배치와 지정 측점 발행

[153차 제품 0.153.0 · f38fd1b](https://github.com/swkang87/kpg/commit/f38fd1bb98e753be402796b6cc3252479a63ded9) · [직전 안건 #50](https://github.com/swkang87/kpg/issues/50) · [이전 계획](https://github.com/swkang87/kpg/blob/f38fd1bb98e753be402796b6cc3252479a63ded9/docs/reviews/KPG153-v1.0/README.md) · [도면과 토적표 발행](https://github.com/swkang87/kpg/blob/f38fd1bb98e753be402796b6cc3252479a63ded9/docs/road_publication.md)

### 153차 결과

- RP5에서 보기 → 측점 이동(F4)에 0+10.0000을 입력하면 10 m와 20 m가 두 열로 표시됐습니다. 같은 시작측점 이동을 KPG에 연결했습니다. 개별 확대와 구분하고 직전·직후가 겹치면 목록에서 선택합니다.
- 새 횡단면도에서 자동출력과 더하기 30을 설정하면 RP5에서 확인한 첫 도면 제목 (30)을 표시합니다. 이후 장의 연번은 KPG 기준입니다. 기존 배치는 원래 규칙을 유지합니다. 도면배치의 영문 접근키는 DXF 출력 Alt+D와 충돌하지 않도록 B를 유지했습니다.
- 같은 평탄 지반·표시 옵션으로 1/100의 3단면과 수평 1/200·수직 1/100의 2단면을 대조했습니다. 두 CAD 도면에서 각각 읽은 중심 위치, 지반고 기준선 위치, 좌우 지반·경계·계획선 끝의 수평 위치와 표고차가 일치했습니다. RP5의 모든 작도 규칙을 확정한 것은 아닙니다.
- AutoCAD 2023 명령행에서 KPG 두 도면의 기존 객체 406개의 비교 항목과 추가 직선 두 개를 재확인했습니다. 저장판 전 구간 절토는 108 ㎥입니다. 관련 검사 54건이 통과했습니다.

### 154차 목표와 순서

1. 도면배치 → 임의 횡단면 배치(Ctrl+F5)에서 RP5로 직접 확인한 두 목록, 오른쪽 화살표 추가와 두 번 클릭 동작을 구현합니다. 선택 취소와 중복 방지, 전체 복원은 KPG에서 확인합니다.
2. 지정한 순서와 쪽·도면번호를 함께 보존합니다. 계산서는 기존의 측점 순서와 전 구간 합계를 유지합니다. 도면에 포함된 측점만 이동하고 편집기의 같은 단면으로 돌아갑니다.
3. 13 m 추가점과 직전·직후, 수동 채택값을 담은 긴 도로로 저장과 재개, 선택 발행, 기존 배치 검증, AutoCAD 2023 재개를 확인합니다. 실제 시험판 화면과 파일 시험을 구별합니다.

### 확인 범위

직원 첫 사용은 대기 중입니다. 지반 갱신·선택 재계산·기존 포장 철거·사면 대조와 NRP 왕복은 별개로 추적합니다. 합성 사본으로만 검증합니다. RP5 업데이트, 설치·전역 설정 변경, 업무 원본과 오류가 반복된 미리보기는 제외합니다. 원도와 화면은 사내에서 보관합니다. 계산 변경 또는 배포 직전에 공동 검토를 요청합니다.
