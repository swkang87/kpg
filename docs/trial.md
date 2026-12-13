# 설계 검산과 독립 시험 준비 · 0.50.0

이번 개발판은 보관자가 사전 조건을 등록하고 제출된 도로·단지 수량을 대조하는 명령을 제공한다. 실제 과업 적합성은 판정하지 않는다. 작업대장과 원도, 원표, 증빙, 실측 좌표, 도면, 사내 지문은 프로젝트 밖의 비공개 폴더에 둔다.

**0.51.0 이후**에는 [대장 증거·기준점·철거 검산과 예행연습](trial51.md)을 먼저 확인한다. 이전 명령을 유지한다. 별도 접수 기록과 조정 근거가 없는 관측은 독립 후보로 사용하지 않는다.

## 합성 자료로 먼저 실행하기

저장소 루트에서 실행한다. Windows 압축판은 압축을 푼 KPG 폴더에서 `python -m kpg`를 `KPG-CLI.cmd`로 바꾼다.

```text
python -m kpg design-trial demo --output "합성 단지 검산"
python -m kpg design-ground --project examples/design/ground.json --output "보완 영향권"
```

- `demo`는 임시 대장에 합성 시험을 등록하고 계산판을 접수한 뒤 원표를 개봉한다. 종료 코드 0은 예제의 수치 검산 성공이다. 자료를 배포하거나 현장 승인을 등록하지 않는다.
- `comparison.xlsx` 첫 장은 전체·사전 대상·대조 면적, 원표 수량 비교율, 구간 차이의 절댓값 합과 최대 위치를 보여 준다. 북측의 평면적은 820 ㎡, 절토는 820 × 1 + 50 × 1² = 870 ㎥다. 남측은 750 ㎡, 성토 750 ㎥다. 반대 공종 원표량은 0이므로 수량 비교율을 비운다.
- `intervals.csv`는 측점 전후와 제외 사유를, `design-audit-*/audit.json`과 그 폴더의 검산표는 원표 기입값과 양단면평균법 역산값·KPG값을 기록한다. `trial.json`은 공정별 미검토와 보류 항목까지 포함한다. 양수는 KPG가 더 크다는 뜻이다.
- `influence.csv`에서 각 검사점에 닿는 유효 삼각형과 최근접 지상기준점 거리를 확인한다. `influence_summary.csv`와 `ground.json`에는 공통 표본의 보완 전후 RMSE, 영향권 밖 표본과 단차 검토가 있다. 초지 3점은 모두 보완 영향권 안이다. 0.068254 m에서 0.017049 m로 감소해도 바깥 검증점은 0개다. 공유 변의 점은 한 번만 센다. 보완 면과 일반 면의 경계에 있는 점은 밖에서 제외한다.
- 지형의 원래 유효면을 확인하지 못하는 구판 절점 CSV는 기존 물량을 유지하고 미리보기 기록·도면·토적표에 경고를 남긴다. `calculated`는 계산 완료다. 검토자의 사유가 있어도 결측이나 관측 독립성 미확인은 계속 표시한다.

## 보관 대장과 관측 이력

보관자가 관리하는 PC와 입력자의 작업 공간을 분리한다. 보관자는 같은 좌표·표고 기준에서 사용하는 모든 관측 묶음을 한 대장에 둔다. 공개 예제의 0.02 m는 반올림 반례를 위한 시험값이다. 실제 허용값은 자료를 넘기기 전에 결정한다. 보관자의 쓰기 권한과 백업, 타임스탬프와 접수증 별도 보존은 사내 관리 절차로 보장해야 한다. SQLite와 SHA-256만으로는 신원, 최초 시각, 대장 전체의 과거 사본 복원을 판별할 수 없다.

```text
python -m kpg design-trial init --registry "보관.db" --project "대장설정.json"
python -m kpg design-trial bundle --registry "보관.db" --source "원관측 식별명"
python -m kpg design-ground --project "표고검증.json" --output "접수결과" --registry "보관.db" --bundle 발급ID
python -m kpg design-trial verify --registry "보관.db" --bundle 발급ID --history "관측이력"
```

