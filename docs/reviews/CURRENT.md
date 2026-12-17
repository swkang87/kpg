# KPG 작업계획 · [GitHub 이슈 #69](https://github.com/swkang87/kpg/issues/69) · KPG172-v1.0

[계획 전문](KPG172-v1.0/README.md) · [171차 제품 기준판](https://github.com/swkang87/kpg/commit/f9db941b085985d6d82bbb6d5a68aef9ecfe588d) · [이전 안건 #68](https://github.com/swkang87/kpg/issues/68) · [직전 계획 고정 링크](https://github.com/swkang87/kpg/blob/f9db941b085985d6d82bbb6d5a68aef9ecfe588d/docs/reviews/CURRENT.md)

[의견 남기기](https://github.com/swkang87/kpg/issues/69#issuecomment-new) · [연결 이슈 초안](https://github.com/swkang87/kpg/issues/new?title=KPG172-v1.0-Claude&body=%2369%20KPG172-v1.0%20f9db941%0A) · [회신 확인 방법](README.md)

## KPG172-v1.0 · 횡단면도 토공표의 구성과 선종류·문자·출력 양식

[171차 제품 0.171.0 · f9db941](https://github.com/swkang87/kpg/commit/f9db941b085985d6d82bbb6d5a68aef9ecfe588d) · [직전 안건 #68](https://github.com/swkang87/kpg/issues/68) · [이전 계획](https://github.com/swkang87/kpg/blob/f9db941b085985d6d82bbb6d5a68aef9ecfe588d/docs/reviews/KPG171-v1.0/README.md) · [도면과 토적표](https://github.com/swkang87/kpg/blob/f9db941b085985d6d82bbb6d5a68aef9ecfe588d/docs/road_publication.md)

### 171차 결과

- RP5 MR에서 기본값으로 한 줄 세 단면이 배치됐습니다. 한 줄 두 단면을 입력했을 때 남는 한 단면이 같은 장 오른쪽에 놓였습니다. F7로 한 줄을 지정하고 10 m를 선택한 뒤 F6으로 20 m가 빠지고 F5로 복귀했습니다. 다시 F6 후 다음장 도면 배치에서 20 m만 확인했습니다.
- KPG에서 자동 체크, 장 끝 F5·F6, 선택 복원과 넓은 단면 선택을 보완했습니다. 실제 창에서 기본값·단면 이동·다음 장·실행 취소·다시 실행·F2와 F3을 확인했습니다. 수동번호의 장수 변경은 차단합니다. RP의 불연속 수동번호 이동은 미확인입니다.
- AutoCAD 2023 명령행에서 기본 한 줄과 세 줄은 각각 지반점 15개·고유 선분 12개·주요 문자 기준점 12개, 마지막 장은 5개·4개·4개 일치했습니다. 1/100 양측 연장 평탄 절토 합성판에 한정합니다. 43단면 중 5개를 선택한 불연속 번호의 장별 발행에서 추가 측점과 직전·직후가 보존됐습니다. 도면 단위·표 전체·선 중복은 다릅니다.
- 관련 검사 160건이 통과했습니다. 직원 첫 사용과 실제 업무 자료는 대기 중입니다.

### 172차 목표와 순서

1. RP5 기본판과 마지막 한 단면 DWG에서 토공표의 병합 칸과 실제 선분, 주요 문자 기준점·높이와 선종류를 확인합니다.
2. KPG의 기존 토공표 표시·숨김과 전체·토적표없이·토적표만 흐름에 반영합니다. 공종판의 입력 원값·채택값과 미산정 공종을 구분하고 추정 수량을 채우지 않습니다.
3. AutoCAD 2023에서 저장 후 재개한 결과를 대조합니다. 단위·폰트·공종 차이와 검증 범위를 기록하고 기존 발행판 재검사를 유지합니다.

### 확인 범위

직원 첫 사용과 실제 업무 도면 검증은 대기 중입니다. 합성 사본만 사용하며 설치 및 전역 설정 변경, RP5 업데이트와 연속 DWG 오류 재현, 계산서 미리보기는 제외합니다. 사내 화면과 원도는 공개하지 않습니다. 수량 계산 변경 또는 사무실 배포 직전에 공동 검토를 요청합니다.
