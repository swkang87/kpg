# KPG 작업계획 · [GitHub 이슈 #74](https://github.com/swkang87/kpg/issues/74) · KPG177-v1.0

[계획 전문](KPG177-v1.0/README.md) · [176차 제품 기준판](https://github.com/swkang87/kpg/commit/8d56212141d54f54bfaaabdd11ff66389134ee9b) · [이전 안건 #73](https://github.com/swkang87/kpg/issues/73) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/8d56212141d54f54bfaaabdd11ff66389134ee9b/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/74#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG177-v1.0-Claude&body=%2374%20KPG177-v1.0%208d56212%0A) · [회신 확인 방법](README.md)

## KPG177-v1.0 · 설계 홈에서 새 과업·저장·재개와 도면 및 토적표 일괄 발행

[176차 제품 0.176.0 · 8d56212](https://github.com/swkang87/kpg/commit/8d56212141d54f54bfaaabdd11ff66389134ee9b) · [직전 안건 #73](https://github.com/swkang87/kpg/issues/73) · [이전 계획](https://github.com/swkang87/kpg/blob/8d56212141d54f54bfaaabdd11ff66389134ee9b/docs/reviews/KPG176-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/8d56212141d54f54bfaaabdd11ff66389134ee9b/docs/road_publication.md)

### 176차 결과

- RP5가 만든 합성본 16개의 보관 지문을 확인했습니다. 무수정 저장 한 쌍은 같았습니다. 같은 가운데 표고 변경을 서로 다른 조건의 두 판에서 비교하니 225바이트와 348바이트가 변했습니다. 표고를 되돌려 계산 결과가 복원된 사례에서도 원래 판과 35바이트가 달랐습니다. 특정 위치를 원본 필드로 단정할 근거가 부족합니다.
- RP 원본 읽기, 수정 사본 쓰기, KPG 신설 설계의 RP 재편집은 모두 미지원입니다. 원본 형식의 구조와 참조·재계산 규칙을 확인하기 전에는 직접 변환하지 않습니다. KPG 저장판 열기에서 RP 폴더를 골랐을 때의 안내와 편집 폐기 전 차단을 추가했습니다. 관련 검사 45건이 통과했습니다.

### 177차 목표와 순서

1. 새 설계 홈에서 합성 곡선 예제로 과업을 만들고 편집 및 저장 후 홈에서 이어 엽니다. 지형, 10 m 측점, 곡선부와 끝단을 확인합니다.
2. 같은 판으로 토적표와 선형도·계획평면도·종단면도·횡단면도를 만들고 원 과업과 재개본, CSV와 AutoCAD 2023 도면의 연결을 확인합니다.
3. 중단이나 출력 경로 문제가 있으면 기존 설계 창에서 고치고 재시험합니다. 직원 첫 사용 평가는 따로 남깁니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
