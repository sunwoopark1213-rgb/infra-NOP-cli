@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [인프라 현장 작업 시뮬레이터] http://localhost:8501 에서 열립니다. (종료: Ctrl+C)
python -m streamlit run app.py
if errorlevel 1 (
  echo.
  echo 실행에 실패했습니다. 아래를 확인하세요:
  echo   1^) python --version  으로 Python 3 설치 확인
  echo   2^) pip install streamlit  으로 Streamlit 설치 (이미 설치되어 있으면 생략)
  pause
)
