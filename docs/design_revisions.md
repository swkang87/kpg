# 33차 설계판 비교와 평면선형

같은 야장으로 과거 납품의 측점 구성과 전환점 채택 결과를 비교합니다. 계산과 출력은 명령행에서 진행합니다. [기본 야장 형식과 적용 기준](design.md), [Windows 실행 방법](windows_portable.md)도 참고하세요. 모든 예제의 수치와 계수는 합성 시험용입니다.

## 1. 비교표부터 열어 보기

소스 폴더에서 아래 명령을 실행합니다. Windows 휴대용 실행판은 `python -m kpg` 부분을 `.\KPG-CLI.cmd`로 바꾸세요.

```powershell
python -m kpg design-pair --project examples/design/design-v2.json --output "설계 결과"
```

새 `design-pair-…` 폴더의 **comparison.xlsx → 노선 증감**에서 다음 값을 확인합니다. 단위는 ㎥입니다. 노선은 서로 독립된 예제입니다.

| 노선 | 재현판 절토 / 성토 | 개선판 절토 / 성토 | 절토 증감 | 성토 증감 | 순토량(환산계수 미적용)의 증감 |
|---|---:|---:|---:|---:|---:|
| 전환 | 100 / 100 | 50 / 50 | −50 | −50 | 0 |
| 단차 | 80 / 0 | 80 / 0 | 0 | 0 | 0 |
| 혼합 | 20 / 20 | 20 / 20 | 0 | 0 | 0 |

**공통 구간**을 열면 전환 노선의 0~20 m가 한 행으로 나옵니다. 재현판은 구간 1개, 개선판은 0~10 m와 10~20 m의 구간 2개입니다. 후자의 절토는 50 + 0, 성토는 0 + 50입니다. **측점 대조**에서 10 m 행의 추가를 확인합니다. 20 m 행은 직전 측점이 바뀌어 **구간과 누가**에서 개별 구간 증감은 비우고 같은 기점부터의 누가 증감만 표시합니다. 단차 노선의 같은 10 m 직전·직후는 거리 0 m, 수량 0으로 남습니다.

## 2. 재현·개선판과 변경 전후 비교

[기존 v1 원본](../examples/design/design.json)은 수정할 필요가 없습니다. 해당 버전으로 검증하고 메모리에서만 v2로 바꿉니다. 전환점을 채택하려면 별도 사본의 `schema_version`을 `designcore/2`로 올리세요. [v2 예제](../examples/design/design-v2.json)와 [v2 스키마](../designcore/schema/design-v2.schema.json)를 참고하세요.

v1·v2에서 아래 다섯 항목은 모두 생략하거나 `null`로 둘 수 있습니다. 이 항목을 바꿔도 같은 야장과 입력 조건의 지문은 유지됩니다.

| 항목 | 사용법 |
|---|---|
| `base_revision` | 비교 기준이 된 판번호입니다. 생략하면 결과에는 원래 입력 판번호를 기록합니다. |
| `scenario_role` | `reproduction`은 재현판, `alternative`는 개선판입니다. v2의 `revision_kind`로는 각각 `reproduction`, `improvement`에 대응합니다. 두 항목이 모순되면 중단합니다. |
| `change_note` | 변경 사유를 토적표와 비교표에 남깁니다. 판을 나눌 때 시나리오를 지정한 메모는 해당 판에만 남습니다. |
| `quantity_policy.C`, `quantity_policy.L` | 각 계수를 독립적으로 지정합니다. 미입력은 미검토로 기록합니다. |

- `design-run`은 한 판만 생성합니다. `revision_kind`와 `scenario_role`을 모두 생략하면 적용된 정책에 따라 판 종류를 기록합니다. `reproduction`을 명시하면 정책은 `existing_only`로 고정되며 전환점을 추가하거나 명령행으로 정책을 바꿀 수 없습니다.
- `design-pair`는 원본 한 건을 읽어 **재현판**(`reproduction/`, R02-R)과 **개선판**(`improvement/`, R02-I)을 새로 만듭니다. 각 폴더에 `result.json`, `table.json`, `earthwork.xlsx`가 있습니다. 개선판은 `warn_and_suggest`를 쓰며 `accepted_transitions`로 명시한 후보만 채택합니다. 목록을 생략하거나 비우면 제안만 남아 두 판의 수량이 같습니다.
- `design-compare`는 이미 저장한 두 판을 같은 비교 함수로 대조합니다. 두 개선판의 계수만 바꿔 비교할 수도 있습니다. 새 계산 설정에는 고유한 `revision`을 지정하세요. 판번호 충돌, 결과 지문 불일치, 서로 다른 입력 지문은 거부합니다. 32차 이하의 결과는 기존 원본으로 다시 실행하세요.

예제에서 채택한 항목은 다음과 같습니다. 실제 현장에서는 이 구간명을 그대로 복사하지 마세요.

```json
{
  "accepted_transitions": [
    {"alignment_id": "전환", "start_id": "S0", "end_id": "S20"}
  ]
}
```

전폭의 높이 차가 같은 비율로 직선 변화하는 가정에서만 단면을 보간합니다. 지반·토공선의 유효 폭 안에 있는 꺾임을 보존하고 새 단면에 `TR_`로 시작하는 ID를 붙입니다. 원본 점 시트에는 **보간**이라고 표시합니다. 모호한 전환, 누락, 중복, 해당 후보가 없는 요청은 중단하며 한 판만 남기지 않습니다. 실측 검증 없이 현장 수량으로 확정하지 마세요.

