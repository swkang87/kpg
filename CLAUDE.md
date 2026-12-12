# KPG — 관보 드론 사진측량 비교시험 도구

이 파일은 Claude Code가 작업을 시작할 때 읽는 프로젝트 안내다. 답변과 문서는 **한국어**로 쓴다.

## 1. 프로젝트 목적

(주)관보종합기술단은 DJI Matrice 4E(M4E) 사진을 PIX4Dmatic(현재 6개월권)으로 처리하고 있다. PIX4Dmatic을 공개 엔진 **ODX**로 대체할 수 있는지 비교시험을 하는 것이 목적이다. ODX는 WebODM이 2026년 4월 ODM에서 분리하며 갈라 만든 엔진이다.

- **판단 기준**: 검사점 수치만 보지 않는다. **ZWCAD에서 만든 횡단도가 실측 횡단과 맞는가**까지 본다. 경계석 단차, 측구 바닥고, 법면 꺾임점이 핵심이다.
- **개발 방식**: 개발은 실장이 남는 시간에 직접 한다(비용 0으로 간주). ODX 엔진은 수정하지 않고, 앞뒤 입력과 후처리만 만든다.
- **대체 판단 시한**: PIX4D 이용기간이 끝나기 전에 같은 현장으로 기준 성과를 확보하고 비교를 마친다. 이용기간은 **2027년 4월까지**다(2026-12-04 실장 확인). 급하지 않다.

## 2. 전체 단계 (입력·처리·결과 검수·횡단 구현, 실측 대조 대기)

1. **입력 도구**: 사진 정보 점검, `gcp_list.txt`, `geo.txt` 생성
2. ODX 실행 관리: A/B 실행, 버전·옵션·처리시간 기록
3. 결과 검수: 검사점 오차표, 정사사진·점군 좌표계 확인
4. 횡단 추출: 지면 분류 점군에서 측점별 횡단을 뽑아 ZWCAD용 DXF로 출력. 실질적 가치가 가장 큰 단계다.

## 3. 비교시험 설계 (확정된 내용)

- PIX4Dmatic `Export marks`로 기존 픽셀 마킹을 재사용한다. 두 엔진이 **같은 사진의 같은 픽셀**을 쓰게 하기 위해서다.
- 측량표는 X=북, Y=동이다. ODX 입력은 E N H 순서다. 검사점에만 `CHK-`를 붙인다.
- **A 시험**: GCP만 쓴다. `force-gps` 끔, `use-exif` 끔.
- **B 시험**: GCP에 사진 RTK 위치를 더한다. `force-gps` 켬, `use-exif` 끔.
- A와 B에 **같은 geo.txt**를 넣는다. 사진 매칭 조건까지 같게 하기 위해서다. `gps-accuracy`는 지정하지 않는다.
- 점군 조건(2026-12-04 실장 확정): A·B 모두 `--pc-quality high`, `--pc-classify` 켬. `--feature-quality`는 ODX 기본값 `high`. `odx-report`가 로그로 확인한다(`odx.expected_pc_quality`).
- PIX4D 종료 후에 쓸 **마킹 도구는 첫 실제 비교 결과를 보고 정한다**(2026-12-04 실장). 그 전에는 만들지 않는다.
- 사진 높이는 **현장 측량이 쓴 지오이드 모델**로 정표고 H = h − N을 계산한다. 정확도는 사진별 `RtkStd*` 값을 쓰고, 고정해(RtkFlag=50)가 아닌 사진은 정책(exclude/downweight)으로 처리한다.
- 기준 ODX 버전: 3.8.7, 커밋 `3730775b092ff9e5753a0ffb1829e81a2b077c65`
- 기준 PIX4Dmatic 버전: **2.3.0**(2026-12-04 확인, Discovery 표시 있음). 비교시험 중에는 업데이트하지 않는다.

세부 요구사항은 `docs/requirements_phase1.md`(지시서 검토 반영본)에, 1차 개발 기록은 `docs/dev_log_phase1.md`에 있다.

## 4. 현재 상태

- **13~16차 개발판 0.16.0 (2026-12-12)**. README 앞부분의 실습과 차수별 문서를 확인한다. 새 작업은 field_tasks.py를 통해 CLI, 일괄 작업, 해시 검증과 납품에 연결했다. 합성 예제는 examples/advanced_demo.py와 examples/advanced_batch.yaml이다. 3절의 동일 픽셀 입력 조건과 10절의 공개 범위는 그대로다.
- 13차 cloud_tiles는 점 원본 레코드를 타일마다 디스크에 나누고 다시 쓴다. cloud_index와 cloud_query는 검증된 원시 블록을 색인당 32 MiB까지 재사용하며 cloud_view가 이동 중 표시 밀도를 낮춘다. 대용량 검증은 합성 1억 점으로 진행했다.
- 14차 coverage는 ODX의 지역 ENU 재구성으로 카메라를 투영하고, 정사사진 유효 영역과 점군 밀도, 정렬 목록과 근거를 함께 본다. 가림은 모델링하지 않는다. 미확인 중복도는 0으로 채우지 않는다. 기존 M4E 4장 모의 A/B 결과로 기능을 시험했다.
- 15차 cloud_classify는 주변 높이와 표면 형태, RGB 기반의 검토 후보를 제시한다. 이미 분류된 점과 보류 플래그, 편집 이력을 보호한다. 화면에서 수동 적용하거나 별도 승인표를 대조한 뒤 사본에 반영한다. 차량 64는 사용자 정의 예시다. 실제 지면·건물·수관·차량의 분류 정확도는 검증 전이다.
- 16차 surface_model과 surface_dialog에서 단일 밴드 지형 격자와 임의 직선 단면을 편집한다. 브레이크라인은 지정 반폭의 격자 표고 보정이다. 제약 삼각망이나 원본 LAS의 높이 변경은 지원하지 않는다. 실제 단차·측구·결측과 좌표계, Windows 그래픽과 ZWCAD 내보내기는 추가 확인이 필요하다.

