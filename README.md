# KPG 0.3.0 관보 드론 사진측량

KPG 데스크톱에서 드론 사진을 정렬하고 ODX로 밀집 점군(LAZ)과 정사사진(GeoTIFF)을 생성한다. 결과를 회전·확대해 확인하고 원래 해상도로 내보낼 수 있다. 한글·공백 경로를 고려해 만들었으며 Windows 실기 검증은 남아 있다.

## Windows에서 시작하기

1. Python 3.11 이상(64비트, 3.11 또는 3.13 권장)을 설치한다. 사진측량까지 실행할 PC에서는 Docker Desktop을 설치하고 Linux 컨테이너 모드로 시작한다.
2. ZIP을 쓰기 가능한 폴더에 풀고 **KPG.cmd**를 더블클릭한다. 처음에는 전용 `.venv`를 만들고 필요한 패키지를 설치하므로 인터넷이 필요하다. 이후에는 설치된 의존성을 먼저 확인한다. 사진·기존 결과를 보는 데는 Python 환경만 필요하다.
3. **새 프로젝트**를 눌러 현장 폴더에 `현장명.kpg`를 만든다. 이미 저장한 현장은 **프로젝트 열기**나 **최근 프로젝트**로 연다. M4E 예제 ZIP을 받았다면 압축을 풀고 안에 있는 `.kpg`를 연다. 예제 전체를 함께 보관한다.
4. **사진 폴더**를 누르거나 폴더 하나를 창에 끌어 놓는다. 선택한 폴더 바로 아래에 겹쳐 찍은 JPG/JPEG 3장 이상이 있어야 처리할 수 있다. M4E의 MPO 형식 JPG를 지원한다. 사진마다 XMP 또는 EXIF에서 같은 출처의 위도·경도를 읽을 수 있어야 한다. 사진명 안에는 공백을 넣지 않는다.
5. 왼쪽에서 원본과 RTK 상태를 확인한다. 오른쪽에서 처리 설정을 확인하고 **처리 시작**을 누른 뒤 원본과 분리된 결과 폴더를 고른다. 예비 처리에는 사진의 위치만 사용한다. 현장 정확도 비교에는 아래의 기준점 절차를 쓴다.
6. 첫 처리 때 Docker가 ODX 3.8.7 이미지를 내려받는다. 오른쪽에서 실제 시작된 단계, 아래 **처리 로그**에서 세부 진행 상황을 확인한다. 처리 중단 시 복사 중인 파일이나 현재 검증이 끝날 때까지 잠시 걸릴 수 있다. 새 실행에는 항상 새 폴더가 생긴다.
7. 완료 후 **3D 점군**과 **정사사진**을 전환한다. 점군은 왼쪽 끌기로 회전, 오른쪽 끌기로 이동하며 **높이**를 누르면 색이 높이에 따라 바뀐다. 휠로 확대하고 두 번 클릭하거나 F를 누르면 전체를 본다. 숫자 1·2·3은 사진·점군·정사사진, Ctrl+L은 로그, F1은 도움말이다.
8. **점군 내보내기** 또는 **정사사진 내보내기**에서 새 파일 이름을 지정한다. 기존 파일과 같은 이름은 거부한다. 다음에 **결과 열기**로 실행 폴더의 `process.json`을 선택하면 사진, 점군, 정사사진을 함께 다시 연다. 단독 LAS/LAZ, 위치 정보가 있는 8·16비트 RGB GeoTIFF도 직접 열 수 있다.

점군은 현재 영역에 맞춰 상세도를 바꾼다. 첫 화면은 멀리 떨어진 이상점의 영향을 줄이고 전체 보기를 누르면 원본 전체 범위에 맞춘다. 정사사진은 긴 변 최대 4,096픽셀로 표시한다. 내보내기는 원본 파일 전체를 복사하며 좌표 변환이나 재압축을 하지 않는다. 지면 분류는 SMRF를 쓴다. 건물·식생·차량 추가 분류 모델을 받을 수 없으면 처리 로그에 경고가 남는다.

## 대용량 점군에서 좌표 확인하기

1. **결과 열기**에서 LAS, LAZ 또는 처리 결과의 `process.json`을 고른다. 원본이 45만 점보다 크면 처음에 공간 색인을 만든다. 아래에서 진행 상황을 확인한다. **읽기 중단**을 누르면 진행 중인 읽기를 취소한다.
2. 움직일 때는 전체 표본으로 위치를 잡고 움직임을 멈추면 화면과 겹치는 구역에서 점을 다시 고른다. 한 화면에 최대 45만 점을 그린다. 확대하면 같은 범위 안에 더 많은 원본 점이 보인다. 전체 보기에서도 작은 물체나 고립점이 표본에서 빠질 수 있다.
3. **위에서 보기**를 누르면 북쪽이 위, 동쪽이 오른쪽이다. **보기 → 점 크기**에서 1~5픽셀을 고른다. 원본 색이 없으면 높이로 표시한다. 높이 범례는 전체 표본의 1~99 백분위수로 정하고 확대해도 유지한다.
4. **S** 또는 조준점 아이콘을 누르고 한 점을 클릭한다. 오른쪽에 원본 점 번호(1부터), LAS 분류 번호와 좌표가 나온다. 화면상 반경 5픽셀 안에서 클릭 위치에 가장 가까운 **원본**을 찾는다. 거리가 같으면 앞쪽 점이 먼저이고 그다음은 원본 번호 순이다. 높이가 다른 점이 겹칠 때는 시점을 회전해 확인한다.
5. **Shift+F**는 선택점 중심으로 확대, **Ctrl+Shift+C**는 좌표 세 값을 탭으로 구분해 복사, **Esc**는 선택 해제다. 점 크기와 시점은 프로젝트에 저장하고 선택 자체는 저장하지 않는다. 표시는 소수 넷째 자리까지이며 복사는 계산한 좌표값을 사용한다.

**좌표 순서에 주의한다.** LAS의 X·Y·Z 순서대로 복사한다. 투영 좌표는 동(E)·북(N)·높이(Z) 순서다. 현장 측량표의 X=북, Y=동은 순서가 다르다. 좌표계나 높이 기준을 자동 변환하지 않는다. 좌표계 미지정 자료는 원본 단위로만 해석한다. 위도·경도, 지구 중심, 높이 전용, 비미터 좌표계가 명시된 파일은 먼저 미터 단위 투영 좌표계로 변환한다. 분류 번호는 파일에 저장된 값이다. 지면 여부나 측량 정확도는 현장에서 별도로 확인한다.

하단에는 화면에 보낸 점 수와 OpenGL 또는 CPU가 표시된다. OpenGL 3.3을 사용할 수 없으면 CPU로 그린다. 하단 설명에 마우스를 대면 드라이버 이름이나 대체 사유를 확인할 수 있다. OpenGL 표시는 소프트웨어 드라이버에서도 나올 수 있다.

### 색인 보관과 재사용

- 같은 원본인지 SHA-256으로 확인한 뒤 색인을 재사용한다. Windows 기본 위치는 `%LOCALAPPDATA%\KPG\cloud`, Linux는 `$XDG_CACHE_HOME/KPG/cloud` 또는 `~/.cache/KPG/cloud`다. 다른 드라이브를 쓰려면 실행 전에 환경 변수 `KPG_CLOUD_CACHE`를 지정한다.
- 1억 점은 원본을 제외하고 처음 만들 때 약 5.44 GB의 여유 공간을 검사한다. 시험한 최종 색인은 약 2.71 GB다. 캐시에도 원본 좌표·색·분류가 들어 있으므로 공개하거나 공유 저장소에 올리지 않는다. 공간을 확보하거나 손상 경고를 처리할 때는 KPG를 닫고 해당 `v2-<SHA-256>` 폴더만 지운다. 원본을 다시 열면 새로 만든다.
- 원본을 변경하면 다시 열어야 한다. 캐시는 원본을 대체할 수 없다. 내보내기는 원본 전체를 복사한다. **프로젝트에서 제외**해도 디스크의 원본과 캐시는 남는다.

### 명령행에서 색인 및 검색 시험

아래 예시는 100만 점 합성 LAS를 새로 만들고, 색인을 만든 뒤 기준 위치에서 가장 가까운 점을 조회한다. 프로그램 폴더에서 의존성을 설치한 Python을 사용한다. Windows에서 `KPG.cmd`로 설치한 경우 `python` 대신 `.venv\Scripts\python.exe`를 쓴다.

```powershell
python -m tools.cloud_benchmark create "../KPG-test/grid.las" --side 1000
python -m kpg cloud-index --cloud "../KPG-test/grid.las"
python -m kpg cloud-index --cloud "../KPG-test/grid.las" --nearest 200050.016 600050.041 --radius 0.02
```

명령행은 작은 파일도 색인을 만든다. `--cache-dir`로 보관 위치를 지정할 수 있다. `--nearest E N`과 `--radius`는 함께 사용한다. 이 예제에서는 500,501번 점까지의 평면 거리가 0.005 m다. 같은 거리라면 높은 점을, 높이도 같으면 원본 번호가 작은 점을 고른다. 종료 코드는 성공 0, 처리 오류 1, 인수 오류 2, 반경 안에 점 없음 3, 사용자 중단 130이다.

