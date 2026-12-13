# KPG50-v1.0 · 설계 독립 검증과 도입 판단

[초판 전문과 Claude 회신](https://github.com/swkang87/kpg/issues/2) · [초판 9쪽 PDF](plan.pdf) · [수식 검산표](checks.xlsx) · [재현 코드](replay_50.py) · [실행 결과](baseline.txt)

기준 코드는 [0.49.0 · f05a5c6](https://github.com/swkang87/kpg/tree/f05a5c6936ad681f442a72c2053bde46994d239a)입니다. 50차 작업 착수 전의 검토안이며, 49차 구현에 관한 의견은 [이슈 #1](https://github.com/swkang87/kpg/issues/1)에서 계속 확인합니다.

## 두 번째 검토 반영본

[12쪽 PDF](reviewed-2.pdf) · [49차 확인 의견](https://github.com/swkang87/kpg/issues/1#issuecomment-7667074112) · [50차 재검토 의견](https://github.com/swkang87/kpg/issues/2#issuecomment-7667073974) · [재현 코드](recheck2.py) · [실행 결과](recheck2.txt)

- **50-1F**는 같은 원지형에 새 점명과 ID, 뒤집은 행 순서 및 반올림한 좌표를 넣어 확인했습니다. 기존 이력이라도 동쪽 좌표가 1 mm 달라지면 검사점을 다시 집계했습니다. CSV를 다시 작성한 시험이며 Excel을 실행하지 않았습니다.
- **50-5D**는 공개 예제의 검사점과 보완한 면의 겹침을 대조했습니다. 초지 3점은 모두 보완 면에 있습니다. 한 점이 두 면에 걸쳐도 한 번만 셉니다. 보완 후의 오차 감소를 보완 전 지형의 실측 생략 근거로 사용할 수 없습니다.
- **50-6B**는 합성 예제의 산식 검산입니다. 연장 95%를 비교해도 원표 절토량은 60%만 대조하는 경우입니다. 공종별 수량 비율의 분모가 0이면 비율을 내지 않습니다.
- **50-2**에서 원도 역할 확정은 보관자 또는 입력과 분리된 제3자에게 맡깁니다. 독립 시험 입력자는 검수한 사본을 사용합니다.

![초지 검사점과 보완 범위](influence.png)

저장소 루트에서 실행할 수 있습니다. 첫 명령은 0.49.0의 현재 동작과 합성 산식을 재현합니다. 두 번째 명령은 관련 모듈의 기존 시험입니다.

```sh
python docs/reviews/KPG50-v1.0/recheck2.py
python -m pytest -q -rs -m 'not regression' tests/test_terrain_link.py tests/test_terrain_spans.py tests/test_road_sheets.py tests/test_design_sheets.py tests/test_design_ledger.py tests/test_ledger_sources.py tests/test_trial_projects.py tests/test_plan.py tests/test_design_audit.py tests/test_design_regression.py tests/test_preflight_gate.py tests/designcore/test_design_ground.py tests/designcore/test_ground_features.py tests/test_design_coverage.py
```

**219건 통과, 비공개 회귀 2건 제외.** 직전 검토의 시험도 포함한 수입니다. 전체 회귀와 실제 Windows·Excel·ZWCAD 실기는 이번 검증 범위에 포함하지 않았습니다. 50차 인수시험은 계획 단계입니다.

## 첫 번째 검토 반영본

[10쪽 PDF](reviewed.pdf) · [49차 재검토](https://github.com/swkang87/kpg/issues/1#issuecomment-7666734940) · [50차 회신](https://github.com/swkang87/kpg/issues/2#issuecomment-7666759261) · [최초 검토 자료](https://github.com/swkang87/kpg/blob/a07d6dee61da040c1df6a81a5d8b826e0be043f0/docs/reviews/CURRENT.md)

49-1C의 구판 경고 전달, 50-1E의 관측 이력 분기, 50-2C의 입력 사본·최초 접수, 50-6A의 비교 범위 고정을 추가했습니다. 최초 검토안과 원 이슈는 보존합니다. 이번 변경은 검토 기록이며 제품 버전은 0.49.0입니다.

### 재검토 결과 재현

[추가 재현 스크립트](recheck.py)와 [실행 기록](recheck.txt)은 합성 예제만 사용합니다. PySide6를 포함한 개발 환경과 PDF에서 문자를 추출할 Poppler의 `pdftotext`가 필요합니다. 이 시험은 기준판의 문제를 재현했을 때 끝나며 개선판의 합격 조건은 반영본을 따릅니다.

```sh
python docs/reviews/KPG50-v1.0/recheck.py
```

- **49-1C**에서 `road.json`과 `site.json`의 토적표 및 도서 출력을 확인합니다. 엑셀의 셀, DXF의 문자와 속성, PDF의 추출 텍스트에 공백을 제거한 뒤 경고가 있는지 대조합니다. 같은 토적표를 두 번 계산해 결과 지문을 비교하고 파일 집계에는 최초 출력만 사용합니다. 종이에서 눈으로 확인하는 시험은 별도입니다.
- **49-6C**는 삼각형을 유지한 채 메모리에서 기존 변의 제약 속성만 바꿉니다. 내부 변과 양쪽 구간이 공유하는 변의 구간 지문 변화를 구분합니다.
- **50-1E**는 동일 이력 세 건을 복제해 같은 보완을 수행하고 네 번째 기록에서 G07의 용도만 바꿉니다. 두 사본의 부모 지문은 같고 현재 지문은 다릅니다. 삼각망 절점에 놓인 S01은 기존 위치 검사에서 이미 거부됩니다.
- **50-2C**는 동결된 선과 배치 문자가 원도에 남아 있음을 확인합니다. 현황 역할 판독만으로는 정답 노출을 막을 수 없습니다. 배포 사본 재구성은 계획 단계입니다.

재검토 시 아래 11개 모듈에서 **146건 통과, 비공개 회귀 2건 선택 제외**를 확인했습니다. 여기에는 지형 13건이 포함됩니다. 전체 회귀와 실제 Windows·Excel·ZWCAD 실기는 이번 확인 범위에 포함하지 않았습니다.

```sh
python -m pytest -q -rs -m "not regression" tests/test_terrain_link.py tests/test_terrain_spans.py tests/test_road_sheets.py tests/test_design_sheets.py tests/test_design_ledger.py tests/test_ledger_sources.py tests/test_trial_projects.py tests/test_plan.py tests/test_design_audit.py tests/test_design_regression.py tests/test_preflight_gate.py
```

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
