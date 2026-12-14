# KPG Windows x64 휴대용 실행판

한국어 Windows 10·11 x64에서 사용한다. 실행 폴더에 CPython과 필요한 라이브러리가 들어 있어 압축을 푼 뒤 Python 설치, 관리자 권한, 패키지 다운로드 없이 실행할 수 있다.

## 0.130.0 측선 구간 대조

[지반선 확인 → 구간 대조](ground_range.md)에서 선택 구간의 검토 엑셀과 JSON을 저장한다. 한글 경로 실행판 검사는 11단면과 합성 검산점 44개의 집계, 전체 절토량, 엑셀 재개방을 포함한다.

## 0.120.0 자동 종횡단 입력

[지반선 확인 실습](ground_review.md)에서 현황도와 삼각망을 대조한다. 압축을 푼 실행판 검사는 합성 점군부터 도로 저장판을 만들어 한글 경로로 옮긴 뒤 30 m 측선의 보간 구간과 0.24 m 차이를 확인한다. 단지는 20 m 종단 교점과 검토서를 검사한다. 직원 PC의 첫 과업과 CAD 출력은 별도로 확인한다.

## 0.110.0 단지 수량 대조

**현장 작업 → 도로·단지 설계 편집 → 단지 예제**에서 [두 블록 실습](design_site.md)을 따라 합니다. 첫 화면의 간편 단지 예제는 다른 입력입니다. B1 계획고를 0.10 m 올려 새 판으로 저장한 뒤 **단지 수량 대조**에서 본체 절토 감소량 66.000㎥를 확인합니다. 사본을 옮길 때는 `history.json`이 든 폴더 전체를 복사하세요. 마지막 선택은 같은 Windows 사용자 계정과 같은 PC에서 이어집니다.

## 0.100.0 현황도에서 변경 도서까지

1. **현장 작업 → 현황도 위 도로 계획 → 합성 예제**를 엽니다. 계획 탭에서 **좌측만** 확장을 고릅니다. 종횡단 탭의 **자동 종횡단 입력**을 켭니다. 합성 지형선이 들어 있는 예제입니다. 일반 DXF는 중심선, 단위, 레이어와 표고 자료를 지정합니다.
2. **계획 및 합성 DXF 저장**에서 결과를 보관할 상위 폴더를 고릅니다. **공종별 토적표로 이어가기**를 누릅니다. 2D 평면만 저장했으면 이 버튼은 비활성입니다. 계획을 수정했으면 먼저 다시 저장하세요.
3. 70 m 행을 누릅니다. 좌폭 4.5 m, 우폭 1.5 m, 토공선 왼쪽 끝 −4.8482 m, 절토 1.315092㎡를 확인합니다. 선택한 단면의 방위각, 철거 폭과 깊이, 사면 최대 폭도 살펴봅니다. 수량 일치는 두 계산의 일치만 뜻합니다. 원도의 저촉 후보와 기준 검토는 남아 있습니다.
4. 계획 포장 두께는 합계 0.35 m입니다. 공종별 층 두께가 미정이면 세 칸을 비워 합계로 시산합니다. 이 실습에서는 아스콘 0.12, 기층 0.13, 보조기층 0.10 m를 입력합니다. **사본 저장 후 토적표 열기**를 누릅니다. 노상은 초기 0 m이므로 실무 두께를 확인하세요. 계획 원본은 유지되고 새 폴더에 입력 사본과 단면별 대조표 `plan-mass.csv`가 생깁니다.
5. 토적표의 **평면·종단·횡단 도서 → 도면 일괄 작성**으로 원판을 만듭니다. 토적표로 돌아와 40 m를 선택하고 **토공량조정 · 단면 편집 → 구간에 적용**에서 40~50 m의 아스콘을 한 번에 0.15 m로 바꿉니다. 합계로 시산한 경우에는 포장 합계 0.38 m를 씁니다. 이유를 적고 수량 미리보기에서 60 m의 앞 구간도 확인합니다.
6. 사본을 저장하고 계산한 뒤 도서를 다시 일괄 작성합니다. **이전 판과의 차이 → 수량 대조**에서 원판과 비교합니다. 도서를 옮길 때는 폴더 전체를 복사합니다. **도로 종횡단 및 토공량 → 공종별 도서 이어 열기**에서 해당 폴더를 엽니다.

같은 창에서 중심선이나 폭을 다시 바꾸면 계획을 새로 저장하세요. 직전 도서는 비교용으로만 연결합니다. 새 계산 사본은 수동 면적 없이 시작합니다. 이동한 측선에는 이전 횡단 중첩과 구간 증감을 표시하지 않습니다. 실제 RP 출력 및 ZWCAD 인쇄 축척은 별도로 확인합니다.

## 0.90.0 당초·변경 횡단과 수량 대조

