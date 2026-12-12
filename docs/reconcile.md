# 측점 정합과 포장 철거 검산

46-14·15 개발판은 **한 노선의 한 공종·재료**를 정리한 JSON을 읽는다. 토공선과 기존 포장 경계를 사용자가 지정한다. 원표·원도·생성 단면이 각각 틀릴 수 있으므로 입력은 보존하고 계산과 근거 확인을 분리한다. 기존 도로 설계 편집기의 계산 및 저장 방식은 유지한다.

## 합성 예제

```powershell
python -m kpg design-reconcile --project examples/design/reconcile.json --output "측점 검산"
python -m kpg design-reconcile --project examples/design/reconcile.json --reverse --output "역방향 검산"
```

[예제](../examples/design/reconcile.json)는 폭 6 m, 길이 10 m에서 포장을 0.20 m 철거한다. 토공선은 지반 아래 0.10 m다. 입력한 깊이는 시험값이다. 아래와 같이 철거 저면이 토공선을 관통하므로 확인 기록이 생긴다. **종료 코드 3**과 새 결과 폴더가 정상이다. 0은 검산 기록에 확인 메시지가 없다는 뜻이고, 1은 처리 오류, 2는 명령행 오류다.

| 공제 방식 | 폐아스콘 ㎥ | 절토에서 뺀 양 ㎥ | 남은 절토 ㎥ | 성토 ㎥ |
|---|---:|---:|---:|---:|
| 철거 후 지반으로 재계산 `post_demo_ground` | 12 | 6 | 0 | 6 |
| 절토 안에서만 공제 `cut_clip_only` | 12 | 6 | 0 | 0 |

폐아스콘은 토공에서 공제하고 별도 폐기물로 산정한다. 공제량을 다시 빼거나 폐기물량을 절토에 더하지 않는다. 두 방식 모두 공제 후 절토 높이는 max(지반고 − 토공고 − 철거 깊이, 0)이다. 첫 방식은 철거한 지반에서 사면과 성토를 다시 계산한다. 둘째 방식은 기존 사면·성토를 유지하고 절토 높이를 넘는 두께를 경고한다. 기존 포장 폭과 수직 깊이, 관통부 처리 근거는 현장에서 확인한다. 폐기물량은 검산 대상 토공 폭 내부의 체적이며 밀도·반출 중량이나 폭 바깥 철거량은 포함하지 않는다.

## 입력 정리

