"""정사사진의 원본 픽셀 경계에서 편집하고 내보낼 때만 지도 좌표로 바꾼다."""
from concurrent.futures import CancelledError
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import shutil
import tempfile

import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer
import rasterio
from rasterio.enums import ColorInterp, MaskFlags
from rasterio.windows import Window
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.geometry.polygon import orient

from . import report
from .config import InputError, layer_name
from .crs import projected


MAX_FEATURES = 5000
MAX_VERTICES = 100_000
MAX_RECORD_BYTES = 16 * 1024**2
KINDS = {"point": "점", "line": "선", "polygon": "면"}
RGB = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
PIXEL = tuple[float, float]
CROP = tuple[int, int, int, int]


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("정사사진 작업을 중단했습니다")


def _files(src):
    return tuple(sorted(Path(f).resolve() for f in src.files))


def _stamps(files):
    return tuple((s.st_size, s.st_mtime_ns, s.st_ino, s.st_ctime_ns) for s in (p.stat() for p in files))


def _hash(path, cancel):
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4194304), b""):
            _check(cancel)
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Source:
    path: Path
    crs: str
    transform: rasterio.Affine
    width: int
    height: int
    files: tuple[Path, ...]
    stamps: tuple
    hashes: tuple[str, ...]

    @classmethod
    def open(cls, path: Path, cancel=None):
        path = Path(path).resolve()
        _check(cancel)
        with rasterio.open(path) as src:
            if src.driver != "GTiff" or src.crs is None or src.gcps[0] or src.rpcs:
                raise InputError("평면 좌표계와 아핀 변환이 있는 정사사진 GeoTIFF가 필요합니다")
            transform = src.transform
            if (transform.is_identity or transform.is_degenerate or not all(map(isfinite, transform))
                    or not isfinite(transform.determinant)):
                raise InputError("정사사진 위치와 해상도를 확인하세요")
            _, crs = projected(src.crs)
            if (src.colorinterp not in (RGB, RGB + (ColorInterp.alpha,)) or len(set(src.dtypes)) != 1
                    or src.dtypes[0] not in ("uint8", "uint16")):
                raise InputError("8비트 또는 16비트 RGB 또는 RGBA 정사사진이 필요합니다")
            if any(w*h*src.count*np.dtype(src.dtypes[0]).itemsize > 256 * 1024**2
                   for h, w in src.block_shapes):
                raise InputError("원본 내부 블록이 256 MiB를 넘습니다. 타일 GeoTIFF로 변환하세요")
            files = _files(src)
            stamps = _stamps(files)
            hashes = tuple(_hash(p, cancel) for p in files)
            result = cls(path, crs, transform, src.width, src.height, files, stamps, hashes)
            result.check(src)
            return result

    @property
    def bounds(self) -> CROP:
        return 0, 0, self.width, self.height

    def xy(self, pixel: PIXEL):
        x, y = pixel
        tr = self.transform
        return tr.a*x + tr.b*y + tr.c, tr.d*x + tr.e*y + tr.f

    def check(self, src):
        if _files(src) != self.files or self.stamps != _stamps(self.files):
            raise InputError("정사사진 또는 부속 파일이 변경됐습니다. 원본을 다시 여세요")

    def identity(self):
        return dict(sha256=list(self.hashes), crs=self.crs, transform=list(self.transform),
                    width=self.width, height=self.height)


def _number(value):
    return type(value) in (int, float) and -1e12 < value < 1e12