[공종별 변경 도서 실습](road_mass_drawings.md)에서 세 단면을 대조합니다. Windows 한글 경로의 압축 해제 시험에서는 직후 단면 중앙 표고차 −0.03 m, 수동 0㎡, 60 m 구간 영향, 대조 PDF와 단면별 PNG 세 장, 토적표 복귀까지 확인합니다. 원판과 변경판의 발행 폴더에는 별도 파일을 넣지 않습니다.

## 0.85.0 표준횡단 구간 적용

[한 번에 두 단면의 포장 두께 변경하기](road_mass_drawings.md)를 따라 해 보세요. 압축 해제 시험에서 40 m 직후의 노상 수동 0㎡를 남긴 채 두 단면에 설계 아스콘 0.15 m를 적용합니다. 비교표 저장, 변경판 재계산, 60 m 앞 구간 절토 73.95㎥와 노선 절토 1,253.00㎥를 확인합니다.

## 0.80.0 수정 사본 재검산과 선택 검토서

[다시 검산과 단면 담기](road_mass_drawings.md)를 참고하세요. 한글 폴더에서 DXF를 같은 이름으로 교체하고, 원 단면 번호로 검색해 두 단면을 담고, 검토서 저장과 편집 복귀를 시험합니다. 사내 ZWCAD의 실제 덮어쓰기와 출력 축척은 별도 확인합니다.

## 0.75.0 원선·수정선 비교

검산표에서 **도형 비교**를 켜고 횡거리별 표고차와 앞 구간 물량을 확인합니다. **검토서 저장**을 누르면 선택한 범위의 PDF와 단면별 PNG를 검산 폴더 아래에 따로 만듭니다. 압축판 시험에서는 한글 경로에서 이동한 발췌 도면과 수정 사본을 검산해 표고차 -0.02 m, 앞 구간 성토량 차 -0.064375㎥와 두 장 출력을 확인합니다. 사무실에서는 실제 ZWCAD 저장 후 단면 식별 정보와 한글 표시를 확인하세요.

## 0.71.0 선택 횡단 수정 검산

공종별 도서에서 **선택 출력 → 발췌 폴더 열기**로 0.70.0부터 작성한 선택 도면을 연결합니다. 방금 출력한 경우에는 바로 **수정 사본 검산**을 누릅니다. 편집한 사본을 골라 검산하고 변경 행에서 Enter를 누릅니다. 압축판의 한글 경로 시험에서는 원 도서와 발췌 폴더를 옮겨 다시 열고 직후 단면 복귀를 확인합니다.

## 0.70.0 도로 토공량 수정과 출력

KPG.cmd → 현장 작업 → 도로 종횡단 및 토공량 → 공종별 예제 → 토적표에서 단면·도서 보기로 시작합니다. 자세한 순서는 실행 폴더의 '도로 도서 안내.txt'를 참고하세요. 토공량조정에서 저장한 엑셀 사본으로 노상 한 단면을 수정한 뒤 당초·변경 계산서와 선택 횡단면도를 확인합니다. 압축 해제판의 자동 시험과 별도로 사용하는 Excel과 CAD의 재저장 및 실제 출력 축척을 확인하세요.

## 0.57.1 두 지형 비교

KPG.cmd → 현장 작업 → Matic·RP 작업과 정밀도 비교 → 비교 자료 선택에서 지면점이 분류된 LAS·LAZ 또는 지면 GeoTIFF 두 개와 공통 표고 기준을 지정한다. 좌표계와 범위 확인 → 확인한 자료 사용 → 결과 위치 → 실행을 누른다. 실측 횡단 CSV를 더하면 측점 표에서 오차가 큰 단면과 보완 후보를 찾아 지도에서 볼 수 있다. 재계산에는 결과 폴더의 inputs 전체를 보존한다.

## 사무실 실기 준비

KPG.cmd → 현장 작업 → Matic·RP 작업과 정밀도 비교에서 오른쪽 위의 합성 횡단 비교 연습을 고른다. 결과 위치를 선택하고 실행한다. 1 m 격자의 합성 A에서 측구 높이차가 0.30 m인지 확인한다. 엑셀과 입력 양식은 결과 폴더에 저장된다. 작업 대응표와 이 PC의 점군 성능 시험도 같은 창에서 연다. [입력과 결과 해석](office57.md)

## 0.53.2 점군에서 설계로 이어가기

지형 모델과 등고선에서 **이 결과로 삼각망 만들기**를 누른다. 작업 범위에서 현황 DXF를 선택하거나 동·북 좌표를 직접 입력하고 사방 여유를 확인한다. 삼각망 결과에서 **이 삼각망으로 설계 시작**을 누른다. 새 판을 저장하고 **이 판의 성과품 열기**로 토적표와 도면을 함께 확인한다. [격자 간격과 준비 시간 기록](start53.md)

## 53차 현황도에서 시작

