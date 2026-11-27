# -*- mode: python ; coding: utf-8 -*-
"""Cấu hình đóng gói PyInstaller Onefile cho Tool Auto Code Live CF - GoPLAY v2.0."""

import sys
from pathlib import Path

block_cipher = None

# Thư mục gốc chứa mã nguồn
src_path = str(Path('src').resolve())

a = Analysis(
    ['src/goplay_tool/main.py'],
    pathex=[src_path],
    binaries=[],
    datas=[
        ('assets/icon.ico', 'assets'),
        ('config/default_pattern.json', 'config'),
    ],
    hiddenimports=[
        'pytchat',
        'undetected_chromedriver',
        'selenium',
        'selenium.webdriver',
        'yt_dlp',
        'cv2',
        'numpy',
        'PIL',
        'pytesseract',
        'psutil',
        'pyperclip',
        'requests',
        'urllib.request',
        'json',
        'queue',
        'threading',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'pytest',
        'matplotlib',
        'scipy',
        'pandas',
        'tkinter.test',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='Tool_Code_Live_CF',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/icon.ico'],
)
