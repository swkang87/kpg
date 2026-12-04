from bisect import bisect_right

from pyproj import Transformer, network

from .config import InputError, choice, number, positive, required, string


class TextGrid:
    """Whitespace-separated latitude, longitude, N in degrees and metres."""
    def __init__(self, text, nodata=None):
        self.values = {}
        for line_no, line in enumerate(text.splitlines(), 1):
            line = line.partition("#")[0].strip()
            if not line:
                continue
            cells = line.split()
            if len(cells) != 3:
                raise InputError(f"격자 {line_no}행: 위도 경도 N 3열이 필요합니다")
            lat, lon, n = (float(number(v, f"격자 {line_no}행")) for v in cells)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise InputError(f"격자 {line_no}행: 도 단위 위경도 범위 오류")
            if (lat, lon) in self.values:
                raise InputError(f"격자 {line_no}행: 중복 노드 {lat}, {lon}")
            self.values[lat, lon] = None if n == nodata else n
        self.lats = sorted({lat for lat, lon in self.values})
        self.lons = sorted({lon for lat, lon in self.values})
        if min(len(self.lats), len(self.lons)) < 2 or len(self.values) != len(self.lats) * len(self.lons):
            raise InputError("격자는 누락 노드가 없는 2 × 2 이상의 직사각 격자여야 합니다")

    @staticmethod
    def interval(axis, value):
        if not axis[0] <= value <= axis[-1]:
            raise InputError(f"지오이드 격자 범위 밖: {value}")
        i = min(bisect_right(axis, value) - 1, len(axis) - 2)
        low, high = axis[i:i + 2]
        return low, high, (value - low) / (high - low)

    def at(self, lon, lat):
        south, north, v = self.interval(self.lats, lat)
        west, east, u = self.interval(self.lons, lon)
        result = 0.0
        for y, wy in ((south, 1 - v), (north, v)):
            for x, wx in ((west, 1 - u), (east, u)):
                if wx * wy:
                    sample = self.values[y, x]
                    if sample is None:
                        raise InputError(f"지오이드 결측 노드: {y}, {x}")
                    result += wx * wy * sample
        return result


class ProjGrid:
    def __init__(self, path):
        network.set_network_enabled(False)
        name = path.resolve().as_posix()
        if any(c in name for c in ',"\n\r'):
            raise InputError(f"PROJ 격자 경로에 지원하지 않는 문자가 있습니다: {name}")
        # Absolute mandatory local grid. With z=0 and multiplier=+1 the direct result is N.
        self.transformer = Transformer.from_pipeline(f'+proj=vgridshift +grids="{name}" +multiplier=1')

    def at(self, lon, lat):
        return self.transformer.transform(lon, lat, 0, errcheck=True)[2]