압축을 새 폴더에 모두 풀고 KPG.cmd를 실행한다. 홈의 **단지·도로 설계 → 단지 예제 열기 → 계산하고 편집하기**로 연습한다. 작업 결과는 실행판 바깥의 쓰기 가능한 폴더에 저장한다. 다른 PC에 전달할 때는 저장한 판의 폴더 전체를 복사해 **저장판 이어 열기**로 연다. [직원용 시작 안내](start53.md) · [0.53.2 직원용 안내 한 장](reviews/KPG54-2-v1.1/staff.pdf) · [관찰자 기록지](reviews/KPG54-2-v1.1/observer.pdf)

## 52차 단지와 도로 검산

압축을 풀고 KPG.cmd → 현장 작업 → 단지 원표 재현 → 합성 단지 열기를 누른다. 결과 폴더를 정하고 원표와 계산값이 다른 행을 선택한다. 제출 근거를 반영한 사본과 도로 대안 비교는 명령 프롬프트에서 아래 두 명령으로 만든다.

```text
KPG-CLI.cmd design-trial site-demo --output "단지 검산"
KPG-CLI.cmd design-trial road-demo --output "도로 검산"
```

단지 수량표의 한 행이 148 ㎥에서 150 ㎥로 달라진 근거와 도로 아스콘 철거량이 5% 증가해 보류된 이유를 확인한다. [52차 절차와 한계](trial52.md)

## 51차 독립 검산과 합성 예행연습

KPG.cmd에서 현장 작업 → 설계 독립 검산 (보관자) → 합성 단지 예행연습을 연다. 저장 폴더를 정해 실행하고 공종·구간별로 횡단을 확인한다. 명령 프롬프트에서는 KPG 폴더에서 아래처럼 실행한다.

```text
KPG-CLI.cmd design-trial rehearse --output "단지 연습"
KPG-CLI.cmd design-trial check-release --output "한글 경로 검산"
```

합성 단지 북측 절토 870 ㎥, 남측 성토 750 ㎥와 지표 검사 후보 3점을 확인한다. 재계산은 별도 폴더에 남긴다. 사무실 권한·실제 조정점·실측 야장·Excel과 ZWCAD·인쇄 검증은 별도다. 현황 전달 시 보관자 폴더를 보내지 않는다. 인계 전 파일 확인을 거쳐 생성한 delivery 폴더에 existing.dxf 하나만 있는지 확인하고 지문은 별도로 전달한다. 입력자는 현장 작업 → 현황 DXF 수신 확인 (입력자)에서 검수한다.

## 50차 합성 단지 검산

압축을 풀고 KPG 폴더에서 명령 프롬프트를 연 뒤 `KPG-CLI.cmd design-trial demo --output "합성 단지 검산"`을 실행한다. `comparison.xlsx`의 북측 절토 870 ㎥, 남측 성토 750 ㎥를 확인한다. 합성 검산의 종료 코드 0은 실제 과업 승인과 구분한다. `KPG-CLI.cmd design-ground --project examples/design/ground.json --output "지표별 검토"`의 `influence_summary.csv`에는 초지 영향권 안 3점, 밖 0점과 미검증이 표시된다. 보관자 전용 설정과 과업별 허용값은 사전에 정한다.

## 49차 지형 전달 예제

한글 경로에 푼 KPG 폴더의 명령 프롬프트에서 `KPG-CLI.cmd design-widen --terrain-example --output "지형 검토"`를 실행한다. 결과의 `widen.json`을 현황도 위 도로 계획에서 다시 연다. 합성 A·B·D·E안은 40~50 m 결측으로 보류하며 C안만 전 구간 절토 150 ㎥를 표시한다. 이 예제의 종료 코드 3은 의도한 보류다.

## 확장 설계 예제

압축을 푼 뒤 **현장 작업 → 현황도 위 도로 계획 → 확장 예제**를 선택한다. 계획 전폭 6 m, 가변폭 도로의 포장 350 ㎡, 전면 철거 35 ㎥를 확인한다. **검토 사본 저장** 후 설정 열기에서 결과의 `widen.json`을 다시 연다. 실제 지적 편입·기준 적합성은 별도 확인한다.

## 처음 실행

1. KPG-0.51.0-Windows-x64.zip을 직접 받은 경우 2단계로 이동한다. GitHub Actions에서 원하는 커밋의 **Windows portable** 실행이 성공했는지 확인하고 **KPG-Windows-x64** 아티팩트를 받는다. GitHub가 한 번 더 압축하므로 안쪽의 `KPG-Windows-x64.zip`까지 풀어야 한다. Actions 마지막 검사 단계에서 표시한 SHA-256은 안쪽 ZIP 기준이다.
2. 폴더 전체를 짧은 로컬 경로에 푼다. 예를 들어 `C:\KPG` 아래에 `KPG.cmd`, `KPG-CLI.cmd`, `runtime` 폴더가 나란히 있어야 한다. 압축 탐색기 안에서 바로 실행하거나 실행 파일만 꺼내면 시작할 수 없다.
3. **KPG.cmd**를 두 번 클릭하면 주 화면이 열린다. 프로젝트 파일을 이 실행 파일로 끌어다 놓아도 된다. 오류가 나면 콘솔 창에 표시된 내용을 확인한다.
4. 명령행에서는 기존 문서의 `python -m kpg` 부분을 `.\KPG-CLI.cmd`로 바꾼다. 상대 경로는 명령을 실행한 폴더 기준이다.

