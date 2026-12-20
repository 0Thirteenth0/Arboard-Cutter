# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
# tifffile and imagecodecs load these codecs by name according to the
# compression tags on each page. Static import analysis misses those paths.
hiddenimports = [
    'imagecodecs._shared_cython', 'imagecodecs._imcd', 'imagecodecs._png',
    'imagecodecs._zlib', 'imagecodecs._deflate', 'imagecodecs._lzma', 'imagecodecs._zstd',
    'imagecodecs._jpeg8', 'imagecodecs._jpeg2k', 'imagecodecs._jpegxl',
    'imagecodecs._jpegxr', 'imagecodecs._lerc', 'imagecodecs._webp',
]
datas += [('assets/artboard_cutter.ico', 'assets')]
datas += [('assets/icons', 'assets/icons')]
datas += [('LICENSE', '.'), ('NOTICE', '.'), ('THIRD_PARTY_NOTICES.md', '.')]
datas += [('build/licenses', 'licenses')]
tmp_ret = collect_all('pymupdf')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('PIL')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# PyInstaller's tkinterdnd2 hook selects the Windows x64 DLL and Tcl scripts.


a = Analysis(
    ['artboard_cutter_gui_advanced.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=['packaging_hooks'],
    hooksconfig={},
    runtime_hooks=['packaging_hooks/pyi_rth_tkinter.py'],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ArtboardCutter',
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
    icon='assets/artboard_cutter.ico',
    version='installer/version_info.txt',
)
