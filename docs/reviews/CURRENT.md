# KPG 작업계획 · [GitHub 이슈 #42](https://github.com/swkang87/kpg/issues/42) · KPG145-v1.0

[계획 전문](KPG145-v1.0/README.md) · [144차 제품 기준판](https://github.com/swkang87/kpg/commit/4ed9a4d0ba43bf9d4b101b277ab4b39eeb9a234a) · [이전 안건 #41](https://github.com/swkang87/kpg/issues/41) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/4ed9a4d0ba43bf9d4b101b277ab4b39eeb9a234a/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/42#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG145-v1.0-Claude&body=%2342%20KPG145-v1.0%204ed9a4d%0A) · [회신 확인 방법](README.md)

## KPG145-v1.0 · 설계와 독립 CAD 간 평면·종단·횡단 연결

[144차 제품 0.144.0 · 4ed9a4d](https://github.com/swkang87/kpg/commit/4ed9a4d0ba43bf9d4b101b277ab4b39eeb9a234a) · [직전 안건 #41](https://github.com/swkang87/kpg/issues/41) · [이전 계획](https://github.com/swkang87/kpg/blob/4ed9a4d0ba43bf9d4b101b277ab4b39eeb9a234a/docs/reviews/KPG144-v1.0/README.md) · [독립 CAD 설명](https://github.com/swkang87/kpg/blob/4ed9a4d0ba43bf9d4b101b277ab4b39eeb9a234a/docs/cad.md)

### 144차 결과

- 벡터수정의 선택, Enter, 기준점, 복사점 순서를 양쪽에서 직접 확인했습니다. 창걸침으로 세 도형을 골라 RP5의 실제 변위를 KPG에 입력했습니다. 양쪽 저장판의 여섯 도형은 좌표, 반지름, 각도, 도면층과 종류를 소수점 7자리로 대조했을 때 일치했습니다.
- AutoCAD 2023 명령행에서 두 판을 각각 편집·저장·재개해 여섯 도형과 추가선 한 개씩을 확인했습니다. 단위 미지정에서 m로 바뀌는 현상은 양쪽 모두 같습니다.
- KPG에 이동·복사, 숫자 회전·축척, 끝점·중간점·중심점·사분점, F8 직각 이동, 도면층 추가와 색 지정이 연결됐습니다. 관련 검사 27건 통과입니다. RP5의 모든 수정 명령과 스냅을 대조한 범위는 아닙니다.
- RP5 CAD의 RP 메뉴에서 평면 및 종횡단 텍스트파일 지원을 열었습니다. 프로젝트·도로, 변환 방향, 파일 종류를 구분하고 종단 계획의 활성 상태가 방향에 따라 달랐습니다. 파일 변환은 실행하지 않았습니다.

### 145차 목표와 순서

| 순서 | 작업 | 확인 기준 |
|---|---|---|
| 145-1 | 도로 주창과 독립 CAD 연결 | 현재 도로와 측점을 표시합니다. 직선부 평면, 종단 계획 절점, 현재 횡단을 구별하고 설계에서 CAD로 옮깁니다. |
| 145-2 | 선택한 도형의 설계 반영 | m 단위의 모델 공간에서 평면 E/N, 종단 누가거리·계획고와 횡단 중심거리·표고를 구분합니다. 다른 종류나 미확정 좌표의 오적용을 차단합니다. |
| 145-3 | 미리보기와 취소 | 수량과 대상 위치를 먼저 제시합니다. 확인 후 기존 편집 이력과 새 판 저장 경로만 사용합니다. 취소, 원도 보존, 측점 복귀를 검사합니다. |
| 145-4 | 실기 검증 | 합성 설계와 DXF를 사용합니다. AutoCAD 2023에서 형상과 단위, 편집 후 재개를 구분해 검증합니다. |

146차는 출력과 외부 CAD 호환을 우선합니다. RP5 텍스트 형식과 원본 파일 호환은 독립 검증이 필요합니다.

### 확인 범위

직원 첫 사용은 대기 중입니다. 지반 갱신·선택 재계산·기존 포장 철거·사면 대조와 NRP 왕복은 별개로 추적합니다. 합성 사본으로만 검증합니다. RP5 업데이트, 설치·전역 설정 변경, 업무 원본과 오류가 반복된 미리보기는 제외합니다. 원도와 화면은 사내에서 보관합니다. 계산 변경 또는 배포 직전에 공동 검토를 요청합니다.
