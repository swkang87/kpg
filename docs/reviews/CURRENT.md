# KPG 작업계획 · [GitHub 이슈 #48](https://github.com/swkang87/kpg/issues/48) · KPG151-v1.0

[계획 전문](KPG151-v1.0/README.md) · [150차 제품 기준판](https://github.com/swkang87/kpg/commit/fc92cf7072828282585cd840a75baabd5595189b) · [이전 안건 #47](https://github.com/swkang87/kpg/issues/47) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/fc92cf7072828282585cd840a75baabd5595189b/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/48#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG151-v1.0-Claude&body=%2348%20KPG151-v1.0%20fc92cf7%0A) · [회신 확인 방법](README.md)

## KPG151-v1.0 · 횡단면도 도면번호 출력과 여러 장 확인

[150차 제품 0.150.0 · fc92cf7](https://github.com/swkang87/kpg/commit/fc92cf7072828282585cd840a75baabd5595189b) · [직전 안건 #47](https://github.com/swkang87/kpg/issues/47) · [이전 계획](https://github.com/swkang87/kpg/blob/fc92cf7072828282585cd840a75baabd5595189b/docs/reviews/KPG150-v1.0/README.md) · [도면과 토적표 발행](https://github.com/swkang87/kpg/blob/fc92cf7072828282585cd840a75baabd5595189b/docs/road_publication.md)

### 150차 결과

- RP5에서 직접 확인한 횡단면도 파일 메뉴의 배치 저장(F2), 불러오기(F3), 1~999 번호, 빈 목록 안내를 반영했습니다. RP에서 실제 배치 저장은 취소했습니다. 저장 범위와 중복 처리 방식은 KPG 기준입니다.
- 설계판별로 축척·범위·간격·단면 배치와 선택 측점을 분리했습니다. 원본 변경, 번호 중복, 배치 파일 변조 시 적용을 보류합니다. 설계판과 이미 발행한 도면은 유지합니다.
- 43단면 8장 중 4장의 200 m 직후 단면을 복원해 전체 단면 위치와 표가 저장 전과 같았습니다. AutoCAD 2023 명령행에서 전후 두 도면의 기존 객체 6,708개의 비교 항목과 추가 직선 두 개, mm 단위가 유지됐습니다. 관련 검사 49건이 통과했습니다.

### 151차 목표와 순서

1. RP5에서 확인한 파일 → 출력의 도면번호 출력선택(Shift+F1), 도면번호 더하기(Shift+F2)를 같은 위치에 둡니다. 기본값은 출력안함과 0입니다.
2. 자동·수동 번호와 가산값을 횡단면도에 적용합니다. RP에서 관찰하지 못한 번호 부여 규칙은 KPG 적용 범위로 구분합니다. 출력 전 점검에서 측점별 번호를 확인하고 번호 설정도 배치와 함께 복원합니다.
3. 실제 창에서 저장·재개·발행까지 확인합니다. 여러 장을 AutoCAD 2023으로 대조하고 이전 발행판 검증과 전체 검사를 진행합니다.

### 확인 범위

직원 첫 사용은 대기 중입니다. 지반 갱신·선택 재계산·기존 포장 철거·사면 대조와 NRP 왕복은 별개로 추적합니다. 합성 사본으로만 검증합니다. RP5 업데이트, 설치·전역 설정 변경, 업무 원본과 오류가 반복된 미리보기는 제외합니다. 원도와 화면은 사내에서 보관합니다. 계산 변경 또는 배포 직전에 공동 검토를 요청합니다.
