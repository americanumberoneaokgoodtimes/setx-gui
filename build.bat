@echo off
setlocal

echo [*] Checking for PyInstaller...
python -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [*] PyInstaller not found. Installing...
    python -m pip install pyinstaller
    if errorlevel 1 (
        echo [!] Failed to install PyInstaller. Aborting.
        exit /b 1
    )
)

echo [*] Building setx-tui.exe ...
python -c ^
"import PyInstaller.__main__; PyInstaller.__main__.run([^
'--onefile','--console','--name','setx-tui','--noconfirm',^
'--hidden-import','rich.align',^
'--hidden-import','rich.live',^
'--hidden-import','rich.panel',^
'--hidden-import','rich.table',^
'--hidden-import','rich.text',^
'--hidden-import','rich.segment',^
'--hidden-import','rich.style',^
'--hidden-import','rich.theme',^
'--hidden-import','rich.console',^
'--hidden-import','rich.markup',^
'--exclude-module','matplotlib',^
'--exclude-module','PIL',^
'--exclude-module','sphinx',^
'--exclude-module','docutils',^
'--exclude-module','jedi',^
'--exclude-module','parso',^
'--exclude-module','notebook',^
'--exclude-module','IPython',^
'--exclude-module','pandas',^
'--exclude-module','numpy',^
'--exclude-module','scipy',^
'--exclude-module','sklearn',^
'--exclude-module','cv2',^
'--exclude-module','torch',^
'--exclude-module','tensorflow',^
'--exclude-module','tkinter',^
'setx-tui.py'])"

if errorlevel 1 (
    echo [!] Build failed.
    exit /b 1
)

echo.
echo [+] Build complete: dist\setx-tui.exe
endlocal