- **11~12차 개발판 0.12.0 (2026-12-12)**. 이전 인계에는 두 차수의 세부 목록이 없어 이번 요청에서 연속 처리·비교와 납품·배포로 범위를 잡았다. `README.md` 첫 표에 기능별 실습과 상세 안내가 있다. 3절의 사진 마킹 도구 보류, 10절 공개 자료 구분을 유지한다. 실제 설치판 UI·독립 실측과 납품 양식 대조는 보류 상태다.
- 11차 `pair-run`은 기존 검증 사본으로 ODX A, B, 양방향 odx-report, 각 품질 PDF, field-compare를 순차 실행한다. Docker가 필요하다. `batch`는 6~9차와 결과 비교를 대기열로 묶는다. `batch.json`은 항목별 상태와 결과 경로를 가진다. 재개할 때 이전 성공분의 해시를 대조하며 재사용한 폴더는 보관한다. `evidence.py`가 새 현장 결과의 파일 목록과 해시를 기록하고, `field_compare.py`는 조건이 다른 수치나 미산정값을 구분한다.
- 12차 `deliver`와 `verify-delivery`는 선택한 성과품을 ZIP으로 묶어 파일 목록과 해시를 검사한다. 발행자 인증이나 좌표 익명화 기능은 없다. `windows-portable.yml`은 Windows x64에서 소스와 임베디드 런타임으로 휴대용 실행판을 생성한다. 실행판에 사용자 입력과 현장 결과를 넣지 않는다. 저장소의 `KPG.cmd`는 자체 가상환경을 쓰고 실행판의 `KPG.cmd`는 동봉한 런타임을 쓴다.

- **5~10차 개발판 0.10.0 (2026-12-12)**. `README.md`의 현장 작업 표와 각 문서를 먼저 확인한다. 실측 비교 전까지 현장별 수치와 양식을 확정하지 않는다. 원본과 실행별 결과를 분리하고 6~9차의 공통 실행기 `field_tasks.py`와 입력 창 `field_dialog.py`에서 조건을 관리한다. `settings.json`은 재사용용이며 입력 경로와 토공량 표고 기준을 옮기지 않는다. `task.json`과 입력·산출물은 공개하지 않는다.
- 5차 `cloud_edit.py`와 편집 창은 원본 점 번호별로 분류·삭제를 기록한다. 형태와 주변 높이로 찾은 후보는 사람이 확인한다. 6차 `terrain.py`는 내보낸 점군에서 DSM·DTM, 경사·음영·등고선·격자 기반 TIN을 만든다. 보간은 기본으로 끈다.
- 7차 `quality.py`는 검증한 odx-report, 선택한 ODX 프로젝트와 외부 비교표에서 GCP와 독립 검사점, 기존 사진 마킹을 검토한다. **3절에 따라 새 마킹 작성과 수정은 계속 보류한다.** 8차 `earthwork.py`는 정렬된 표고 격자 두 장에서 계산한다. 횡단은 동쪽 또는 북쪽 진행이며 공통 비교 면적을 확인한다.
- 9차 `route_setup.py`에서 현장 YAML을 만들고 `cad_sheets.py`가 기존 종횡단 엔진과 같은 계산값으로 검토표와 DXF를 작성한다. 표고 기준명은 일치 여부만 검사한다. 10차 `ortho_edit.py`와 `ortho_model.py`는 RGB GeoTIFF와 수동 벡터 도형을 새로 내보내며 원본에 맞는 편집 기록을 다시 읽는다.
- 합성 실습과 M4E 4장으로 만든 기존 모의 처리 결과로 연결을 확인했다. 실측 검증 시 분류·격자·보간·허용값·도면 양식의 영향을 분리한다. 전체 촬영분, 실제 검사점, Windows 사무실 PC, ZWCAD와 보유 PIX4Dmatic 대조가 남아 있다. 공개 저장소에 실측 자료·도면·현장 결과를 넣지 않는다.