class Heights:
    def __init__(self, cfg, run):
        height = cfg.section("height")
        survey = cfg.section("survey")
        self.mode = choice(required(height, "mode"), ("ellipsoidal", "geoid_grid", "constant_n"), "height.mode")
        if height.get("photo_altitude_is_ellipsoidal") is not True:
            raise InputError("photo_altitude_is_ellipsoidal은 원본 확인 후 true로 지정해야 합니다")
        string(required(height, "photo_height_evidence"), "photo_height_evidence")
        if "expected_altitude_type" not in height:
            raise InputError("expected_altitude_type에 확인한 값 또는 태그 부재(null)를 명시하세요")
        self.expected = height["expected_altitude_type"]
        if self.expected is not None:
            string(self.expected, "expected_altitude_type")
            if any(k in self.expected.casefold() for k in (
                "orthometric", "relative", "pressure", "baromet", "msl", "정표고", "상대고", "기압",
            )):
                raise InputError("확인한 AltitudeType이 타원체고 전제와 충돌합니다")
        kind = "ellipsoidal" if self.mode == "ellipsoidal" else "orthometric"
        if survey.get("height_type") != kind:
            raise InputError(f"{self.mode}: survey.height_type은 {kind}이어야 합니다")
        string(required(survey, "vertical_reference"), "vertical_reference")
        self.grid = self.constant = self.nodata = self.limits = None
        if self.mode == "ellipsoidal":
            return
        limits = height.get("n_sanity_range")
        if limits is not None:
            if not isinstance(limits, list) or len(limits) != 2:
                raise InputError("n_sanity_range: [최소, 최대]가 필요합니다")
            self.limits = tuple(float(number(v, "n_sanity_range")) for v in limits)
            if self.limits[0] > self.limits[1]:
                raise InputError("n_sanity_range 최솟값이 최댓값을 넘습니다")
        if self.mode == "constant_n":
            self.constant = float(number(required(height, "constant_n_m"), "constant_n_m"))
            run.warn("test_height", "고정 지오이드고 사용. 이 결과는 시험 확인용입니다")
            return
        model = string(required(height, "geoid_model_name"), "geoid_model_name")
        if model != survey.get("geoid_model_name"):
            raise InputError("사진과 측량성과의 지오이드 모델 이름·버전이 일치해야 합니다")
        path = cfg.file("height", "geoid_grid_file")
        run.track(path)
        run.note(f"지오이드 모델 {model}  파일 {path}  SHA256={run.digest(path)}")
        if height.get("grid_nodata") is not None:
            self.nodata = float(number(height["grid_nodata"], "grid_nodata"))
        if path.suffix.lower() == ".txt":
            self.grid = TextGrid(run.read(path), self.nodata)
        elif path.suffix.lower() in (".gtx", ".tif", ".tiff"):
            if self.nodata is not None:
                raise InputError("grid_nodata는 텍스트 격자의 노드에 적용됩니다. 이진 격자는 PROJ의 내장 결측 정의를 사용하세요")
            self.grid = ProjGrid(path)
        else:
            raise InputError(f"지원하지 않는 지오이드 격자 형식: {path.suffix}")
        checks = height.get("grid_checks")
        if not isinstance(checks, list) or not checks:
            raise InputError("grid_checks에 같은 모델의 독립 조회값이 1개 이상 필요합니다")
        for control in checks:
            if not isinstance(control, dict):
                raise InputError("grid_checks 원소는 매핑이어야 합니다")
            lon, lat, expected = (float(number(required(control, k), k))
                                  for k in ("longitude", "latitude", "geoid_n_m"))
            tol = positive(required(control, "tolerance_m"), "tolerance_m")
            actual = self.undulation(lon, lat)
            run.note(f"독립 지오이드 검증 lon={lon} lat={lat} N={actual} 기준={expected} 허용={tol} m")
            if abs(actual - expected) > tol:
                raise InputError(f"지오이드 독립 조회값 불일치: 계산 {actual}, 기준 {expected} m")
            if "h_ellipsoid_m" in control or "H_orthometric_m" in control:
                h, H = (float(number(required(control, k), k)) for k in ("h_ellipsoid_m", "H_orthometric_m"))
                if abs((h - H) - actual) > tol:
                    raise InputError(f"기준점 h−H={h-H}와 모델 N={actual} m 불일치")

    def undulation(self, lon, lat):
        n = self.grid.at(lon, lat) if self.grid is not None else self.constant
        n = float(number(n, "지오이드고 N"))
        if n == self.nodata or self.limits and not self.limits[0] <= n <= self.limits[1]:
            raise InputError(f"지오이드고 N={n} m 결측 또는 현장 검증 범위 밖")
        return n

    def convert(self, row, lon, lat):
        actual = row.get("AltitudeType") or None
        if actual != self.expected:
            raise InputError(f"AltitudeType 불일치: 실제 {actual!r}, 확인 근거 {self.expected!r}")
        h = float(number(row.get("AbsoluteAltitude"), "AbsoluteAltitude"))
        if self.mode == "ellipsoidal":
            return h, None, None, h
        n = self.undulation(lon, lat)
        H = float(number(h - n, "H = h − N"))
        return h, n, H, H
