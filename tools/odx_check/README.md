# ODX 실제 엔진 확인 도구

`odx-report`가 읽는 파일 형식과 부호를 **실제 ODX 처리 결과**로 다시 확인할 때 쓴다. ODX 버전이 바뀌었을 때(도커 이미지를 다시 받았을 때 등) 반복한다. KPG 본체나 자동 검사에는 포함되지 않는다.

원리: 사진을 한 번 정렬한 뒤, 그 결과의 점을 "측량점"으로, 그 점을 각 사진에 투영한 값을 "마킹"으로 쓴다. 참값을 아는 입력이므로 일부러 넣은 오차가 보고서에 그대로 나오는지 볼 수 있다. 여기서 나온 정확도 수치는 엔진의 성능과 관계가 없다.

```bash
# 1) 정렬만 한다. <작업폴더>/정렬/images 에 사진을 둔다.
docker run --rm -v <작업폴더>:/datasets webodm/odx --project-path /datasets 정렬 --end-with opensfm

# 2) 기준점·검사점·마킹·geo.txt를 만든다. 검사점 하나에 아는 오차를, 사진 높이에 25 m를 넣는다.
python tools/odx_check/make_control.py <작업폴더>/정렬 <작업폴더>/입력 --shift CHK-P02 0.30 -0.20 0.50 --geo-height 25

# 3) A, B 프로젝트에 같은 images 와 입력/gcp_list.txt, 입력/geo.txt 를 넣고 처리한다.
docker run --rm -v <작업폴더>:/datasets webodm/odx --project-path /datasets 시험A --end-with opensfm
docker run --rm -v <작업폴더>:/datasets webodm/odx --project-path /datasets 시험B --end-with opensfm --force-gps

# 4) 보고서. 연습 처리이므로 설정의 odx.expected_pc_quality 를 medium 으로 둔다.
python -m kpg odx-report --config 설정.yaml --project <작업폴더>/시험A --pair <작업폴더>/시험B
python -m kpg odx-report --config 설정.yaml --project <작업폴더>/시험B --pair <작업폴더>/시험A
```

A, B는 **새 폴더에서 처음부터** 돌린다. 시간을 줄이려고 정렬 폴더의 `opensfm/features` 등을 복사해 넣으면 값은 같게 나오지만 `odx-report`가 `outputs_reused` 오류를 낸다(이전 결과물을 다시 쓴 처리).

기대하는 결과(2026-12-04, ODX 3.8.7에서 확인)

- `point_errors.csv`의 `CHK-P02`가 (동 -0.30, 북 +0.20, 높이 -0.50) 부근. 나머지 검사점은 cm 이하.
- GCP 마킹 잔차 평균 0.00 px. 0이 아니면 `gcp_list.txt`의 픽셀 기준이 바뀐 것이다.
- A에 `gps_offset` 경고(상 약 -25 m), B에 `gps_bias` 경고(상 약 -25 m). B의 검사점 오차는 A와 거의 같다.
- `--pixel 0.5 0.5`를 주어 다시 만들면 검사점 마킹 잔차 평균이 음수 쪽으로 약 반 픽셀 움직인다(GCP 쪽은 거의 그대로).

`--site-crs EPSG:5187 --min-marks 3`을 주면 KPG 입력용 측량표(`survey_site.csv`)와 마킹 파일(`marks_export.csv`, 0.5 px 더한 값)도 나온다. M4E 사진으로 `make-geo` → `make-gcp` → `verify-ab` → ODX → `odx-report --verified --pair` 전체 흐름을 볼 때 쓴다.
