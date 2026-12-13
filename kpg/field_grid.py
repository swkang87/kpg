"""실행 전 점군 범위와 격자 표본 수를 보여 준다. 입력값은 사용자가 눌러야 바꾼다."""
from math import ceil, sqrt
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .desktop_widgets import button, label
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
    def __init__(self, command, source, values, linked=None):
        super().__init__()
        self.cloud = command == "terrain"
        self.source = source
        self.linked = linked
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
        self.pending()

    def pending(self):
        self.suggestion = None
        self.use.hide()
        self.info.setText("격자 범위 확인 중...")
        self.timer.start()

    def apply(self):
        if self.suggestion is not None:
            self.setting.setText(self.suggestion)

    def refresh(self):
        self.timer.stop()
        self.use.hide()
        self.suggestion = None
        self.info.setStyleSheet("")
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
                with laspy.open(path, read_evlrs=False) as las:
                    w, h, step = cloud_estimate(las.header, float(self.setting.text()))
                count = w * h
                prefix = f"격자 {w:,} x {h:,}칸   /   예상 절점 최대 {count:,}점"
                unit = "m"
                if step is not None:
                    self.suggestion = f"{step:.2f}"
            else:
                import rasterio
                stride = int(self.setting.text())
                if not 1 <= stride <= 1000:
                    raise ValueError("격자 표본 간격은 1~1,000칸입니다.")
                with rasterio.open(path) as src:
                    w, h = src.width, src.height
                valid = self.linked[1] if self.linked and path == self.linked[0] and stride == 1 else None
                count, step = sample_estimate(w, h, stride, valid)
                prefix = ("DTM 유효 절점" if valid is not None else "예상 절점 최대") + f" {count:,}점"
                unit = "칸"
                if step is not None:
                    self.suggestion = str(step)
        except Exception as exc:
            self.info.setText("격자 범위를 확인할 수 없습니다. 파일과 간격을 확인하세요.")
            self.info.setToolTip(str(exc))
            return

        text = f"{prefix}   /   한도 {MAX_NODES:,}점"
        self.info.setToolTip("빈 칸을 포함한 최대치입니다. 실제 절점 수는 지면 분류와 결측에 따라 줄어듭니다."
                             if valid is None else "지면 관측과 보간을 합한 유효 칸 수입니다.")
        if count > MAX_NODES:
            self.info.setStyleSheet("color:#ffbf70;")
            text += "\n한도 초과 가능. " if valid is None else "\n한도 초과. "
            text += "간격을 키우면 세부 지형이 줄어듭니다." if self.suggestion else "작업 범위를 나눠 주세요."
            if self.suggestion:
                self.use.setText(f"제안 {self.suggestion} {unit} 적용")
                self.use.show()
        self.info.setText(text)
