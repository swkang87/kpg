# KPG50-v1.0 · 설계 독립 검증과 도입 판단

[계획서 전문과 Claude 회신](https://github.com/swkang87/kpg/issues/2) · [9쪽 PDF](plan.pdf) · [수식 검산표](checks.xlsx) · [재현 코드](replay_50.py) · [실행 결과](baseline.txt)

기준 코드는 [0.49.0 · f05a5c6](https://github.com/swkang87/kpg/tree/f05a5c6936ad681f442a72c2053bde46994d239a)입니다. 50차 작업 착수 전의 검토안이며, 49차 구현에 관한 의견은 [이슈 #1](https://github.com/swkang87/kpg/issues/1)에서 계속 확인합니다.

## 합성 입력으로 기준판을 확인하는 방법

개발 환경을 갖춘 저장소에서 이 계획서를 추가한 시점의 소스와 공개 예제를 사용합니다. 이전 기준 커밋에는 이 문서와 재현 파일이 없습니다. 아래 명령은 저장소 루트에서 실행합니다.

```sh
python docs/reviews/KPG50-v1.0/replay_50.py
```

- `50-1A`에서 같은 이력으로 관측 ID의 용도를 바꾸면 오류가 발생합니다. `50-1B`는 **보완 전 원래 지형**에서 새 이력 폴더를 최초 등록하는 경우입니다. 기존 이력을 지우지 않습니다. 보완 이력이 기록된 보완 지형의 이력 누락 검사와 구분합니다.
- 실행 결과에서 포장 독립점이 3개에서 4개로 증가합니다. 한 관측이 지면 분류 후와 보완 후 두 행에 들어갑니다. **기준판에서 잘못된 재사용을 재현해야 이 스크립트의 검사가 끝납니다.** 개선판에서는 이를 차단하는 별도 시험이 필요합니다.
- [도로·단지 예제](../../trial_projects.md)의 원판과 편집판을 미리 계산해 절토와 성토를 각각 대조합니다. 스크립트는 임시 폴더에서 합성 자료만 사용합니다.
- 검산표의 세 시트에서 단지, 구간 대조, 포장 철거를 확인합니다. 기본 입력이 합성 예제와 일치합니다. 실제 원표와 현장 시험은 별도입니다.

## 계획서 작성 중 확인한 범위

```sh
python -m pytest -q -m "not regression" tests/test_terrain_link.py tests/test_terrain_spans.py tests/test_trial_projects.py tests/test_design_audit.py tests/designcore/test_design_site.py tests/designcore/test_site.py tests/test_preflight_gate.py tests/test_design_regression.py
```

139건 통과, 선택한 모듈의 비공개 시험 2건 제외. 전체 회귀·Windows 압축판·Excel·ZWCAD 실기는 이번 검증에 포함하지 않았습니다.

[검토 지형 연결](../../terrain_link.md) · [원표 대조](../../design_audit.md) · [10건 종료 조건](../../preflight_gate.md) · [추가 2건](../../design_regression.md) · [공동 검토 절차](../README.md)

검산표는 LibreOffice 변환이 완료되지 않아 별도 수식 계산기인 Python의 `formulas` 1.3.4로 다시 계산했습니다. 수식 57개의 기본값과 세 시트에서 입력을 바꾼 뒤의 14개 결과를 확인했습니다. Microsoft Excel의 재계산·저장·인쇄는 50-4D에서 확인합니다.
