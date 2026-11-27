@echo off
chcp 65001 > nul
title Quy trình Build Windows EXE - Tool Auto Code Live CF v2.0
echo ========================================================
echo  ĐÓNG GÓI PYINSTALLER CHO HỆ ĐIỀU HÀNH WINDOWS
echo ========================================================

cd /d "%~dp0\.."

echo.
echo [1/3] Cài đặt / cập nhật các gói phụ thuộc...
pip install -r requirements-dev.txt

echo.
echo [2/3] Dọn dẹp thư mục dist và build...
if exist "dist" rmdir /s /q "dist"
if exist "build" rmdir /s /q "build"

echo.
echo [3/3] Tiến hành biên dịch bằng PyInstaller...
pyinstaller --clean -y Tool_Code_Live_CF.spec

if exist "dist\Tool_Code_Live_CF.exe" (
    echo.
    echo ========================================================
    echo  HOÀN TẤT XUẤT SẮC! File chạy tại: dist\Tool_Code_Live_CF.exe
    echo ========================================================
) else (
    echo.
    echo ========================================================
    echo  LỖI: Quá trình đóng gói thất bại.
    echo ========================================================
    exit /b 1
)
