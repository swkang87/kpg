# 46-18 · 관로와 지형 피복률 추가 회귀

관로 공제와 지형 피복률 검산을 각각 두 번 실행해 등록한 수치, 계산 상태, 보류 이유와 비교한다. 보류로 등록한 사례는 동일한 근거로 보류돼야 한다. 판독 오류나 대상 파일 누락은 실패다. **이 두 사례는 [기존 열 건 및 Windows 압축 해제판 종료 판정](preflight_gate.md)과 별개다.** 재현에 성공해도 자료가 부족한 물량은 계속 미확정이다.

## 비공개 자료 구성과 최초 등록

저장소 밖의 비공개 상위 폴더에 다음 두 폴더를 둔다. 아래에서는 이 상위 폴더를 `$p`로 표시한다.

| 폴더 | 보관할 자료 |
| --- | --- |
| `pipe` | `design-pipe`용 `project.json`, 검토한 원본·도면·대조표 등 등록 근거 |
| `coverage` | `design-coverage`용 `project.json`, `points`가 지정하는 지형 CSV, 측점과 폭 및 표고 근거 |

두 폴더 아래의 모든 일반 파일을 지문으로 등록한다. 관로의 원표 검수 보고서(`ledger.file`)를 지정했다면 그 파일과 피복률의 지형 CSV는 경로를 따라 따로 확인한다. 지문 목록에만 적힌 외부 원본까지 자동으로 찾지는 않는다. 등록 대상 원본과 사본은 두 폴더 안에 모아 두고 링크를 사용하지 않는다. 등록 후 입력 폴더에 실행 결과나 임시 파일을 넣으면 입력 변경으로 실패한다.

다음은 PowerShell 예시다. 명령별 종료 코드를 확인한 후 다음 단계로 진행한다.

```powershell
$p = "D:\검산\추가사례"
python -m kpg.design_regression freeze --private $p
python -m kpg.design_regression record --private $p
```

1. `freeze`는 두 사례의 입력과 근거를 읽어 SHA-256 목록을 만든다.
2. `record`는 등록한 입력 지문을 재확인하고 각 검산을 최초 한 번 실행한다. 결과 JSON 본문과 파일별 지문을 등록한다. 이는 반복 검사의 비교 기준이며 권위 있는 설계 정답은 아니다. 실제 검산 결과를 미리 검토하고 미확정 사항과 가정을 확인한다.
3. `baseline`에 `design-inputs.json`, `design-results.json`과 각각의 `.sha256`이 생성된다. 프로그램은 기존 기준을 덮어쓰지 않는다. 등록 때 출력된 지문을 별도 접근권한으로 보관하고 기준 변경 시 새 상위 폴더에서 사유와 검토자를 기록한 후 재등록한다.

## 등록 후 반복 대조

```powershell
python -m kpg.design_regression check --private $p --output "D:\검산\추가회귀-01"
$env:KPG_DESIGN_PRIVATE = $p
python -m pytest -q -m regression tests/test_design_regression.py
Remove-Item Env:KPG_DESIGN_PRIVATE
```

- `check`는 등록 판본, 입력과 결과 지문을 먼저 검사한다. 새 출력 경로에 `pipe-1`, `coverage-1`, `pipe-2`, `coverage-2`를 생성하고 각 회차의 실제 결과를 보존한다. 판본 불일치, 등록 자료 손상이나 경로 누락은 재실행 전에도 실패할 수 있다.
- `check.json`의 `state`는 실행 대조 상태다. `matched`는 일치, `changed`는 차이, `failed`는 실행이나 산출물 확인 실패다. `status`는 실제 계산 판정이다. `review`도 기준판과 동일한 경우에만 일치로 기록한다. `differences`에는 등록값 대비, `repeat_differences`에는 1회차 대비 변경된 JSON 항목의 경로와 차이가 들어간다. 네 실행 모두 일치하고 입력과 등록 지문이 그대로일 때에만 종료 코드 0이다.
- 단위가 `_m3`으로 명시된 체적만 절대차 0.000001 ㎥까지 허용한다. 비율, 측점, 면적, 공란과 0, 누락 구간, 보류 사유 및 경고 목록은 정확히 비교한다. 관로 XLSX와 피복률 PNG의 파일 구조, 피복률 CSV의 행 수와 파일 지문도 확인한다. 그림 픽셀이나 Excel 화면의 동일성은 별도 검토한다.
- 회귀 pytest는 비공개 경로가 없으면 건너뛴다. `check`는 경로가 없으면 실패한다. 합성 검사는 `python -m pytest -q -m unit tests/test_design_regression.py`로 실행한다.

## 이전 프로그램 버전으로 등록한 결과와 대조

예를 들어 0.46.3에서 기준을 등록하고 0.47.0에서 대조할 때는 **기존 기준을 그대로 보존한다**. `freeze`와 `record`를 다시 실행하지 않는다. 열려 있는 PowerShell에서 `$p`에 기존 등록 폴더를 지정하고 빈 출력 경로를 사용한다.

```powershell
python -m kpg.design_regression check --private $p --from-version 0.46.3 --output "D:\검산\추가회귀-02"
$env:KPG_DESIGN_PRIVATE = $p
$env:KPG_DESIGN_FROM_VERSION = "0.46.3"
python -m pytest -q -m regression tests/test_design_regression.py
Remove-Item Env:KPG_DESIGN_FROM_VERSION
Remove-Item Env:KPG_DESIGN_PRIVATE
```

`check`에 두 설정이 있으면 명령행의 `--from-version`을 먼저 사용한다. 둘 다 없으면 실행 중인 버전과 같은 기준만 허용한다. 지정한 판본과 기준 파일 및 두 보고서의 버전이 모두 일치해야 한다. 새 보고서 네 건은 실행 중인 버전으로 작성됐는지 확인한다. 기준과 새 결과를 대조할 때만 보고서 최상위 `version`을 따로 처리한다. 중첩된 버전, 입력 지문, 수치, 보류 사유와 반복 실행의 비교 규칙은 그대로 적용한다. `check.json`의 `from_version`은 등록판이고 `version`은 실행판이다.

기준판·원본·검산 결과·실패 로그에는 비공개 정보가 담긴다. 모두 사내에서만 보관하고 공개 저장소나 배포판에는 넣지 않는다.
