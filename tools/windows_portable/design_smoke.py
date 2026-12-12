"""한글 경로에 푼 실행판과 같은 커밋의 소스에서 동일한 합성 야장을 계산한다."""
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess
import sys


PROJECT = "examples/design/design.json"


def check_assets(repo, root):
    """격리된 프로세스가 실제로 압축에서 푼 모듈과 기준표, 서식을 읽는지 확인한다."""
    for name in ("kpg", "designcore"):
        if Path(files(name)).resolve() != root / "runtime" / name:
            raise RuntimeError(f"실행판 밖에서 모듈을 불러왔습니다. {name}")
    design = files("designcore")
    for name in ("schema/design-v1.schema.json", "resources/rules.json", "resources/workbook.json"):
        data = design.joinpath(name).read_bytes()
        if not json.loads(data) or data != (repo / "designcore" / name).read_bytes():
            raise RuntimeError(f"설계 자료가 비었거나 원본과 다릅니다. {name}")
    for name in (PROJECT, "examples/design/fieldbook.csv"):
        if (root / name).read_bytes() != (repo / name).read_bytes():
            raise RuntimeError(f"합성 설계 입력이 원본과 다릅니다. {name}")


def result(parent):
    """작업 폴더 하나와 유효한 계산 결과, 수식이 포함된 통합 문서를 확인한다."""
    from openpyxl import load_workbook

    folders = list(parent.glob("design-run-*"))
    if len(folders) != 1 or not folders[0].is_dir():
        raise RuntimeError("설계 작업 결과 폴더 수가 다릅니다.")
    folder = folders[0]
    record = json.loads((folder / "result.json").read_bytes())
    if not isinstance(record, dict) or not record.get("rows") or record.get("quantity_complete") is not True:
        raise RuntimeError("설계 계산 결과가 비었거나 수량이 미산정되었습니다.")
    book = load_workbook(folder / "earthwork.xlsx", read_only=True)
    try:
        formulas = {(sheet.title, cell.coordinate): cell.value
                    for sheet in book for row in sheet for cell in row if cell.data_type == "f"}
    finally:
        book.close()
    if not formulas:
        raise RuntimeError("토적표에 계산 수식이 없습니다.")
    return record, formulas


def compare(repo, root, work, source_python, portable_python):
    # 저장소 모듈을 우선하고 같은 wheel과 sitecustomize의 Windows DLL 검색 설정을 쓴다.
    runtime = root / "runtime"
    paths = os.pathsep.join(map(str, (repo, runtime / "packages", runtime)))
    source_env = dict(os.environ, PYTHONPATH=paths)
    packaged_env = os.environ.copy()
    packaged_env.pop("PYTHONPATH", None)
    args = ["-B", "-X", "utf8", "-m", "kpg", "design-run", "--project", PROJECT, "--output"]
    reference, actual = work / "소스 설계 결과", work / "실행판 설계 결과"
    subprocess.run([source_python, "-s", *args, reference], cwd=repo, env=source_env, check=True)
    subprocess.run([portable_python, "-I", *args, actual], cwd=root, env=packaged_env, check=True)
    if result(reference) != result(actual):
        raise RuntimeError("소스와 실행판의 설계 결과 또는 토적표 수식이 다릅니다.")
    print("소스와 실행판의 합성 설계 결과 전체 및 토적표 수식 일치")


if __name__ == "__main__":
    runtime = Path(sys.executable).resolve().parent
    if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError("외부 Python 경로를 참조합니다.")
    repo = Path(__file__).resolve().parents[2]
    root = runtime.parent
    check_assets(repo, root)
    compare(repo, root, Path.cwd(), Path(sys.argv[1]), Path(sys.executable))
