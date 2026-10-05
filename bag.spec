# -*- mode: python ; coding: utf-8 -*-
bag_name='小娥频谱显示安装包'





dic = 'E:/xe/sound_line_2/dist/app/'

a = Analysis(
    ['bag.py'],
    pathex=[],
    binaries=[],
    datas=[((dic),'app')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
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
    name=bag_name,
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
    uac_admin=True,
    icon=f'{dic}_internal/icos/logo.ico',
)