- **4차 개발판 0.4.0 (2026-12-12)**. 3D 점군에서 D 거리·고저차·경사, A 수평면적, V 수평 기준고 대비 체적, P 직선 종횡단이 동작한다. 측정 도형과 그래프는 measure_drawing.py, 데스크톱 조작은 measure_panel.py가 맡는다. 기존 마우스 회전·이동 조작은 유지했다. 설치판 인터페이스 대조는 월요일, 마킹 편집은 3절 조건이 충족된 뒤 진행한다.
- measure_source.py가 원본 점군 색인에서 영역을 읽는다. measure.py의 체적은 실제 교차면적과 구간별 평균 높이로 계산하며 미관측 면적을 제외한다. measure_sections.py는 지면 분류 2 또는 전체 점을 고르고 중앙값으로 단면을 낸다. 측량에는 미터 단위 투영 좌표계가 필요하다. 다각형 처리를 위해 Shapely 2 이상을 추가했다. 기존 곡선 중심선과 납품 양식은 cross-sections를 쓴다.
- measure_record.py는 프로젝트별 원본 점 번호와 계산 조건을 저장하고 원본에서 다시 조회한다. measure_export.py는 CSV와 DXF를 실행별 폴더에 낸다. 전체 점을 사용한 단면은 KPG_SURFACE, 지면만 쓴 단면은 KPG_GROUND다. 실자료의 측정 기록과 내보낸 파일은 공개하지 않는다. 1억 점 합성 자료, 100만 점으로 잘라낸 실습 자료, 기존 M4E 예제로 검증했다. 실측·한글 Windows 실기·ZWCAD는 확인 대기다. 재현 설정과 결과는 README에 있다.

- **3차 개발판 0.3.0 (2026-12-12)**. cloud_index.py는 LAS/LAZ의 원본 정수 좌표, RGB, 분류와 점 번호를 해시별 외부 색인에 보존한다. cloud_query.py는 화면 영역에 맞춰 45만 점까지 그릴 표본을 구하고 원본에서 클릭 위치 또는 평면 최근접점을 찾는다. cloud_view.py는 이동 중 전역 표본을 쓰고 멈추면 영역 조회를 비동기로 실행한다. gl_points.py는 OpenGL 3.3을 사용하며 실패하면 CPU로 그린다. 명령행 cloud-index로 색인과 평면 조회를 시험할 수 있다. 캐시에도 원본 좌표가 있으니 공개하지 않는다.
- 공식 PIX4Dmatic 매뉴얼의 LAS/LAZ 가져오기, 3D 표시와 단일 선택을 참고했다. S로 선택, Shift+F로 확대, Ctrl+Shift+C로 동·북·높이 순서 복사, Esc로 해제한다. 1억 점 합성 LAS와 기존 M4E 고품질 A 점군으로 확인했다. 수치·재현 명령은 README에 있다. 월요일 사무실에서 설치판의 화면과 조작을 대조할 때까지 기존 배치와 마우스 조작은 유지한다. 실제 그래픽 카드와 전체 촬영분 검증은 남아 있다. 3절의 마킹 편집 보류는 그대로다.

- **2차 개발판 0.2.0 (2026-12-12)**. `KPG.cmd` 또는 `python -m kpg.desktop`. `project.py`는 현장별 자료와 설정·화면 상태, `project_session.py`는 Qt 프로젝트 전환·최근 목록·복구, `project_io.py`는 충돌 검사와 원자적 저장, `photo_identity.py`는 사진명과 해시 대조를 맡는다. 이름이 있는 작업만 복구본을 쓴다. `.kpg`와 `.kpg.autosave`는 공개 저장소 밖에서 관리한다. 프로젝트는 원본이나 결과를 내장하지 않는다.
- 예비 처리는 점군 품질, 지면 분류, 정사사진 해상도와 동시 처리 수를 바꿀 수 있다. CLI는 `--no-ground`, `--resolution`, `--concurrency`를 추가했다. A/B 설정은 그대로 고정한다. 실제 4장을 medium·8 cm/픽셀·3개·분류 끄기로 시험해 311,725점과 792 × 779 정사사진을 확인했다. 원본 해시와 ODX 실제 옵션이 일치한다. Linux Qt 의존성과 Windows 자동 검사 대기 문제를 수정했다.