- 최상위 `format`은 `KPG-reconcile/1`이다. 노선 `alignment_id`, 자료 식별자 `source_id`, 판본 `revision`, 공종 `work_item`(cut 또는 fill), `material_class`를 정한다. 방향 `direction`은 forward, reverse, unknown이다. 수평 좌표계 `horizontal_crs`와 수직 기준 `vertical_datum`을 명시한다. 불명확하면 unknown으로 표시한다.
- `scope`는 공종과 범위가 같으면 same, 조건을 놓고 시험하면 trial, 불명확하면 unknown이다. unknown에서는 검산판과 원표의 증감을 비운다. `demolition_policy`가 null이면 두 방식을 나란히 출력하고 선택을 보류한다. 명시한 경우에도 두 결과를 구분해서 저장한다. 같은 구간에서 한 방식만 채택한다.
- `stations`는 원표 표기 측점 오름차순이다. 물리키는 노선·`station_id`·`face`다. 같은 측점의 before와 after에 같은 ID를 쓴다. 일반은 single이다. 발췌 범위가 직후에서 시작하거나 직전에서 끝나면 해당 끝행에만 `range_edge: true`를 적는다. `station_m`은 표기값이고 `axis_m`은 축상 위치다. 구간 거리 `distance_m`와 원표 기입량 `stored_m3`는 도착행에 입력한다. 시작행 이전 값은 제외한다.
- `area_m2`는 원표 기입 단면적이다. `digits`와 `rounding`(round 또는 truncate)은 원표 구간 재현에만 적용한다. 미지정 시 자릿수를 제한하지 않는다. 거리 셀·수식·별도 복원 거리 `formula_distance_m`를 보존한다. `gh_m`, `fh_m`과 참조 높이를 입력하려면 `reference_vertical_datum`도 지정한다.
- `match`에 missing 또는 ambiguous를 넣으면 인접한 구간의 적산을 보류한다. 정리 단계에서 결측 단면의 행 자체를 지우지 않는다. 대응하지 않는 별도 표기 자료는 `unmatched`에 둔다. 인접 측점 자동 병합과 전환점 삽입은 하지 않는다. `--reverse`는 구간 시종점과 거리의 연결을 유지하며 횡거리 부호와 전후·좌우를 함께 바꾼다.
- `ground`, `design`은 지반선과 토공선의 [횡거리, 표고] 목록이다. 우측이 양수이고 단위는 m다. `ground_state`는 pre_demo, post_demo, unknown이다. `strips`는 기존 포장의 시작·끝 횡거리와 수직 깊이 목록이다. 철거 없음은 빈 목록, 미확인은 null이다. `topsoil_m`는 철거 띠 외측에서만 제거한다. 사면 연장 시 [도로 단부 규격](design_road.md)의 `edges`를 사용한다. 생략하면 기입된 토공선 끝까지만 계산한다. 세 점 이상이 같은 횡거리에서 한 방향으로 이어지는 수직벽은 중간점을 보존한다. 이러한 벽에 사면 확장을 함께 요청하거나 제거 후 벽이 역전되면 보류한다.
- `reference`에는 원도 지반 ground, 하부선 lower, 수량 경계 bounds를 넣는다. `boundary`는 검산판의 철거 전 폭별 비교 경계다. 공통 폭과 양쪽 전용 폭을 나누며 관측되지 않은 외측은 비운다. 철거 적분의 폭은 완성된 설계 단면으로 정해지므로 폭별 분석과 섞지 않는다.
- `diagnose_omission: true`는 두 지반을 같은 고정 토공선에 대입하고 포장 공제를 해제하는 **반증 시험**이다. 절토 공종, 철거 전 지반, 고정 토공선과 비교 경계가 필요하며 표토 제거·사면 연장은 제외한다. 순서별 기여량과 일괄 효과에서 단독 효과 합을 뺀 상호작용을 기록한다. 공제 해제는 실무 정책으로 선택할 수 없다. 원표에 가까워진다는 이유로 조건을 채택하지 않는다.

## 검수 보고서 연결과 대안판

```powershell
python -m kpg design-reconcile --project "정리표.json" --ledger "원표 검수/report.json" --output "기준판"
python -m kpg design-reconcile --project "대안.json" --ledger "원표 검수/report.json" --previous "기준판/실행폴더/station_map.json" --output "대안판"
```

[검수](preflight.md) 결과를 연결할 때 입력에 원표의 `source_sha256`, 0부터 세는 `block`, 각 단면의 엑셀 행 `source_row`를 넣는다. 공종·재료가 같은 연속 행만 읽으며 기존 입력과 충돌하면 중지한다. 공란은 0으로 바꾸지 않는다. 원표 자체는 검수 단계에서 지문을 대조한다. 검수 보고서를 지정하지 않고 지문도 생략하면 직접 기입한 표를 지문화한다. 이 경우 외부 원본이 검증되지는 않는다.

대안판은 `scenario_role: alternative`, 새 revision, 기준판 `base_revision`, 변경 이유 `change_note`가 필요하다. 재현판은 reproduction이며 기존 측점만 사용한다. `review`에는 status(approved 또는 exception), reviewer, note를 기록한다. 승인 승계는 물리키와 내용 지문이 같을 때만 한다. 변경된 단면의 종전 검토는 history에 남고 연결된 양의 거리 구간만 재검토한다. 새 검토는 해당 단면의 새 content_sha256을 명시한다.

## 출력

새 실행 폴더에 단면·구간별 대응과 이력 `station_map.json`, 반올림 전 계산과 보류 사유 `comparison.json`, 임시 검산표 `comparison.xlsx`, 검토 메모 `decision.md`를 만든다. 검산 결과의 부호는 검산판 − 원표다. 누락이 있으면 전체 수량과 유효분 소계를 구별한다. 원표가 0이면 차이율을 비운다. 사전 수용 기준 및 원도·원표 확인 없이 납품을 승인하지 않는다. 실제 입력과 결과는 공개 저장소 밖에서 보관한다.

[비공개 10건과 Windows 압축 해제판의 종료 판단](preflight_gate.md)
