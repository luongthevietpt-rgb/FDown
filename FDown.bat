@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FDown
python -c "import yt_dlp, playwright" 2>nul || (
  echo [FDown] Dang cai thu vien lan dau...
  python -m pip install -r requirements.txt
)
start "" pythonw app.py
