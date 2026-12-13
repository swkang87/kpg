"""북쪽이 위인 원본 격자를 보존한다. 화면에서만 같은 실제 위치를 쌍으로 읽는다."""
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

from .earthwork import _read
from .tin_mesh import check


def save_grid(folder, record, name, transform, width, height, cancel, *, data=None, source=None, tol=None):
    """표고를 m 단위 float64로 저장한다. 빈 칸과 외부 마스크는 NaN으로 통일한다."""
    rel = f"layers/{len(record['layers'])+1:02}.tif"
    target = folder/rel
    target.parent.mkdir(exist_ok=True)
    low, high = np.inf, -np.inf
    with rasterio.open(target, "w", driver="GTiff", count=1, dtype="float64", nodata=np.nan, width=width,
                       height=height, crs=f"EPSG:{record['epsg']}", transform=transform, tiled=True,
                       blockxsize=256, blockysize=256, predictor=3, compress="deflate", BIGTIFF="IF_SAFER") as dst:
        dst.set_band_unit(1, "m")
        dst.update_tags(vertical_datum=record["datum"])
        for _, window in dst.block_windows(1):
            check(cancel)
            block = (data[window.toslices()] if data is not None else
                     _read(source, Window(0, 0, width, height), window))
            valid = block[np.isfinite(block)]
            if valid.size:
                low = min(low, float(valid.min()))
                high = max(high, float(valid.max()))
            dst.write(np.where(np.isfinite(block), block, np.nan), 1, window=window)
    record["layers"].append(dict(run=name, method="지면점 평균" if data is not None else "원본 DTM",
                                 cell_m=transform.a, file=rel, west=transform.c, north=transform.f,
                                 width=width, height=height, min_m=low if np.isfinite(low) else None,
                                 max_m=high if np.isfinite(high) else None,
                                 cloud_tol_m=None if tol is None else list(map(float, tol[:2]))))


def extent(layer):
    cell = layer["cell_m"]
    w, n = layer["west"], layer["north"]
    return w, n-cell*layer["height"], w+cell*layer["width"], n


def common_extent(a, b):
    west, south, east, north = zip(extent(a), extent(b))
    w, s, e, n = max(west), max(south), min(east), min(north)
    return (w, s, e, n) if w < e and s < n else None


def indices(layer, east, north):
    """점군은 서·남 포함, 원본 DTM은 서·북 포함으로 횡단 추출과 동일하게 한다."""
    dx = layer["cell_m"]
    tol = layer["cloud_tol_m"]
    x = np.asarray(east, dtype=float)
    y = np.asarray(north, dtype=float)
    if tol is None:
        col = np.floor((x-layer["west"])/dx)
        row = np.floor((layer["north"]-y)/dx)
    else:
        col = np.floor((x+tol[0])/dx)-round(layer["west"]/dx)
        row = round(layer["north"]/dx)-1-np.floor((y+tol[1])/dx)
    return row.astype(np.int64), col.astype(np.int64)


class Grid:
    """작은 지면은 한 번 읽고 큰 지면은 화면에 필요한 블록만 읽는다."""

    def __init__(self, folder, layer):
        self.layer = layer
        self.path = Path(folder)/layer["file"]
        self.data = None

    def read(self, east, north):
        """동쪽 좌표열과 북쪽 좌표열의 직교 격자. 범위 밖은 보간하지 않는다."""
        row, col = indices(self.layer, east, north)
        h, w = self.layer["height"], self.layer["width"]
        result = np.full((len(row), len(col)), np.nan)
        i, j = np.flatnonzero((row >= 0) & (row < h)), np.flatnonzero((col >= 0) & (col < w))
        if not len(i) or not len(j):
            return result
        if self.data is None and h*w <= 4_194_304:
            with rasterio.open(self.path) as src:
                self.data = src.read(1)
        if self.data is not None:
            result[np.ix_(i, j)] = self.data[np.ix_(row[i], col[j])]
        else:
            with rasterio.open(self.path) as src:
                for ty in np.unique(row[i]//256):
                    yr = i[row[i]//256 == ty]
                    for tx in np.unique(col[j]//256):
                        xr = j[col[j]//256 == tx]
                        block = src.read(1, window=Window(int(tx)*256, int(ty)*256, 256, 256))
                        result[np.ix_(yr, xr)] = block[np.ix_(row[yr]%256, col[xr]%256)]
        return result


def difference(a, b):
    """둘째 판에서 첫 판을 뺀 값이다. 한쪽이라도 없으면 차이도 없다."""
    return np.where(np.isfinite(a) & np.isfinite(b), b-a, np.nan)


def colors(values, low, high, *, delta=False):
    """두 지형은 같은 표고 범위, 차이는 0 중심 양방향 색을 쓴다."""
    palette = ([(45, 140, 248), (224, 232, 233), (229, 87, 39)] if delta else
               [(25, 75, 110), (32, 159, 159), (147, 198, 145), (247, 219, 144), (239, 245, 234)])
    valid = np.isfinite(values)
    out = np.full((*values.shape, 3), [46, 55, 67], dtype=np.uint8)
    ticks = np.linspace(low, high, len(palette))
    for k, stops in enumerate(zip(*palette)):
        out[valid, k] = np.interp(values[valid], ticks, stops) if low < high else stops[len(stops)//2]
    return out
