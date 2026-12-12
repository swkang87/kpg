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


if __name__ == "__main__":
    runtime = Path(sys.executable).resolve().parent
    if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError("외부 환경을 참조합니다")
    if not any((runtime / "packages/PySide6").rglob("qwindows.dll")):
        raise RuntimeError("Qt Windows 플러그인이 없습니다")
    smoke()
