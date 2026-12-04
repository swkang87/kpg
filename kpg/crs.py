from pyproj import CRS, Transformer, network

from .config import InputError, number, required


def projected(value):
    crs = CRS.from_user_input(value)
    epsg = crs.to_epsg()
    if not crs.is_projected or not epsg or len(crs.axis_info) != 2 or any(
        axis.unit_conversion_factor != 1 for axis in crs.axis_info
    ):
        raise InputError("출력 CRS는 m 단위의 2차원 EPSG 투영 좌표계여야 합니다")
    return crs, f"EPSG:{epsg}"


class Plane:
    def __init__(self, cfg):
        network.set_network_enabled(False)
        group = cfg.section("crs")
        self.crs, self.header = projected(group.get("horizontal", "EPSG:5187"))
        self.transformer = Transformer.from_crs("EPSG:4326", self.crs, always_xy=True, allow_ballpark=False)
        self.bounds = None
        bounds = group.get("bounds_check")
        if bounds is not None:
            if not isinstance(bounds, dict):
                raise InputError("bounds_check는 E/N 범위 매핑이어야 합니다")
            self.bounds = [number(required(bounds, key), key) for key in ("e_min", "e_max", "n_min", "n_max")]
            if self.bounds[0] >= self.bounds[1] or self.bounds[2] >= self.bounds[3]:
                raise InputError("bounds_check 최솟값은 최댓값보다 작아야 합니다")

    def check(self, e, n):
        if self.bounds:
            e_min, e_max, n_min, n_max = self.bounds
            if not (e_min <= e <= e_max and n_min <= n <= n_max):
                raise InputError(f"현장 범위 밖: E={e}, N={n}")

    def forward(self, lon, lat):
        e, n = self.transformer.transform(lon, lat, errcheck=True)
        self.check(e, n)
        return e, n


def survey_crs(cfg, plane):
    source, _ = projected(required(cfg.section("survey"), "horizontal_crs"))
    if not source.equals(plane.crs):
        raise InputError(f"측량표 수평 CRS {source.to_string()}와 출력 {plane.header} 불일치")