```powershell
.\KPG-CLI.cmd --help
.\KPG-CLI.cmd design-widen --example --output "..\확장 설계 실습"
.\KPG-CLI.cmd earthwork --help
.\KPG-CLI.cmd design-road --project examples\design\road.json --output "..\도로 검산"
.\KPG-CLI.cmd design-road --project examples\design\road_detail.json --output "..\상세 검산"
.\KPG-CLI.cmd design-road --project examples\design\road_edit.json --output "..\도로 편집 검산"
.\KPG-CLI.cmd design-site --project examples\design\site.json --output "..\단지 검산"
.\KPG-CLI.cmd design-run --project examples\design\design.json --output "..\설계 결과"
.\KPG-CLI.cmd design-pair --project examples\design\design-v2.json --output "..\설계 결과"
.\KPG-CLI.cmd design-alignment --project examples\design\alignment.json --output "..\설계 결과"
.\KPG-CLI.cmd design-hatch --output "..\설계 결과"
.\KPG.cmd "D:\실습 자료\점군과 정사사진.kpg"
```

## 현황도 위 도로 계획

1. **현장 작업 → 현황도 위 도로 계획 → 합성 예제**에서 전폭 6 m를 유지하고 양측, 좌측, 우측 확장의 간섭 후보가 각각 3개, 2개, 2개 객체인지 확인한다.
2. 양측 균등 확장으로 돌아가 **종횡단**에서 지형선 계산을 켠다. **계획 및 합성 DXF 저장**을 누르고 한글 경로에 저장한다. 종횡단 계산에 쓰는 `road.json`을 **설계 편집**에서 열어 본다.
3. ZWCAD에서 `combined.dxf` 사본을 열어 기존 레이어와 계획 레이어를 따로 켜고 끈다. 시점과 종점 간 거리 100 m, 좌우 각 3 m, 한글, 간섭 번호와 원도 위치가 유지되는지 확인한다. 다른 이름으로 저장한 뒤 다시 연다. 외부 참조를 쓰면 참조 경로도 확인한다.
4. 실행판 명령행의 `.\KPG-CLI.cmd design-plan --example --output "..\현황도 실습"`은 지형선 계산을 끈 평면 예제다. 간섭 후보를 포함하므로 종료 코드 3이 정상이다.

## 도로 설계도서 일괄 작성

**현장 작업 → 도로 설계도서**에서 `examples\design\trial_road.json`을 선택한다. PowerShell에서는 실행판의 KPG 폴더에서 다음 명령을 실행한다.

```powershell
$study = Join-Path $env:TEMP ("KPG-도로-" + [guid]::NewGuid().ToString("N"))
.\KPG-CLI.cmd design-drawings --project examples\design\trial_road.json --output "$study"
if ($LASTEXITCODE -notin @(0, 3)) { throw "도로 도면 작성에 실패했습니다." }
explorer.exe $study
```

1. 실행별 폴더의 `stations.csv`에서 0~100 m 구간에 10 m 간격으로 11개 단면이 있는지 확인한다. 종단과 횡단의 50 m 측점에서 지반고는 30.00 m, 계획고는 30.50 m다. 종료 코드 3이면 `road_sheets.json`의 `issues` 항목을 먼저 확인한다.
2. ZWCAD에서 `plan_world.dxf` 사본을 열어 원곡선 중앙의 동·북 좌표를 확인한다. 합성 예제에서는 각각 약 48.006 m, 7.458 m다. 이 파일은 원위치의 m 단위다. `plan\plan.dxf`, `profile\profile.dxf`, `sections\sheets.dxf`는 인쇄용 도곽을 포함한 mm 단위다.
3. 각 폴더에서 같은 이름의 PDF를 열어 한글 글꼴과 표 배치를 확인한다. 기본 서식은 종단면도의 가로와 세로 축척이 다르므로 용지 맞춤을 끄고 100%로 인쇄한 뒤 각 축척을 따로 재 본다. 검산을 위해 `road_sheets.json`과 하위 폴더를 모두 보관한다.

## 횡단면도 작성과 수정 도면 역검산

**현장 작업 → 횡단면도 작성 및 DXF 검산**에서 **도로 예제**를 선택한다. 명령행으로 실습하려면 실행판의 KPG 폴더에서 PowerShell을 열고 아래 명령으로 합성 도로 11단면을 그린다. 출력물은 사용자의 임시 폴더에 저장된다. 보관할 때는 결과 폴더 전체를 따로 복사한다.