- KPG 개발판은 기존 `cloud-index`, `inspect-photos`, `make-gcp`, `make-geo`, `verify-ab`, `process`, `odx-report`, `cross-sections`, `compare-sections`와 현장 작업 `terrain`, `quality-report`, `earthwork`, `cad-sheets` 및 한국어 데스크톱을 제공한다.
- **데스크톱**(2026-12-12)은 `KPG.cmd` 또는 `python -m kpg.desktop`으로 시작한다. 사진 위치로만 예비 처리하거나, 현장 YAML에서 `prepare.py`로 A/B 사본·검증 기록을 만든 뒤 한 조건씩 처리한다. 기존 마킹은 사진 위에 표시만 한다. `engine.py`는 Docker로 ODX 3.8.7을 실행하고 정렬·점군·정사사진을 검사한다. `workspace.py`는 완료된 `process.json`이나 단독 LAS/LAZ·GeoTIFF를 연다. 원본 전체를 내보내며 화면만 최대 45만 점과 긴 변 4,096픽셀로 제한한다.
- **실행 검증**(2026-12-12, Linux)에서 M4E 원본 4장이 모두 정렬됐다. 사진 위치만 쓴 예비 처리는 307,480점, 고품질 A는 1,203,270점, B는 1,228,349점이며 두 조건의 `odx-report --verified … --pair …`가 통과했다. 점군·정사사진의 좌표계는 모두 EPSG:32652였다. 역산한 모의 기준점·검사점 각 6점과 마킹 39개를 썼으므로 정확도 근거로 쓰지 않는다. SMRF 지면 분류는 완료됐고 OpenPointClass 추가 분류는 모델 다운로드 중 인증서 오류로 실패했다. 화면에 경고를 표시한다.
- `cross-sections`(4단계 1차): 중심선 CSV + 측점 간격 + 좌우 폭으로 점군에서 횡단 지반선을 뽑아 DXF(R12)·CSV로 낸다. 실제 ODX 점군(M4E 4장)으로 읽기·좌표 변환·분류 선택까지 통과했다(9절). 실측 대조는 합성 점군으로만 시험했다. ZWCAD 열기 확인, 실제 점군 조정이 남았다.
- **도면의 선으로 종단·횡단 만들기**(2026-12-05, 실장 요청: "PIX4D 처리 후 DXF로 선을 넣어 주면 점군에서 종횡단을 만들 수 있나"): `cross-sections`가 중심선을 DXF로도 받는다(`centerline.file: *.dxf`, `centerline.layer`). 따로 만든 명령은 없다.
  - `kpg/centerline.py`: DXF의 LINE·ARC·LWPOLYLINE·POLYLINE·SPLINE을 끝점끼리(5 mm) 이어 하나의 선으로 만든다. 호는 벌어짐 1 mm·각 0.1도 이하로 나눈다. 갈림길·끊김·닫힌 고리·호뿐인 선은 멈춘다. 방향은 파일에 먼저 나온 조각을 따른다(`centerline.reverse`). `centerline.section_layer`의 직선은 횡단선으로 읽어 위치·방향·좌우 폭을 그린 대로 쓴다. 측점은 `"No.36+13.4"` 표기도 받는다(`station_value`).
  - **도면은 실제 좌표여야 한다.** 받은 납품 도면은 도곽에 맞춰 옮긴 좌표((920, 428) 부근)라 점군과 겹치지 않는다. 좌표가 현장 좌표계의 사용 범위(여유 1도) 밖이면 점군을 읽기 전에 멈춘다(`centerline.check_position`). 실장에게 좌표가 살아 있는 도면에서 중심선을 복사해 달라고 안내했다.
  - 종단: 횡단이 있는 측점은 그 횡단의 중심 높이, 그 사이는 `profile.step_m`마다 중심선을 따라가는 좁은 띠의 중앙값(`sections.make_strips`, `long_profile`) → `profile.csv`.
  - `kpg/sheets.py`: 사무실 양식 `profile.dxf`(종단면도, A1 1:600, 높이 2배, 아래 표)와 `section_sheets.dxf`(횡단면도, A3 1:100, 한 장 3단면, 중심 십자·측점명·GH). 배치 수치·레이어(`지반`, `체인_text`)·색은 2026-12에 실장이 준 완성 도면(평면·종단·횡단) 한 벌에서 읽었다. 한글 레이어 때문에 이 두 파일만 ezdxf로 R2010(UTF-8)을 쓴다. 기존 `sections.dxf`·`section_plan.dxf`는 그대로 R12다. 계획고 등 설계 칸과 도곽·표제는 비운다.
  - 확인한 것: 받은 평면도의 중심선으로 계산한 측점 15곳이 그 도면의 측점 표시와 2 cm 안에서 일치. 그 선형 위에 만든 합성 점군에서 종단면도의 측점별 지반고가 다시 나오고, 두 양식 도면이 받은 도면과 같은 자리에 그려짐(그림으로 겹쳐 봄). **받은 도면 파일과 그 선형·지반선·계획선(실제 위치와 설계 내용)은 저장소에 넣지 않는다**(공개 저장소, 실제 설계 자료). 저장소에 들어간 것은 양식 수치(배치, 글자 크기, 레이어 이름·색)와 예시로 쓴 측점 표기(`No.36+13.4`), 지반고 범위(4.70~8.20 m)뿐이다. 검사는 모두 합성 도면이다(`tests/test_route.py`, 79개). 변형 검사로 새 코드의 160가지 변형을 모두 잡는 것을 확인했다(처음에는 25가지가 통과해 검사를 보강했다. 그중 3가지는 예전부터 검사가 없던 CSV 중심선 행 검사였다).
  - 남은 것: ZWCAD에서 두 R2010 파일이 열리는지와 한글 레이어·글꼴(`gulim.ttc`) 표시(안 되면 `drawing.dxf_version`), 실제 점군. 도면의 측점 글자와 계산한 측점을 견주는 검사는 만들지 않았다(받은 도면의 글자가 선에서 3~4 m 떨어져 있어 짝짓기가 짐작이 된다).
