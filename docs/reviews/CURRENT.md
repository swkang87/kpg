# KPG 작업계획 · [GitHub 이슈 #53](https://github.com/swkang87/kpg/issues/53) · KPG156-v1.0

[계획 전문](KPG156-v1.0/README.md) · [155차 제품 기준판](https://github.com/swkang87/kpg/commit/5b2c0f83522a423db6bf61e4932be31677befd3a) · [이전 안건 #52](https://github.com/swkang87/kpg/issues/52) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/5b2c0f83522a423db6bf61e4932be31677befd3a/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/53#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG156-v1.0-Claude&body=%2353%20KPG156-v1.0%205b2c0f8%0A) · [회신 확인 방법](README.md)

## KPG156-v1.0 · 횡단면도 제목·측점과 표 수치의 문자 기준점 대조

[155차 제품 0.155.0 · 5b2c0f8](https://github.com/swkang87/kpg/commit/5b2c0f83522a423db6bf61e4932be31677befd3a) · [직전 안건 #52](https://github.com/swkang87/kpg/issues/52) · [이전 계획](https://github.com/swkang87/kpg/blob/5b2c0f83522a423db6bf61e4932be31677befd3a/docs/reviews/KPG155-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/5b2c0f83522a423db6bf61e4932be31677befd3a/docs/road_publication.md)

### 155차 결과

- RP5 측점정보의 17열과 선택·아래 방향키에 따른 단면 변화를 확인했습니다. KPG도 횡단 → 횡단계획 → 측점정보 보기에서 현재 행과 단면을 연결했습니다. 합성 10 m 지반고 100, 계획고 99.20, 구배 +2%, 절성고 -0.80 m가 같습니다. 근거가 없는 사면끝과 용지끝은 미확인입니다. RP5의 일괄 적용은 구현하지 않았습니다.
- 양쪽에서 한 장 한 단면으로 시작해 다음장 도면 배치를 누르면 10·20 m가 나란히 표시됩니다. KPG에서 20 m 토적표 확대, 이전 배치 복귀, Ctrl+PgDn 및 10 m 편집 복귀를 확인했습니다. 전 구간 절토는 108 ㎥입니다. 번호가 있는 배치는 재번호 없이 이동합니다.
- AutoCAD 2023 합성 삽입 실측에서 대상 mm일 때 RP5는 1000, KPG는 1이고 대상 m일 때 각각 1과 0.001입니다. 삽입 후 DWG 저장·재개로 확인했습니다. 단위는 유지했습니다. 관련 42건과 마지막 변경 후 신규 검사 4건이 통과했습니다.

### 156차 목표와 순서

1. RP5에서 출력한 합성 DWG를 기준으로 제목, 자동번호, 축척, 지반고·계획고·측점·토사 값을 대조합니다. 삽입점과 정렬점을 구분합니다.
2. 옛 발행판을 기존 서식으로 대조하고 새 도면의 문자 위치와 미리보기를 함께 맞춥니다. 임의 순서, 측점 직전·직후, 추가점과 도면번호를 유지합니다.
3. AutoCAD 2023에서 새 DXF를 편집·저장하고 다시 읽어 좌표, 정렬점과 수량을 확인합니다. 실측한 삽입 차이에 대한 사용자 안내와 별도 사본 처리는 다음 과제로 분리합니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
