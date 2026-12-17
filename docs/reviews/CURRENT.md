# KPG 작업계획 · [GitHub 이슈 #71](https://github.com/swkang87/kpg/issues/71) · KPG174-v1.0

[계획 전문](KPG174-v1.0/README.md) · [173차 제품 기준판](https://github.com/swkang87/kpg/commit/92c554cd80b01b819492300e0b9a1f26c77a4857) · [이전 안건 #70](https://github.com/swkang87/kpg/issues/70) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/92c554cd80b01b819492300e0b9a1f26c77a4857/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/71#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG174-v1.0-Claude&body=%2371%20KPG174-v1.0%2092c554c%0A) · [회신 확인 방법](README.md)

## KPG174-v1.0 · 평면선형도·계획평면도 작도 및 출력 경로

[173차 제품 0.173.0 · 92c554c](https://github.com/swkang87/kpg/commit/92c554cd80b01b819492300e0b9a1f26c77a4857) · [직전 안건 #70](https://github.com/swkang87/kpg/issues/70) · [이전 계획](https://github.com/swkang87/kpg/blob/92c554cd80b01b819492300e0b9a1f26c77a4857/docs/reviews/KPG173-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/92c554cd80b01b819492300e0b9a1f26c77a4857/docs/road_publication.md)

### 173차 결과

- 합성 직선의 RP5 종단면도에서 수평 1/1200, 수직 1/100, 자동 폴 최저점 94.00 m를 확인했습니다. KPG도 같은 구간에서 확인했습니다. 양쪽에서 F4로 10 m를 지정해 구간을 바꾸고 재진입·취소를 확인했습니다. KPG 도면 대화상자는 편집 복귀 시 10 m를 반환했습니다.
- 종단면도 기본자료에 텍스트 간격·높이맞춤을 반영했습니다. AutoCAD 2023 재개 기준 주요 표선 12개, 수직선 3개, 종단지반선·계획선 각 2개 및 비교한 제목·축척·수치표와 구배 문자 26개의 내용·높이·각도·정렬점이 일치했습니다. 문자 폭, 한글 낱자, 폴 편집, 인출선·구조물, 종곡선의 구배 표기와 전체 도면 동등성은 미확인입니다.
- 관련 검사 168건이 통과했습니다.

### 174차 목표와 순서

1. RP5의 평면선형도와 계획평면도 명령의 진입 순서와 기본 설정, 합성 도로의 표시 범위를 확인합니다.
2. KPG 평면선형도·계획평면도에 검증한 기본 설정과 작도 동작을 반영합니다. 방향과 실좌표, 거리 단위는 유지합니다.
3. AutoCAD 2023에서 도면별 재개 후 중심선·측점·경계·도각을 확인합니다. 확인되지 않은 차이와 다음 CAD 작업 범위를 구분합니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