- 실측 횡단 대조(`measured.file`, 2026-12-04): GPS 측량 좌표 CSV(점명, X=북, Y=동, H)를 그대로 받아 실측점별 높이 차(점군 − 실측)와 단차 차이를 낸다(`measured_compare.csv`, `measured_steps.csv`, `measured_summary.csv`, DXF 레이어 `KPG_MEASURED`). 실측점이 꺾임선 위에 있는 것을 전제로 **좌우 면을 따로 맞춘다**(`sections.find_sides` → `height_offset` → `resolve`). 주변 점 전체에 평면 하나를 맞추는 방식은 경계석·측구에서 단차의 절반만큼 틀려서 버렸다. 단차 위의 실측점은 **점군 전체의 치우침을 먼저 추정해 뺀 뒤** 가까운 면을 고른다(실측 높이에 그냥 가까운 면을 고르면 점군이 단차의 절반 넘게 밀렸을 때 단차 비교까지 틀린다). 실측점이 놓인 면이 평면으로 안 잡히면 값을 내지 않는다(중앙값 대체 없음). `guard_m`·`radius_m`·`break_m`·`planar_m`은 실제 점군으로 조정해야 한다.
- 2026-12-04 독립 검토에서 나온 횡단 코드 결함 11건(면 고르기, 잘린 LAS 통과, 위치가 다른 실측 자료 통과, mm 반올림에 따른 측점 중복, 정수 설정값, nan, 틀 밖 점)을 고치고 검사를 추가했다. 면 고르기 규칙을 바꿀 때는 `tests/test_sections.py`의 `test_measured_does_not_report_a_neighbouring_facet`(드문 점군에서 옆 면 높이를 내지 않는지)를 기준으로 삼는다.
- `compare-sections`(2026-12-04): 점군별 `cross-sections` 실행 폴더를 `--run 이름=폴더`로 받아 한 도면(`sections_compare.dxf`)과 한 표(`compare_summary.csv` 등)로 모은다. PIX4Dmatic·ODX A·ODX B를 실측과 나란히 놓고 보는 최종 판단표다. 합성 자료와 실제 ODX 점군 2개(`high`, `ultra`)로 시험했다.
- **ODX 결과 점군은 WGS84 UTM(부산 EPSG:32652)** 이다(GCP를 UTM으로 바꿔 처리, `modules/types.py`). 현장 좌표계와 비교하려면 변환이 필요하다.
- `odx-report`(2·3단계 일부): ODX 처리 폴더에서 로그 대조, 실효 설정, 검사점 오차, 마킹 잔차, GPS 편향을 뽑는다. `--pair`로 짝 시험을 같은 기준으로 읽어, 두 처리가 `force-gps` 말고 같은 조건이고 둘 다 유효한지 대조한다. **2026-12-04 도커판 ODX 3.8.7을 직접 돌린 결과로 검증했다**(9절). 사무실 설치판과 Windows는 아직이다.
- 2026-12-04 `odx-report` 독립 검토 결함 7건을 고쳤다. 계산식(좌표 변환, 편향 환산, 부호)은 맞았고, 고친 것은 **무효인 처리를 통과시키던 빈틈**이다: (1) B인데 편향이 추정되지 않은 처리(`bias_missing`, B의 `gps_offset`은 오류), (2) ODX가 프로젝트 폴더 밖의 GCP·geo를 읽은 처리(`input_path`)와 `gcp_list.txt`와 값이 다른 점(좌표·픽셀까지 대조), (3) 이전 결과물 재사용(`outputs_reused`, 문구는 `REUSED`), (4) 무효인 짝(`pair_invalid`: 짝에도 같은 검사를 `Quiet`로 돌린다), (5) 나뉜 재구성·빠진 사진은 오류(`odx.max_lost_photos`로만 받아들임), (6) 구조가 다른 결과 파일은 추적 오류 대신 `odx_format`(`tolerant`), `log.json`을 못 읽으면 A/B를 짐작하지 않음, (7) 검사 보강. 검사를 고칠 때는 변형 검사(코드를 한 줄씩 망가뜨려 검사가 잡는지 확인)로 81가지를 모두 잡는 것을 확인했다. 새 검사를 넣을 때도 그 검사를 지우면 실패하는 시험을 함께 넣는다.
- WebODM/NodeODM은 GCP 파일을 `--gcp <작업폴더>/gcp/…` 경로로 넘기므로 지금의 `input_path` 검사에 걸린다. 사무실에서 WebODM 화면으로 실행하기로 하면(실장 답 대기) 그 구조를 받아들이도록 고친다.
- 연습용 자료: `examples/make_demo.py`가 합성 점군 2개(현장 좌표계, UTM+분류)·중심선·실측 CSV·설정을 만든다. 그 결과 DXF가 `examples/demo_output/`에 있다(ZWCAD 열기 확인용).
- `requirements-desktop.txt` 설치 후 `python -m pytest -q`로 이전 개발판의 Linux 검사 351개가 통과했다(2026-12-12, 기존 294개에 합성 검사 57개 추가). 원본 사진 4장이 없는 배포본에서는 원본 검사 1개를 건너뛴다. GitHub Actions(`.github/workflows/tests.yml`)에 Windows·Linux의 데스크톱 검사와 연습용 자료 절차를 설정했다. 2차 개발판 0.2.0은 Linux에서 전체 458개가 통과했다. 사무실 한글 Windows와 Docker Desktop 실기 확인은 아직이다.
- LAS에 기록된 좌표계는 글자가 아니라 좌표로 견준다(`sections.plane_gap`). LAS의 WKT1 표기에는 축 순서가 없어, 글자로 견주면 같은 EPSG:5187 점군(PIX4D가 낼 형식)을 다르다며 멈췄다(2026-12-04 수정).
- 기존 횡단 추출 시험에서 1억 점 LAZ를 47초, 메모리 0.5 GB로 처리한다(조각 읽기).
- 작업 브랜치: `phase1-review-fixes`. 5절 필수·권장 항목(1~7) 모두 완료(2026-12-04). 남은 것은 실제 자료 검증과 ODX 단계. 재현 검사 파일 `tests/test_probe_review.py`는 모두 정식 검사로 옮기고 지웠다.
- 2026-12-04: 실제 M4E 원본이 MPO 형식이라 모든 명령이 사진 읽기에서 실패하던 결함을 고쳤다(아래 8절).
- 실제 M4E 원본 4장으로 전체 흐름(입력 생성 → ODX A/B → 보고서 → 횡단)을 한 번 통과시켰다(9절). 이때 마킹과 측량표는 정렬 결과에서 거꾸로 만든 것이다. 실제 마킹·측량표·지오이드, Windows 실기, 사무실 ODX 설치판은 아직이다.