@dataclass(frozen=True)
class Feature:
    kind: str
    layer: str
    vertices: tuple[PIXEL, ...]

    def __post_init__(self):
        if not isinstance(self.kind, str) or self.kind not in KINDS:
            raise InputError("도형 종류를 확인하세요")
        if (not isinstance(self.layer, str) or not self.layer.isprintable()
                or self.layer.startswith(("+", "-", "@")) or self.layer.casefold() in ("0", "defpoints")):
            raise InputError("레이어 이름을 확인하세요")
        layer_name(self.layer, "레이어")
        if (not isinstance(self.vertices, tuple) or len(self.vertices) > MAX_VERTICES
                or not all(isinstance(p, tuple) and len(p) == 2 and all(map(_number, p)) for p in self.vertices)):
            raise InputError("꼭짓점 좌표를 확인하세요")
        n = len(self.vertices)
        if ((self.kind == "point" and n != 1) or (self.kind == "line" and n < 2)
                or (self.kind == "polygon" and n < 3)):
            raise InputError("점은 한 곳, 선은 두 곳 이상, 면은 세 곳 이상 찍으세요")
        if any(a == b for a, b in zip(self.vertices, self.vertices[1:])):
            raise InputError("이웃한 꼭짓점이 겹칩니다")
        if self.kind == "polygon":
            polygon = Polygon(self.vertices)
            if self.vertices[0] == self.vertices[-1] or not polygon.is_valid or polygon.area <= 0:
                raise InputError("마지막에 첫 점을 반복하지 말고 면의 겹침과 교차를 확인하세요")

    def geometry(self, source):
        xy = [source.xy(v) for v in self.vertices]
        if self.kind == "point":
            return Point(xy[0])
        return Polygon(xy) if self.kind == "polygon" else LineString(xy)


@dataclass(frozen=True)
class State:
    crop: CROP | None = None
    brightness: int = 0
    contrast: int = 100
    features: tuple[Feature, ...] = ()

    def validate(self, source):
        if (type(self.brightness) is not int or not -100 <= self.brightness <= 100
                or type(self.contrast) is not int or not 1 <= self.contrast <= 300):
            raise InputError("밝기(-100~100)와 대비(1~300)를 확인하세요")
        bounds = source.bounds if self.crop is None else self.crop
        if not isinstance(bounds, tuple) or len(bounds) != 4 or any(type(i) is not int for i in bounds):
            raise InputError("자르기 범위를 확인하세요")
        l, t, r, b = bounds
        if not 0 <= l < r <= source.width or not 0 <= t < b <= source.height:
            raise InputError("사진 안에서 한 픽셀 이상 선택하세요")
        if (not isinstance(self.features, tuple) or len(self.features) > MAX_FEATURES
                or not all(isinstance(f, Feature) for f in self.features)
                or sum(len(f.vertices) for f in self.features) > MAX_VERTICES):
            raise InputError("도형은 5,000개, 전체 꼭짓점은 100,000개까지 사용할 수 있습니다")
        names = {}
        for feature in self.features:
            if names.setdefault(feature.layer.casefold(), feature.layer) != feature.layer:
                raise InputError("대소문자만 다른 레이어는 CAD에서 구분할 수 없습니다")
            if not all(l <= x <= r and t <= y <= b for x, y in feature.vertices):
                raise InputError("영역 밖에 도형이 있습니다. 자르기 범위를 늘리거나 도형을 수정하세요")
        return self


def load(source: Source, path: Path) -> State:
    """편집 기록은 원본 경로를 지시할 수 없다. 사용자가 연 정사사진과 대조한다."""
    def fields(items):
        result = dict(items)
        if len(result) != len(items):
            raise InputError("편집 기록에 중복 항목이 있습니다")
        return result

    if path.stat().st_size > MAX_RECORD_BYTES:
        raise InputError("정사사진 편집 기록이 16 MiB를 넘습니다")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=fields)
        if set(data) != {"format", "source", "state"} or data["format"] != "KPG-ORTHO-1":
            raise InputError("정사사진 편집 기록의 버전을 확인하세요")
        if data["source"] != source.identity():
            raise InputError("기록과 원본 정사사진이 다릅니다")
        state = data["state"]
        if (set(state) != {"brightness", "contrast", "crop", "features"}
                or state["crop"] is not None and not isinstance(state["crop"], list)
                or not isinstance(state["features"], list) or len(state["features"]) > MAX_FEATURES):
            raise InputError("정사사진 편집 조건을 확인하세요")
        features = []
        for item in state["features"]:
            if set(item) != {"kind", "layer", "vertices"} or not isinstance(item["vertices"], list):
                raise InputError("편집 기록의 도형을 확인하세요")
            features.append(Feature(item["kind"], item["layer"], tuple(map(tuple, item["vertices"]))))
        result = State(None if state["crop"] is None else tuple(state["crop"]),
                       state["brightness"], state["contrast"], tuple(features))
    except InputError:
        raise
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise InputError("정사사진 편집 기록을 읽을 수 없습니다") from exc
    with rasterio.open(source.path) as src:
        source.check(src)
    return result.validate(source)