PowerShell에서 방금 만든 한 쌍을 다시 비교할 수 있습니다. 아래 명령은 결과 폴더 중 가장 최근에 만든 한 쌍을 사용합니다.

```powershell
$pair = Get-ChildItem "설계 결과" -Directory -Filter "design-pair-*" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
python -m kpg design-compare --before "$($pair.FullName)/reproduction/result.json" --after "$($pair.FullName)/improvement/result.json" --output "대조 결과"
```

두 비교 명령은 같은 구조의 `comparison.json`과 `comparison.xlsx`를 냅니다. 증감은 **변경 후 − 변경 전**입니다. `rows`는 노선·측점 ID·직전/직후를 구별하고, `intervals`는 위치가 같은 공통 양끝 사이의 세부 구간량을 합산하며, `summaries`는 노선별 계수와 수량을 대조합니다. 결측 또는 비교 불가인 증감은 JSON의 null과 엑셀의 빈칸으로 남습니다. 미산정 구간이 있으면 종료 코드 3을 반환합니다.

| 기록 | 뜻 |
|---|---|
| input_sha256 | 검증한 원본별 SHA-256, 자료 ID와 역할, 단위·좌표 기준 등 입력 해석 조건, 도로/단지 구분의 지문. 파일 경로와 나열 순서, 계수와 채택 내역은 제외 |
| project_sha256 | 입력한 설계 JSON 파일 자체의 SHA-256 |
| revision_sha256 | 판번호, 적용 정책, 계산 행, 검토 기록과 프로그램 버전 등을 포함해 판 지문 자체를 제외한 결과의 지문 |

지문은 파일 혼동과 우발적 변경을 찾기 위한 값입니다. 원본 파일을 바꾸면 입력 지문도 달라집니다. 엑셀을 편집해도 판 기록에는 반영되지 않습니다. 변경한 설정으로 새 판을 계산하세요.

## 3. 환산계수와 임시 양식

`quantity_policy` 안에 `"C": 0.9`, `"L": 1.2`처럼 0보다 큰 유한한 수를 각각 선택 입력합니다. 근거가 없는 키는 생략하거나 `null`을 입력합니다. 0과 음수, 문자열은 거부합니다. **토량 검토** 시트에서 빠진 계수는 ‘미검토’, 입력한 계수는 ‘입력됨’으로 표시합니다. 계수가 없는 참고량은 비워 둡니다.

| 항목 | 계산 기준 | 개선판 전환 노선 예 |
|---|---|---:|
| C | 다짐 상태 체적 ÷ 자연 상태 체적 | 0.9 |
| L | 느슨한 상태 체적 ÷ 자연 상태 체적 | 1.2 |
| 절토의 다짐량 | 절토 × C | 45 ㎥ |
| 성토에 필요한 자연량 | 성토 ÷ C | 약 55.556 ㎥ |
| 절토의 느슨한 양 | 절토 × L | 60 ㎥ |
| 순토량(환산계수 미적용) | 원래 절토 − 원래 성토 | 0 ㎥ |

절토는 자연 상태, 성토는 다짐 상태로 가정합니다. **순토량(환산계수 미적용)**은 절토량에서 성토량을 뺀 값이며 부호가 양수이면 절토량이 더 큽니다. C와 L을 입력해도 이 값에는 영향을 주지 않습니다. 이 수치만으로 반출·반입량을 확정할 수 없습니다. 토질별 계수, 유용 가능량, 손실 및 계약상 기준을 별도 확인하세요. 입력한 계수는 해당 판 전체에 적용됩니다.

토적표와 판 비교표는 모든 시트에 **임시 양식**으로 표시합니다. `designcore.earthwork_table.build_table`의 표 데이터는 `table.json`에 보관합니다. 회사 양식은 `kpg.design_workbook.write_table`에서 서식과 수식 배치를 바꿔 적용할 수 있습니다. 비교표도 `designcore.comparison.compare`의 결과와 `kpg.design_comparison.write_comparison` 출력을 분리했습니다.

## 4. 교점과 반경으로 평면선형 계산

```powershell
python -m kpg design-alignment --project examples/design/alignment.json --output "설계 결과"
```

[예제](../examples/design/alignment.json)는 평면의 동쪽 좌표 `e_m`, 북쪽 좌표 `n_m`와 꺾이는 교점의 양의 반경 `radius_m`을 m 단위로 입력합니다. 시점부터 종점까지 진행 순서로 기입합니다. `start_sta_m`은 시점 누가거리, `station_interval_m`은 정규 측점 간격입니다. 입력점과 결과 측점은 각각 최대 10만 개입니다. 인접 곡선의 접선장이 겹치면 중단합니다.

`alignment_result.json`에서 좌회전 90°, R 200 m, BC 100 m, EC 약 414.159 m, 전체 연장 약 614.159 m를 확인합니다. `stations.csv`에는 시·종점, 간격 20 m의 정규점, 곡선 경계의 좌표와 단위 접선·우측 법선이 33행으로 담깁니다. IP 첨자는 0부터 시작합니다. 여기서 계산한 직선과 원곡선은 야장에 자동 반영하지 않습니다. 완화곡선, 편경사, 종단과 횡단 계획, 선형의 기준 적합성은 별도 검토가 필요합니다.