## 5. 바로 할 일 — 2026-12-02 검토에서 나온 수정사항

`tests/test_probe_review.py`는 **현재 코드가 잘못된 입력을 정상 종료시키는 것**을 재현한다. 각 항목을 고친 뒤, 해당 검사를 "오류로 멈춰야 통과"하도록 바꾼다.

### 필수 (A/B 본시험 입력 확정 전)

1. ✅ **완료** — **GCP와 사진 위치 교차검사 (P1)** — `gcp_writer.make_gcp`, `survey.py`
   - 구현: 설정 `crs.max_photo_distance_m`(기본 300). 오류 코드 `photo_distance`, `photo_position`. 점별 최대 거리는 `point_name_map.csv`의 `max_photo_distance_m`.
   - 문제: X·Y 열이 바뀌어도 넓은 범위 검사를 통과한다. `survey_controls`가 비어 있으면 그대로 정상 종료한다.
   - 수정: make-gcp에서 사진 XMP 위치를 읽는다(`load_photos(..., metadata=True)`). 각 GCP·검사점이 자신을 마킹한 사진들의 투영 위치에서 설정 거리(기본 예: 300 m) 안에 있는지 검사하고, 벗어나면 오류로 멈춘다.
   - 이 검사로 잡히는 것: 축 반전, 좌표계 오류, 마킹 점명과 측량점의 잘못된 대응.
2. ✅ **완료** — **위경도 출처 혼용 금지 (P2)** — `dji_meta.photo_data`, `geo_writer.make_geo`
   - 구현: `dji_meta.coordinates`가 두 성분 모두 XMP일 때만 좌표를 준다. make-geo와 make-gcp가 같이 쓴다.
   - 문제: 위도는 XMP, 경도는 EXIF처럼 출처가 섞인 좌표가 그대로 geo.txt에 들어간다.
   - 수정: make-geo는 위도와 경도가 둘 다 XMP일 때만 사용하고, 그 외에는 오류로 멈춘다. inspect-photos는 기록만 한다.

### 권장

3. ✅ **완료**(`dji_meta.check_camera`, 오류 코드 `dewarp`, `camera_mix`) — **카메라·영상 조건 혼합 검사 (P3)**: 선정 사진에서 `DewarpFlag`가 0이 아니거나, `ImageSource`·카메라 모델·영상 크기가 섞여 있으면 오류로 멈춘다.
4. ✅ **완료**(`gcp_manifest.json`, `kpg/verify_ab.py`) — **A/B 입력 동일성 자동 확인 (P4, P5)**
   - make-gcp가 마킹·측량표·선정 기록·출력 파일의 SHA-256을 담은 manifest를 남기게 한다.
   - `verify-ab` 명령을 추가해 A/B 두 프로젝트의 images 집합, gcp_list, geo 해시를 대조한다.
5. ✅ **완료**(`point_name_map.csv`의 `max_baseline_m`, `base_height_ratio`, 경고 `weak_check_geometry`) — **검사점 기하 기록**: 검사점별 관측 사진 사이의 최대 거리(촬영 기선)를 기록하고, 기준에 못 미치면 경고한다. 1번 작업 후에 하면 된다.
6. ✅ **완료**(`verify_ab.height_precheck`, 경고 `height_reference`) — **높이 기준 사전 점검(경고)**: GCP 표고와 (사진 Z − RelativeAltitude)를 비교해 수십 m 차이가 나면 경고한다. 지오이드를 두 번 빼거나 빠뜨린 경우를 ODX에 넣기 전에 잡기 위해서다.
7. ✅ **완료**(`selection.junk_hint`, README 설치 절차) — **Windows 운영 문제**
   - 처리 폴더에 `Thumbs.db`·`desktop.ini`가 생기면 폴더 대조가 실패한다. 오류 메시지에 이 가능성을 적어 준다.
   - README의 PowerShell 절차는 배포 폴더에서 실행해야 동작한다. 이 조건을 명시한다.

### ODX 단계에서 확인할 것 — `odx-report`로 구현, 2026-12-04 실제 엔진으로 검증(9절)

