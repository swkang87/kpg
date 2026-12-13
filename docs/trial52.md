# 52차 단지 원표 재현과 신규 도로 검산 · 0.52.0

## 1. 두 가지 연습

**현장 작업 → 단지 원표 재현 → 합성 단지 열기**에서 새 폴더를 선택한다. 두 번째 탭에서 보류된 한 행을 선택해 구간 양끝의 설계·기준 단면과 수식을 확인한다. 첫 번째 탭에서 예제 폴더의 `submitted.txt`를 제출 근거로 선택하고 `수량!G3`, 반영값 150, 검토자, 제출본 위치를 입력해 다시 실행한다. 실자료 작업은 대화창을 닫고 새로 연다.

명령행에서는 다음 두 명령으로 연습한다. Windows 압축판에서 `python -m kpg` 부분은 `KPG-CLI.cmd`로 쓴다. 모든 예제 수치와 한계는 합성 시험 전용이다.

```text
python -m kpg design-trial site-demo --output "연습"
python -m kpg design-trial road-demo --output "연습"
```

| 예제 | 먼저 열 파일 | 확인할 결과 |
|---|---|---|
| 단지 원표 연습 | `stages.json`의 pending 및 resolved 폴더 안 `검토표.xlsx` | 단면 12개, 공종별 24행. 수동 계산으로 남은 148 ㎥와 재계산한 150 ㎥를 함께 보존한다. 제출본과 대조 후 보류 1행이 해소된다. |
| 도로 두 단계 연습 | `summary.json`의 comparison 폴더 안 `comparison.xlsx` | 20 m 구간의 폭 3 m 포장을 0.100 m와 0.105 m 깊이로 철거한다. 6.0 → 6.3 ㎥, 절대차 0.3 ㎥는 1 ㎥ 이내이나 차율 5%가 2%를 넘어 보류한다. |
| 별도 평면 검산 | 같은 `summary.json`의 width | 100 m 연장의 기존 3 m를 6 m로 확장한다. 계획 600 ㎡, 추가 300 ㎡다. 위 20 m의 철거량과 합산하지 않는다. |

`road-demo`의 종료 코드 0은 예상한 보류가 재현됐음을 뜻한다. 합성 결과는 실단지 검토 이력을 만들지 않는다.

## 2. 단지 원표를 처음 대조할 때

1. 원본을 보존한다. XLSX는 저장한 그대로의 파일과 별도로 전체 재계산해 저장한 XLSX 사본을 준비한다. KPG는 수식을 실행하지 않는다. XLS는 [기존 검수 절차](preflight_gate.md)로 승인한 `converted.xlsx`와 `meta.json` 폴더를 지정한다. 이 경우 계산 방식·표시 정밀도·반복 계산 설정은 변환본에서만 읽는다. XLS 원본 설정은 미확인으로 남긴다. 표시 정밀도로 이미 저장한 값에서 소실된 자릿수는 복원할 수 없다.
2. 원표와 원도 판, 평면도, 야장, 기준 횡단, 기준 지형, 산정·공제 근거, KPG의 `site.json`을 지정한다. 판이 다르면 대응 근거를 적는다. 횡단 허용값은 측선 끝점(m), 방향(도), 높이(m), 단차(m), 면적(㎡) 순이다. 미입력은 미검토로 남긴다.
3. 블록 ID와 절토·성토별로 시트, 처음·끝 행 번호, 측점·전후·면적·거리·구간량의 열 문자를 지정한다. 첫 행 거리와 구간량은 공란, 이후는 앞 행과 연결된 값이다. 전후는 일반·직전·직후 또는 single·before·after를 쓴다. 전후 열 생략은 모두 일반인 경우에만 쓴다. 역방향에서는 연결 구간을 함께 뒤집고 직전과 직후를 교환한다.
4. 별도 재계산 사본과 값·수식이 다르거나 양옆의 같은 상대 참조 수식 사이에 상수·다른 수식이 있으면 해당 근거를 확인한다. 첫 행과 마지막 행의 수기 수정, 양쪽 식이 제각각인 구간은 사람이 확인해야 한다. 함수명과 계산 설정은 원인 조사용이다.
5. 제출 PDF나 내역서 등 실제 반영값을 보여 주는 별도 파일과 해당 셀의 값·검토자·위치를 남긴다. 저장값·재계산값 어느 쪽과도 맞지 않는 값은 자동 채택하지 않는다. 파일 내용의 진위와 반영 위치는 검토자가 대조한다. 원표를 고쳐 덮어쓰지 않는다.

`mapping.json`과 `resolved.json`이 입력 예시다. 설정 내 상대 경로는 해당 JSON 위치를 기준으로 읽는다. 단지 연습 폴더에서 실제 폴더명을 넣어 실행한다.

```text
python -m kpg design-trial site-import --project mapping.json --output "1차 확인"
python -m kpg design-trial site-import --project resolved.json --output "제출본 대조"
python -m kpg design-trial site-repeat --intake "완료한 결과 폴더/intake.json" --project trial_site.json --output "재실행"
```

`site-import`는 보류 시 종료 코드 3을 반환한다. 결과에는 `intake.json`, `reference.csv`, 검토표, 보존 사본과 설계 대조 근거가 있다. `site-repeat`는 입력 지문을 확인하고 설계를 다시 계산해 단면·구간·블록 합계를 대조한다. `repeat.json`을 보존한다. 담당자 분리와 원자료의 적합성은 따로 확인한다. 실단지 재현 계획에 `intake`로 해당 JSON을 연결할 때는 같은 원표 CSV·기준 단면·지형·계산 결과를 사용한다. 기존 직접 입력 CSV 검토 경로도 유지한다.