```powershell
$study = Join-Path $env:TEMP ("KPG-횡단-" + [guid]::NewGuid().ToString("N"))
.\KPG-CLI.cmd design-sheets --project examples\design\trial_road.json --output "$study\작도"
if ($LASTEXITCODE -notin @(0, 3)) { throw "횡단 작도에 실패했습니다." }
$draw = (Get-ChildItem -LiteralPath "$study\작도" -Directory | Select-Object -First 1).FullName
Copy-Item -LiteralPath "$draw\sheets.dxf" -Destination "$study\검토 사본.dxf"
.\KPG-CLI.cmd design-sheet-check --manifest "$draw\sheets.json" --drawing "$study\검토 사본.dxf" --output "$study\첫 검산"
if ($LASTEXITCODE -ne 0) { throw "수정 전 원본과 역검산 결과를 확인하세요." }
explorer.exe $study
```

1. 원본 `sheets.dxf`와 사본의 11개 단면이 일치하는지 첫 검산 결과의 `comparison.csv`에서 확인한다. 이 도면의 단위는 종이 기준 mm이며 단면적은 ㎡다.
2. `sheets.pdf`와 장별 `sheet-001.png` 등을 확인한다. 실제 인쇄 시 용지 크기를 맞추고 배율 100%에서 축척과 한글 문자를 확인한다. 도면 서식을 바꾸려면 출력된 `template.json`을 다른 위치에 복사해 수정하고 작도 명령에 `--template`과 그 파일의 경로를 추가한다.
3. ZWCAD에서 `검토 사본.dxf`의 STA 50 단면을 찾는다. `횡단_토공` 레이어 선의 가운데 꼭짓점 하나만 종이 좌표에서 위로 1 mm 옮겨 저장한다. `성토_경계` 레이어는 그대로 둔다. 다음 명령으로 차이 또는 보류 사유를 확인한다.

```powershell
.\KPG-CLI.cmd design-sheet-check --manifest "$draw\sheets.json" --drawing "$study\검토 사본.dxf" --output "$study\수정 검산"
```

기본 축척 1:100이면 꼭짓점이 실제로 0.1 m 높아진다. 성토 단면적은 0.4 ㎡에서 0.8 ㎡로 늘어 토공선과 기존 폐합 면적의 불일치가 표시되고 종료 코드 3이 예상된다. 한 단면의 변경으로 40~50 m와 50~60 m의 성토량이 각각 2 ㎥씩 늘어난다. 60 m 단면의 형상은 그대로이므로 인접 구간의 체적 증감도 함께 확인한다.

검산 결과는 설계에 자동 반영하지 않는다. 원본 도면, 작도 기록과 지문 파일은 원래 폴더에 보존한다. 연관 해칭의 경계 편집 시험에는 별도 `design-hatch` 도면을 사용한다.

## 토적표와 검산 실습

**토적표와 변경 비교**는 PowerShell에서 다음 순서로 실습한다. 첫 명령의 결과 폴더에 생성된 `ledger.json`을 다음 판의 `--previous`에 지정한다. 실습마다 고유한 임시 폴더를 사용한다.

```powershell
$study = Join-Path $env:TEMP ("KPG-수량표-" + [guid]::NewGuid().ToString("N"))
.\KPG-CLI.cmd design-ledger --project examples\design\ledger.json --output "$study\기준"
if ($LASTEXITCODE -ne 0) { throw "기준판 검산을 확인하세요." }
$previous = Get-ChildItem -LiteralPath "$study\기준" -Directory -Filter 'design-ledger-*' | Select-Object -First 1
.\KPG-CLI.cmd design-ledger --project examples\design\ledger_next.json --output "$study\변경" --previous (Join-Path $previous.FullName "ledger.json")
if ($LASTEXITCODE -ne 0) { throw "변경판 검산을 확인하세요." }
explorer.exe $study
```

두 합성 예제 모두 종료 코드 0이 예상된다. 각 `design-ledger-*` 폴더의 `ledger.xlsx`에 총괄표, 토적표, 터파기 및 되메우기, 토공유동표, 철거 수량표, 검산표, 설계조건이 있다. R02에서 추가된 **변경 비교** 시트에서 절토가 R01의 248.5 ㎥에서 244.5 ㎥로 4 ㎥ 감소하고 성토는 132 ㎥로 같은지 확인한다. 출력 양식은 관보 표준 토적표 1.0으로 확정했다. 예제에 쓰인 수량과 계수는 합성 검산용이다.

**관로 및 지형 검산**은 아래 명령으로 실행한다. 관로 예제의 pipe.xlsx에서 공제 후 24.036505㎥와 재료별 수급을 확인한다. 지형 예제는 검토할 자료를 포함하므로 종료 코드 3을 반환한다. coverage.png에서 노면 피복이 최대변 4 m에서 0/3, 5 m에서 3/3으로 바뀌는지 보고 survey.csv의 보완 위치를 확인한다.