def _window(bounds):
    l, t, r, b = bounds
    return Window(l, t, r - l, b - t)


def _tone(rgb, valid, state):
    if state.brightness or state.contrast != 100:
        peak = np.iinfo(rgb.dtype).max
        values = (rgb.astype(np.float32) - peak/2) * (state.contrast/100)
        values += peak*(0.5 + state.brightness/100)
        np.copyto(rgb, np.rint(np.clip(values, 0, peak)), where=valid, casting="unsafe")


def preview(source, state, bounds, limit=2048):
    """현재 보이는 원본 창만 읽는다. 전체 영상의 축소판을 확대하지 않는다."""
    with rasterio.open(source.path) as src:
        source.check(src)
        window = _window(bounds)
        ratio = min(1, limit / max(window.width, window.height))
        w = max(1, round(window.width * ratio))
        h = max(1, round(window.height * ratio))
        bands = src.read(window=window, out_shape=(src.count, h, w))
        valid = src.dataset_mask(window=window, out_shape=(h, w))
        _tone(bands[:3], valid > 0, state)
        if bands.dtype == np.uint16:
            bands = (bands >> 8).astype("uint8")
        if src.count == 4:
            valid = np.minimum(valid, bands[3])
        return np.ascontiguousarray(np.vstack((bands[:3], valid[None])).transpose(1, 2, 0))


def _write_image(source, state, path, cancel):
    # 불투명한 검은색 등 새로 생긴 값이 기존 NoData에 걸리지 않도록 유효영역을 따로 보존한다.
    region = _window(state.crop or source.bounds)
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(source.path) as src:
        source.check(src)
        mask = src.nodata is not None or any(MaskFlags.per_dataset in flags and MaskFlags.alpha not in flags
                                             for flags in src.mask_flag_enums)
        profile = dict(driver="GTiff", width=region.width, height=region.height, count=src.count,
                       dtype=src.dtypes[0], transform=src.window_transform(region), crs=src.crs,
                       tiled=True, blockxsize=512, blockysize=512, compress="deflate",
                       photometric="RGB", BIGTIFF="IF_SAFER")
        with rasterio.open(path, "w", **profile) as dst:
            dst.colorinterp = src.colorinterp
            if "AREA_OR_POINT" in src.tags():
                dst.update_tags(AREA_OR_POINT=src.tags()["AREA_OR_POINT"])
            for _, tile in dst.block_windows(1):
                _check(cancel)
                window = Window(tile.col_off + region.col_off, tile.row_off + region.row_off, tile.width, tile.height)
                bands = src.read(window=window)
                valid = src.dataset_mask(window=window)
                _tone(bands[:3], valid > 0, state)
                dst.write(bands, window=tile)
                if mask:
                    if ((valid != 0) & (valid != 255)).any():
                        raise InputError("부분 투명도는 RGBA 알파 밴드로 저장한 뒤 편집하세요")
                    dst.write_mask(valid, window=tile)
    with rasterio.open(path) as dst:
        if (dst.width != region.width or dst.height != region.height or dst.crs != profile["crs"]
                or dst.transform != profile["transform"] or dst.count != profile["count"]
                or dst.dtypes != (profile["dtype"],) * dst.count):
            raise InputError("편집본의 크기 또는 위치가 맞지 않습니다")


def _json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")