- ✅ **B 시험의 GPS 편향 보정**: 사진 높이에 25 m를 더해 처리하니 B의 검사점 오차는 A와 같았고 편향으로만 드러났다. 편향은 회전·축척이 섞인 변환이므로 이동 성분이 아니라 **사진 위치에서의 실제 이동량**(`shift_at_photos_m`)으로 읽는다.
- ✅ **반 픽셀 원점**: ODX의 `gcp_list.txt`는 맨 위 왼쪽 픽셀의 중심이 (0, 0)이다. 어긋남은 **검사점** 마킹 잔차 평균에만 드러난다(GCP 쪽은 번들조정이 흡수). PIX4Dmatic Export marks가 어느 기준인지는 실제 파일로 확인해야 한다.
- ✅ **입력 반영 확인**: `Updated … image positions`, `Found … usable images`가 실제 로그에 그 문구로 찍힌다.

## 6. 작업 원칙

- 원본 사진, 마킹 파일, 측량표는 읽기만 한다. 출력은 실행별 폴더에 쓴다.
- 확인되지 않은 사실(마킹 형식, 높이 종류, 지오이드 형식 등)은 추측으로 확정하지 않는다. 설정값으로 빼고, 값이 없으면 오류로 멈춘다.
- 결과를 바꿀 수 있는 문제는 경고가 아니라 오류로 처리한다.
- 수정할 때마다 `python -m pytest -q`를 통과시킨다. 새 검사는 합성 자료로 만든다.
- 실행 환경은 Windows 10/11, Python 3.11 이상이다. 경로에 한글과 공백이 들어갈 수 있다.
- 화면에 찍는 안내문에는 CP949에 있는 글자만 쓴다(`—`, `−` 금지. `tests/test_workflow.py`가 CP949 출력으로 검사한다). CSV는 `report.write_csv`로 쓴다(Excel용 BOM 포함). ODX 입력 파일에는 BOM을 넣지 않는다.

## 7. 실제 자료가 오면 할 일

1. `inspect-photos`로 확인한다: 실제 DJI 태그명(`missing_dji_tags`, `unknown_dji_tags`), AltitudeType, RtkFlag 분포, RtkStd 단위, DewarpFlag, ImageSource.
2. Export marks의 실제 형식(구분자, 머리글, 열, 정밀도)을 설정에 맞춘다. `--preview` PNG로 마킹 위치를 육안 확인한다.
3. 측량에 쓴 지오이드 모델 파일과 기준점 h·H 한 쌍으로 `grid_checks`를 채운다.
4. 필요한 자료: M4E 원본 JPG 전체(메신저를 거치지 않은 것), Export marks, GCP·검사점이 구분된 측량표, 지오이드 모델과 기준점 성과, 실측 횡단도.

## 8. 실제 M4E 원본 확인 결과 (2026-12-04, 사진 4장)

`DJI_20260305143822_0026_V.JPG` ~ `0029_V.JPG`, 2026-03-05 촬영, 부산 부근(위도 35.19, 경도 128.90).

- **파일 형식**: 본 영상 5280×3956 + 미리보기 영상이 붙은 MPO다. Pillow는 `MPO`로 식별한다. 파일 끝은 4096바이트 단위로 채워져 있다. → `dji_meta.photo_data`가 MPO를 받도록 고쳤다.
- **태그명**: `missing_dji_tags` 없음. KPG가 읽는 태그명은 실제와 일치한다. `Version="1.6"`.
- **RTK**: 4장 모두 `RtkFlag=50`, `GpsStatus="RTK"`, `SurveyingMode=1`. RtkStd는 m 단위로 보이며 수평 약 0.002~0.0025, 수직 약 0.006이다. 기본 하한 0.01 m가 실제로 적용된다.
- **높이**: `AltitudeType="RtkAlt"`. AbsoluteAltitude ≈ 89.0, RelativeAltitude ≈ 44.1이다. 이 값이 타원체고인지는 **아직 확인되지 않았다**. 태그만으로 판단하지 말고 현장 기준점(h·H)으로 확인한다.
  - 참고: 직하 촬영인데 `LRFTargetAbsAlt`(42.400)가 AbsoluteAltitude − `LRFTargetDistance`(89.038 − 42.846 = 46.192)와 약 3.8 m 다르다. 원인은 모른다.
- **영상 조건**: `DewarpFlag=0`, `ImageSource="WideCamera"`, 카메라 모델 `M4E`, Orientation 1. 짐벌 Pitch −90, Roll +180.
- **추가로 있는 태그**: `DewarpData`, `CalibratedFocalLength`, `LRFTarget*`, `UTCAtExposure`, `RtkDiffAge` 등. 지금은 진단표의 `unknown_dji_tags`에만 기록된다.

## 9. 실제 ODX 실행 확인 결과 (2026-12-04, 도커판)

클라우드 작업 환경의 도커에서 `webodm/odx:latest`(다이제스트 `sha256:f3f70cd9a0c4339eb5c52deb1e5d7e95d4988da69f92b6de3875d01067b5c949`, 버전 3.8.7)를 돌렸다. 도커 허브에 버전 꼬리표가 없으므로 다이제스트로 구분한다.

