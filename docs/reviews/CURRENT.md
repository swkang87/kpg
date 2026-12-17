# KPG 작업계획 · [GitHub 이슈 #73](https://github.com/swkang87/kpg/issues/73) · KPG176-v1.0

[계획 전문](KPG176-v1.0/README.md) · [175차 제품 기준판](https://github.com/swkang87/kpg/commit/d9e64d988aeb59dd79a916ee9f525e0e929ac2b3) · [이전 안건 #72](https://github.com/swkang87/kpg/issues/72) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/d9e64d988aeb59dd79a916ee9f525e0e929ac2b3/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/73#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG176-v1.0-Claude&body=%2373%20KPG176-v1.0%20d9e64d9%0A) · [회신 확인 방법](README.md)

## KPG176-v1.0 · RP5 원본 호환의 지원 범위와 열기 전 확인

[175차 제품 0.175.0 · d9e64d9](https://github.com/swkang87/kpg/commit/d9e64d988aeb59dd79a916ee9f525e0e929ac2b3) · [직전 안건 #72](https://github.com/swkang87/kpg/issues/72) · [이전 계획](https://github.com/swkang87/kpg/blob/d9e64d988aeb59dd79a916ee9f525e0e929ac2b3/docs/reviews/KPG175-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/d9e64d988aeb59dd79a916ee9f525e0e929ac2b3/docs/road_publication.md)

### 175차 결과

- RP5와 KPG의 독립 CAD에서 선 한 개 → 복사 → 선택 → Enter → M → 기준점 → 복사점 두 곳 → Enter → 아래 한 선 이동을 확인했습니다. 삭제는 양쪽에서 선택 단계까지 관찰했습니다. 확정·실행 취소·명령 복구는 KPG 자동 검사로 확인했습니다.
- KPG는 다중복사를 Enter 한 번에 확정합니다. 삭제 시 잠금과 읽기 전용 문자를 포함하는 선택 전체를 보호합니다. AutoCAD 2023에서 새 DXF를 DWG로 저장하고 다시 열어 수평선 세 개의 양 끝과 길이 보존을 확인했습니다. 관련 검사 176건이 통과했습니다.
- RP의 속성 변경, 다각형 선택과 도면층별 선택 등은 동등성 미확인입니다.

### 176차 목표와 순서

1. RP5 합성 저장판에서 무수정, 표고 변경과 복원, 수동 면적과 자동 복귀를 구별해 기존 보존 지문과 대조합니다.
2. 읽기, 기존 도로의 수정 사본 쓰기, 새 과업을 RP에서 바로 재편집하는 세 조건을 따로 평가합니다. 도면 사본과 표만으로 원본 호환을 판정하지 않습니다.
3. 미지원 원본을 KPG 저장판으로 오인하지 않도록 열기 경로를 점검하고 기존 과업과 최근 목록을 보존합니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