def _write_vectors(source, state, folder, cancel):
    import ezdxf

    drawing = ezdxf.new("R2010", units=0)
    model = drawing.modelspace()
    features = []

    def rows():
        if not state.features:
            return
        to_wgs = Transformer.from_crs(source.crs, 4326, always_xy=True, allow_ballpark=False)
        for n, feature in enumerate(state.features, 1):
            _check(cancel)
            shape = feature.geometry(source)
            layer, kind = feature.layer, feature.kind
            attrs = {"layer": layer}
            if layer not in drawing.layers:
                drawing.layers.add(layer, color=(2, 4, 3, 5, 6)[(len(drawing.layers)-2) % 5])
            coords = list(shape.exterior.coords)[:-1] if kind == "polygon" else list(shape.coords)
            if kind == "point":
                model.add_point(coords[0], dxfattribs=attrs)
            else:
                model.add_lwpolyline(coords, close=kind == "polygon", dxfattribs=attrs)
            fields = dict(id=n, layer=layer, kind=kind, length_m=shape.length if kind != "point" else None,
                          area_m2=shape.area if kind == "polygon" else None)
            lonlat = list(zip(*to_wgs.transform(*zip(*coords), errcheck=True)))
            if not all(-180 <= x <= 180 and -90 <= y <= 90 for x, y in lonlat):
                raise InputError("경위도 변환 범위를 벗어났습니다")
            if kind == "polygon":
                geometry = orient(Polygon(lonlat), sign=1.)
            else:
                geometry = Point(lonlat[0]) if kind == "point" else LineString(lonlat)
            features.append(dict(type="Feature", geometry=mapping(geometry), properties=fields))
            for k, ((x, y), (e, north)) in enumerate(zip(feature.vertices, coords), 1):
                yield dict(fields, vertex=k, pixel_x=x, pixel_y=y, easting=e, northing=north, crs=source.crs)

    report.write_csv(folder / "vertices.csv", ("id", "kind", "layer", "vertex", "pixel_x", "pixel_y",
                                                "easting", "northing", "crs", "length_m", "area_m2"), rows())
    drawing.saveas(folder / "vectors.dxf")
    _json(folder / "vectors.geojson", dict(type="FeatureCollection", features=features))


def _write_preview(source, state, folder):
    bounds = state.crop or source.bounds
    image = Image.fromarray(preview(source, state, bounds, limit=1920))
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = bounds
    xscale, yscale = image.width/(right-left), image.height/(bottom-top)
    for k, feature in enumerate(state.features, 1):
        pts = [((x-left)*xscale, (y-top)*yscale) for x, y in feature.vertices]
        color = dict(point="#ffc661", line="#6effe3", polygon="#ffe36c")[feature.kind]
        if feature.kind == "polygon":
            pts.append(pts[0])
        if len(pts) > 1:
            draw.line(pts, fill="#172331", width=5)
            draw.line(pts, fill=color, width=2)
        x, y = pts[0]
        draw.ellipse((x-4, y-4, x+4, y+4), fill=color, outline="#172331")
        draw.text((x+6, y-6), str(k), fill=color, stroke_width=2, stroke_fill="#172331")
    image.save(folder / "preview.png")


def export(source: Source, state: State, parent_folder: Path, *, cancel=None) -> Path:
    _check(cancel)
    state.validate(source)
    parent_folder.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="KPG-ortho-", dir=parent_folder))
    try:
        _write_image(source, state, folder / "edited.tif", cancel)
        _write_vectors(source, state, folder, cancel)
        _write_preview(source, state, folder)
        _json(folder / "edits.json", dict(format="KPG-ORTHO-1", source=source.identity(), state=asdict(state)))
        # 파일 크기와 구조를 실제 다시 열기 경로로 확인하고 입력 변동도 검사한다.
        if load(source, folder / "edits.json") != state:
            raise InputError("저장된 편집 기록을 다시 확인할 수 없습니다")
        _check(cancel)
    except BaseException:
        shutil.rmtree(folder)
        raise
    return folder
