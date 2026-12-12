"""임베디드 Python 전용 DLL 검색과 자식 프로세스 입출력 설정."""
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
# Qt보다 먼저 불러오는 C++ 라이브러리도 wheel에 포함된 MSVCP140.dll을 찾게 한다.
dlls = Path(__file__).resolve().parent / "packages" / "PySide6"
if os.name == "nt" and dlls.is_dir():
    dll_directory = os.add_dll_directory(str(dlls))

# 임베디드 Python은 PYTHONIOENCODING을 무시하므로 품질 PDF용 JSON 파이프를 맞춘다.
for stream in (sys.stdin, sys.stdout, sys.stderr):
    if stream is not None and not stream.isatty():
        stream.reconfigure(encoding="utf-8")
