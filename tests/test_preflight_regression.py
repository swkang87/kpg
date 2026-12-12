"""검수 전용 비공개 입력은 명시적인 회귀 실행에서만 접근한다."""
import os
from pathlib import Path

import pytest

from kpg.preflight_baseline import rerun

pytestmark = pytest.mark.regression


@pytest.mark.parametrize("number", range(1, 11), ids=[f"{i:02d}" for i in range(1, 11)])
def test_private_preflight(number):
    location = os.environ.get("KPG_PREFLIGHT_PRIVATE", "").strip()
    if not location:
        pytest.skip("KPG_PREFLIGHT_PRIVATE에 등록한 비공개 프로젝트 폴더를 지정하세요")
    try:
        rerun(Path(location).absolute(), number=number, from_version=os.getenv("KPG_PREFLIGHT_FROM_VERSION"))
    except Exception as exc:
        # 비공개 원표·셀·수량 또는 경로가 공개 테스트 로그에 섞이지 않게 한다.
        failure = type(exc).__name__
    else:
        return
    pytest.fail(f"{number:02d}번 검수 실패 ({failure}). 비공개 환경에서 check를 실행하세요",
                pytrace=False)
