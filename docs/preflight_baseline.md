# 46-18 · 검수 기준 등록과 회귀 시험

원본·기존 대조표의 지문을 먼저 고정하고, 프로젝트와 보고서 기준을 차례로 등록한다. 각 프로젝트를 두 번 독립 실행해 수치, 계산 범위, 보류 사유가 달라졌는지 확인한다. **재현에 성공해도 보류 사항은 남는다.** 원표나 설계의 정확성, 최종 납품 가능 여부는 별도로 검토한다.

## 자료 보관

저장소와 배포 폴더 밖에 접근권한을 제한한 작업 폴더를 둔다. 아래 예시는 Windows PowerShell에서 소스 루트로 이동한 뒤 실행한다. 지정한 경로는 예시다.

- `private`에 `01.json`부터 `10.json`까지 프로젝트를 하나씩 둔다. 각 프로젝트의 `source`는 서로 다른 원표여야 한다. CAD가 있으면 `cad`의 각 `source`도 등록한다. 상대 경로는 해당 JSON 파일의 폴더를 기준으로 푼다.
- `frozen`으로 기존 XLS 변환본 폴더를 지정한 경우 `converted.xlsx`와 `meta.json` 두 파일을 함께 보관한다. 원표도 유지한다. 이 모드에서는 사전에 저장한 변환본을 사용하므로 변환 프로그램을 다시 실행하는 시험은 별도로 한다.
- `private`의 **형제 폴더** `baseline`에는 원본 절대경로, 지문과 비공개 보고서가 들어간다. 두 폴더와 원자료, 검수 결과, 실행 로그를 공개 저장소나 실행판에 넣지 않는다.

## 최초 등록

먼저 원본과 기존 대조표를 빠짐없이 열거한다. 아래 명령은 각 전용 폴더 아래의 모든 일반 파일을 포함한다. 변환본과 검수 결과는 원본 폴더 밖에 보관한다.

```powershell
$root = "D:\검수\기준판"
$p = Join-Path $root "private"
$original = (Get-ChildItem "$root\원본" -File -Recurse | Sort-Object FullName).FullName
$reference = (Get-ChildItem "$root\기존대조표" -File -Recurse | Sort-Object FullName).FullName
python -m kpg.preflight_baseline freeze --private $p --original $original --reference $reference
```

`freeze`는 원본과 대조표를 바이트 단위로 읽고 `inputs.json`에 파일명, 크기, SHA-256을 기록한다. 원표 셀을 읽거나 재계산하지 않는다. 이 단계에서 이전 결과의 **증거 파일**을 보존한다. 과거 결과를 현재 프로그램이 산출한 수치로 간주하지 않는다.

프로젝트 설정, 변환본과 연결된 도면을 검토한 후 다음 순서대로 실행한다. 실패 시 다음 단계로 넘어가기 전에 원인부터 확인한다.

```powershell
python -m kpg.preflight_baseline register --private $p
python -m kpg.preflight_baseline verify --private $p
python -m kpg.preflight_baseline record --private $p
```

| 명령 | 확인 및 보존 범위 |
|---|---|
| `register` | 원본·대조표 불변 여부를 다시 확인한다. 각 원표는 등록한 원본과 내용이 일치해야 한다. 프로젝트 설정과 연결된 원표·도면·지정 변환본의 지문을 `projects.json`에 기록한다. 파생 도면은 이 시점에 고정한다. |
| `verify` | 현재 파일과 등록한 입력 기준을 대조한다. 보고서 기준이 존재하면 해당 파일의 무결성과 연결된 설정 지문도 확인한다. 검수 계산은 실행하지 않는다. |
| `record` | 프로젝트마다 독립된 임시 폴더에서 실제 검수를 두 번 수행한다. 열 건 모두 재현된 경우에만 `results.json`에 비교용 보고서 본문, 지문, 두 실행의 변환본 지문을 기록한다. 임시 결과 폴더는 정리한다. |

각 단계의 JSON 옆에 `.sha256` 파일이 생긴다. 기존 기준을 덮어쓰거나 자동 갱신하지 않는다. 기록이 중단돼 한 파일만 남은 경우도 재등록을 막는다. 새 기준이 필요하면 기존 자료를 보존하고 별도 작업 폴더에서 등록한 뒤 변경 사유, 판본과 검토자를 남긴다. 지문과 기준 파일을 함께 바꾸는 공격에 대비해 각 단계의 출력 지문을 권한이 분리된 기록에도 보관한다.

## 변경 후 시험

```powershell
python -m pytest -q
python -m pytest -q -m unit
$env:KPG_PREFLIGHT_PRIVATE = $p
python -m pytest -q -m regression -rs
Remove-Item Env:KPG_PREFLIGHT_PRIVATE
```

기본 실행은 기존 일반 시험과 합성 시험을 수행하고 `regression`을 제외한다. `-m unit`은 해당 표식이 붙은 합성 시험만 선택한다. `-m regression`은 번호별로 열 건을 각각 두 번 재실행한다. 환경 변수 미지정은 경로 안내와 함께 건너뛰며, 경로를 지정했는데 파일이 누락되거나 기준이 달라지면 실패한다. 개별 번호는 테스트 ID로 선택할 수 있다.

```powershell
python -m kpg.preflight_baseline check --private $p
```

`check`는 같은 검사를 한 번에 수행하며 실패한 첫 지점에서 멈춘다. 두 실행 사이와 각 실행 후에 입력 변경을 검사한다. 보고서 JSON은 저장본과 반환값이 같아야 한다. 보류 사유의 코드·위치·상세·순서와 수량·공란·버전 등을 포함한 전체 내용을 등록 기준 및 반복 실행끼리 비교한다. 객체 키 순서는 무시하고 배열 순서는 유지한다. 매번 생성하는 XLSX의 내부 시각은 달라질 수 있어 `source.xlsx_sha256`은 따로 기록한다. 고정한 변환본을 쓰면 해당 파일과 이 값도 일치해야 한다. 결과 통합문서는 ZIP 구조와 손상을 확인한다. 도면 윤곽이 있으면 겹침 그림의 PNG 형식과 손상 여부도 확인한다. Excel의 표시 모양이나 CAD 그림의 픽셀 일치는 이 시험의 범위에 포함하지 않는다.
