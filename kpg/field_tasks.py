"""현장별 조건을 분리한 실행기. 설정 파일에서는 계산 조건만 다시 쓴다."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import import_module
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import __version__
from .config import InputError


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    pattern: str = ""
    optional: bool = False


@dataclass(frozen=True)
class Option:
    label: str
    default: float | str | int | None
    minimum: float = 0
    maximum: float = 0
    choices: tuple = ()
    integer: bool = False
    local: bool = False

    @property
    def kind(self):
        if isinstance(self.default, str):
            return str
        return int if self.integer or type(self.default) is int else float

    def validate(self, value):
        if self.default is None and value is None:
            return None
        if self.kind is str:
            if (not isinstance(value, str) or not value.strip() or len(value) > 128
                    or not value.isprintable() or (self.choices and value not in dict(self.choices))):
                raise InputError(f"{self.label}을 확인하세요")
            return value.strip()
        if (type(value) not in (int, float) or self.kind is int and type(value) is not int
                or not self.minimum <= value <= self.maximum or not isfinite(value)):
            raise InputError(f"{self.label} 범위는 {self.minimum} ~ {self.maximum}입니다")
        return self.kind(value)


@dataclass(frozen=True)
class Task:
    title: str
    note: str
    module: str
    sources: tuple
    options: dict


TASKS = {
    "terrain": Task(
        "지형 모델과 등고선", "지면 분류가 있는 점군으로 DSM, DTM, 경사, 음영, 등고선과 삼각망을 만듭니다. "
        "보간 거리가 0이면 빈 곳을 채우지 않습니다.",
        "terrain", (Source("source", "점군", "LAS · LAZ (*.las *.laz)"),),
        {
            "resolution": Option("격자 간격 (m)", 0.5, 0.01, 100),
            "interval": Option("등고 간격 (m)", 1., 0.01, 100),
            "gap": Option("최대 보간 거리 (m)", 0., 0., 100),
            "ground_class": Option("지면 분류 번호", 2, 0, 255),
            "rough_limit": Option("의심 지면 기준 (m, 0은 끔)", 0.08, 0., 100),
        }),
    "cloud-tiles": Task(
        "점군 타일 분할", "미터 단위 점군을 동·북 방향의 정사각형으로 나눕니다. 각 점은 한 번만 저장합니다. "
        "점이 있는 타일만 최대 4,096개 만듭니다. 비압축 점 자료와 출력 타일이 들어갈 공간을 확보하세요.",
        "cloud_tiles", (Source("source", "점군", "LAS · LAZ (*.las *.laz)"),),
        {
            "size": Option("타일 한 변 (m)", 100., 0.1, 100000),
            "chunk": Option("한 번에 읽을 점 수", 200000, 1000, 500000),
            "encoding": Option("저장 형식", "laz", choices=(("laz", "LAZ (압축)"), ("las", "LAS"))),
        }),
    "cloud-classify": Task(
        "점군 자동 분류 후보표", "분류 0·1에서 지면, 건물, 식생, 차량, 전선 후보를 찾습니다. 외부 예측·학습표로 대조할 수 있습니다. "
        "승인표를 생략하면 검토 자료만 저장합니다. 분류를 개별 수정하려면 점군 편집 및 분류를 여세요.",
        "cloud_classify", (Source("source", "점군", "LAS · LAZ (*.las *.laz)"),
                           Source("review", "승인표 (선택)", "승인표 (*.csv)", optional=True),
                           Source("predictions", "외부 분류·학습표 (선택)", "분류표 (*.csv)", optional=True)),
        {
            "cell": Option("격자 간격 (m)", 0.5, 0.05, 5),
            "terrain_radius": Option("지면 추정 반경 (m)", 6., 0.5, 50),
            "ground_tol": Option("지면 허용차 (m)", 0.2, 0.01, 0.7),
            "building_height": Option("건물 최소 높이 (m)", 2.5, 1, 100),
            "tree_height": Option("식생 최소 높이 (m)", 2., 0.5, 100),
            "green": Option("녹색 우세 기준", 0.08, 0.01, 1),
        }),
    "photo-quality": Task(
        "사진 품질 자동 점검", "폴더 바로 아래의 JPG·JPEG를 분석합니다. 흐림과 흔들림, 노출, 중복과 유사 사진을 "
        "검토할 수 있습니다. 원본을 변경하거나 처리 대상에서 자동 제외하지 않습니다.",
        "photo_quality", (Source("source", "원본 사진 폴더"),),
        {
            "focus": Option("최소 선명도 (라플라시안 분산)", 40., 0., 1000000),
            "motion": Option("흔들림 검토 방향 비율", 5., 1.1, 1000),
            "dark": Option("최소 평균 밝기 (0~255)", 45., 0., 254),
            "bright": Option("최대 평균 밝기 (0~255)", 210., 1., 255),
            "clip": Option("암부·명부 포화 검토 비율 (%)", 20., 0.01, 100),
            "similar": Option("유사 사진 최대 해시 차이 (비트)", 6, 0, 16),
        }),
    "coverage": Task(
        "사진측량 정밀 검수", "ODX 처리 폴더에서 정렬 누락, 촬영 범위 추정과 점군 밀도를 함께 확인합니다. "
        "기준값은 재촬영 검토용이며 측량 정확도나 실제 관측 횟수를 보증하지 않습니다.",
        "coverage", (Source("source", "ODX 처리 폴더"),),
        {
            "cell": Option("검수 격자 한 변 (m)", 2., 0.1, 100),
            "min_views": Option("최소 중복 사진 수", 3, 1, 100),
            "min_density": Option("최소 점군 밀도 (점/㎡)", 20., 0, 1000000),
        }),
    "camera-audit": Task(
        "카메라 보정 검수", "ODX 처리 폴더에서 사진별 초기 위치와 정렬 위치 차이, 연결점 재투영 잔차를 확인합니다. "
        "허용값은 검토 후보 표시용으로만 사용하며 독립 검사점의 측량 정확도와 구분합니다.",
        "camera_audit", (Source("source", "ODX 처리 폴더"),),
        {
            "position": Option("위치 차이 검토 기준 (m)", None, 0.000001, 100000),
            "residual": Option("재투영 잔차 검토 기준 (px)", 2., 0.001, 10000),
        }),
    "quality-report": Task(
        "기준점과 검사점 품질보고서", "검증한 odx-report 폴더를 선택하세요. 원래 ODX 처리 폴더를 함께 지정하면 "
        "사진별 정렬과 마킹을 대조합니다. 허용 오차를 비우면 적합 여부를 판정하지 않습니다.",
        "quality", (Source("source", "검증 보고서 폴더"), Source("project", "ODX 폴더 (선택)", optional=True),
                    Source("reference", "비교표 (선택)", "외부 비교표 (*.csv)", optional=True)),
        {
            "horizontal": Option("수평 허용 오차 (m)", None, 0.000001, 100000),
            "vertical": Option("수직 허용 오차 (m)", None, 0.000001, 100000),
        }),
    "surface-edit": Task(
        "3D 지형 편집과 단면", "표고 GeoTIFF에 구역 편집과 브레이크라인을 적용하고 직선 단면을 만듭니다. "
        "편집 지시서 또는 같은 원본에 저장한 surface.json을 선택하세요. 계획고 대조에는 공통 표고 기준명이 필요합니다.",
        "surface_task", (Source("source", "원본 표고", "표고 GeoTIFF (*.tif *.tiff)"),
                         Source("plan", "편집 지시서 또는 기록", "지형 편집 (*.json)"),
                         Source("reference", "계획고 (선택)", "표고 GeoTIFF (*.tif *.tiff)", optional=True)),
        {"step": Option("단면 간격 (m, 선택)", None, 0.001, 10000)}),
    "tin": Task(
        "제약 삼각망과 절점 편집", "동·북·표고 측점 CSV 또는 표고 GeoTIFF에서 TIN을 만듭니다. "
        "브레이크라인과 절점 편집을 JSON으로 지정합니다. 미터 좌표계와 표고 기준, 최대 변 길이를 확인하세요.",
        "tin", (Source("source", "표고 측점 또는 격자", "측점 CSV 또는 지형 (*.csv *.tif *.tiff)"),
                Source("plan", "편집 지시 또는 surface.json (선택)", "편집 지시 (*.json)", optional=True),
                Source("checks", "검증용 독립 측점 (선택)", "검증점 (*.csv)", optional=True)),
        {
            "epsg": Option("미터 투영 EPSG 번호", 5187, 1, 999999, local=True),
            "datum": Option("확인한 표고 기준명", "", local=True),
            "max_edge": Option("최대 수평 변 길이 (m)", 10., .001, 100000),
            "max_slope": Option("최대 경사각 (도)", 85., .001, 90),
            "stride": Option("격자 표본 간격 (칸)", 1, 1, 1000),
            "min_e": Option("동 최소 (m)", None, -1e8, 1e8, local=True),
            "min_n": Option("북 최소 (m)", None, -1e8, 1e8, local=True),
            "max_e": Option("동 최대 (m)", None, -1e8, 1e8, local=True),
            "max_n": Option("북 최대 (m)", None, -1e8, 1e8, local=True),
            "margin": Option("작업 범위 여유 (m)", None, 0, 1e8, local=True),
        }),
    "landform": Task(
        "지형 경사와 배수 분석", "표고 격자의 경사·방향·음영과 원지형 D8 배수 방향, 누적 면적, 함몰 깊이를 봅니다. "
        "결측에 닿는 곳은 함몰 계산에서 열린 경계로 봅니다. 실제 침수나 배수시설을 예측하지 않습니다.",
        "landform", (Source("source", "표고 GeoTIFF", "표고 GeoTIFF (*.tif *.tiff)"),),
        {
            "azimuth": Option("광원 방위각 (도)", 315., 0, 360),
            "altitude": Option("광원 고도각 (도)", 45., 0, 90),
        }),
    "elevation-change": Task(
        "시기별 지형 변화", "촬영 순서대로 두 시기 또는 세 시기의 표고 격자를 비교합니다. 날짜는 쉼표로 구분하세요. "
        "이후 표고에서 이전 표고를 뺍니다. 수직 기준과 정합, 지표 상태를 먼저 확인하세요.",
        "elevation_change", (Source("source", "첫 시기 표고", "표고 GeoTIFF (*.tif *.tiff)"),
                             Source("middle", "중간 시기 표고 (선택)", "표고 GeoTIFF (*.tif *.tiff)", optional=True),
                             Source("reference", "마지막 시기 표고", "표고 GeoTIFF (*.tif *.tiff)")),
        {
            "dates": Option("촬영일 순서 (YYYY-MM-DD)", "", local=True),
            "datum": Option("확인한 공통 표고 기준", "", local=True),
            "threshold": Option("변화 검토 기준 (m)", 0.1, 0, 10000),
            "min_area": Option("표시할 최소 구역 (㎡)", 1., 0, 1e12),
        }),
    "earthwork": Task(
        "지형 간 토공량 비교", "기존 높이에서 설계 또는 이후 높이를 뺍니다. 양수는 절토, 음수는 성토입니다. "
        "양쪽의 좌표계와 격자, 수직 기준을 먼저 확인하세요. 결측은 계산에서 제외합니다.",
        "earthwork", (Source("source", "기존 표고", "표고 GeoTIFF (*.tif *.tiff)"),
                      Source("reference", "설계 · 이후 표고", "표고 GeoTIFF (*.tif *.tiff)")),
        {
            "datum": Option("확인한 공통 표고 기준", "", local=True),
            "axis": Option("측점 진행 축", "x", choices=(("x", "동쪽으로 (X)"), ("y", "북쪽으로 (Y)"))),
            "spacing": Option("횡단 간격 (m)", 5., 0.001, 100000),
        }),
    "cad-sheets": Task(
        "종횡단 도면과 실측 대조", "중심선과 점군이 지정된 cross-sections 현장 YAML을 선택하세요. "
        "비워 둔 값은 현장 YAML과 기존 도면 기본값을 따릅니다. 실측 편차는 점군에서 실측을 뺀 값입니다.",
        "cad_sheets", (Source("source", "현장 설정", "현장 설정 (*.yaml *.yml)"),),
        {
            "tolerance": Option("높이 검토 기준 (m)", None, 0.000001, 1000),
            "interval": Option("횡단 간격 (m)", None, 0.01, 10000),
            "band": Option("횡단 편측 띠 (m)", None, 0.001, 100),
            "scale": Option("횡단 축척 분모", None, 1, 100000),
            "per_sheet": Option("한 장의 단면 수", None, 1, 12, integer=True),
        }),
    "road-features": Task(
        "도로 지형지물 검토", "종횡단 도면 결과에서 경계석 상·하단, 측구 바닥, 도로 경계와 법면 꺾임점을 찾습니다. "
        "처음에는 승인표를 비워 두고, 후보를 검토한 뒤 승인한 점만 별도 성과로 만드세요.",
        "road_features", (Source("source", "종횡단 도면 결과 폴더"),
                          Source("review", "승인표 (선택)", "승인표 (*.csv)", optional=True)),
        {
            "curb": Option("경계석 최소 단차 (m)", 0.08, 0.001, 1),
            "depth": Option("측구 최소 깊이 (m)", 0.08, 0.001, 5),
            "angle": Option("최소 경사 변화 (도)", 12., 1, 85),
            "start": Option("중심에서 탐색 시작 (m)", 1., 0., 1000),
            "gap": Option("횡단 안 최대 점 간격 (m)", 0.3, 0.001, 20),
            "span": Option("측점 간 최대 연결 거리 (m)", 25., 0.01, 1000),
            "shift": Option("최대 좌우 위치 변화 (m)", 1., 0.001, 100),
        }),
    "civil-sheets": Task(
        "평면·종단·횡단 도면 세트", "검증한 종횡단 도면(cad-sheets) 결과로 도곽과 표제란을 포함한 검토용 DXF·PDF·PNG를 만듭니다. "
        "지형지물은 같은 원본에서 승인한 점만 반영합니다. 계획고를 넣을 때는 표고 기준을 확인하세요.",
        "civil_sheets", (Source("source", "종횡단 도면 결과"),
                         Source("features", "승인한 지형지물 결과 (선택)", optional=True),
                         Source("template", "도면 서식 (선택)", "도면 서식 (*.json)", optional=True),
                         Source("design", "중심선 계획고 (선택)", "계획고 (*.csv)", optional=True)), {}),
    "volume-methods": Task(
        "토공량 3방법 비교", "검증된 기존·계획 TIN 결과 폴더를 순서대로 지정하세요. "
        "공통 영역의 절토·성토를 삼각망, 격자, 평균단면으로 대조합니다. 높이차는 기존 - 계획입니다.",
        "volume_methods", (Source("source", "기존 지형 TIN 결과 폴더"),
                           Source("reference", "계획 또는 이후 TIN 결과 폴더")),
        {
            "axis": Option("측점 진행 축", "x", choices=(("x", "동쪽으로 (X)"), ("y", "북쪽으로 (Y)"))),
            "spacing": Option("단면 간격 (m)", 5., 0.001, 100000),
            "cell": Option("격자 한 변 (m)", .5, 0.001, 10000),
        }),
    "field-compare": Task(
        "두 실행 결과 비교", "같은 종류의 결과 폴더 두 개를 선택하세요. 변경 실행에서 기준 실행을 뺍니다. "
        "지형, 품질보고서, 토공량, 종횡단을 지원합니다. 검토가 필요한 항목은 별도로 표시합니다.",
        "field_compare", (Source("source", "기준 실행 폴더"), Source("reference", "변경 실행 폴더")), {}),
}


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise InputError(f"중복 설정 {key}")
        result[key] = value
    return result


# 나중에 추가한 항목이 없는 이전 설정은 기본값으로 연다.
_ADDED = {"terrain": {"rough_limit"}}


def read_preset(command, path):
    if path.stat().st_size > 64 * 1024:
        raise InputError("계산 설정 파일이 너무 큽니다")
    raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    fields = TASKS[command].options
    expected = {key for key in fields if not fields[key].local}
    if (not isinstance(raw, dict) or set(raw) != {"format", "command", "options"}
            or raw["format"] != "KPG-settings-1" or raw["command"] != command
            or not isinstance(raw["options"], dict)
            or not expected - _ADDED.get(command, set()) <= set(raw["options"]) <= expected):
        raise InputError("이 작업의 settings.json 형식과 맞지 않습니다")
    options = {key: fields[key].default for key in expected} | raw["options"]
    return {key: fields[key].validate(v) for key, v in options.items()}


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def execute(command, output, *, inputs, options, cancel=None):
    """완료 후 새 폴더로 한 번에 공개한다. 이전 결과나 입력은 수정하지 않는다."""
    from .cloud_index import hash_file

    task = TASKS[command]
    _check(cancel)
    if set(options) - task.options.keys() or set(inputs) - {s.key for s in task.sources}:
        raise InputError("작업에 없는 입력 또는 설정입니다")
    params = {key: spec.validate(options.get(key, spec.default)) for key, spec in task.options.items()}
    # 새 선택 항목을 쓰지 않으면 기존 결과와 같은 형식으로 보관한다.
    params = {k: v for k, v in params.items() if v is not None or not task.options[k].local}
    if not output:
        raise InputError("결과 폴더를 지정하세요")
    parent = Path(output).resolve()
    sources = {}
    for spec in task.sources:
        value = inputs.get(spec.key)
        if not value and spec.optional:
            continue
        if value and Path(value).is_symlink():
            raise InputError(f"{spec.label} 원본을 선택하세요. 링크는 사용할 수 없습니다")
        path = Path(value).resolve() if value else None
        if not path or not (path.is_file() if spec.pattern else path.is_dir()):
            raise InputError(f"{spec.label} 경로를 확인하세요")
        if parent.is_relative_to(path):
            raise InputError("입력 안에 작업 결과를 저장할 수 없습니다")
        sources[spec.key] = path
    files = {path for path in sources.values() if path.is_file()}
    stamps = {path: _stamp(path) for path in files}
    data = {key: {"path": str(p), "sha256": hash_file(p, cancel) if p in files else None}
            for key, p in sources.items()}
    module = import_module("." + task.module, __package__)
    now = datetime.now(timezone.utc)
    parent.mkdir(parents=True, exist_ok=True)
    name = f"{command}-{now:%Y%m%d-%H%M%S}-{uuid4().hex[:10]}"
    with TemporaryDirectory(dir=parent, prefix=".kpg-") as work:
        folder = Path(work) / "result"
        folder.mkdir()
        _check(cancel)
        stats = module.build(folder=folder, **sources, **params, cancel=cancel)
        for path, stamp in stamps.items():
            if _stamp(path) != stamp:
                raise InputError(f"계산 중 원본이 변경됐습니다. {path}")
        _save(folder / "settings.json", dict(format="KPG-settings-1", command=command,
              options={k: v for k, v in params.items() if not task.options[k].local}))
        from .evidence import seal
        seal(folder, dict(format="KPG-result-1", command=command, version=__version__,
             utc=now.isoformat(), inputs=data, options=params, summary=stats), cancel)
        _check(cancel)
        folder.rename(parent / name)
    return parent / name


def add_commands(commands):
    for name, task in TASKS.items():
        cmd = commands.add_parser(name, help=task.title, description=task.note)
        for src in task.sources:
            cmd.add_argument("--" + src.key, required=not src.optional, type=Path, help=src.label)
        cmd.add_argument("--output", required=True, type=Path, help="새 결과를 둘 상위 폴더")
        cmd.add_argument("--preset", type=Path, help="이 작업에서 저장한 settings.json")
        for key, spec in task.options.items():
            cmd.add_argument("--" + key.replace("_", "-"), type=spec.kind, default=None,
                             choices=list(dict(spec.choices)) or None, required=spec.local and spec.default is not None,
                             help=spec.label.replace("%", "%%"))


def run_command(args):
    task = TASKS[args.command]
    settings = read_preset(args.command, args.preset) if args.preset else {}
    settings.update({k: getattr(args, k) for k in task.options if getattr(args, k) is not None})
    return execute(args.command, args.output, inputs={s.key: getattr(args, s.key) for s in task.sources},
                   options=settings)
