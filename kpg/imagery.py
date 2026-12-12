"""사진과 GeoTIFF의 화면 표시용 사본. 내보내기에는 항상 원래 파일을 쓴다."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QAbstractListModel, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView

from .config import InputError
from .dji_meta import photo_data


@dataclass
class Ortho:
    image: QImage
    crs: str
    width: int
    height: int
    resolution: str


def load_ortho(path: Path, limit=4096) -> Ortho:
    """타일을 축소해서 읽는다. GeoTIFF 전체를 한 번에 풀지 않는다."""
    import rasterio
    from rasterio.enums import ColorInterp, Resampling

    with rasterio.open(path) as src:
        if src.driver != "GTiff" or not src.crs or src.transform.is_identity:
            raise InputError("좌표계와 위치 정보가 있는 GeoTIFF 파일을 선택하세요")
        bands = list(src.colorinterp)
        colors = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
        if not all(channel in bands for channel in colors):
            raise InputError("RGB 컬러 정사사진을 선택하세요")
        indices = [bands.index(channel) + 1 for channel in colors]
        if ColorInterp.alpha in bands:
            indices.append(bands.index(ColorInterp.alpha) + 1)
        ratio = min(limit / max(src.width, src.height), 1)
        w, h = max(1, round(src.width * ratio)), max(1, round(src.height * ratio))
        pixels = src.read(indices, out_shape=(len(indices), h, w), resampling=Resampling.bilinear)
        if pixels.dtype == np.uint16:
            pixels = (pixels >> 8).astype(np.uint8)
        elif pixels.dtype != np.uint8:
            raise InputError("8비트 또는 16비트 RGB 정사사진을 선택하세요")
        if len(indices) == 3:
            alpha = src.dataset_mask(out_shape=(h, w))
            pixels = np.concatenate((pixels, alpha[None, :, :]))
        rgba = np.ascontiguousarray(pixels.transpose(1, 2, 0))
        image = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        unit = "도" if src.crs.is_geographic else src.crs.linear_units
        if unit in ("metre", "meter"):
            unit = "m"
        res = f"{src.res[0]:.5g} × {src.res[1]:.5g} {unit}/px"
        return Ortho(image, src.crs.to_string(), src.width, src.height, res)


def photo_preview(path, size=3200):
    # MPO의 첫 프레임과 마킹에 사용한 원본 방향을 유지한다.
    with Image.open(path) as image:
        image.draft("RGB", (size, size))
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        rgb = image.convert("RGB")
        return QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()


@dataclass
class Photo:
    path: Path
    model: str
    rtk: str
    size: str
    width: int
    height: int


def inspect_photo(path):
    row = photo_data(path)
    return Photo(path, row.get("camera_model") or "모델 미상", row.get("RtkFlag") or "",
                 f"{row['width']:,} × {row['height']:,}", row["width"], row["height"])


class PhotoList(QAbstractListModel):
    """화면에 들어온 사진의 썸네일만 만들고 최대 80개를 보관한다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.photos = []

    def replace(self, photos):
        self.beginResetModel()
        self.photos = photos
        self.thumbnail.cache_clear()
        self.endResetModel()

    def rowCount(self, parent):
        return 0 if parent.isValid() else len(self.photos)

    @staticmethod
    @lru_cache(maxsize=80)
    def thumbnail(path):
        return QPixmap.fromImage(photo_preview(path, 64))

    def data(self, index, role):
        if not index.isValid():
            return None
        photo = self.photos[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return photo.path.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{photo.path.name}\n{photo.size} px · {photo.model} · RTK {photo.rtk or '미확인'}"
        if role == Qt.ItemDataRole.DecorationRole:
            try:
                return self.thumbnail(photo.path)
            except (OSError, ValueError):
                return None
        if role == Qt.ItemDataRole.SizeHintRole:
            return QSize(140, 64)
        return None


class ImageView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#141c23"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._zoom = 1
        self.marks = []

    def display(self, image):
        self.marks.clear()
        self.scene().clear()
        if image is not None:
            item = self.scene().addPixmap(QPixmap.fromImage(image))
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            self.scene().setSceneRect(item.boundingRect())
            self.fit()

    def show_marks(self, photo, marks):
        # ODX의 (0,0)은 첫 픽셀 중심이다. 축소 미리보기의 왼쪽 위 경계 기준으로 옮긴다.
        bounds = self.sceneRect()
        for name, x, y in marks:
            color = QColor("#ffbe6c" if name.upper().startswith("CHK-") else "#58efcd")
            anchor = self.scene().addEllipse(-6, -6, 12, 12, QPen(color, 2), QColor(0, 0, 0, 100))
            anchor.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            anchor.setPos(QPointF((x + 0.5) * bounds.width() / photo.width,
                                  (y + 0.5) * bounds.height() / photo.height))
            tag = self.scene().addSimpleText(name)
            plate = self.scene().addRect(tag.boundingRect().adjusted(-4, -1, 4, 1),
                                         QPen(Qt.PenStyle.NoPen), QColor(10, 22, 28, 215))
            plate.setParentItem(anchor)
            plate.setPos(13, -10)
            tag.setParentItem(plate)
            tag.setBrush(color)
            self.marks.append(anchor)

    def toggle_marks(self, visible):
        for mark in self.marks:
            mark.setVisible(visible)

    def fit(self):
        self._zoom = 1
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor):
        target = min(100, max(0.1, self._zoom * factor))
        self.scale(target / self._zoom, target / self._zoom)
        self._zoom = target

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._zoom == 1:
            self.fit()

    def wheelEvent(self, event):
        self.zoom(1.2 ** (event.angleDelta().y() / 120))
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.fit()
        event.accept()