```powershell
.\KPG-CLI.cmd design-pipe --project examples\design\pipe.json --output "..\관로 검산"
.\KPG-CLI.cmd design-coverage --project examples\design\coverage.json --output "..\지형 피복"
```

**측점·철거 검산**은 명령행에서 실행한다. 아래 합성 예제는 관통부를 포함해 종료 코드 3과 확인 기록이 생긴다. comparison.xlsx에서 폐기물 12㎥, 절토 공제 6㎥, 처리 방식별 성토 6㎥ 또는 0㎥를 대조한다.

```powershell
.\KPG-CLI.cmd design-reconcile --project examples\design\reconcile.json --output "..\측점 검산"
```

**납품 전 검수**는 현장 작업 → 납품 전 토적표·횡단 검수에서 검수 JSON과 결과 폴더를 지정한다. 검수 JSON에는 원표의 경로와 공종별 열·측점이 필요하다. DXF 대조를 함께 지정할 수 있다. XLS의 최초 변환에만 별도 LibreOffice Calc 설치가 필요하다. XLSX 또는 원본 지문까지 확인한 고정 변환 사본은 그대로 검수할 수 있다. 실행 예시는 다음과 같다.

```powershell
.\KPG-CLI.cmd design-preflight --project "..\검수 연습\preflight.json" --output "..\검수 결과"
```

종료 코드 3은 담당자가 확인할 사항이 있다는 뜻이다. 검수 폴더에 생성한 report.xlsx의 보류·구간검산·3자 대조 시트를 검토한다. 원표를 덮어쓰거나 수량을 승인하지 않는다.

**46차 설계 검증**은 현장 작업 → 원표 비교 및 지형 검증에서 실행한다. 합성 도로 계산 및 원표 비교 실습을 선택하고 결과 상위 폴더를 지정한다. 지형 표고 검증 및 보완에서는 지형 예제를 선택해 같은 방식으로 실행한다. 명령행 실습은 다음과 같다.

```powershell
.\KPG-CLI.cmd design-ground --project examples/design/ground.json --output "..\지형 검토"
$road = Get-ChildItem "..\도로 검산" -Directory -Filter "design-road-*" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
.\KPG-CLI.cmd design-audit --source $road.FullName --reference examples/design/audit_road.csv --output "..\원표 비교"
```

위 원표 비교에는 앞에서 생성한 합성 road.json의 결과 폴더를 사용한다. 자료가 섞이지 않도록 빈 상위 폴더에서 실습한다. 검토 조건이 부족하면 결과 폴더에 사유가 남고 종료 코드 3을 반환한다. 설계 편집기의 자동 사본은 사용자 계정 아래에 최근 5개를 유지하므로 공동 PC에서 보관 위치와 접근 권한을 확인한다.

설계 야장 실습은 명령행에서 진행한다. design-run 결과의 earthwork.xlsx 첫 시트에서 전환 노선의 절토·성토 각 100 ㎥와 단차 노선의 절토 80 ㎥를 확인한다. 전환점 검산 시트의 각 50 ㎥는 추가 단면을 가정한 값이다. design-pair에서는 [판 비교 안내](design_revisions.md)에 따라 전환점 채택 전후를 comparison.xlsx에서 확인한다. 여기서 만든 earthwork.xlsx와 comparison.xlsx는 기존 보조표다. 관보 표준 양식은 design-ledger 명령으로 만든다. design-hatch는 별도 시험용 도면이다. hatch_sample.png를 열고 ZWCAD에서 DXF 사본의 경계 꼭짓점을 옮겨 빗금이 따라오는지 확인한다. 이 예제는 실제 납품에 사용하지 않는다.

원본과 프로젝트, 결과는 프로그램 폴더 밖에 보관한다. 새 판은 새 빈 폴더에 푼다. 소스 배포본의 동명 `KPG.cmd`는 별도의 Python 설치를 사용하는 방식이다.

## 필요한 외부 환경

- 기존 점군·정사사진 검토, 측량, 지형·토공량과 도면 생성에는 Docker가 필요 없다. 사진으로 새 점군과 정사사진을 만드는 ODX 처리는 별도 Docker Desktop과 지정된 엔진 이미지가 필요하다. 첫 이미지 다운로드는 인터넷이 필요하며 Docker 라이선스 조건은 별도로 확인한다.
- 한글 화면과 품질 PDF에 Windows 한글 글꼴이 필요하다. 한글 글꼴이 없는 PC에서는 맑은 고딕 등 한글 표시가 가능한 글꼴을 준비한다. PDF와 도면 미리보기용 글꼴 파일을 지정하려면 실행 전 PowerShell에서 `$env:KPG_FONT_FILE`에 사용 권한이 있는 글꼴의 전체 경로를 지정한다.
- Microsoft Visual C++ 실행 라이브러리가 없는 PC에서 MSVCP140 또는 VCRUNTIME140 관련 오류가 나면 Microsoft 공식 x64 재배포 가능 패키지를 확인한다. 개별 DLL을 임의의 사이트에서 내려받지 않는다.
- 이 개발판은 KPG 자체의 Windows 코드 서명이 없다. 신뢰할 수 있는 저장소의 빌드와 해시를 확인한다. 사무실 PC의 보안 설정, 실제 그래픽 카드, Excel·ZWCAD 연동은 별도로 확인한다.