[PIX4Dmatic 공식 매뉴얼](https://support.pix4d.com/hc/pix4dmatic)의 [점군 가져오기와 색상 표시](https://support.pix4d.com/hc/import-point-cloud-pix4dmatic), [3D 탐색과 점 크기](https://support.pix4d.com/hc/en-us/articles/360045523171), [단일 선택 S](https://support.pix4d.com/hc/selection-tool)를 참고했다. KPG의 색인 방식, 선택 반경과 단축키는 이 버전의 동작을 기준으로 설명했다. 기존 회전·이동 조작은 유지했다.

## 프로젝트를 저장하고 이어서 작업하기

- **Ctrl+N**으로 빈 프로젝트를 만든다. 사진 폴더, YAML로 준비한 비교시험 입력, 완료된 실행과 외부 점군·정사사진을 열면 왼쪽 **프로젝트 자료**에 쌓인다. 같은 자료를 다시 열면 기존 항목으로 돌아간다. 항목마다 선택 사진·탭·확대·이동·3D 회전·높이 색상·마킹 표시를 기억한다.
- **Ctrl+S**로 저장하고 **Ctrl+O**로 다시 연다. 창에 `.kpg` 한 개를 끌어 놓아도 된다. 프로젝트를 만들지 않고 사진부터 여는 경우 **임시 프로젝트**로 시작한다. 작업을 남기려면 다른 프로젝트로 전환하거나 종료하기 전에 Ctrl+S로 이름을 정한다.
- **Ctrl+Shift+S**는 새 이름으로 프로젝트 문서만 저장한다. **Ctrl+W**는 현재 프로젝트를 닫는다. 시작 화면과 파일 메뉴에서 최근 8개를 열 수 있다. **목록 지우기**는 이 PC의 최근 경로만 지운다.
- 이름을 정한 프로젝트에서 변경이 약 1초간 멈추면 옆에 `.kpg.autosave` 복구본을 만든다. 정상 종료·프로젝트 전환·저장 때 변경을 본문에 반영한다. 비정상 종료 후 열 때 **예**는 복구, **아니요**는 복구본 삭제 후 마지막 저장본 열기, **취소**는 현재 작업 유지다. 손상됐거나 버전이 다른 복구본은 보존하고 정상 저장본을 임시로 연다. 다른 창에서 파일이 바뀌면 덮어쓰지 않고 새 이름으로 저장할 수 있다. 중단된 엔진 계산을 자동 재개하는 기능은 없다.
- `.kpg`는 UTF-8 JSON이며 자료 경로·SHA-256 확인값·입력별 설정·처리 결과 목록·화면 상태를 담는다. 사진, 측량표, 점군 자체는 들어 있지 않다. 복사할 때는 **프로젝트와 자료를 같은 폴더 구조로 함께 옮긴다.** 같은 드라이브는 상대 경로, 다른 드라이브는 절대 경로를 기록한다. 검증된 A/B의 원래 절대 경로가 바뀌면 현장 YAML에서 검증을 다시 진행한다.
- 사진 폴더만 옮겼다면 항목을 선택하고 **파일 > 선택한 자료 다시 연결**을 누른다. 파일명과 내용이 모두 일치해야 한다. 결과는 실행 폴더의 `process.json`을 지정한다. 처음 등록하고 다시 열 때 사진 사본·점군·정사사진을 검증하므로 대용량 자료는 시간이 걸릴 수 있다. **파일 > 선택한 자료를 프로젝트에서 제외**는 디스크의 파일을 유지한다.
- 실제 현장의 `.kpg`와 복구 파일에는 자료 이름과 경로가 기록된다. 현장 자료, 산출물과 함께 공개 저장소 밖에 둔다.

### 처리 설정과 이력

| 항목 | 사진 위치만 사용하는 예비 처리 | 검증된 A/B |
|---|---|---|
| 점군 품질 | 보통 또는 높음 | 높음 |
| 정사사진 요청 해상도 | 1~50 cm/픽셀 | 5 cm/픽셀 |
| 지면 분류 | 사용 또는 사용 안 함 | 사용 |
| 동시 처리 수 | 1~8개 | 4개 |

해상도는 요청값이며 ODX가 원본 지상표본거리(GSD)에 따라 제한한다. 실제 값은 정사사진 아래에 표시한다. 동시 처리 수를 높이면 메모리 사용량이 늘어난다. 왼쪽에서 **입력 사진 폴더**를 선택하면 설정을 바꿔 새로 처리할 수 있다. **완료된 각 결과**를 선택하면 당시 설정과 로그가 표시된다. 실패·중단된 시도는 실행 폴더의 `process.json`과 `process.log`에서 확인한다.

## 현장 기준점과 기존 마킹으로 처리하기

1. `examples/config.example.yaml`을 복사하고 원본 사진, 측량표, PIX4Dmatic Export marks, 지오이드·높이 근거, RTK 정책을 채운다. 설정 방법은 아래 각 절에 있다. 현장 자료와 산출물은 공개 저장소 밖에서 관리한다.
2. **파일 > 현장 설정으로 비교시험 준비**에서 YAML을 열고 A/B 사본을 보관할 전용 폴더를 선택한다. 예를 들어 원본은 `D:\현장\사진`, YAML의 `project.output_dir`은 `D:\현장\검증`, 사본은 `D:\현장\입력`, ODX 처리 결과는 `D:\현장\처리`로 지정한다. 프로젝트마다 선정 사진의 사본이 생기므로 여유 공간을 확인한다.
3. KPG가 사진을 선별하고, 사본을 원본과 대조해 `geo.txt`와 `gcp_list.txt`를 만든다. 두 프로젝트에 같은 입력을 넣어 `verify-ab`로 검증한다. 경고를 로그에서 확인하고 A 또는 B를 선택한다. 사진의 민트색 표시는 기준점, 주황색은 검사점이다. **마킹**으로 표시를 켜고 끈다. 원본 픽셀 검수용 PNG는 `make-gcp` 실행 폴더의 `preview`에 있다. 직접 마킹 편집은 첫 현장 비교 후 결정한다.
4. **처리 시작**으로 한 조건을 처리한다. 다른 조건은 **파일 > 검증된 비교시험 열기**에서 같은 `verify-ab` 실행 폴더의 `ab_manifest.json`을 선택한다. 수동으로 준비한 경우에도 `--selection`과 `--gcp-run`을 모두 사용한 검증 기록이 필요하다. 두 프로젝트와 선정·마킹 검증 기록의 원래 경로를 유지한다.
5. 완료된 두 실행 폴더를 아래의 `odx-report --verified ... --pair ...`에 전달해 수치와 조건을 비교한다. 이어서 `cross-sections`, `compare-sections`에 각 점군을 사용한다. 처리 성공은 파일 생성과 기본 검증을 뜻하며 측량 정확도는 독립 검사점과 실측 횡단으로 판단한다.

### PowerShell에서 같은 처리 실행

프로젝트 루트의 활성 Python 환경에서 실행한다. `KPG.cmd`로 설치했다면 아래 `python` 대신 `.\.venv\Scripts\python.exe`를 써도 된다.

```powershell
python -m pip install -r requirements-desktop.txt
python -m kpg.desktop
python -m kpg process --photos "D:\현장\사진" --quality medium --resolution 8 --concurrency 3 --no-ground --output "D:\현장\예비"
$verified = "D:\현장\검증\verify-ab\이번실행폴더"
python -m kpg process --verified $verified --side A --output "D:\현장\처리"
python -m kpg process --verified $verified --side B --output "D:\현장\처리"
```

예비 처리의 기본 품질은 `high`이며 `medium`도 선택할 수 있다. A/B는 `high`로 고정한다. 예비 처리의 지면 분류는 기본으로 켜져 있으며 위 예시는 `--no-ground`로 끈다. 별도 3D 메시 내보내기는 `--skip-3dmodel`로 생략한다. 밀집 점군과 정사사진용 2.5D 표면을 생성한다. 동시 처리 수의 기본값은 4다. 실행별 폴더에 입력 사본과 `process.log`, 처리 상태·조건·시간을 담은 `process.json`이 남는다. 한 묶음으로 정렬된 사진 수, LAZ 점 수, GeoTIFF 데이터, 두 좌표계 일치를 검사한다. 실패·중단된 폴더를 재사용하지 않는다. 주요 결과는 다음 두 파일이다.

- `odm_georeferencing/odm_georeferenced_model.laz`
- `odm_orthophoto/odm_orthophoto.tif`

## 비교시험 입력 명령

KPG는 DJI Matrice 4E 원본 JPG, PIX4Dmatic에서 내보낸 픽셀 마킹, 현장 측량좌표표로 ODX 비교시험 입력을 만든다. A와 B에는 같은 사진, 마킹, GCP, 검사점, 사진 위치 파일을 공급한다. 번들조정에서 사진 GPS 위치 제약을 사용하는 조건만 바꾼다.

| 명령 | 주 산출물 | 쓰임 |
|---|---|---|
| `inspect-photos` | `photos_meta.csv` | 사진별 좌표 출처, 절대·상대 높이, RTK, 자세, 방향, 누락 태그 점검 |
| `make-gcp` | `gcp_list.txt`, `gcp_check.csv`, `point_name_map.csv`, `gcp_manifest.json` | 측량점과 마킹 결합, 검사점 분리, 남은 관측 수 확인, 입력 해시 기록 |
| `make-geo` | `geo.txt`, `geo_detail.csv`, `selected_photos.txt`, `excluded_photos.txt`, `selection.json` | 현장 높이 기준과 RTK 정책을 적용한 사진 위치 및 공통 처리 목록 생성 |

## 입력 명령만 설치하고 실행하기

Windows 10/11에서 ZIP을 풀고 `README.md`가 있는 폴더에서 PowerShell을 연다. Python 3.11 이상을 사용한다. 아래 예시는 3.11 기준이다.

```powershell
py -3.11 -m venv .venv
$kpgRoot = (Get-Location).Path                     # README.md가 있는 배포 폴더
$py = Join-Path $kpgRoot ".venv\Scripts\python.exe"
$env:PYTHONPATH = $kpgRoot                         # 다른 폴더에서도 python -m kpg가 동작하게
& $py -m pip install -r requirements.txt
& $py -m pytest -q
Copy-Item .\examples\config.example.yaml ".\현장 설정.yaml"
$cfg = Join-Path $kpgRoot "현장 설정.yaml"
```

**주의**: KPG는 설치형 패키지가 아니다. `python -m kpg`는 현재 폴더 또는 `PYTHONPATH`에 배포 폴더가 있어야 동작한다. 위 블록은 반드시 **배포 폴더(README.md가 있는 폴더)에서** 실행하고, 이후 다른 폴더로 이동해도 같은 PowerShell 창에서는 `$py`, `$cfg`, `$env:PYTHONPATH`가 절대 경로로 남아 있어 동작한다. 새 PowerShell 창을 열면 배포 폴더에서 `$kpgRoot`, `$py`, `$env:PYTHONPATH`, `$cfg` 네 줄을 다시 실행한다.

실행 의존성은 Pillow, pyproj, PyYAML이고, 횡단 기능(`cross-sections`)에는 numpy와 laspy(LAZ 읽기용 lazrs 포함), ezdxf(중심선 DXF 읽기와 종단면도·횡단면도 양식 쓰기)가 더 필요하다. pytest는 테스트에만 사용한다. 입력 명령은 설치 후 인터넷이나 외부 메타데이터 프로그램 없이 동작한다. 데스크톱과 `process`는 위의 `requirements-desktop.txt`를 사용한다. 폐쇄망에서는 같은 운영체제·Python 버전용 wheel을 준비하고 `pip install --no-index --find-links <wheel폴더> -r requirements.txt`로 설치한다. 구형 PowerShell에서 출력을 파일로 리디렉션할 때는 `$env:PYTHONUTF8 = "1"`로 Python 표준 출력 인코딩도 지정할 수 있다.

**사진만 먼저 점검**하려면 YAML에 아래 두 경로만 있으면 된다. 산출물 전용 폴더는 원본·설정·처리용 사진 폴더와 겹치지 않게 놓는다. YAML의 상대 경로는 설정 파일 위치 기준이고 명령행 경로는 현재 폴더 기준이다.

```yaml
project:
  output_dir: D:/관보 시험/결과
photos:
  dir: D:/관보 시험/원본 사진
  recursive: false
```

```powershell
& $py -m kpg inspect-photos --config $cfg
& $py -m kpg make-gcp --config $cfg --preview
& $py -m kpg make-geo --config $cfg
```

두 번째 명령부터는 예제의 해당 설정을 채운다. `make-gcp` 단독 실행은 원본 전체로 마킹을 점검하며 지오이드와 RTK 정책을 요구하지 않는다. `make-geo`는 마킹 파일과 측량 CSV를 읽지 않으며 측량의 수평·수직 기준 설정을 사용한다. 확인할 수 없는 높이 근거와 RTK 정책의 예제값은 비워 두었다. 모든 설정 키와 단위는 예제의 한국어 주석에 있다. [예제 설정](examples/config.example.yaml)

## 사진 점검

`.jpg`와 `.jpeg`를 대소문자 구분 없이 찾는다. M4E 원본처럼 미리보기 영상이 붙은 MPO도 첫 영상을 본 영상으로 읽는다. Pillow로 JPEG 마커를 읽고 표준 APP1 XMP 패킷에서 DJI 네임스페이스의 속성과 요소를 읽는다. 위도와 경도는 각각 XMP를 우선하며 비어 있는 성분만 EXIF GPS 도분초에서 읽는다. `latitude_source`와 `longitude_source`에서 출처를 확인한다. `make-geo`(포함 사진)와 `make-gcp`(선정 사진)는 `DewarpFlag`가 0이 아니거나 없는 사진, 카메라 모델·`ImageSource`·영상 크기가 다수와 다른 사진을 오류로 멈춘다. ODX가 한 카메라 모델로 왜곡을 추정하기 때문이다. `inspect-photos`는 출처를 기록만 한다. `make-geo`와 `make-gcp`는 위도와 경도가 **둘 다 XMP**인 사진만 위치로 쓰고, 출처가 섞이거나 EXIF뿐이면 오류로 멈춘다(RTK 정책으로 제외되는 사진은 제외 사유에만 기록). 촬영시각은 EXIF DateTimeOriginal, 없으면 DateTime 순서다.

`photos_meta.csv`의 DJI 열은 부호 등 원본 표기를 보존한다. `missing_dji_tags`는 기대했으나 찾지 못한 태그, `unknown_dji_tags`는 패킷에서 새로 발견한 DJI 태그 이름이다. 없는 값은 빈 칸이다. 화면과 로그에 RtkFlag·AltitudeType별 장수, 유효한 양수 RtkStd의 최소·중앙·최대, Orientation이 1이 아닌 장수와 태그 부재 장수를 기록한다. JPEG 자체가 잘못되거나 지원 범위 밖의 확장 XMP를 발견하면 진단표에 표시한다.

## GCP와 검사점

- **마킹**은 기본적으로 머리글 없는 쉼표 5열 `사진명,점명,픽셀x,픽셀y,정확도`다. 첫 행도 관측이다. `delimiter`, `has_header`, `columns`로 변형을 지정한다. 머리글이 없으면 `field_count`에 전체 열 수를 지정할 수 있다. 머리글 이름은 정확히 일치시킨다. 열 번호는 1부터 시작하는 YAML 정수다. 소수점은 마침표다. 마킹 정확도는 `gcp_check.csv`의 `accuracy_px`에 그대로 남긴다.
- **측량**은 수평과 높이 모두 m 단위만 지원한다. 국내 측량표의 X는 북, Y는 동이다. `survey.py`가 Y, X, H를 E, N, H 순서로 한 번 배열한다. `survey.horizontal_crs`와 `crs.horizontal`은 일치해야 한다. 기본은 EPSG:5187이다. 현장 E/N 범위는 `crs.bounds_check`, 성과표와 독립된 기지점의 E/N 및 평면거리 허용차는 `crs.survey_controls`에 입력한다. 넓은 사각 범위 안에 X/Y를 뒤바꾼 값도 들어갈 수 있다. 그래서 `make-gcp`는 각 마킹 관측마다 측량점과 그 사진의 XMP 촬영 위치(투영) 사이 평면거리를 계산하고, `crs.max_photo_distance_m`(기본 300 m)를 넘으면 오류로 멈춘다. X·Y 열 바뀜, 좌표계 오류, 마킹 점명과 측량 점명의 잘못된 대응을 독립 기지점 없이도 잡는다. 점별 최대 거리는 `point_name_map.csv`의 `max_photo_distance_m`에 남는다. 같은 표에 관측 사진 사이 최대 평면거리(`max_baseline_m`)와 이를 RelativeAltitude 중앙값으로 나눈 기선/높이 비(`base_height_ratio`)도 남는다. 2장 이상에 남은 검사점의 비가 `marks.min_check_base_height_ratio`(기본 0.3)보다 작으면 경고한다. 인접한 두 장에만 마킹된 검사점은 높이 오차를 제대로 검사하지 못하기 때문이다. RelativeAltitude는 이륙 지점 기준이므로 비는 대략값이다. 경사 촬영이 많거나 비행고도가 높으면 값을 늘린다.
- **점명**은 `names.point_whitespace`, `point_case_sensitive`로 결합하고 `survey.role_map`으로 역할을 정한다. GCP의 점명 철자를 유지하고 검사점에만 대문자 `CHK-`를 한 번 붙인다. GCP의 `chk-` 등 예약 접두어, 정규화·접두어 처리 후 점명 충돌, 역할 미정은 오류다. ODX가 재독해할 수 있는 점명 내부의 단일 공백은 유지한다. 사진명은 마킹 결합 시 경로 제거·대소문자 옵션을 지원하며 항상 실제 파일명을 출력한다.
- **정밀도**는 측량 E/N/H를 소수 셋째 자리까지 기록하고, 픽셀은 내보낸 십진 정밀도를 유지한다. 측량 반올림은 동률에서 짝수 방향이다. 출력 정밀도의 같은 E/N/H에 두 점이 있으면 중단한다. ODX가 이 수치로 관측을 묶고 먼저 읽은 점의 역할을 채택하기 때문이다.
- **검증**은 유효한 점·사진 연결, 사진과 점의 중복 마킹, 픽셀 범위 `0 ≤ x < 폭`, `0 ≤ y < 높이`, 유한한 수치, 현장 범위, 실제 남은 GCP와 검사점 수를 검사한다. 같은 파일명이나 Windows에서 대소문자만 다른 파일명이 둘이면 중단한다. 측량표에만 있는 점, 남은 관측 사진이 1~2장인 점, 마킹된 GCP가 1~4개인 경우에는 경고한다. GCP 또는 검사점 마킹이 모두 사라지면 실패한다.
- **검사점 수**는 한 장에만 남은 점과 서로 다른 사진 두 장 이상에 남은 점을 구분한다. 후자가 0개면 A/B 입력 확정을 중단한다. 두 장 이상은 관측 수 조건이며 실제 3차원 교차의 기하와 오차는 후속 처리에서 평가한다.
- **미리보기**는 `--preview`로 원본 배열에서 각 점의 중앙에 가까운 관측과 가장자리 관측, 가능하면 중간 관측까지 고른다. 관측이 한 장이면 한 장을 쓴다. `preview/<점명>/` PNG의 십자선과 표지 중심을 비교한다. `point_name_map.csv`에는 원명·출력명·관측 사진 수·안전한 폴더명이 있고 `preview_index.csv`에는 실제 사진과 픽셀 위치가 있다. Orientation이 명시적으로 1이 아닌 사용 사진의 마킹은 오류로 보류한다. 방향 태그 부재는 원본 배열 그대로 처리한다.

`gcp_list.txt`의 첫 줄은 수평 CRS다. 이후에는 E N H 픽셀x 픽셀y 사진명 점명 순서로 쓴다. ODX는 앞의 수치 5개와 6번째 사진명 뒤의 문자열을 점 식별자로 사용한다.

```text
EPSG:5187
200000.000 600000.000 70.000 152.12340 98.5000 DJI_0001.JPG G01
200010.000 600020.000 72.000 351.2500 201.875 DJI_0002.JPG CHK-C01
```

## 사진 위치, 높이, 정확도

경도·위도를 `always_xy=True`로 E·N에 투영한다. 높이는 `AbsoluteAltitude`에서만 읽는다. `RelativeAltitude`는 이륙점 기준의 참고 열이다. 세 모드 모두 `photo_altitude_is_ellipsoidal: true`, 확인 근거 `photo_height_evidence`, 기대하는 `expected_altitude_type`, 측량 `height_type`과 `vertical_reference`가 필요하다. 태그 부재를 별도로 확인한 자료는 기대값을 명시적으로 `null`로 둔다. 포함할 사진마다 기대 표기를 대조하며 혼합·충돌·판별 불가는 중단한다.

| `height.mode` | ODX에 쓰는 Z | 확인할 측량 기준 |
|---|---|---|
| `ellipsoidal` | 타원체고 h | `survey.height_type: ellipsoidal` |
| `geoid_grid` | 정표고 H = h − N | `orthometric`, 같은 지오이드 모델명·버전, 현장 기준점 |
| `constant_n` | h − `constant_n_m` | `orthometric`. 로그에 고정 N 시험 확인용으로 표시 |

**격자 모드**는 `height.geoid_model_name`과 `survey.geoid_model_name`을 대조하고, 로컬 파일 경로와 SHA-256을 로그에 남긴다. `grid_checks`에 같은 모델의 독립 조회 경위도·N(m)과 허용차를 적는다. 기준점에서 측정한 `h_ellipsoid_m`, `H_orthometric_m`를 함께 입력하면 h−H도 대조한다. 가설수준점에 별도 보정이 있는 경우 이 비교로 현장 수직기준을 확인한다.

- `.txt`는 머리글 없는 공백 구분 `위도(십진도) 경도(십진도) N(m)`이다. 빈 행과 `#` 주석을 허용한다. 행 방향과 무관하게 전체 직사각형 노드를 정렬해 쌍선형 보간하며 끝 노드를 포함한다. 중복·빠진 노드, 범위 이탈, 보간 가중치가 있는 결측 노드는 오류다. 텍스트의 결측 표지는 `grid_nodata`에 지정한다.
- GTX / GeoTIFF는 pyproj의 로컬 PROJ `vgridshift`로 0 높이에서 N을 조회한다. 격자는 위경도 입력과 양의 N(m) 규약을 독립 조회값으로 통과해야 한다. PROJ의 내장 결측 정의를 쓰며 일부 모서리만 결측이면 버전에 따라 유효 노드로 보간할 수 있다. 현장 경계가 결측 셀에 닿으면 배포 모델의 결측 지도를 점검하고, 엄격한 노드 검사가 필요하면 확인된 텍스트 격자를 사용한다. 파일 부재·미지원 형식·범위 이탈에는 대체 모델을 찾지 않는다. `n_sanity_range`는 해당 현장에서 정한 선택 범위다.

**RTK 정책**은 직접 선택한다. 고정해 기본 플래그는 50이다. 유효한 고정해 수평 정확도는 기본 `max(StdLat, StdLon)`이며 `rss`는 두 성분 제곱합의 제곱근이다. 수직 정확도는 StdHgt다. 먼저 각 성분이 유한한 양수인지 확인한 후 기본 하한 0.01 m를 적용한다. 비고정해·플래그 부재 또는 Std 결측·0·음수·비유한 값에는 같은 정책을 적용한다.

- `exclude`는 두 시험의 공통 처리 목록과 geo에서 사진을 제외한다. `excluded_photos.txt`에 사진명과 사유를 기록한다.
- `downweight`는 좌표와 높이 기준이 확인된 사진을 유지하고 설정한 수평·수직 정확도(기본 5 m)를 쓴다. `geo_detail.csv`의 `included`, `reason` 및 정확도 열에서 확인한다.

`geo_detail.csv`에서 `h_ellipsoid_m`, `geoid_N_m`, `H_orthometric_m`, `z_output_m`, `easting_m`, `northing_m`를 구분한다. 타원체고 모드는 N과 H를 비워 둔다. `geo.txt`는 첫 줄에 CRS, 이후 한 사진당 **사진명 E N Z yaw pitch roll 수평정확도 수직정확도** 9열이다. 아래 합성 예의 단위는 m다.

```text
EPSG:5187
DJI_0001.JPG 200000.000000 600000.000000 70.000000 nan nan nan 0.02 0.03
```

자세 세 칸의 소문자 `nan`은 검토 버전에서 결측으로 읽혀 원본 자세가 유지된다. `0 0 0`은 실제 각도로 적용된다. 정확도 두 칸은 항상 채운다. 한글 사진명과 상위 폴더의 공백을 지원한다. 사진명 자체에 공백이 있으면 ODX geo 파서가 이름을 공백에서 자르므로 원본 파일명을 진단표에 기록하고 생성을 중단한다. `%20`으로 바꾸어 전달하는 방식도 사용할 수 없다.

## A/B 공통 사진 목록 전달

1. 원본 전체로 `make-geo`를 실행한다. 화면에 찍힌 **이번 성공 실행 폴더**를 보관한다. `selected_photos.txt`가 이름 목록이고 `geo_detail.csv`에는 전체 원본의 포함 여부·사유·경로·SHA-256이 있다. `selection.json`은 이 산출물과 geo, 선택한 수평·수직 기준을 연결한다. 이 단계의 geo는 처리 폴더 대조 전 후보다.
2. A와 B를 각각 비어 있는 신규 ODX 프로젝트로 준비한다. 아래처럼 선택된 사진만 두 프로젝트의 평평한 `images` 폴더에 복사한다. `$cand` 값은 1단계에서 표시한 실제 폴더로 바꾼다.
3. 두 생성 명령에 같은 `--selection`을 주고 각 실제 `images` 폴더를 `--processing-dir`로 전달한다. `make-geo`는 현 설정의 RTK 목록과 재생성한 geo도 비교한다. `make-gcp`는 제외 사진의 마킹을 `gcp_check.csv`에 기록하고 남은 점별 수를 다시 센다. 원본·복사본 해시, 이름 대소문자, 누락·추가 파일, 변경된 선정 산출물이 있으면 실패한다.

```powershell
$ErrorActionPreference = "Stop"
$cand = "D:\관보 시험\결과\make-geo\이번후보실행폴더"
$projects = @("D:\ODX 비교\시험A", "D:\ODX 비교\시험B")
$photos = Import-Csv -LiteralPath (Join-Path $cand "geo_detail.csv") -Encoding UTF8 |
  Where-Object { $_.included -eq "yes" }
foreach ($projectDir in $projects) {
    if (Test-Path -LiteralPath $projectDir) { throw "새 프로젝트 경로가 필요합니다 $projectDir" }
    $images = Join-Path $projectDir "images"
    New-Item -ItemType Directory -Path $images | Out-Null
    foreach ($photo in $photos) {
        Copy-Item -LiteralPath $photo.path -Destination (Join-Path $images $photo.image)
    }
    & $py -m kpg make-geo --config $cfg --selection $cand --processing-dir $images
    if ($LASTEXITCODE -ne 0) { throw "사진 위치 입력 검증 실패" }
    & $py -m kpg make-gcp --config $cfg --selection $cand --processing-dir $images --preview
    if ($LASTEXITCODE -ne 0) { throw "마킹 입력 검증 실패" }
}
```

4. 각 프로젝트 폴더 바로 아래에 성공한 실행의 `gcp_list.txt`와 `geo.txt`를 복사한다. 프로젝트 폴더는 `images`, `gcp_list.txt`, `geo.txt`만 있는 상태여야 한다.
5. `verify-ab`로 두 프로젝트를 대조한다. `--gcp-run`에는 A 쪽 `make-gcp` 성공 실행 폴더를 준다.

```powershell
& $py -m kpg verify-ab --config $cfg --a "D:\ODX 비교\시험A" --b "D:\ODX 비교\시험B" --selection $cand --gcp-run "A의 make-gcp 성공 실행 폴더"
```

`verify-ab`는 다음이 하나라도 어긋나면 실패한다.
- A/B의 images 사진 이름 집합과 각 사진의 SHA-256, `gcp_list.txt`와 `geo.txt`의 바이트 내용
- 각 프로젝트 안에서 geo 사진 = images 사진, gcp 사진 ⊂ images 사진, 두 파일의 CRS 첫 줄
- `--selection`: geo.txt가 선정 실행의 geo와 같고, images가 선정 목록·원본 해시와 같은지
- `--gcp-run`: gcp_list.txt가 그 실행 결과와 같고, 그 실행이 `--selection`과 같은 선정으로, 같은 사진으로 만들어졌는지(`gcp_manifest.json`)
- images 폴더의 `Thumbs.db`·`desktop.ini`(Windows 탐색기가 만들 수 있다), 사진이 아닌 항목
- 프로젝트 폴더의 이전 처리 흔적(`opensfm`, `images.json`, `odm_*` 등)

`verify-ab`는 **높이 사전 점검**도 한다. 사진별 (geo.txt 높이 − RelativeAltitude)는 이륙 지점 높이이므로 측량점 높이와 대략 같아야 한다. 두 중앙값 차이가 `height.precheck_warn_m`(기본 15 m)를 넘으면 경고한다. 지오이드를 빠뜨리거나 두 번 빼면 국내에서 약 23~32 m 차이가 나는데, B 시험에서는 이런 일정한 높이 오류가 GPS 편향 보정에 흡수되어 결과가 정상처럼 보일 수 있으므로 ODX에 넣기 전에 확인한다. 이륙 지점이 현장보다 크게 높거나 낮아도 경고가 날 수 있다.

성공하면 `ab_manifest.json`에 두 파일과 사진의 해시, 사진·GCP·검사점·관측 수, 높이 사전 점검 값이 남는다. ODX에 넘기기 직전에 실행한다. 고정 N 출력은 이 절차를 거쳐도 시험 확인용이다.

`make-gcp`의 `gcp_manifest.json`에는 설정·마킹·측량표의 경로와 SHA-256, 픽셀 오프셋, 사용한 선정 실행(`selection.json`, `selected_photos.txt`, `geo.txt` 해시), 사용 사진별 해시, `gcp_list.txt` 해시가 기록된다.

## ODX에서 비교할 조건

| 조건 | A | B |
|---|---|---|
| 사진, `--gcp`, `--geo` | 공통 확정 입력 | A와 동일 |
| `--force-gps` | 끔(생략) | 켬 |
| `--use-exif` | 끔(생략) | 끔(생략) |
| `--gps-accuracy` | 생략 | 생략 |
| `--pc-classify` | 켬 | 켬 |
| `--pc-quality` | `high` | `high` |
| `--feature-quality` | `high`(ODX 기본값) | `high` |

**횡단 비교를 위한 점군 옵션**(ODX `modules/config.py`에서 확인한 기본값)

- `--pc-classify`는 기본이 꺼짐이다. 켜야 결과 점군(`odm_georeferencing/odm_georeferenced_model.laz`)에 지면 분류가 들어가 `cross-sections`에서 `classes: [2]`를 쓸 수 있다. 처음부터 켜고 처리해야 다시 처리하지 않는다. `--dtm`을 주면 자동으로 켜진다.
- 지면 분류는 SMRF 방식이고 기본값은 `--smrf-slope 0.15`, `--smrf-threshold 0.5`(m), `--smrf-window 18`(m), `--smrf-scalar 1.25`다. 실제 M4E 4장 점군에서는 이 기본값으로 높이 1 m쯤의 비탈과 0.4 m 단차가 지면으로 남았고 주차된 차량은 빠졌다. **경계석과 측구 벽을 지면으로 남기는지는 아직 확인하지 못했다.** 첫 본 처리 점군에서 `classes: all`과 `classes: [2]`로 `cross-sections`를 각각 실행하고 `compare-sections`로 겹쳐 보면, 분류가 깎아 낸 곳이 바로 보인다. 깎였다면 `all`로 비교하거나 SMRF 값을 조정한다.
- `--pc-quality`는 기본이 `medium`이고 한 단계 올릴 때마다 처리 시간이 약 4배가 된다(`ultra`, `high`, `medium`, `low`, `lowest`). `--feature-quality`는 기본이 `high`다. 경계석처럼 작은 형상은 점군 밀도에 좌우되므로 **판정용 처리는 `--pc-quality high`로 정했다**(2026-12-04). `odx-report`는 로그의 두 값이 설정 `odx.expected_pc_quality`, `odx.expected_feature_quality`(기본 둘 다 `high`)와 다르면 오류로 알린다. 흐름만 확인하는 연습 처리를 `medium`으로 했다면 그 실행의 설정에서 기대값을 `medium`으로 바꾼다.
- `--pc-filter`(기본 5), `--pc-sample`(기본 0)은 기본값 그대로 둔다.

ODX 3.8.7 검토 커밋은 `3730775b092ff9e5753a0ffb1829e81a2b077c65`다. 설치판에서 아래 파일·옵션의 의미를 다시 확인한다.

- 사진 위치 파서는 파일명을 대소문자까지 정확히 조회하고 9열의 자세 결측과 두 정확도를 읽는다. 적용 코드는 기존 자세를 유지하는 조건을 결정한다. [modules/geo.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/modules/geo.py) · [modules/photo.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/modules/photo.py)
- 마킹 파서는 6번째 열에서 사진명을 읽고 이후 토큰을 합쳐 점 식별자로 쓴다. 같은 E/N/H끼리 묶고 `CHK-`를 대소문자 없이 확인한다. OpenSfM 관측을 만들 때 원본 픽셀 x와 y에 각각 0.5를 더해 정규화한다. [modules/gcp.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/modules/gcp.py)
- 두 실행 로그에서 `Updated … image positions`와 `Found … usable images`가 모두 확정 목록 수와 같은지 확인한다. 하나라도 빠지면 원본 위치와 geo 위치가 섞일 수 있다. `Forcing GPS DOP to … for all images`가 있으면 전역 정확도가 사진별 값을 덮어쓴 실행이다. 기존 `images.json`을 불러온 흔적, 위치 갱신 단계 생략, 전 실행의 `opensfm` 산출물이 보이면 새 프로젝트에서 다시 시작한다. 검사점만 남으면 데이터셋 단계가 `force-gps`를 켤 수 있다. [stages/dataset.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/stages/dataset.py) · [modules/config.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/modules/config.py)
- 다음 묶음에서 `opensfm/config.yaml`의 실효 설정과 `opensfm/ground_control_points.json`의 점별 역할·관측 수를 진단표와 맞춘다. A는 `bundle_use_gcp` 활성과 `bundle_use_gps` 비활성, B는 GCP와 GPS 위치 제약 및 `bundle_compensate_gps_bias` 동작을 기록한다. [modules/osfm.py](https://github.com/WebODM/ODX/blob/3730775b092ff9e5753a0ffb1829e81a2b077c65/modules/osfm.py)

### 실제 ODX로 확인한 것 (2026-12-04, 도커판 `webodm/odx` 3.8.7)

Linux의 도커에서 `webodm/odx:latest`(다이제스트 `sha256:f3f70cd9…5c949`, 로그의 버전 3.8.7)를 직접 돌려 확인했다. 사무실의 설치 방식(도커, WebODM 화면)과 Windows에서는 아직 확인하지 않았다.

실행한 명령은 아래와 같다. 프로젝트 폴더 바로 아래의 `gcp_list.txt`와 `geo.txt`는 ODX가 스스로 찾으므로 `--gcp`, `--geo`를 주지 않아도 된다(로그의 `gcp`, `geo` 옵션은 `None`으로 남는다). 한글 폴더명과 공백이 든 경로도 통과했다.

```powershell
docker run --rm -v "D:\ODX 비교:/datasets" webodm/odx --project-path /datasets 시험A --pc-quality high --pc-classify
docker run --rm -v "D:\ODX 비교:/datasets" webodm/odx --project-path /datasets 시험B --pc-quality high --pc-classify --force-gps
```

- **도커 이미지에는 버전 꼬리표가 없다**(`latest`, `gpu` 등뿐). `docker pull`을 다시 하면 버전이 바뀔 수 있으므로 비교시험 중에는 다시 받지 않고, `docker images --digests webodm/odx`로 다이제스트를 적어 둔다. `odx-report`는 로그의 버전이 3.8.7이 아니면 경고한다.
- **KPG 전체 흐름 통과**: 실제 M4E 사진 4장으로 `make-geo` → `make-gcp`(`pixel_offset -0.5`) → `verify-ab` → ODX A/B → `odx-report --verified --pair`가 오류 없이 끝났다. 측량 좌표(EPSG:5187)에 일부러 넣은 검사점 오차(동 +0.05, 북 -0.03, 높이 +0.10 m)가 `point_errors.csv`에 -0.049, +0.033, -0.100으로 나왔다. 오차의 정의(결과 - 측량)와 축, 좌표계 변환이 맞다는 뜻이다. 기준점과 마킹은 정렬 결과에서 거꾸로 만든 것이라 **정확도 수치 자체는 의미가 없다.**
- **`geo.txt`**: 로그에 `Updated 4 image positions`가 찍히고, ODX가 쓴 사진 위치(`images.json`)의 정확도가 KPG가 준 값(0.01 m)으로 바뀌었다. `nan nan nan`(자세 없음)도 그대로 읽는다. `geo.txt`가 없으면 ODX는 사진 XMP의 `RtkStd*`를 스스로 읽어 **2배**로 쓴다(이 사진에서는 수평 0.0049, 수직 0.0124 m).
- **`gcp_list.txt`의 픽셀 기준**: 맨 위 왼쪽 픽셀의 **중심**이 (0, 0)이다. 이 기준으로 만든 마킹은 GCP 재투영 잔차 평균이 0.00 px였다.
- **B 시험의 편향 보정**: 사진 높이에 일부러 25 m를 더한 `geo.txt`로 처리하니 A에서는 `gps_offset` 경고(상 -25.15 m), B에서는 `gps_bias` 경고(상 -25.16 m)로 드러났고 B의 검사점 오차는 A와 같았다. 높이 기준 오류가 B에서 숨는다는 예상 그대로다.
- **지면 분류는 두 단계**다. 첫 단계 SMRF가 지면(2)을 정하고, 둘째 단계 OpenPointClass는 **지면이 아닌 점만** 건물·식생·차량으로 다시 나눈다(`pcclassify -u -s 2,64`). 둘째 단계는 처리 중에 GitHub에서 모델 파일을 내려받는데, 인터넷이 막혀 있으면 경고만 남기고 건너뛴다. 지면(2)은 바뀌지 않으므로 `classes: [2]` 횡단에는 영향이 없다.
- **결과 점군**(`odm_georeferencing/odm_georeferenced_model.laz`)은 LAS 1.4(점 형식 7), WGS84 UTM 52N이고 `cross-sections`가 그대로 읽는다. 주차된 차량은 SMRF가 지면에서 빼 주었다.
- **`--pc-quality`에 따른 차이**(M4E 4장 한 줄, 고도 약 44 m): `high`는 1 m²에 약 270점, `ultra`는 약 1,000점(3.7배)이고 점군 생성 시간은 76초에서 302초로 4배였다. 다만 사진이 4장뿐이고 횡단 위치가 촬영선에서 34 m 떨어진 가장자리라, 같은 사진을 두 번 처리한 지반선끼리도 3~10 cm 달랐다. **경계석이 살아나는지는 이 자료로 판단할 수 없다.** 본 처리에서 `high` 결과를 본 뒤, 필요하면 같은 입력을 `ultra`로 한 번 더 처리해 `compare-sections`로 겹쳐 본다.
- **처리시간 기록**: `log.json`의 단계에는 시작 시각만 있다(마지막 단계만 `totalTime`). `odx-report`는 다음 단계 시작 시각과의 차로 단계별 시간을 낸다. 같은 값이 프로젝트 폴더의 `benchmark.txt`에도 있다.

## ODX 결과 검수 (`odx-report`)

ODX 처리가 끝난 프로젝트 폴더 하나를 읽어 비교시험에 필요한 값을 뽑는다. A와 B에 각각 실행한다. `--pair`에 짝이 되는 시험의 프로젝트 폴더를 주면 짝도 같은 기준으로 읽어, 두 처리가 `force-gps` 말고 같은 조건이고 둘 다 유효한 처리인지 대조한다.

```powershell
& $py -m kpg odx-report --config $cfg --project "D:\ODX 비교\시험A" --verified "verify-ab 성공 실행 폴더" --pair "D:\ODX 비교\시험B"
& $py -m kpg odx-report --config $cfg --project "D:\ODX 비교\시험B" --verified "verify-ab 성공 실행 폴더" --pair "D:\ODX 비교\시험A"
```

| 읽는 파일 | 확인하는 것 |
|---|---|
| `log.json` | ODX 버전, 성공 여부, 전체·단계별 처리시간, `force_gps`·`use_exif` 옵션, `Updated … image positions` 수 = `Found … usable images` 수, 전역 GPS 정확도 덮어쓰기, 검사점만 남아 force-gps가 켜진 경우, **이전 실행의 결과물을 다시 쓴 흔적**(`images.json`, OpenSfM 설정·특징점·정합·재구성·통계 등 ODX가 "이미 있어 건너뛴다"고 남긴 메시지), 재구성이 여러 덩어리로 나뉘어 ODX가 합친 경우, `--gcp`·`--geo`로 프로젝트 폴더 밖의 파일을 읽은 경우. 옵션 89개 전체를 `odx_report.json`에 남긴다 |
| 짝 시험의 폴더 전체(`--pair`) | 엔진·버전·사진 수·재구성한 사진 수가 같은지, 한쪽만 `force_gps`인지, 그 밖의 옵션이 모두 같은지. 프로젝트 이름·경로, `end_with`, `rerun*`, `max_concurrency`처럼 결과를 바꾸지 않는 값은 달라도 된다. 짝에도 이 표의 검사를 모두 적용해, 짝이 실패했거나 입력이 다르거나 이전 결과물을 다시 쓴 처리면 `pair_invalid` 오류로 그 오류 코드를 알려 준다 |
| `opensfm/config.yaml` | A: `bundle_use_gcp` 켬·`bundle_use_gps` 끔, B: GCP·GPS 제약과 `bundle_compensate_gps_bias` 켬 |
| `opensfm/ground_control_points.json` | ODX가 실제로 읽은 점이 프로젝트 폴더의 `gcp_list.txt`와 **값까지** 같은지: 점 역할, 관측 수, 좌표(2 mm 이내), 마킹 픽셀(0.01 px 이내). `gcp_list.txt`를 고친 뒤 ODX를 다시 돌리지 않은 처리를 잡는다 |
| `opensfm/stats/stats.json` | 점별 오차(동·북·높이), 마킹 재투영 잔차, GPS 오차, **GPS 편향 추정값**, 재구성 덩어리 수와 빠진 사진 수. ODX가 읽은 점인데 통계에 없는 점 |
| `opensfm/exif/*.exif`, `opensfm/reference_lla.json` | ODX가 쓴 사진 위치의 평균. 편향 추정값을 사진 위치에서의 실제 이동량으로 바꾸는 데 쓴다 |

산출물은 `odx_report.json`(전체 값), `point_errors.csv`(점별 오차), `mark_residuals.csv`(관측별 재투영 잔차 픽셀)다. 시험을 무효로 만드는 문제는 오류로 기록하고 종료 코드 1을 돌려주지만 보고서는 남긴다.

읽는 법
- **검사점 RMSE**가 독립 정확도다. 오차는 (ODX가 삼각측량한 위치 − 측량 위치)이며 국소 동·북·상 방향의 m다.
- **높이 기준 오류 찾기**: A에서는 `gps_offset` 경고(결과 - 사진 위치의 평균)로, B에서는 `gps_bias` 경고(ODX가 편향 보정으로 사진 위치를 옮긴 양)로 나타난다. 둘 다 **상이 음수면 사진 높이가 GCP 기준보다 높았다**는 뜻이다. B는 편향을 흡수하므로 검사점 오차만 보면 정상처럼 보일 수 있다. 경고 기준은 `odx.bias_warn_m`(기본 0.5 m)이다.
- **B의 편향은 사진 위치에서의 이동량으로 읽는다**: ODX가 추정하는 편향은 회전·축척·이동을 함께 가진 변환이라, `stats.json`의 이동 성분(`translation`)만 읽으면 작은 회전이 사진 높이만큼의 팔 길이로 섞인다. 실제 처리에서 이동 성분은 북 4.5 m였지만 사진 위치는 3 mm도 움직이지 않은 경우가 있었다. `odx-report`는 사진 위치 평균에 그 변환을 적용해 실제 이동량(`gps_bias.…shift_at_photos_m`)을 내고 그 값으로 경고한다. 원래 값(`rotation`, `translation`, `scale`)도 `odx_report.json`에 남긴다.
- **반 픽셀 원점**: 같은 입력을 `marks.pixel_offset_x/y` 0과 -0.5로 각각 처리해 **검사점** 쪽 `check.mean_residual_x_px`, `mean_residual_y_px`가 0에 가까운 쪽을 고른다. GCP 쪽 평균은 번들조정이 흡수해서 판정에 쓸 수 없다. 실제 엔진에서 모든 마킹을 +0.5 px 밀어 처리하니 GCP 평균은 -0.05, -0.07 px에 그쳤고 검사점 평균은 -0.27, -0.68 px(밀지 않으면 0.01 px)로 드러났다. 검사점 평균이 x·y 모두 음수 쪽으로 약 반 픽셀이면 `pixel_offset`을 -0.5로 한다. 검사점 마킹 수가 적으면 평균이 흔들리므로 마킹 40개 안팎은 있어야 한다. 반 픽셀은 M4E 고도 44 m에서 지상 약 6 mm다.
- **B인데 편향이 없으면 B 시험이 아니다**: B의 `stats.json`에 편향이 추정되지 않은 채(회전 0, 이동 0, 축척 1) 적혀 있으면 `bias_missing` 오류다. ODX가 나뉜 재구성을 합치면 편향 추정값이 사라져, 사진 높이가 25 m 틀려도 "0 m 옮김"으로 보인다. B는 편향 보정 뒤의 값이라 결과 - 사진 위치의 평균이 0에 가까워야 하므로(실제 처리: 편향 -25.2 m일 때 평균 -0.002 m), 이 평균이 `odx.bias_warn_m`을 넘으면 B에서는 경고가 아니라 `gps_offset` 오류다.
- **새 폴더에서 처음부터 한 번에 처리한다**: 같은 폴더에서 다시 돌리거나 다른 처리의 `opensfm` 폴더를 가져다 쓰면 ODX는 있는 결과물을 그대로 쓰고 로그에 경고 한 줄만 남긴다. 그 결과는 이번 입력으로 만든 것이 아닐 수 있고 처리시간도 비교할 수 없으므로 `outputs_reused` 오류로 처리한다.
- **빠진 사진과 나뉜 재구성은 오류다**: 재구성이 한 덩어리가 아니면 `components`, 재구성되지 않은 사진이 있으면 `shots_lost` 오류다. 빠진 사진이 횡단 구간과 상관없어 받아들일 수 있으면 설정 `odx.max_lost_photos`에 그 수를 적는다(그러면 경고). 그래도 A와 B가 재구성한 사진 수는 같아야 한다.
- **ODX는 프로젝트 폴더의 `gcp_list.txt`·`geo.txt`를 읽어야 한다**: `--gcp`, `--geo`로 다른 경로를 주어 처리했으면 `input_path` 오류다. KPG와 `verify-ab`가 대조하는 파일이 ODX가 읽은 파일이 아니기 때문이다.
- `--verified`를 주면 사용 사진 수, 점 수, `gcp_list.txt`·`geo.txt` 해시가 `verify-ab`로 확인한 입력과 같은지도 대조한다. `--pair`를 함께 주면 짝의 입력도 같은 확인본과 대조한다.
- 결과 파일의 구조가 예상과 다르면(ODX 버전이 바뀌었거나 파일이 잘림) `odx_format` 오류를 내고, 읽을 수 있는 나머지 값은 보고서에 남긴다. `log.json`을 읽지 못하면 A인지 B인지 알 수 없으므로 시험별 판정은 하지 않는다.

**확인한 것과 남은 것**: 파일 형식은 ODX 3.8.7(커밋 `3730775b`)과 그 OpenSfM(`c303f195`) 소스로 맞췄고, 2026-12-04에 도커판 3.8.7의 실제 처리 결과(공개 예제 사진 77장의 A·B, M4E 4장의 A·B)로 대조했다. 남은 것은 사무실 설치판과 Windows다. WebODM 화면으로 실행하면 프로젝트 폴더가 WebODM 자료 폴더 안에 있고 GCP 파일을 `--gcp` 경로로 넘기므로 지금 기준으로는 `input_path` 오류가 난다. 사무실에서 WebODM 화면을 쓰기로 하면 그 폴더 구조에 맞춰 고친다. 실제 기준점·마킹으로 낸 정확도는 다음 주 자료가 와야 나온다.

## 횡단·종단 추출 (`cross-sections`)

점군에서 측점별 횡단 지반선과 중심선 종단 지반선을 뽑아 ZWCAD에서 열 수 있는 DXF와 CSV로 낸다. PIX4Dmatic 점군과 ODX 점군에 같은 설정으로 각각 실행하면 두 결과를 같은 측점에서 비교할 수 있다. 중심선은 CSV로도, ZWCAD에서 그린 선(DXF)으로도 줄 수 있다(아래 "도면의 선으로 종단·횡단 만들기").

```powershell
& $py -m kpg cross-sections --config $cfg
```

![합성 자료로 만든 횡단 예](docs/sample_sections.png)

**입력**
- `pointcloud.file`: LAS/LAZ, 또는 머리글 없는 텍스트(`E N H` 세 열이나 `E N H 분류` 네 열. 열이 더 있으면 넷째 열을 분류로 보지 않는다). 머리글의 점 수보다 적게 읽히는 LAS(복사가 끊긴 파일)와 숫자가 아닌 값이 든 텍스트는 오류로 멈춘다.
- `pointcloud.crs`(필수): 점군의 수평 좌표계. **ODX는 결과 점군을 WGS84 UTM으로 낸다**(부산은 52N, `EPSG:32652`). `crs.horizontal`과 다르면 현장 좌표계로 변환한 뒤 횡단을 뽑는다. 높이는 그대로 쓴다. LAS에 기록된 좌표계가 설정과 다르면 멈춘다. 같은지는 이름이나 표기가 아니라 **좌표로** 판정한다(파일 범위의 점을 서로 변환해 1 mm 넘게 움직이면 다른 좌표계). LAS는 좌표계를 옛 표기(WKT1)로 적어서, 같은 EPSG:5187도 글자로 견주면 다르다고 나오기 때문이다. 지역 좌표계(Arbitrary)로만 적힌 점군은 견줄 수 없으므로 경고를 남기고 설정값을 쓴다.
- `pointcloud.classes`(필수): 사용할 분류 번호 목록. 지면은 보통 `[2]`다. 분류가 안 된 점군이면 `all`.
- `centerline.file`: 중심선 꼭짓점 CSV(측량표와 같이 X=북, Y=동. 곡선 구간은 꼭짓점을 촘촘히 넣는다) 또는 DXF.
- `sections.interval_m`, `left_m`, `right_m`(필수): 측점 간격과 좌우 폭.
- `sections.start_station_m`: 중심선 시작점의 측점. 거리(m)로도, `"No.36+13.4"`처럼 측점 표기로도 쓸 수 있다(번호 x `station_base_m` + 나머지).

**방법**: 측점마다 중심선에 직각인 횡단선을 긋고(꺾이는 꼭짓점 위에서는 이등분 방향), 횡단선 양쪽 `band_m`(기본 0.15 m) 안의 점을 (중심선 기준 거리, 높이)로 옮긴다. 거리 `step_m`(기본 0.05 m) 칸마다 대표 높이(기본 중앙값)를 구하고, `max_gap_m`(기본 0.5 m)보다 넓게 비면 선을 끊는다. 도면용 선은 `simplify_m`(기본 0.01 m) 안에서 직선 구간의 중간점을 지워 꺾임점만 남긴다. 왼쪽 거리는 음수, 오른쪽은 양수다(측점이 커지는 방향을 볼 때). 좌표를 mm로 적으면 길이가 1 mm쯤 어긋나므로, 측점 거리와 꼭짓점·끝점은 2 mm 안에서 같은 위치로 본다. 측점명은 `No.3+10` 형식이며 `station_base_m`(기본 20 m)마다 번호가 오른다.

**산출물**
| 파일 | 내용 |
|---|---|
| `sections.dxf` | 횡단도(R12 DXF, 단위 m). 레이어 `KPG_GROUND` 지반선, `KPG_POINTS` 띠 안의 원래 점(그 횡단의 틀 높이 안에 있는 것만), `KPG_CENTER` 중심선, `KPG_DATUM` 기준고선·눈금, `KPG_TEXT` 측점명·`DL`·`GH`. 각 횡단의 원점은 (중심선, 기준고 DL)이다 |
| `section_plan.dxf` | 횡단 위치 확인용 평면도(도면 X=동, Y=북 실제 좌표) |
| `section_profile.csv` | 단순화 전 지반선: 측점, 거리, 높이, 칸의 점 수, 실제 E·N |
| `section_summary.csv` | 횡단별 중심 좌표, 오른쪽 방위각, 점 수, 점이 있는 칸의 비율, 빈 구간, 최저·최고·중심 높이 |
| `profile.csv` | 종단: 누가거리, 측점명(횡단이 있는 곳), 지반고, 점 수, 실제 E·N, 근거(횡단 중심 / 띠 중앙값) |
| `profile.dxf` | 사무실 양식 종단면도(아래) |
| `section_sheets.dxf` | 사무실 양식 횡단면도(아래) |

점이 있는 칸의 비율이 `min_coverage`(기본 0.8)보다 낮은 횡단은 경고한다. 띠 안에 점이 하나도 없으면 좌표계 문제일 가능성이 커서 멈춘다. 3천만 점(2 km, 횡단 101개) 처리에 약 11초가 걸렸다(Linux 합성 자료).

### 도면의 선으로 종단·횡단 만들기 (DXF 중심선)

PIX4Dmatic(또는 ODX) 처리가 끝난 뒤, ZWCAD에서 중심선을 그린 도면을 DXF로 저장해 주면 점군에서 종단과 횡단을 뽑는다.

```yaml
centerline:
  file: D:/현장 자료/시험현장1/중심선.dxf
  layer: centerline          # 중심선이 있는 레이어
  section_layer: 횡단선       # (선택) 횡단선을 직접 그린 레이어
sections:
  start_station_m: "No.36+13.4"
  interval_m: 20
  left_m: 15
  right_m: 15
```

**도면이 지켜야 할 것**
- **실제 좌표**여야 한다(도면 x = 동 = 측량 Y, 도면 y = 북 = 측량 X, 단위 m). 납품용으로 도곽에 맞춰 옮기거나 돌린 도면은 점군과 겹치지 않는다. 그런 도면이나 mm 단위 도면은 좌표가 현장 좌표계를 쓰는 지역 밖이라 점군을 읽기 전에 오류로 멈춘다. 현황측량 원도처럼 좌표가 살아 있는 도면에서 중심선만 복사해 쓰면 된다. DWG는 읽지 못하므로 "다른 이름으로 저장"에서 DXF로 저장한다. 도면의 단위 설정(`INSUNITS`)은 보지 않는다.
- `centerline.layer`의 **선, 호, 폴리선(호 포함), 스플라인**을 읽어 끝점이 맞닿은 것끼리(5 mm 안) 하나로 잇는다. 호는 벌어짐 1 mm, 각 0.1도 이하의 꺾은선으로 바꾼다. 그 레이어의 블록(측점 표시), 글자, 점은 쓰지 않는다. 블록 안에 든 선은 읽지 않는다.
- 이은 결과가 **양 끝이 열린 선 하나**가 아니면 멈춘다: 떨어진 선이 둘 이상(같은 중심선이 도면 두 장에 복사돼 있는 경우 포함), 갈림길, 닫힌 고리.
- **측점이 커지는 방향**은 폴리선이면 그린 방향이다. 여러 조각이면 먼저 그린 조각의 방향을 따르고, 반대로 그려진 조각이 있으면 경고한다. 실행 화면에 시작·끝 좌표가 찍히니 확인하고, 반대면 `centerline.reverse: true`로 뒤집는다.
- `centerline.section_layer`(선택)의 **직선**은 횡단선이다. 선마다 중심선과 만나는 곳이 측점이 되고(`No.39+6.4`처럼 이름이 붙는다), 방향과 좌우 폭은 그린 대로다. 중심선에 직각이 아니어도 되지만 중심선과 30도 이상으로 만나야 하고, 중심선을 한 번만 가로질러야 한다. 간격 측점과 같은 자리(2 mm 안)에 그리면 그린 선이 우선이다. `interval_m`을 비우고 `include_ends: false`로 두면 그린 선만 낸다.

**종단**: 횡단이 있는 측점의 지반고는 그 횡단의 **중심 높이**다(횡단면도의 GH와 종단면도의 지반고가 같은 값이 되도록). 측점 사이는 `profile.step_m`(기본 1 m)마다 중심선 좌우 `half_width_m`(기본 0.25 m), 앞뒤 `step_m`/2 띠 안 점들의 중앙값이다. 점이 `min_points`(기본 3)보다 적은 곳은 비우고, 빈 구간이 `max_gap_m`(기본 5 m)보다 길면 지반선을 끊는다. 실측 종단은 측점에서만 높이를 알지만, 점군 종단은 그 사이의 굴곡까지 나온다.

**사무실 양식 도면**: 2026-12에 받은 완성 도면(횡단면도, 종단면도)의 배치를 읽어 같은 자리에 그린다. 도곽과 표제는 그리지 않으므로, 사무실 도곽 파일에 원점을 맞춰 붙여 넣어 쓴다. 한글 레이어 이름이 들어가므로 이 두 파일은 R2010 DXF(UTF-8)다. 값은 `drawing` 설정으로 바꾼다.

![연습 자료로 만든 종단면도 양식](docs/sample_profile.png)

![연습 자료로 만든 횡단면도 양식](docs/sample_sheets.png)

| 도면 | 받은 도면에서 맞춘 것 | 비워 둔 것 |
|---|---|---|
| `section_sheets.dxf` 횡단면도 | A3 1:100, 한 장에 3단면을 아래에서 위로(장 간격 42.05, 단면 간격 8, 중심 x 20.967). 높이 과장 없음. 십자 중심 표시가 지반고 위치이고 그 아래에 측점명과 `GH: 8.20`(글자 높이 0.25). 지반선은 레이어 `지반`(색 8), 글자와 중심 표시는 `체인_text`(색 7). A3 자리는 출력하지 않는 레이어 `KPG_도곽` | 계획선, 측점별 토공 표, 경계 표시, 구조물 |
| `profile.dxf` 종단면도 | A1 1:600, 높이 2배. 가로 1 = 1 m. 아래 표(행 높이 9, 머리 칸 30)에 측점(`No 37`, `+13.40`), 누가거리, 지반고를 세로로 적고, 측점마다 지반선에서 기준선까지 세로선. 왼쪽에 높이 눈금(받은 도면처럼 지반고 4.70~8.20 m면 기준고 -10 m, 맨 위 20 m, 눈금 글자 10 m마다) | 계획고, 절토고, 성토고, 종단선형, 평면선형 칸. 위쪽 평면도 |

- 횡단면도 한 칸(1:100에서 높이 8 m, 폭 좌우 약 21 m)에 들어가지 않는 횡단은 경고(`sheet_overflow`)하고 그대로 그린다. `drawing.sections_per_sheet`를 줄이거나 `section_scale`을 키운다.
- 중심에 점이 없어 지반고를 못 구한 횡단은 `GH` 대신 `EL`(지반선 높이의 가운데)을 적고, 종단면도의 지반고 칸은 비운다.
- **확인 필요**: 받은 평면도의 중심선(폴리선 57점, 262.81 m)에 시작 측점 `No.36+13.4`, 간격 20 m를 넣어 계산한 측점 15곳이 그 도면의 측점 표시와 2 cm 안에서 일치하는 것, 그리고 두 양식 도면이 받은 도면과 같은 자리에 그려지는 것은 확인했다. 그 도면 자체는 실제 설계 자료라 저장소에 넣지 않았고, 검사는 모두 합성 도면이다. ZWCAD에서 이 두 파일이 열리는지, 한글 레이어·글꼴(`gulim.ttc`)이 제대로 나오는지는 아직 확인하지 못했다(독립 판독기 ezdxf로는 확인). 안 열리면 `drawing.dxf_version`을 `R2000`이나 `R2018`로 바꿔 본다.

### 실측 횡단 대조 (`measured`)

설정에 `measured.file`을 넣으면 같은 실행에서 실측점과 점군을 대조한다. 실측 자료는 GPS 측량기에서 내보낸 **좌표 CSV 그대로**(점명, X=북, Y=동, H) 쓴다. 측점·거리 표로 바꿀 필요가 없다. 열 이름이나 순서가 다르면 `measured.columns`로 맞춘다(머리글이 없으면 `has_header: false`와 열 번호).

![실측점을 겹친 횡단 예](docs/sample_measured.png)

- 각 실측점은 가장 가까운 횡단선(`max_line_distance_m`, 기본 1 m 이내)에 배정되어 `sections.dxf`의 `KPG_MEASURED` 레이어에 원과 선으로 겹쳐 그려진다. 원 옆의 숫자(`KPG_MEASURED_TEXT`)는 **점군 높이 − 실측 높이**(m)다.
- 횡단선에서 먼 실측점은 도면에는 못 그리지만 높이 대조는 한다. 경고에 나오는 측점 거리를 `sections.extra_stations_m`에 넣으면 그 위치에 횡단이 생긴다.
- **높이를 구하는 방법**: 실측점은 경계석 모서리, 측구 구석, 법면 꺾임점처럼 꺾임선 위에 찍는 것이 보통이다. 주변 점을 한꺼번에 평균하면 위아래 면이 섞여 단차의 절반만큼 틀린 값이 나온다. 그래서 실측점의 **왼쪽 면과 오른쪽 면을 따로** 평면으로 맞춰 실측점 위치까지 늘인다(꺾임선은 중심선과 나란하다고 가정).
  - 면은 실측점에 가장 가까운 점 `min_points`(기본 10)개에서 시작해, 한 평면으로 볼 수 있는 동안만 `radius_m`(기본 0.30 m)까지 넓힌다. 한 평면인지는 잔차 표준편차 `planar_m`(기본 0.03 m) 이하인지로 본다. 꺾임선에서 `guard_m`(기본 0.03 m) 안의 점은 모서리가 뭉개진 구간이라 쓰지 않는다. 모서리가 그보다 넓게 뭉개진 점군이면, 벗어난 점들이 반대쪽 면을 향해 있는 한 걸러 내고 맞춘다.
  - 두 면의 높이가 `break_m`(기본 0.03 m) 안에서 같으면 평균을 쓴다(`basis`=양쪽). 다르면 단차다. 이때는 먼저 **점군 전체가 실측보다 얼마나 높은지(치우침)** 를 모든 실측점에서 추정해 빼고, 그 뒤 실측 높이에 가까운 쪽 면을 쓴다(`basis`=왼쪽/오른쪽). 치우침을 빼지 않으면 점군이 단차의 절반 넘게 밀려 있을 때 모든 점에서 엉뚱한 면이 뽑힌다. 추정값은 `run_log.txt`에 남고, 실측점의 절반 이상이 그 값에 모이지 않으면 경고한다(`measured_offset_unclear`).
  - 한쪽 면만 평면으로 잡히면 그 면을 쓴다(`왼쪽만`/`오른쪽만`). 다만 반대쪽에 높이가 다른 점들이 있고 실측 높이가 그쪽에 더 가까우면, **실측점이 놓인 면을 잡지 못한 것**이므로 높이를 내지 않는다(옆의 다른 면과 비교하지 않는다).
  - 구한 높이의 표준오차가 `max_se_m`(기본 0.02 m)보다 크면 대조에서 뺀다. 높이를 내지 못한 실측점은 사유가 `note`에 적히고 경고(`measured_no_cloud`)로 남는다. 평면이 안 잡히는 곳을 중앙값 같은 다른 값으로 대신하지 않는다.
- **단차 대조**: 한 횡단에서 붙어 있는 두 실측점(폭 `step_max_width_m` 0.5 m 이하, 높이 차 `step_min_m` 0.05 m 이상, 기울기 1:1보다 급함)의 높이 차를 실측과 점군에서 각각 구해 비교한다. 경계석 단차와 측구 깊이가 여기에 잡힌다. 높이 차끼리 비교하고 면도 치우침을 뺀 뒤 고르므로, 점군 전체가 위아래로 밀린 것(지오이드, 기준점 문제)과는 무관하다(0.4 m, 25 m 밀린 합성 자료로 확인).

| 파일 | 내용 |
|---|---|
| `measured_compare.csv` | 실측점별: 배정된 측점, 중심선 기준 거리, 실측 높이, 점군 높이, `dh_m`(점군 − 실측), 사용한 면(`basis`), 점군 높이의 표준오차, 좌우 면의 높이·점 수·반경, 좌우 면의 높이 차(`cloud_step_m`) |
| `measured_steps.csv` | 단차별: 두 점 이름, 폭, 실측 단차, 점군 단차, 차이 |
| `measured_summary.csv` | 횡단별·전체: 높이 차의 평균(전체 치우침), 표준편차(모양 차이), RMSE, 최대, 단차 수와 단차 차이의 RMSE·최대 |

읽는 법: **평균**이 크고 표준편차가 작으면 높이 기준(지오이드, 기준점)이 어긋난 것이고, **표준편차**나 **단차 차이**가 크면 횡단 모양 자체가 다른 것이다. `basis`가 왼쪽/오른쪽인데 실측점이 꺾임선에 찍은 점이 아니라면 점군에 없어야 할 단차가 있다는 뜻이므로 `cloud_step_m`을 본다. 높이를 못 구한 실측점은 경고(`measured_no_cloud`)로 남는다. `note`가 "한 평면을 이루지 않음"인 점이 많으면 `planar_m`이 점군 잡음보다 작은 것이므로 잡음의 1.5~2배로 올린다.

**점군 밀도의 한계**: 면 하나를 잡으려면 그 면 위에 점이 10개쯤 있어야 한다. 합성 자료에서 폭 15 cm인 경계석 윗면의 모서리를 잰 실측점은 1,000점/m²에서는 모두, 500점/m²에서는 96%, 300점/m²에서는 57%만 높이가 나왔다(나머지는 "면이 잡히지 않음"으로 빠진다). 높이가 나온 점 가운데 옆의 다른 면이 섞여 3 cm 넘게 틀린 것은 1,000점/m²에서 0, 500점/m²에서 0.2%, 300점/m²에서 1.7%였다(각 500회). 점이 드문 점군에서 대조 점수가 적게 나오는 것은 이 때문이다.

3천만 점에 실측점 819개를 대조해도 처리 시간은 8초 정도였다(Linux 합성 자료).

**확인 필요**: 실제 ODX 점군(M4E 4장, LAS 1.4, UTM 52N, 분류 있음)으로 읽기·좌표 변환·분류 선택·`compare-sections`까지 통과했다(2026-12-04). 실측 대조는 합성 점군으로만 시험했다. 실제 ODX·PIX4Dmatic 점군의 밀도와 분류 상태에 맞춰 `band_m`, `step_m`, `classes`를 조정해야 한다. 실측 대조의 `guard_m`, `radius_m`, `break_m`, `planar_m`도 실제 점군의 잡음과 모서리가 뭉개지는 폭을 보고 조정한다. 꺾임선이 중심선과 나란하지 않은 곳(횡단 구조물 등)의 실측점은 좌우로 나눠도 면이 섞이므로 `roughness_m`이 크게 나온다. 수직면(경계석 옆면, 측구 벽)에는 점이 거의 없어 그 구간은 위아래 점을 잇는 선으로 그려진다. ZWCAD에서 DXF를 여는 것은 아직 확인하지 못했다(독립 DXF 판독기 ezdxf로는 확인).

## 여러 점군의 횡단 비교 (`compare-sections`)

PIX4Dmatic 점군, ODX A 점군, ODX B 점군에 **같은 설정(중심선·간격·폭·실측 파일)** 으로 `cross-sections`를 각각 실행한 뒤, 그 실행 폴더들을 한 도면과 한 표로 모은다. 점군은 다시 읽지 않으므로 바로 끝난다. 대체 여부를 판단할 때 보는 표가 이것이다.

```powershell
$out = "D:\KPG 결과\시험현장1\cross-sections"
& $py -m kpg compare-sections --config $cfg `
    --run "PIX4D=$out\20261207T010203000000Z-abc12345" `
    --run "ODX_A=$out\20261207T011500000000Z-def67890" `
    --run "ODX_B=$out\20261207T012800000000Z-ghi13579"
```

`--run`은 `이름=실행 폴더`다. 이름은 영문·숫자·밑줄 16자 이내이며 도면 레이어 이름과 표의 열 이름에 쓰인다. **첫 번째가 지반선 비교의 기준**이다. 점군마다 `pointcloud` 설정(파일, 좌표계, 분류)만 바꿔 `cross-sections`를 실행하면 된다.

![두 점군과 실측점을 겹친 예](docs/sample_compare.png)

| 파일 | 내용 |
|---|---|
| `sections_compare.dxf` | 점군마다 지반선을 다른 레이어·색으로 겹친 횡단도(`KPG_GROUND_이름`), 실측점(`KPG_MEASURED`), 왼쪽 아래에 범례 |
| `compare_summary.csv` | 점군별 한 줄: 실측 높이 차의 평균·표준편차·RMSE·최대, 단차 차이의 RMSE·최대, 기준 지반선과의 차 |
| `measured_by_run.csv` | 실측점별로 점군마다의 높이 차(`dh_이름_m`)와 사용한 면 |
| `steps_by_run.csv` | 단차별로 실측 단차와 점군마다의 단차·차이. 경계석 단차와 측구 깊이를 엔진끼리 나란히 본다 |
| `profile_diff.csv` | 횡단별·전체: 지반선끼리의 높이 차(다른 점군 − 기준)의 평균·표준편차·RMSE·95%·최대와 최대인 위치 |

- 요약은 **모든 점군에서 높이를 구한 실측점과 단차만으로** 계산한다. 같은 조건으로 비교하기 위해서다.
- 측점 목록, 횡단 위치·폭, 실측 자료(점명, 위치, 높이)가 실행마다 다르면 오류로 멈춘다. 실측 대조가 없는 실행은 지반선만 비교한다(경고).
- 지반선끼리의 차이에서 **최대값**은 경계석 옆면이나 측구 벽처럼 거의 수직인 곳에서 나오는 것이 보통이다. 수평으로 몇 cm만 어긋나도 단차만큼 차이가 나기 때문이다. 전체 경향은 평균·RMSE·95%로 보고, 단차는 `steps_by_run.csv`로 본다.

## 연습용 자료로 횡단 기능 먼저 돌려 보기

실제 점군이 없어도 Windows 설치 상태와 ZWCAD에서 DXF가 열리는지를 확인할 수 있다.

1. **ZWCAD만 확인**: `examples/demo_output/`에 아래 절차로 만든 결과가 들어 있다. `sections.dxf`(횡단 6개, 실측점, 띠 안의 점 약 2만 9천 개), `sections_compare.dxf`(두 점군 겹침), `section_plan.dxf`(횡단 위치 평면도)를 ZWCAD에서 열어 본다. 볼 것: 열리는지, 단위가 m로 맞는지(`DIST`로 눈금 5 m 확인), 레이어가 나뉘어 있는지, 글자가 깨지지 않는지. `examples/demo_output/dxf_centerline/`에는 DXF 중심선(`centerline_input.dxf`)으로 만든 사무실 양식 `profile.dxf`(종단면도)와 `section_sheets.dxf`(횡단면도)가 있다. 이 둘은 형식이 다르므로(R2010, 한글 레이어) 따로 열어 한글이 깨지지 않는지 본다.
2. **Windows에서 직접 실행**(LAZ 읽기, 좌표 변환, CP949 실측 파일 읽기까지 확인된다):

```powershell
$demo = "D:\KPG 연습"   # 비어 있는 폴더
& $py (Join-Path $kpgRoot "examples\make_demo.py") $demo
& $py -m kpg cross-sections --config "$demo\설정_가.yaml"
& $py -m kpg cross-sections --config "$demo\설정_나.yaml"
$runs = Get-ChildItem "$demo\결과\cross-sections" | Sort-Object Name
& $py -m kpg compare-sections --config "$demo\설정_가.yaml" --run "PIX4D=$($runs[0].FullName)" --run "ODX=$($runs[1].FullName)"
& $py -m kpg cross-sections --config "$demo\설정_도면.yaml"   # 중심선.dxf로 종단·횡단 (결과는 결과_도면 폴더)
```

`설정_도면.yaml`은 '가' 점군에 `중심선.dxf`(레이어 `centerline`의 폴리선, 레이어 `횡단선`의 직선 2개)를 쓴다. 시작 측점이 `No.36+13.4`라 횡단은 `No.36+13.4`, `No.37` … `No.41+13.4`에 그린 선 2개(`No.39+6.4`, 비스듬한 `No.40+6.4`)가 더해져 9개가 나온다. `중심선.dxf`를 ZWCAD에서 열어 선을 옮기거나 더 그린 뒤 다시 실행해 볼 수 있다.

`점군_가.laz`는 현장 좌표계(EPSG:5187) 점군, `점군_나.laz`는 ODX처럼 WGS84 UTM 52N에 지면·식생 분류가 있는 점군이다(각 200만 점). '나'는 일부러 모서리를 더 뭉개고 측구 바닥을 6 cm 얕게 만들었다. 그래서 비교표에서 `ODX`의 단차 차이 RMSE가 약 0.06 m로, `PIX4D`(약 0.01 m)보다 크게 나오면 정상이다. '나'는 모서리가 뭉개져 있어 실측 102점 중 8점쯤이 "높이가 불확실"로 대조에서 빠진다. 이름만 PIX4D·ODX로 붙인 합성 자료이며 실제 엔진의 성능과는 아무 관계가 없다.

## 실행 기록과 실패 판독

결과 위치는 `project.output_dir/명령/UTC시각-고유값/`이다. 이전 실행의 성공 파일은 그 실행 폴더에 있다. 프로세스 종료 코드 0은 성공, 1은 해당 실행의 검증 실패, 2는 명령 인수나 실행 폴더 생성 전 오류다. 출력 경로와 원본이 겹치거나 설정 원문을 해석할 수 없어 안전한 출력 위치를 알 수 없는 경우에는 표준 오류에서 사유를 확인한다.

`run_log.txt`에는 실행 시각·버전, 설정 원문, 실제 읽은 입력 경로·크기·수정시각, 인코딩, 경고와 오류가 있다. 텍스트 입력은 UTF-8 BOM, UTF-8, CP949를 지원한다. 산출물은 UTF-8이다. ODX가 읽는 `gcp_list.txt`·`geo.txt`와 그 밖의 TXT·JSON에는 BOM이 없고, Excel로 여는 CSV에만 BOM을 붙인다(BOM이 없으면 한국어 Windows의 Excel에서 한글이 깨진다). 화면 안내문은 CP949에 있는 글자만 쓰고, 사진명·경로에 CP949에 없는 글자가 섞이면 `\uXXXX`로 바꿔 출력한다(PowerShell에서 `> 기록.txt`로 넘길 때 죽지 않게). `gcp_check.csv`는 마킹 줄 번호·원본 픽셀·정확도·제외 사유를 함께 보여준다. 나머지 명령의 오류는 `diagnostics.csv`와 해당 사진별 표에 남긴다. 임시 출력 파일의 헤더·열·유한 수치와 대응 관계를 재독해하고 오류가 없는 실행만 ODX 입력 파일을 확정한다.

## 검증 결과와 현장 인계

### 3차 개발판 검증 (2026-12-12)

Linux에서 10,000 × 10,000 합성 LAS(간격 0.1 m, EPSG:5187, 3.60 GB)를 만들고 시험했다. 원본과 색인 작업 공간을 합쳐 10 GB 이상의 여유가 있는 폴더에서 재현한다. 매번 처음부터 재려면 빈 캐시 폴더를 지정한다.

```powershell
python -m tools.cloud_benchmark create "../KPG-test/grid100m.las" --side 10000
python -m tools.cloud_benchmark measure "../KPG-test/grid100m.las" --cache-dir "../KPG-test/cache100m"
```

| 시험 | 클라우드에서 측정한 한 회의 결과 |
|---|---|
| 처음 색인 생성 | 69.76초, 3,600개 구역, 최종 2.71 GB |
| 같은 파일 재열기 | 원본 SHA-256 검증 포함 4.79초 |
| 전체 보기 조회 | 450,000점, 508 ms |
| 확대 조회 | 4구역 110,889점을 확인해 23,375점 반환, 24.69 ms |
| 원본 점 선택 / 평면 최근접점 | 5.64 ms / 2.53 ms |

조회는 1,200 × 800픽셀 위에서 보기에서 측정했다. 확대 배율은 m당 64픽셀이다. 수치는 화면을 그리는 시간과 사용자 입력 대기 시간을 제외한다. 합성 LAS의 확대 영역에 있는 원본 번호를 모두 대조했다. 전체 표본에 없던 50,005,001번 점의 좌표·분류도 일치했다. 명령행 시험 프로세스의 누적 최대 상주 메모리는 129.4 MiB였다. 실제 지형, 파일 압축, 드라이브와 그래픽 장치에 따라 달라진다.

별도로 Qt 창에서 1억 점 자료와 2차 M4E 예제 프로젝트의 고품질 A 점군 1,203,270점을 열었다. 점 선택·좌표 복사 결과를 원본과 대조하고 프로젝트를 저장해 다시 열었다. 이 실험에서 기존 A는 모의 기준점을 사용했다. 현장 측량 정확도는 판정하지 않는다. Linux의 소프트웨어 OpenGL(Mesa llvmpipe)과 CPU 경로를 검사했다. 한글 Windows에서 실제 그래픽 카드와 고해상도 화면, PIX4Dmatic 2.3.0의 LAS/LAZ 내보내기 파일, 전체 M4E 촬영분으로 추가 확인해야 한다.

### 2차 개발판 검증 (2026-12-12)

Linux와 Python 3.12.14에서 자동 검사 458개가 통과했다. Qt 창으로 새 프로젝트 저장, 최근 목록, 변경 사항 복구, 파일 충돌, 결과 전환, 사진 재연결과 화면 복원을 시험했다. 전체 자동 검사는 프로젝트 폴더에서 `python -m pip install -r requirements-desktop.txt` 설치 후 `python -m pytest -q`로 실행한다. 화면이 없는 Linux에서는 Qt에 필요한 libegl1·libgl1·libxkbcommon0·libfontconfig1을 설치하고 `QT_QPA_PLATFORM=offscreen`을 설정한다. 소스 ZIP에서는 M4E 원본 회귀 검사 한 건이 생략된다.

별도로 ODX 3.8.7에서 M4E 4장에 보통 품질·8 cm/픽셀·동시 3개·지면 분류 끄기를 지정했다. 네 장이 모두 정렬되고 LAZ 311,725점, GeoTIFF 792 × 779픽셀, EPSG:32652가 생성됐다. 원본과 사본의 해시 및 실제 처리 옵션을 대조했다. 이 시험은 사진만 사용한 예비 처리다. 사무실 한글 Windows와 Docker Desktop, ZWCAD, 실측 성과 검증은 남아 있다.

### 이전 데스크톱과 사진측량 검증 (2026-12-12)

`requirements-desktop.txt` 설치 후 Linux, Python 3.12.14에서 `QT_QPA_PLATFORM=offscreen python -m pytest -q`로 351개가 통과했다. 실제 사진이 없는 소스 ZIP에서는 원본 확인 1개를 건너뛴다. 추가한 57개는 임시 폴더의 합성 자료를 사용한다. 테스트에서는 Docker 실행을 대체하며 실제 처리는 별도로 확인했다.

ODX 3.8.7로 M4E 원본 4장을 처리했다. 세 번 모두 네 장이 하나의 묶음으로 정렬됐다. 좌표계는 EPSG:32652, 정사사진 픽셀 크기는 약 5 cm다. 픽셀 크기로 현장 위치 정확도를 판단할 수 없다.

| 구분 | 점군 품질 | LAZ 점 수 | 정사사진 크기 |
|---|---|---:|---:|
| 사진 위치만 사용 | medium | 307,480 | 1,265 × 1,283 |
| A 기준점 | high | 1,203,270 | 1,298 × 1,283 |
| B 기준점 + 사진 위치 제약 | high | 1,228,349 | 1,266 × 1,298 |

데스크톱에서 예비 처리를 실행한 뒤 내보낸 두 파일과 처리 원본의 SHA-256이 일치했다. A/B는 첫 정렬 결과로 역산한 모의 기준점 6개·검사점 6개·마킹 39개를 사용했다. 양쪽의 검증 기록과 짝 시험을 `odx-report`로 대조했다. SMRF 지면 분류는 완료됐고 건물·식생·차량 모델은 다운로드 중 인증서 오류가 발생해 적용되지 않았다. 실제 측량표와 독립 검사점, 현장 지오이드, PIX4Dmatic 내보내기 자료로 검증해야 한다.

### 기존 명령 검증 (2026-12-05)

**실행 결과**는 Linux x86_64, Python 3.13.18, pytest 9.1.1에서 `294 passed`다(2026-12-05). 올릴 때마다 GitHub Actions가 Windows와 Linux, Python 3.11과 3.13에서 같은 검사와 아래 "연습용 자료" 절차를 돌린다(`.github/workflows/tests.yml`). 1억 점 LAZ(677 MB, 횡단 51개)는 Linux 4코어에서 47초, 메모리 0.5 GB로 처리됐다. 이 실행에서 사용한 버전은 Pillow 13.0.0, pyproj 3.8.0(PROJ 9.8.1), PyYAML 6.0.3, numpy 2.5.3, laspy 2.7.0, ezdxf 1.4.5다.

**Linux 합성 검증**에는 실제 JPEG에 삽입한 APP1 XMP와 EXIF GPS, 한글·공백 경로에서의 세 CLI, CP949·BOM, 독립 점 좌표와 축 반전, 점 충돌·제외 후 마킹 소실, 원본 해시, 로컬 텍스트·GTX·GeoTIFF, 두 RTK 정책과 실패 재실행을 포함한다. 테스트는 임시 폴더에 자료를 만들고 오프라인에서 실행한다. ODX 파서의 9열 계약은 작성한 파일을 독립적으로 분해해 자세 결측, 0.02/0.03 m 정확도, 역투영 위치·높이를 확인한다.

EPSG:5187 투영 원점은 경도 129°, 위도 38°에서 E 200000, N 600000 m이다. 부산 PUSN은 국토지리정보원 고시 제2008-259호 첨부 12번의 위도 35°14′02.1759″, 경도 129°04′29.4402″를 사용했다. 같은 표의 가산 전 Y +6812.916, X −306948.860 m에 2010 동부원점의 E +200000, N +600000 m를 더한 기대값은 E 206812.916, N 293051.140 m이다. 각 축 0.001 m 허용차는 고정된 수치 회귀 기준이다. 현장 정확도는 현장 독립 기준점으로 평가한다. [국토지리정보원 고시 첨부 공지](https://www.jeonbuk.go.kr/board/view.jeonbuk?boardId=BBS_0000114&dataSid=13123&menuCd=DOM_000000102001003000) · [동부원점 가산수치](https://www.law.go.kr/LSW/flDownload.do?bylClsCd=110201&flSeq=160125933&gubun=)

**실제 Windows 10/11 확인**은 인계 항목이다. 한글과 공백이 있는 경로에 압축을 풀고 KPG.cmd 실행, Docker 폴더 공유, 처리 시작과 중단, 결과 열기와 내보내기를 확인한다. 위 설치·pytest·세 CLI·공통 목록 전달 절차도 실행한다. PowerShell에서 원본 파일명, CP949 머리글, UTF-8 로그, 미리보기 폴더, 실제 사용하는 로컬 격자 경로를 확인한다. ODX 설치판의 TXT 읽기 환경이 UTF-8인지 한글 사진명으로 대조한다.

**가정한 것과 확인이 필요한 것**

| 항목 | 이번 구현의 기준 | 현장 원본 또는 설치판 확인 |
|---|---|---|
| 마킹 형식 | 공식 머리글 없는 5열. 다섯째 정확도는 진단에 보존 | 실제 Export marks의 구분자·머리글·열·정밀도와 첫 관측 대조 |
| 픽셀 원점·방향 | 좌상단 배열, 두 오프셋 기본 0 | 알려진 픽셀 중심 좌표로 반 픽셀 차이를 수치 확인하고 PNG로 축·회전·표지 확인 |
| geo 열 순서 | 지정 ODX 커밋의 9열, 자세는 `nan nan nan` | 설치판의 높이·정확도·기존 자세 보존, GCP/검사점 역할과 실제 사용 사진 수 |
| DJI 태그 | DJI 네임스페이스의 표준 APP1 태그, 위경도만 EXIF 대체 | 같은 과업의 M4E 원본으로 태그명·AltitudeType·AbsoluteAltitude의 타원체고 근거·RTK Std 단위 대조 |
| 지오이드 격자 | 확인된 위경도/N 텍스트 또는 PROJ 호환 로컬 GTX/GeoTIFF | 실제 배포 모델·버전·좌표 기준·행 방향·단위·부호·결측·경계와 독립 N, 현장 기준점 h−H 대조 |

현장에서는 같은 과업의 JPG, PIX4Dmatic 마킹, 역할이 있는 측량표, 수직기준과 실제 격자, 설치 ODX 버전을 함께 사용한다. 원본 4장으로 처리 절차를 확인했으며 전체 현장의 품질 검증은 남아 있다. [PIX4Dmatic 마킹 내보내기](https://support.pix4d.com/hc/en-us/articles/360035474951) · [DJI Matrice 4 설명서](https://dl.djicdn.com/downloads/DJI_Matrice_4_Series/DJI_Matrice_4_Series_User_Manual_en.pdf#page=89) · [KNGeoid24 모델 설명](https://new.isgeoid.polimi.it/Geoid/Asia/Korea_SUD/korea_sud2024_g.html)
