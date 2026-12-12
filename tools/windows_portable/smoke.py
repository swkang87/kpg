"""배포본을 푼 임시 경로에서 실행한다. 이 검사와 합성 자료는 배포하지 않는다."""
from pathlib import Path
import runpy
import sys

import contourpy
import ezdxf
import laspy
import lazrs
import openpyxl
import pyproj
import rasterio
from scipy.spatial import cKDTree
import shapely
from PySide6.QtWidgets import QApplication

from kpg import desktop


def civil_smoke(repo):
    """합성 입력만 저장소에서 만들고 검사는 배포한 런타임과 패키지 안에서 실행한다."""
    from kpg import batch
    from kpg.evidence import verify_result

    sys.path.append(str(repo))
    try:
        from examples.civil_demo import generate
        data = generate(Path("도로 실습"))
    finally:
        sys.path.pop()
    plan = batch.load_plan(data / "도로 대기열.yaml")
    record = batch.read_batch(batch.run_batch(plan, Path("도로 결과")))
    if record["status"] != "completed":
        raise RuntimeError([v["error"] for v in record["items"] if v["status"] == "failed"])
    folders = [Path(item["result"]) for item in record["items"]]
    stats = [verify_result(folder)["summary"] for folder in folders]
    if (stats[1]["candidates"] != 129 or stats[2]["pages"] != 7
            or (folders[2] / "civil_sheets.pdf").stat().st_size < 1000
            or abs(stats[5]["tin_net"] - 197.7) > .001 or not (folders[5] / "volumes.xlsx").is_file()):
        raise RuntimeError("합성 도로 지형지물·도면·토공량 검증 실패")
    print("합성 도로 6개 작업과 도면 PDF, 토공량 XLSX 검증 성공")


def smoke():
    if rasterio.crs.CRS.from_epsg(5187).to_epsg() != 5187 or not laspy.LazBackend.detect_available():
        raise RuntimeError("좌표계 또는 LAZ 처리 구성 확인 실패")
    app = QApplication(["KPG"])
    desktop.apply_style(app)
    window = desktop.Window()
    window.show()
    app.processEvents()
    if not window.isVisible() or window.grab().isNull():
        raise RuntimeError("KPG 데스크톱 표시 실패")
    window.close()
    app.processEvents()
    demo = Path(__file__).resolve().parents[2] / "examples/quality_demo.py"
    runpy.run_path(str(demo))["generate"](Path("합성 자료"))
    civil_smoke(demo.parents[1])


if __name__ == "__main__":
    runtime = Path(sys.executable).resolve().parent
    if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError("외부 환경을 참조합니다")
    if not any((runtime / "packages/PySide6").rglob("qwindows.dll")):
        raise RuntimeError("Qt Windows 플러그인이 없습니다")
    smoke()