## 도로와 단지의 편집·토적표·복원 실습

1. **현장 작업 → 도로·단지 설계 편집 → 설계 열기**에서 `examples\design` 폴더의 `trial_road.json` 또는 `trial_site.json`을 고른다. 도로는 `trial_alignment.json`을 참조하며 두 예제 모두 `trial_points.csv`가 필요하다. 네 파일을 같은 폴더에 둔다.
2. 다음 표에서 지정한 계획고 한 곳만 고치고 계산이 끝나면 **새 판 저장**으로 실행판 밖의 폴더에 저장한다. 표의 수량은 ㎥ 단위이며 화면에서는 소수점 아래 일부 자리만 보인다.

| 합성 입력 | 변경 위치와 값 | 절토 전 → 후 | 성토 전 → 후 |
| --- | --- | ---: | ---: |
| `trial_road.json` 도로 11단면 | 종단 탭 50 m 교점의 계획고 30.5 → 30.75 m | 199 → 159.75 | 247.5 → 319.5625 |
| `trial_site.json` 단지 2블록 12단면 | 블록과 경계 탭 북측 블록의 첫 꼭짓점 계획고 29 → 29.5 m | 870 → 422.5 | 750 → 750 |

3. **엑셀 열기**로 `output\ledger.xlsx`를 열고 총괄표와 변경 비교 시트에서 수량을 대조한다. 두 실습은 토질·배분 등 자료가 부족해 절토·성토가 계산돼도 검토 상태가 유지된다. 검산표에서 보류 이유를 확인한다.
4. 다른 PC에서 편집을 이어가려면 `history.json`과 입력·결과가 든 `design-edit-*` 폴더 전체를 옮긴다. **설계 열기**에서 옮긴 폴더의 `history.json`을 선택한다. 편집한 높이가 복원되고 절토·성토가 표의 변경 후 수량과 일치하는지 확인한다.

설계를 편집하지 않고 토적표만 만들 때는 **현장 작업 → 관보 표준 토적표**에서 설계 입력과 결과를 저장할 상위 폴더를 선택한다.

## 기존 도로 설계 실습

**현장 작업 → 도로·단지 설계 편집**을 열면 합성 도로 예제가 표시된다. 평면의 두 번째 교점 R을 160에서 180으로 바꾸면 절토 +5.50 ㎥, 성토 +2.53 ㎥다. 평면·종단의 교점, 횡단의 포장 끝, 단지의 경계 꼭짓점을 끌어 편집할 수 있다. 합성 단지 예제는 2블록 16단면, 절토 657.042 ㎥와 성토 836.302 ㎥다.

**새 판 저장**으로 입력 사본, 계산 결과와 수량 차이를 새 폴더에 저장한다. 저장 이력까지 복원하려면 **설계 열기**에서 `history.json`을 선택한다. 이력 파일이 없는 옛 판은 `input` 안의 `road.json` 또는 `site.json`을 새 기준판으로 연다. `output` 안의 동명 파일은 계산 기록이다. 블록 사면은 횡단 양끝에 적용되며 시종단과 모서리의 입체 사면은 별도 검토한다. Windows에서 실제 한글 경로, 확대 배율, 엑셀 재계산과 ZWCAD 편집까지 확인한다.

**현장 작업 → 도로 종횡단 및 토공량**에서 **합성 예제 선택**을 누르고 결과 상위 폴더를 지정한 후 **계산**을 누른다. 예제는 단면 10개, 절토 169.422 ㎥와 성토 165.456 ㎥가 나온다. 결과 폴더에서 road.png로 종단과 대표 단면을 확인한다. road.dxf에는 모든 단면이 들어 있다. profile.csv는 측점별 표고와 수량, earthwork.xlsx는 임시 서식의 토적표다. 지형이 필요한 폭만큼 없으면 미산정 단면을 표시하고 전체 토적표를 내지 않는다.

**단차·사면 예제**를 선택하면 9개 단면의 경계석, 측구와 양쪽 사면을 계산한다. 절토 191.038 ㎥, 성토 161.583 ㎥다. 공종별 수량에서 work_items.xlsx를 열어 노상·노체를 확인한다. 공종별 합계는 반올림 전 값으로 검산한다. 지형 부족이나 사면 미교차가 있으면 전체 토적표와 공종표를 발행하지 않는다. 기준 횡단을 reference로 지정하면 화면을 대조 그림으로 바꾸고 차이표와 중첩 도면도 열 수 있다.