1. `examples/design/trial_registry.json`의 필드에 담당자·좌표계·수직 기준·m 단위와 수평 및 표고차 허용값을 넣는다. `init`은 기존 파일을 덮어쓰지 않는다. 대장이 없을 때 새 파일을 만들어 이력을 대신할 수 없다.
2. [지형 연결 절차](terrain_link.md)를 따라 `tin_link`와 승인한 기준 지형을 선택한다. 관측 CSV의 마지막 열에 `observation_id`를 추가한다. 등록 설정의 `observation_history`에는 `{"path":"관측이력","initialize":true}`를 넣고 최초 접수 이후에는 `initialize`를 끈다. 이력 전체를 옮겨야 한다. 구판 기록은 접수 전 참고 계산으로 둔다.
3. 대장은 전체 묶음의 위치·표고를 대조한다. 과거 사용점과 근접하면 자동 접수를 보류한다. `--proofs`로 새 관측 ID별 `observed_at`(시간대 포함), `instrument`, `operator`, `raw_sha256`, `reviewer`, `reason`을 지정할 수 있다. 현장에서 재관측 원본을 직접 대조한 보관자만 사용한다. 동일 이력 안에서 이미 사용한 ID와 동일 좌표의 용도 변경 금지는 그대로 유지한다.
4. `verify`는 현지 사본의 마지막 순번·지문을 최신 접수와 비교한다. 분기한 4번끼리 충돌하면 먼저 접수한 것만 유효하다. 내용과 조건까지 같은 4번 재전송은 중복 등록하지 않는다. 실패나 중단 시 접수증과 현지 이력을 각각 확인하고 복구 전까지 독립 채점을 보류한다.
5. `policy.min_checks`는 3 이상이다. `policy.surface_min_checks`에 예를 들어 `{"초지":6,"수풀":8}`처럼 더 높은 하한을 지정한다. `policy.gcp_radius_m`를 미리 정한 경우 반경 안의 통계도 제시한다. 중복 반경은 한 번만 센다. 거리만으로 보정 영향을 확정하지 않는다. 관측 접수증이 있더라도 지형이 구판이거나 전달이 보류된 경우 독립 후보가 되지 않는다.

## 정답을 분리한 현황 DXF 인계

보관자가 원도 검토 후 `design-trial handoff --source "원도.dxf" --project "대응.json" --output "사본검토"`를 실행한다. 입력자는 원도와 대응표를 받지 않는다.

```json
{
  "source_sha256": "원도 SHA-256으로 교체",
  "operator": "입력 담당",
  "reviewer": "사본 검토 담당",
  "existing": ["2F"],
  "exclude": {"30": "계획선"}
}
```

핸들은 사전 확인한 원도의 값으로 교체한다. `holder.json`은 보관자만 열람한다. `ready=true`이면 `input/existing.dxf`만 전달한다. m 단위 모형에서 승인한 선·점·원·원호·폭 없는 경량 폴리선만 새 파일에 쓴다. 원도 레이어명·주석·속성·외부 참조를 복제하지 않는다. 배치·동결·꺼진 레이어는 제외 근거를 남긴다. 분류되지 않은 문자와 블록 삽입, 지원하지 않는 방향·폭·두께 등은 보류한다. 좌표·단위와 사본 도형을 다시 대조한다. 도형에 계획 정보가 섞였는지는 담당자가 재확인한다. 이 기능은 일반 도면 편집용 원도 사본을 대체하지 않는다.

## 최초판 접수와 개봉

`examples/design/trial_protocol.json`은 합성 사전 등록 예시다. `trial_reference.csv`는 독립 해석해로 작성한 예시 원표다. 실자료는 같은 열의 비공개 CSV 또는 단일 시트 XLSX로 준비한다. 원표·기준 횡단·작업 기록 경로는 보관자에게만 제공한다.

```text
python -m kpg design-trial freeze --registry "보관.db" --project "사전등록.json"
python -m kpg design-trial submit --registry "보관.db" --trial 시험ID --source "계산결과" --work "시간.json"
python -m kpg design-trial open --registry "보관.db" --trial 시험ID --output "개봉"
```

