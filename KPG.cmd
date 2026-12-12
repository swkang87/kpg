@echo off
setlocal EnableExtensions DisableDelayedExpansion
for /f "tokens=2 delims=:" %%C in ('chcp') do set "KPG_CODEPAGE=%%C"
chcp 65001 >nul
set "KPG_EXIT=1"
pushd "%~dp0" || goto :folder_error
set "PYTHONHOME="
set "PYTHONPATH="
set "KPG_PY=.venv\Scripts\python.exe"
set "KPG_CHECK=import sys; sys.exit(sys.version_info < (3, 11))"

if exist "%KPG_PY%" goto :check
set "KPG_BOOT=py -3"
%KPG_BOOT% -I -c "%KPG_CHECK%" >nul 2>&1 && goto :create
set "KPG_BOOT=python"
%KPG_BOOT% -I -c "%KPG_CHECK%" >nul 2>&1 || goto :python_error

:create
echo KPG 전용 Python 환경을 만드는 중입니다.
%KPG_BOOT% -I -m venv .venv || goto :venv_error
goto :install

:check
"%KPG_PY%" -I -c "%KPG_CHECK%" >nul 2>&1 || goto :venv_error
"%KPG_PY%" -I -m pip install --disable-pip-version-check --no-index -r requirements-desktop.txt >nul 2>&1 && goto :run

:install
echo KPG 실행에 필요한 패키지를 설치합니다. 처음에는 몇 분 걸릴 수 있습니다.
"%KPG_PY%" -I -m pip install --disable-pip-version-check -r requirements-desktop.txt || goto :install_error

:run
"%KPG_PY%" -m kpg.desktop %*
if not "%errorlevel%"=="0" goto :run_error
set "KPG_EXIT=0"
goto :done

:python_error
echo Python 3.11 이상을 설치하고 KPG.cmd를 다시 실행하세요.
goto :done

:venv_error
echo KPG 환경을 열 수 없습니다. 폴더 쓰기 권한과 Python 3.11 이상 설치 여부를 확인하세요.
echo 기존 .venv가 손상된 경우 이름을 바꾸고 다시 실행하세요.
goto :done

:install_error
echo 패키지 설치에 실패했습니다. 위 오류와 인터넷 연결을 확인한 뒤 다시 실행하세요.
goto :done

:run_error
echo KPG 실행 중 오류가 발생했습니다. 위 오류 내용을 확인하세요.

:done
popd
goto :finish

:folder_error
echo KPG 폴더를 열 수 없습니다. 압축을 풀고 KPG.cmd를 다시 실행하세요.

:finish
if not "%KPG_EXIT%"=="0" pause
if defined KPG_CODEPAGE chcp %KPG_CODEPAGE% >nul
exit /b %KPG_EXIT%