- **실행**: `docker run --rm -v <상위폴더>:/datasets webodm/odx --project-path /datasets <프로젝트> [옵션]`. 프로젝트 폴더의 `images/`, `gcp_list.txt`, `geo.txt`를 스스로 찾는다. 한글 폴더명·공백 경로 통과(Linux).
- **자료**: (가) 공개 예제 aukerman 77장(Sony, 일반 GPS). 정렬 결과의 점을 측량점으로, 그 점의 사진 투영을 마킹으로 써서 참값을 아는 GCP 6점·검사점 6점을 만들었다. (나) 저장소의 M4E 4장으로 KPG 전체 흐름(`make-geo` → `make-gcp` → `verify-ab` → ODX A/B → `odx-report --verified --pair`).
- **부호와 축**: 검사점 측량 좌표에 넣은 오차 (동 +0.30, 북 -0.20, 높이 +0.50)가 `stats.json`에 (-0.302, +0.197, -0.519)로 나왔다. 오차 = 삼각측량 위치 - 측량 위치, 동·북·상.
- **실제 파일 형식**: `config.yaml`에 A는 `bundle_use_gcp: true`·`bundle_use_gps: false`, B는 `bundle_use_gcp: true`·`bundle_compensate_gps_bias: true`. `stats.json`의 `annotated`는 `gcp_list.txt` 픽셀을 영상 크기로 나눈 값. `camera_errors.<카메라>.bias`는 A에도 있다(이동 0, 축척 1). `log.json` 단계에는 `startTime`만 있고 옵션은 89개.
- **ODX가 사진에서 직접 읽는 것**: DJI XMP의 위경도·높이·자세, 그리고 `RtkStd*`의 2배를 사진별 정확도로 쓴다. `geo.txt`를 주면 위치와 정확도가 그 값으로 바뀐다.
- **`--pc-classify`**: SMRF(지면 2) 다음에 OpenPointClass가 지면이 아닌 점만 다시 나눈다. 모델을 GitHub에서 내려받으며 실패해도 지면은 그대로다.
- **M4E 4장 점군**(고도 44 m, 한 줄): `high` 약 270점/m², `ultra` 약 1,000점/m², 점군 생성 76초 → 302초. 횡단 위치가 촬영선에서 34 m 떨어진 가장자리여서 0.4 m 단차가 0.3~0.5 m 폭으로 뭉개졌고, 같은 사진의 두 처리끼리도 지반선이 3~10 cm 달랐다. **사진 4장으로는 경계석 재현 여부를 판단할 수 없다.** 본 처리 결과가 나오면 `guard_m`·`radius_m`을 그 점군의 뭉개짐 폭에 맞춘다.
- **확인 도구**: `tools/odx_check/`(정렬 결과에서 참값을 아는 기준점·마킹·`geo.txt`를 만드는 `make_control.py`와 절차). ODX 버전이 바뀌면 이 절차로 다시 확인한다. 처리 결과물 자체는 작업 환경의 임시 폴더에 있어 남지 않는다.

## 10. 이어받을 때 알아야 할 것 (2026-12-12)

다른 세션이나 다른 AI 도구(Codex 등)로 이어갈 때를 위한 메모다. 대화 내용은 옮겨지지 않으므로, 대화에서만 정해진 것을 여기에 적는다.

- **브랜치**: `phase1-review-fixes`에 커밋하고 올린다. `main`에는 합치지 않았다. PR은 실장이 요청할 때만 만든다.
- **저장소는 공개 상태다.** 실장이 공개 여부를 정할 때까지 실제 측량 좌표, 실측 횡단, 받은 설계 도면과 거기서 나온 선형·지반선·계획 내용은 저장소에 넣지 않는다. 검사는 합성 자료로 만든다.
- **일하는 방식**(실장 지시): 웬만한 것은 묻지 않고 판단해서 진행한다. 답변과 문서는 한국어. 실장은 주로 휴대폰으로 확인하므로 DXF 결과는 그림(PNG)으로도 보여 준다. 마킹 도구는 첫 실제 비교 결과를 보기 전에는 만들지 않는다(3절).
- **실장이 사무실에서 하기로 한 것**(2026-12-09 안내, 결과 대기):
  1. `examples/demo_output/`의 DXF 3개와 `dxf_centerline/`의 `profile.dxf`·`section_sheets.dxf`(R2010, 한글 레이어)를 ZWCAD에서 열어 보기.
  2. 한글 Windows에 설치하고 README의 연습용 자료 절차 실행.
  3. PIX4Dmatic 2.3.0에서 `Export marks`와 점군(LAS/LAZ)을 한 번 내보내기.
  4. 자료: M4E 원본 JPG 전체, GCP·검사점이 구분된 측량표, 지오이드 모델과 기준점 h·H, 실측 횡단 CSV, 실제 좌표의 중심선 DXF.
- **실장이 정할 것**: 사무실 ODX를 Docker 명령으로 돌릴지 WebODM 화면으로 돌릴지(WebODM이면 4절의 `input_path` 검사를 고친다), 저장소를 비공개로 바꿀지. 개발판은 우선 Docker로 연결했다. 사무실 한글 Windows에서 `KPG.cmd` 설치와 실행, Docker 폴더 공유, 실제 처리·중단·결과 다시 열기와 내보내기를 확인한다.
- **저장소에 없는 것**: 받은 설계 도면 3장(실장 보관), 받은 선형으로 한 시험 결과, 변형 검사 스크립트(임시 폴더에서 돌렸다. 방법은 4절: 코드를 한 줄씩 망가뜨린 사본에서 검사가 실패하는지 본다).
