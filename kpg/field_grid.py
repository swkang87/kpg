"""실행 전 점군 범위와 격자 표본 수를 보여 준다. 입력값은 사용자가 눌러야 바꾼다."""
from math import ceil, sqrt
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .config import InputError
from .desktop_widgets import button, label
from .tin_window import select
from .tin import MAX_NODES


def cloud_estimate(header, step):
    """LAS 헤더만으로 계산한 최대 절점 수와 1 cm 단위의 대안. 빈 칸은 아직 알 수 없다."""
    from .terrain import grid_layout, MAX_SIDE

    *_, width, height = grid_layout(header, step)
    if width * height <= MAX_NODES:
        return width, height, None
    # 실제 셀 수는 원점 정렬 때문에 단조 감소하지 않는다. 면적 하한부터 직접 대조한다.
    dx, dy = (header.maxs - header.mins)[:2]
    lower = sqrt(float(dx) * float(dy) / MAX_NODES)
    for cm in range(max(1, int(lower * 100), int(step * 100) + 1), 10001):
        *_, cols, rows = grid_layout(header, cm / 100)
        if min(cols, rows) >= 2 and max(cols, rows) <= MAX_SIDE and cols * rows <= MAX_NODES:
            return width, height, cm / 100
    return width, height, None


def sample_estimate(width, height, stride, valid=None):
    """tin._sample과 같이 마지막 행과 열도 포함한다. 한 칸 간격이면 실측한 유효 칸 수를 쓴다."""
    def size(n, step):
        return ceil((n - 1) / step) + 1

    def count(step):
        return size(width, step) * size(height, step)

    n = valid if valid is not None and stride == 1 else count(stride)
    if n <= MAX_NODES:
        return n, None
    return n, next((k for k in range(stride + 1, 1001) if count(k) <= MAX_NODES), None)


class GridGuide(QWidget):
    def __init__(self, command, source, values, area=None):
        super().__init__()
        self.cloud = command == "terrain"
        self.source = source
        self.linked = None
        self.area = area
        self.setting = values["resolution" if self.cloud else "stride"]
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        self.use = button("", "check", self.apply, "tool")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.info, 1)
        row.addWidget(self.use)
        self.timer = QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.refresh)
        source.textChanged.connect(self.pending)
        self.setting.textChanged.connect(self.pending)
        if area:
            for field in area.edits.values():
                field.textChanged.connect(self.pending)
        self.pending()

    def pending(self):
        self.suggestion = None
        self.use.hide()
        self.info.setText("격자 범위 확인 중...")
        self.timer.start()

    def apply(self):
        if self.suggestion is not None:
            self.setting.setText(self.suggestion)

    def region(self, src):
        area = self.area.area() if self.area else None
        return select(src.width, src.height, src.transform, area)

    def validate_area(self):
        if self.area is None or self.area.validate() is None:
            return
        if Path(self.source.text().strip()).suffix.lower() not in (".tif", ".tiff"):
            raise InputError("작업 범위는 표고 GeoTIFF에만 적용합니다.")
        import rasterio
        try:
            with rasterio.open(self.source.text().strip()) as src:
                self.region(src)
        except rasterio.errors.RasterioError as exc:
            raise InputError("지형 격자를 열 수 없습니다.") from exc

    def refresh(self):
        self.timer.stop()
        self.use.hide()
        self.suggestion = None
        self.info.setStyleSheet("")
        self.info.setToolTip("")
        path = Path(self.source.text().strip())
        if self.cloud and path.suffix.lower() not in (".las", ".laz"):
            self.info.setText("점군을 고르면 설계 삼각망의 예상 절점 수를 표시합니다.")
            return
        if not self.cloud and path.suffix.lower() not in (".tif", ".tiff"):
            self.info.clear()
            return
        valid = None
        try:
            if not path.is_file() or path.is_symlink():
                raise ValueError("원본 파일을 확인하세요.")
            if self.cloud:
                import laspy
                from .terrain import grid_layout, MAX_CELLS, MAX_SIDE
                with laspy.open(path, read_evlrs=False) as las:
                    *_, w, h = grid_layout(las.header, float(self.setting.text()))
                count = w * h
                prefix = f"격자 {w:,} × {h:,}칸   /   예상 절점 최대 {count:,}점"
                if count > MAX_CELLS or max(w, h) > MAX_SIDE:
                    self.info.setStyleSheet("color:#ffbf70;")
                    self.info.setText(f"{prefix}\n지형 모델 한도 초과 · 먼저 점군 타일 분할을 사용하세요.")
                    self.info.setToolTip(f"지형 모델 최대 {MAX_CELLS:,}칸, 한 변 {MAX_SIDE:,}칸입니다.")
                    return
            else:
                import rasterio
                stride = int(self.setting.text())
                if not 1 <= stride <= 1000:
                    raise ValueError("격자 표본 간격은 1~1,000칸입니다.")
                with rasterio.open(path) as src:
                    region = self.region(src)
                    w, h = region.width, region.height
                    whole = (w, h) == (src.width, src.height)
                if whole and self.linked and path == self.linked[0] and stride == 1:
                    valid = self.linked[1]
                count, step = sample_estimate(w, h, stride, valid)
                prefix = ("DTM 유효 절점" if valid is not None else "예상 절점 최대") + f" {count:,}점"
                prefix = f"범위 {w:,} × {h:,}칸   /   " + prefix
                if step is not None:
                    self.suggestion = str(step)
        except Exception as exc:
            self.info.setText(str(exc) if isinstance(exc, InputError) else
                              "격자 범위를 확인할 수 없습니다. 파일과 간격을 확인하세요.")
            self.info.setToolTip(str(exc))
            return

        text = f"{prefix}   /   설계 한도 {MAX_NODES:,}점"
        if not self.cloud and region.clipped:
            self.info.setStyleSheet("color:#ffbf70;")
            text += "\n범위 일부가 원본 밖입니다. 겹치는 부분만 사용합니다."
        self.info.setToolTip("빈 칸을 포함한 최대치입니다. 실제 절점 수는 지면 분류와 결측에 따라 줄어듭니다."
                             if valid is None else "지면 관측과 보간을 합한 유효 칸 수입니다.")
        if count > MAX_NODES:
            self.info.setStyleSheet("color:#ffbf70;")
            if self.cloud:
                text += "\n지면 격자를 유지하고 다음 삼각망 단계에서 작업 범위를 지정하세요."
            else:
                text += "\n작업 범위를 먼저 줄이세요. 표본 간격을 키우면 세부 지형이 줄어듭니다."
            if self.suggestion:
                self.use.setText(f"대안 {self.suggestion}칸 적용")
                self.use.show()
        self.info.setText(text)