자체 입력은 examples/design/road.json과 참조 파일을 별도 폴더에 복사해 편집한다. 출력 폴더의 road.json은 결과 기록이다. 생성한 야장으로 다시 계산할 때는 design-run에 결과 폴더의 design.json을 지정한다. 사면·측구·구조물 등 도로 본체 외부 수량은 별도로 검토한다.

## 빌드와 배포 범위

`phase1-review-fixes`에 올리거나 GitHub Actions에서 수동 실행하면 Windows x64에서 공식 CPython 3.13.17 임베디드 배포본의 SHA-256을 대조한 뒤 실행용 wheel과 묶는다. Git이 추적하는 kpg, designcore 모듈과 입력 스키마, 기준표·서식, 설계 실습용 design.json, design-v2.json, fieldbook.csv, alignment.json, road.json, road_detail.json, road_alignment.json, road_points.csv, 실행 안내와 실행 스크립트를 포함한다. 작업 기록, 사용자 원본, 저장소 관리 파일은 넣지 않는다. 작업 결과의 보관 기간은 14일이며 GitHub Release는 만들지 않는다.

빌드 시 압축 파일을 한글과 공백이 있는 경로에 다시 풀고 외부 Python 경로를 제외해 두 실행 파일과 화면 없는 Qt 창, 좌표계·LAZ 라이브러리, 합성 자료 품질보고서 PDF를 확인한다. 합성 도로 일괄 작업 6개도 실행해 후보 수, 도면 7장과 PDF, 순토량과 엑셀 생성을 검사한다. 설계 실습은 소스와 실행판에서 각각 실행하고 v1 단일판과 v2 재현·개선판의 전체 result.json, 토적표 수식 셀과 comparison.json을 대조한다. 도로 예제의 종단표·야장·계산 기록과 토적표 수식, PNG와 DXF 구성도 검사한다. 검사 글꼴과 설계 예제 이외의 합성 자료는 검사에만 사용한다.

수량표 서식 `designcore/resources/ledger.json`과 실습 입력 `examples/design/ledger.json`, `ledger_next.json`도 포함한다. 소스와 실행판에서 각각 두 판을 순서대로 계산해 입력 및 이전 결과의 SHA-256, 합성 수량과 변경량을 검증한다. 두 환경의 전체 결과 JSON과 Excel 필수 시트별 셀 내용도 대조한다. 압축을 푼 실행판에서 도로와 단지의 계획고를 수정해 한글 경로에 저장하고 표준 토적표 8개 시트, 기준판과 편집판의 수량, 이력 복원 후 재계산 결과를 확인한다.

횡단면도 서식 `designcore/resources/section_sheet.json`은 압축 해제 후 소스와 대조한다. 합성 도로 11단면을 그려 PDF와 장별 PNG를 확인하고, 수정하지 않은 DXF의 역검산 절차를 자동 검사한다. 10 m 간격의 단면적으로 다시 계산한 절토 199 ㎥와 성토 247.5 ㎥, 각 단면의 절토·성토 면적을 대조한다. 실제 ZWCAD에서의 편집과 종이 출력 축척은 사무실에서 확인한다.

도로 설계도서 서식 `designcore/resources/road_sheets.json`도 소스와 대조한다. 같은 도로에서 평면·종단·횡단을 한 번에 작성해 원곡선 중앙의 좌표, 지반고·계획고, 구간별 토량, 페이지 연결, PDF와 장별 PNG를 확인한다. 원위치 평면과 인쇄용 도면의 DXF를 다시 열어 m와 mm 단위를 구분해 검사한다.

## 외부 구성 요소

사용한 CPython과 패키지 버전은 `THIRD-PARTY.txt`에서 확인한다. CPython 라이선스는 `runtime/LICENSE.txt`, 각 패키지의 라이선스와 고지는 `runtime/packages` 아래 패키지 및 `*.dist-info` 폴더에 있다. Qt와 PySide6는 별도 동적 라이브러리로 제공한다. 해당 라이브러리를 호환 버전으로 교체할 수 있다. 관련 라이선스에서 허용하는 교체·수정과 디버깅 목적의 역분석을 제한하지 않는다.

- CPython 원본과 라이선스 https://www.python.org/downloads/windows/
- Qt 및 Qt for Python 소스 https://download.qt.io/archive/qt/ 및 https://download.qt.io/official_releases/QtForPython/
- Qt 오픈소스 배포 조건 https://www.qt.io/licensing/open-source-lgpl-obligations

제3자에게 재배포할 때는 포함한 각 버전의 라이선스, 저작권 고지와 해당 소스 제공 의무를 검토한다. Windows 글꼴, Microsoft 재배포 패키지, Docker, ODX 이미지와 상용 프로그램은 동봉하지 않는다.
