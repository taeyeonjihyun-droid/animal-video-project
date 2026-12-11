@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto dependencies
echo 처음 실행할 때 전용 파이썬 환경을 만듭니다.
where py >nul 2>nul
if errorlevel 1 (
  python -m venv .venv
) else (
  py -3 -m venv .venv
)
if errorlevel 1 goto python_error

:dependencies
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 11))"
if errorlevel 1 goto python_error
"%PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto failed

:menu
echo.
echo   1. 상어와 친구들 20초 미리보기 만들기
echo   2. 내 세로 영상 합치기  ^(assets\shorts 폴더^)
echo   3. 8장면 스토리보드 점검만 하기
echo   4. 8장면 프롬프트 저장하기
echo   5. 64초 스토리보드 만들기
echo   0. 종료
choice /c 012345 /n /m "번호를 누르세요. "
if errorlevel 6 goto storyboard
if errorlevel 5 goto prompts
if errorlevel 4 goto check
if errorlevel 3 goto shorts
if errorlevel 2 goto preview
exit /b 0

:preview
"%PY%" main.py --config preview.json
goto result
:shorts
if not exist "assets\shorts" mkdir "assets\shorts"
"%PY%" main.py --shorts
goto result
:check
"%PY%" main.py --check
goto menu
:prompts
"%PY%" main.py --generate-image-prompts
goto result
:storyboard
"%PY%" main.py
:result
if errorlevel 1 goto menu
start "" "%CD%\output"
goto menu

:python_error
echo Python 3.11 이상이 필요합니다. Python 3.12 설치를 권장합니다.
:failed
echo 준비에 실패했습니다. 위 메시지와 인터넷 연결을 확인해 주세요.
pause
exit /b 1