## 3. 조정점과 독립 검사점 대조

[51차 합성 연습](trial51.md)으로 생성한 `보관자/controls.json`이 예시다. ODX와 PIX4Dmatic의 사진측량 조정 기록에는 검토자가 원자료와 대조해 만든 아래 두 UTF-8 CSV와 처리 기록의 사용 점 수가 필요하다. `point_check`에 `survey`와 `usage`의 `path`·`sha256`, `used_count`를 둔다.

| 표 | 열 | 단위·역할 |
|---|---|---|
| 원측량 정리표 | `name,observation_id,role,e_m,n_m,z_m` | 동·북·표고 m, gcp 또는 check |
| 사진별 사용표 | `name,role,axes,photo,reason` | used·unused·check, 조정 축과 사진명, 미사용 사유 |

```text
python -m kpg design-trial check-points --project "보관자/controls.json" --output "점 대조"
```

사진별 기록과 점 개수를 구분한다. 원측량 근거 누락, 사유 없는 미사용, 같은 좌표의 다른 점명, 개명·축 반전 의심, 용도 충돌, 점 수 불일치는 등록 전에 확인한다. 보류 시 종료 코드 3이다. 좌표 비교는 기록 단위에 따른 기존 한계를 쓴다. 사진 처리 프로그램의 원본 보고서에서 역할을 자동으로 추측하지 않는다. 조정 기록과 원자료를 계속 보존한다.

## 4. 신규 도로의 과업 조건과 설계판 고정

보관자가 [기존 대장·현황 인계 절차](trial.md)를 먼저 진행한다. `road-demo`로 생성된 `보관자/prepare.json`이 설정 예시다. 완결된 연습 대장에 같은 시험을 중복 등록하지 않는다. 새 과업의 대장·계획을 준비해 아래의 시험 ID와 전체 순번을 실제 출력값으로 바꾼다. 대장에 접근하는 명령은 보관자가 수행한다. 입력자에게는 승인된 현황과 설계 입력만 전달한다.

```text
python -m kpg design-trial prepare --registry "보관.db" --project prepare.json
python -m kpg design-trial candidate --registry "보관.db" --trial 시험ID --project A.json --output "계산"
python -m kpg design-trial candidate --registry "보관.db" --trial 시험ID --project B.json --output "계산"
python -m kpg design-trial history --registry "보관.db" --trial 시험ID
python -m kpg design-trial lock --registry "보관.db" --trial 시험ID --number 3 --reason "선정 근거" --output "선정판"
```

- 1단계에서 `plan`에 설계판을 뺀 범위·기준·원표·단면·공제·허용값과 인계 기록을 넣고 `terrain`, `delivery`, `standards_file`, `templates_file`을 지정한다. 사전에 등록한 조건과 파일 내용을 다시 확인한다.
- `candidate`로 계산한 각 판의 지문과 순번을 남긴다. 대장 밖에서 임의로 계산한 이력까지 파악할 수는 없다. 2단계에서 해당 시험의 후보 한 개를 사유와 함께 선정하고 다시 계산한다. `submit`에는 이때 출력한 결과 경로를 쓴다. 순서는 대장의 전체 순번으로 정한다.
- 변경은 원판 파일을 보존하고 새 사본과 `prepare --parent 원시험ID --reason "변경 근거"`로 조정 시험을 만든다. 원판의 판정을 소급 수정하지 않는다. 실제 단지 재현에 대한 검토 이력이 있어야 신규 독립 시험을 등록할 수 있다.

## 5. 개봉과 총량 판정의 변경

독립 시험의 `open`에는 `--receipt "입력자 별도 보관.json"`으로 해당 시험의 마지막 제출 접수증 사본을 제시한다. 입력자는 제출 시 별도 계정·복구 범위에 보존한다. 자동 기록 폴더 안의 파일, 연결 파일과 과거 순번은 증거로 인정하지 않는다. 접수증이 없으면 독립 개봉을 중단한다. 독립 자격을 포기할 때만 `--adjusted-only`를 지정한다. 충돌하는 증거를 무시할 수 없다. 프로그램이 저장장치 분리와 계정 권한을 인증하지는 않는다.

총량 절대차와 차율은 원정밀도 KPG 구간량에서 원표 기입량을 뺀 차이의 합으로 판정한다. 원표 합계가 차율의 분모다. 공종별 구간 판정과 기입 차이 합에는 등록한 반올림·절사를 유지한다. 예를 들어 1.049 ㎥를 1.0 ㎥로 기록한 400구간의 기입 차이는 0이지만 원차이는 +19.6 ㎥, +4.9%다.

독립적인 최근접 반올림이라는 근거가 있을 때만 `rounding`의 `mode=nearest`, `digits`, `basis`와 선택값 `allowance_k`를 사전 등록한다. 양·음 차이가 모두 있는 경우에만 절대차 한도에 `k × 기록 단위 × √(대조 구간 수 / 12)`를 더한다. 기본 여유량은 0이다. 차율, 절사, 한 방향 편차에는 더하지 않는다. 양방향 편차가 있다는 사실만으로 독립 오차를 증명할 수 없다.

## 실무 확인

실제 단지 한 건의 원표·계산 설정·제출 근거와 담당자 재현, 처리 기록 원본, 분리 계정과 복구 시험, Windows 사내 환경의 비공개 회귀, Excel·ZWCAD 편집과 종이 축척, 신규 독립 현장 대조는 별도다. 검토표와 예제는 현장 승인서가 아니다.