- `freeze`는 설계 입력과 연결 파일, 정리 원표 및 검토 기준을 고정한다. 원표는 개봉 전 바이트 지문만 계산한다. `scope`는 노선 또는 블록별 계산 순서다. 각 단면의 `extent`는 앞 구간의 연장(m) 또는 본체 면적(㎡)이다. 첫 단면은 null, 동일 측점 직전·직후는 0을 쓴다. 사전 제외 구간에는 `exclude`에 근거를 쓴다. 연장 기준은 누가거리 차이다.
- `limits.extent_rate`와 공종별 `volume_rate`는 0~1, `max_abs_m3`는 절토·성토 각각의 구간별 절대차 허용값이다. 연장·면적과 공종별 원표 수량의 하한을 동시에 확인한다. 원표가 0일 때는 절대 차이를 본다. 원표 누락·미산정·범위 불일치는 0으로 치환하지 않는다. 비교율이 충분해도 원인 미결 사항은 보류한다.
- 기존 단지 재현은 `mode=reproduction`으로 등록한다. 첫 대조 후 담당자가 전 구간을 확인하고 `design-trial review-site --registry "보관.db" --trial 시험ID --reviewer "검토 담당" --reason "근거"`를 기록한다. 합성 모드로는 이 단계를 통과할 수 없다. 실제 원자료 여부와 미사용 현장 선정은 보관자 책임이다.
- `mode=independent` 등록은 기존 단지 검토 후 진행한다. `adjusted`나 `exposed`가 참이거나 보관자와 입력자가 같거나 대장 내 현장 ID·기준 지형·원표 중복이면 조정용으로 기록한다. 새 사본을 만들기 전 원도 열람 이력을 포함한다. 설계에는 `existing_only`를 사용한다. `observation`에는 `ground.json`의 `receipt` 중 `bundle`, `sequence`, `sha256`만 옮긴다. 등록한 지형의 지문과 표본 하한이 같아야 한다. 지형을 바꾼 경우 새로 확인한다.
- 독립 시험은 `sections`에 기준 횡단 JSON 경로를, `section_limits`에 `endpoint_m`, `direction_deg`, `height_m`, `step_m`, `area_m2`를 지정한다. 기준 횡단은 설계와 같은 `horizontal_crs`, `vertical_datum`, `length_unit` 및 `sections` 목록이다. 각 행에 `line`, `station_m`, `face`, `e_m`, `n_m`, `right_e`, `right_n`, `ground`, `design`을 쓰고 철거가 있으면 `stripped`도 넣는다. 선은 [횡거리, 표고] 쌍의 목록이다. 횡단은 측선 끝점 실좌표·방향, 공통 폭 표고차, 단차, 외측 끝과 단면적을 대조한다. 도로 `fieldbook`을 별도 지정하면 야장 겹침 도면도 생성한다.
- `submit`은 `design-road` 또는 `design-site`의 결과 폴더를 받는다. `--work`는 선택 항목이다. `examples/design/trial_time.json`에 숙련도·사전 지식·수행 순서와 작업 구간을 기록한다. 작업시간과 기계 대기의 중복은 방법별 전체 시간에서 한 번만 센다. 추가 제출 파일 경로는 시간 기록의 `artifacts` 배열에 넣는다. 계산 내용 지문과 제출물 파일 지문을 분리한다. 입력·원표·최초판은 접수한 위치에 보존한다.
- 개봉할 때 `open`은 기본적으로 최초판을 다시 확인한다. 이후 접수본은 `--submission 2`처럼 선택한다. 개봉 후 `--adjustments`에 `{"exclude":[{"line":"북측","item":"cut","interval":1,"reason":"추가 검토"}]}`를 넣으면 첫 구간을 조정용 비교에서만 제외한다. 원래 분모와 최초 결과는 유지한다. 실제 `open`의 보류 종료 코드 3과 `demo`의 합성 검산 성공을 구분한다.

## 도입 판정을 위해 남은 기록

| 단계 | 확보할 증거 | 확인 전 상태 |
|---|---|---|
| 단지 재현 | 과거 단지 1건 이상, 원표 셀·계산식과 차이 사유, 담당자 확인 | 합성 검산만 완료 |
| 독립 시험 | 조정에 쓰지 않은 도로 2건·단지 1건, 사전 허용값과 기준 판본, 단계별 실제 시간 | 미검토 |
| 배포 | 한글 경로의 실제 Windows 압축판, 원표 10건 개발·실행판 반복 대조와 관로·피복 2건, Excel 전체 재계산 | 실기 대기 |
| 발행 | ZWCAD 해칭 편집·미러·재저장 후 검수, 1/500에서 50 m가 100 mm인지 실측 | 보류 |
| 사진측량 | 같은 M4E 원본과 픽셀 마킹으로 ODX A/B와 PIX4Dmatic을 별도 비교 | 설계 시험과 별도 |

실측 생략이나 납품 가능 여부를 자동으로 승인하지 않는다. 해당 과업에서 적용할 철거 관통 처리, 기준 판본과 검토 책임자를 먼저 정한다. 실제 좌표와 원표는 공개 저장소나 검토 이슈에 올리지 않는다.
