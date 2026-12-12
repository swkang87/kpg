# 46-18 · 개발판과 Windows 압축 해제판의 회귀 종료 판정

[최초 등록](preflight_baseline.md)을 마친 비공개 기준판으로 검수 계산을 다시 실행한다. **두 환경에서 각각 10건씩 두 번 실행하고 `finish`가 종료 코드 0을 반환해야 회귀 종료 조건을 충족한다.** 보류 사유를 똑같이 재현해도 해당 사유의 현장 검토는 남는다. 이 시험은 납품 승인, Excel 재계산, Windows 화면이나 CAD 인쇄 확인을 대신하지 않는다.

원표, 설정, 파일 지문, 이동용 사본, 실행 기록과 산출물은 모두 비공개다. 접근권한을 제한한 별도 폴더에서 다루고 공개 저장소, 배포 ZIP, 공개 CI에는 넣지 않는다. 이동용 사본에는 원본과 기존 대조표가 들어가며 기준 파일에는 최초 등록 장비의 경로도 남아 있다. 아래 경로는 예시다. 매번 새 출력 경로를 지정하고 단계별 종료 코드를 확인한다.

## 1. 개발판 실행과 입력 사본 준비

등록판의 원래 경로를 읽을 수 있는 장비에서 소스 루트로 이동한다. 아래는 0.46.1에 등록한 기준판을 0.46.2로 대조하는 예시다. 같은 버전의 기준판을 사용하면 `--from-version`을 생략한다.

```sh
python -m kpg.preflight_gate collect --private /secure/original/private --from-version 0.46.1 --target development --output /secure/development
python -m kpg.preflight_gate transfer --private /secure/original/private --output /secure/transfer
```

- `collect`는 pytest를 호출하지 않고 검수를 실제로 수행한다. `1`, `2`에 각각 번호별 실행 폴더를 남기며 산출물을 확인한 후 `run.json`, `run.sha256`을 기록한다. 수집 성공만으로 종료 판정을 내리지 않는다.
- `transfer`는 기존 기준판을 다시 산정하지 않는다. 등록한 `baseline`과 번호별 `private` 설정 파일을 바이트 그대로 복사하고 원표·근거 파일·도면·고정 변환본을 지문으로 식별해 `payload`에 모은다. 출력한 기준 SHA-256은 최초 결과 등록 시 별도로 보관한 지문과 대조한다.
- 두 환경에서 프로그램은 고정한 입력을 임시 폴더에 복사하고 실행용 설정의 파일 경로만 바꾼다. 무결성 검증에는 원래 등록한 설정과 실행 설정의 지문을 둘 다 쓴다. 이동 사본은 등록 장비의 절대경로를 따라가지 않는다. XLS 변환본을 고정한 프로젝트의 시험 범위는 등록한 변환 사본을 재사용하는 과정까지다.

## 2. Windows 배포판에서 독립 실행

`transfer` 폴더 전체를 승인된 비공개 방법으로 Windows 장비로 옮긴다. 같은 버전과 소스의 실행판을 새 폴더에 압축 해제하고 `KPG-CLI.cmd`가 있는 위치의 PowerShell에서 실행한다.

```powershell
.\runtime\python.exe -B -X utf8 -m kpg.preflight_gate collect --target windows --private D:\검수\transfer\private --from-version 0.46.1 --output D:\검수\windows
if ($LASTEXITCODE -ne 0) { throw "압축 해제판 검수 수집 실패" }
```

`--target`은 실제 환경을 확인한다. 운영체제, 임베디드 Python 격리 모드, 실행기와 모듈의 위치, 전용 경로 설정과 실행 스크립트를 검사한다. Linux나 Windows 일반 개발용 Python에서 `--target windows`를 지정하면 실패한다. Windows 장비나 배포판이 없으면 종료 판정을 보류한다.

## 3. 대조

Windows 결과 폴더 전체를 비공개로 옮겨 개발판에서 실행한다. 반대로 개발판 결과와 이동 사본을 Windows에 옮겨 동봉된 Python에서 실행해도 된다. `--private`에는 원래 등록판 또는 이동 사본의 `private`을 지정한다. 입력과 두 결과 폴더 모두 파일 내용을 보존해 이동한다.

```sh
python -m kpg.preflight_gate finish --private /secure/original/private --from-version 0.46.1 --development /secure/development --windows /secure/windows
```

- 비공개 경로가 없거나 기준 지문이 다르면 실패한다. `--private` 대신 `KPG_PREFLIGHT_PRIVATE` 환경 변수도 사용한다.
- 개발판·압축 해제판의 구분, 프로그램 버전과 검수 관련 소스 지문, 기준 결과 지문, 두 회차의 01~10번 결과를 다시 읽는다. 건너뜀·실패·누락·중복, 손상된 기록, 개별 산출물 지문 변경은 실패다. 매회 생성된 XLSX나 PNG의 바이트가 다른 환경과 같을 필요는 없다.
- 등록 결과 대 실행 결과, 같은 환경의 두 실행, 두 환경 사이의 각 실행을 비교한다. 단위가 `m3`인 구간·합계의 저장값과 검산값, 차이 및 대안 계산값, 도면 대입에 의한 인접 구간 체적과 증감만 **절대 차이 0.000001 ㎥ 이하**를 허용한다. 상대오차는 쓰지 않는다. 면적, 거리, 공란과 0의 구분, 단위 불명의 추적값, 요약 문구 및 보류 사유의 코드·위치·상세·순서는 정확히 일치해야 한다.
- `--from-version`은 등록 결과 전체의 버전을 검증한 뒤 보고서 최상위 `version`만 현재 실행 버전과 따로 대조한다. 두 환경의 새 보고서는 모두 현재 프로그램 버전이어야 한다. 결과 기준판은 바뀌지 않는다.
- 파일 지문은 손상·누락 확인용이다. 기록과 지문을 함께 위조하는 경우까지 판별하는 전자서명 기능은 없다. 현장 책임자는 배포본 출처, 실행 장비와 결과 이송 경로를 확인하고 원래 등록 지문을 분리 보관한다.

## 기존 검사와 기준판 변경

기존 `preflight_baseline check`의 기본 엄격 비교와 일반 pytest의 선택 실행은 유지한다. 이전 판에 대한 아래 명령은 명시한 보고서 버전 차이만 허용한다. 이 검사에는 체적 허용오차가 없다. 비공개 경로가 없을 때 회귀 pytest는 건너뛸 수 있으므로 종료 판단에는 위의 `finish`를 쓴다.

```sh
python -m kpg.preflight_baseline check --private /secure/original/private --from-version 0.46.1
KPG_PREFLIGHT_PRIVATE=/secure/original/private KPG_PREFLIGHT_FROM_VERSION=0.46.1 python -m pytest -q -m regression tests/test_preflight_regression.py
```

같은 입력과 설정으로 다른 계산 결과를 새 기준으로 채택할 때만 담당자가 차이를 검토한 다음 별도 명령을 실행한다. 이전 기준을 덮어쓰지 않는다.

```sh
python -m kpg.preflight_gate revise --private /secure/original/private --output /secure/revised --reason "검토한 변경 근거" --reviewer "검토자 식별자"
```

`revise`는 동일 입력으로 다시 계산한 두 실행이 서로 재현되는지 확인하고 새 계산 결과에 이전 기준 지문, 사유, 검토자, 실행 버전과 시각을 기록한다. 이후 `/secure/revised/private`로 양쪽 실행과 종료 대조를 다시 진행한다. 기존 설정이나 원표 자체가 달라졌다면 별도 자료로 최초 등록부터 진행한다.
