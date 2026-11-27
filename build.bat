@echo off
chcp 65001 > nul
title Đóng gói Tool Auto Code Live CF - GoPLAY v2.0
echo ========================================================
echo  1. Kiểm tra và cài đặt thư viện phát triển (dev)
echo ========================================================

python -m pip install --upgrade pip
if exist "requirements-dev.txt" (
    pip install -r requirements-dev.txt
) else (
    pip install -r requirements.txt
    pip install pytest pyinstaller
)

echo.
echo ========================================================
echo  2. Dọn dẹp các thư mục build cũ
echo ========================================================

if exist "dist" rmdir /s /q "dist"
if exist "build" rmdir /s /q "build"

echo.
echo ========================================================
echo  3. Thực thi đóng gói PyInstaller Onefile
echo ========================================================

pyinstaller --clean -y Tool_Code_Live_CF.spec

echo.
echo ========================================================
echo  4. Kiểm tra kết quả đóng gói
echo ========================================================

if exist "dist\Tool_Code_Live_CF.exe" (
    echo.
    echo [THÀNH CÔNG] File thực thi đã được tạo sẵn sàng:
    echo  dist\Tool_Code_Live_CF.exe
) else (
    echo.
    echo [THẤT BẠI] Không tìm thấy file dist\Tool_Code_Live_CF.exe! Vui lòng kiểm tra log lỗi bên trên.
)

echo ========================================================
pause
