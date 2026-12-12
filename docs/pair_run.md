# ODX A/B 연속 처리

검증한 같은 입력으로 A를 끝낸 뒤 B를 실행한다. 두 처리 결과에서 실제 옵션과 입력을 서로 대조한 다음 독립 검사점의 수평·높이 오차를 비교한다. 시험마다 새 작업 폴더에 사진과 입력 파일을 복사한다.

## 준비

1. 데스크톱의 비교시험 입력 준비를 마치거나, 명령행에서 사진 선정 결과와 GCP 생성 결과를 모두 지정해 **verify-ab**를 성공시킨다. 검증한 A·B 입력 폴더, 선정 기록, GCP 생성 기록은 당시 경로에 그대로 둔다.
2. 높이 사전 점검과 마킹 미리보기를 확인한다. 독립 검사점은 GCP와 구분해 둔다. 재구성에서 역산한 모의점으로는 실제 정확도를 판단할 수 없다.
3. 데스크톱 의존성을 설치하고 Docker를 실행한다. 결과는 입력 폴더 밖에 둔다. A와 B 각각의 JPG 사본, 점군, 정사사진, 중간 산출물을 둘 공간이 필요하다.

## 명령행

아래 경로는 예시다. `--source`에 검증 실행 폴더나 그 폴더의 `ab_manifest.json`을 지정한다. 현장 YAML을 다시 고를 필요는 없다.

```console
python -m kpg pair-run --source "검증 기록/verify-ab/성공한 실행" --output "비교 결과"
```

현장에서 허용 오차를 정했다면 `--horizontal`과 `--vertical`로 수평 거리와 높이 절댓값의 허용값을 m 단위로 지정한다. 둘 중 한 항목만 지정할 수도 있다. 아래 숫자는 예시다. 생략한 항목은 적합 여부를 판정하지 않는다.

```console
python -m kpg pair-run --source "검증 기록/verify-ab/성공한 실행/ab_manifest.json" --output "비교 결과" --horizontal 0.05 --vertical 0.08
```

## 고정한 시험 조건

| 항목 | A | B |
| --- | --- | --- |
| 번들조정에 쓸 위치 | GCP | GCP와 사진 RTK 위치 |
| force-gps | 끔 | 켬 |
| use-exif | 끔 | 끔 |
| 사진·마킹·geo.txt | 동일 | 동일 |

두 시험 모두 ODX 3.8.7의 같은 이미지를 사용한다. 점군과 특징점 품질은 high, 지면 분류는 켬, 요청 정사사진 해상도는 5 cm/픽셀, 동시 처리 수는 4다. 전역 GPS 정확도는 지정하지 않는다. 실제 해상도는 원본 영상의 지상 표본 거리로 제한될 수 있다.

실행 전 두 입력의 사진 목록과 GCP·geo 파일을 검사한다. 각 처리 직전에 사본의 해시를 대조하고 처리 후에도 JPG 사본을 확인한다. A와 B 양쪽에서 `odx-report --verified … --pair …` 검사를 수행한다. 한 묶음으로 전 사진이 정렬돼야 한다. GPS 편향 경고 기준은 0.5 m다. 품질보고서에서 각 ODX 프로젝트와 사진별 관측을 다시 대조한다.

## 확인할 결과

`pair-run-`으로 시작하는 새 폴더가 매번 생긴다. 최상위 `task.json`의 `history`에는 단계별 시작·종료 시각과 상태가 들어 있다. `summary`의 하위 경로는 이 폴더를 기준으로 읽는다.

| 항목 | 확인할 내용 |
| --- | --- |
| `projects.A`, `projects.B` | ODX 실행 폴더. `process.json`, `process.log`, LAZ와 정사사진 |
| `reports.A`, `reports.B` | 실제 옵션과 짝 대조 결과인 `odx_report.json`, `diagnostics.csv`, 점 오차표와 마킹 잔차표 |
| `quality.A`, `quality.B` | `quality.pdf`, `quality.png`, 사진별·점별·관측별 CSV |
| `checks.A`, `checks.B` | 독립 검사점 수와 RMSE, 지정한 허용값 검토 결과 |
| `comparison` | `compare.xlsx`, `compare.png`, 비교 조건과 점별 대조 CSV |

비교표의 기준은 A, 변경은 B다. 차이는 **B에서 A를 뺀 값**이다. 수평 RMSE의 차이가 양수이면 B의 수평 RMSE가 더 크다. 비교에서 제외한 값과 미산정 값은 빈칸으로 둔다. 처리 성공 여부와 측량 허용값 충족 여부는 각각 확인한다.

오류나 취소 시 후속 처리를 멈추고 완료한 산출물과 진행 기록을 보존한다. `task.json`의 마지막 단계와 `error`를 먼저 확인한다. ODX 오류는 해당 시험의 `process.log`, 검수 오류는 `odx-report` 아래의 `diagnostics.csv`에서 확인한다. 다시 실행하면 새 폴더에서 A부터 시작한다. 현장 실행 기록과 결과는 공개 저장소에 올리지 않는다.
