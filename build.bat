@echo off
chcp 65001 > nul
title Dong Goi Tool Auto Code Live CF - GoPLAY
echo ================================================
echo  1. Cai dat va cap nhat thu vien Python
echo ================================================

python -m pip install --upgrade pip
pip install pyperclip pytchat selenium requests undetected-chromedriver pyinstaller

echo.
echo ================================================
echo  2. Dong goi Ung Dung thanh file Tool_Code_Live_CF.exe
echo ================================================

if exist "dist" rmdir /s /q "dist"
if exist "build" rmdir /s /q "build"

pyinstaller --name "Tool_Code_Live_CF" --icon="icon.ico" --noconsole --onefile codecfnoAPI.py

echo.
echo ================================================
echo  HOAN THANH! File chay nam trong thu muc 'dist'
echo ================================================
pause
