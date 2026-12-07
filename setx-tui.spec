# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['setx-tui.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['rich.align', 'rich.live', 'rich.panel', 'rich.table', 'rich.text', 'rich.segment', 'rich.style', 'rich.theme', 'rich.console', 'rich.markup'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'PIL', 'sphinx', 'docutils', 'jedi', 'parso', 'notebook', 'IPython', 'pandas', 'numpy', 'scipy', 'sklearn', 'cv2', 'torch', 'tensorflow', 'tkinter'],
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
    name='setx-tui',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
