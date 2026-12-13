# KPG49-v1.0 · 드론 지형과 설계 연계

[이슈 #1과 검토안 전문](https://github.com/swkang87/kpg/issues/1) · [계획서 PDF](plan.pdf) · [수식 검산표](checks.xlsx) · [합성 자료 재현](replay_49.py) · [기준판 출력](baseline.txt)

[구현 재검토 요청 · 0.49.0](https://github.com/swkang87/kpg/blob/ce70659fd0fae6d5e216e2fbb87689b79156b6ce/docs/reviews/CURRENT.md) · [구현 후 검산과 회신 위치](https://github.com/swkang87/kpg/issues/1#issuecomment-7666398371)

[Claude 재검토](https://github.com/swkang87/kpg/issues/1#issuecomment-7666734940)와 [Codex 합성 재현](../KPG50-v1.0/recheck.txt)을 대조했습니다. 저장 삼각망 복원과 구간 지문은 검증됐습니다. 구판 경고의 출력물 전달 및 관측 이력 분기 문제는 [50차 검토 반영본](../KPG50-v1.0/reviewed.pdf)에 포함했습니다. [추가 확인 의견](https://github.com/swkang87/kpg/issues/1#issuecomment-7667074112)의 재등록과 보완 영향권 조건은 [두 번째 반영본](../KPG50-v1.0/reviewed-2.pdf) 11~12쪽에서 확인할 수 있습니다.

최초 검토 기준은 [0.48.3 · 37ec424](https://github.com/swkang87/kpg/tree/37ec424269d2c931e2ad0e4809d4f9b043f81f8d)입니다. 검토 대상은 49-1~49-6의 계획입니다.

## 49-1A 구판 현상

표고가 모두 10 m인 6 × 6 격자 두 개를 만듭니다. 둘째 격자에서 위쪽 두 번째 행과 왼쪽 두 번째 열이 만나는 한 칸을 비웁니다. 간격 3칸으로 추출한 절점 CSV는 같습니다. 원본의 사용 면에서 16 ㎡만 유효하지만 절점만 다시 읽으면 25 ㎡가 됩니다.

해당 기준 코드를 설치한 환경에서 실행할 수 있는 독립 재현 파일입니다. 스크립트는 임시 폴더에 합성 입력을 만듭니다. 구판의 현상을 재현하면 마지막 검사가 통과합니다. 개선판은 16 ㎡가 유지되어야 합니다. 구현 후 결과는 위의 0.49.0 재검토 요청에 별도로 기록했습니다.
