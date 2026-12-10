@echo off
rem 建置免轉區相容元件（需 Visual Studio 的 C++ 工具與 Python）。產物在 compat\build\。
setlocal
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%i"
if not defined VS (echo Visual Studio C++ tools not found & exit /b 1)
call "%VS%\VC\Auxiliary\Build\vcvarsall.bat" x86 >nul || exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
rem 轉送表依建置機的系統 DLL 產生；/MT 靜態連結 CRT，玩家不必裝 VC 執行階段
python gen_proxy.py "%SystemRoot%\SysWOW64\winmm.dll" build\proxy_winmm.c || exit /b 1
python gen_proxy.py "%SystemRoot%\SysWOW64\version.dll" build\proxy_version.c || exit /b 1
rem /Brepro：可重現建置（不嵌入時間戳）；不加 /Zi、/DEBUG，所以沒有 PDB 路徑
set CF=/nologo /O2 /W4 /MT /utf-8 /Brepro
set LF=/Brepro /DEBUG:NONE
rc /nologo /fo build\galtl_locale.res src\version.rc || exit /b 1
rc /nologo /fo build\launcher.res src\launcher.rc || exit /b 1
cl %CF% /LD src\galtl_locale.c build\proxy_winmm.c /Fobuild\ /Fe:build\winmm.dll /link %LF% build\galtl_locale.res user32.lib gdi32.lib || exit /b 1
cl %CF% /LD src\galtl_locale.c build\proxy_version.c /Fobuild\ /Fe:build\version.dll /link %LF% build\galtl_locale.res user32.lib gdi32.lib || exit /b 1
cl %CF% src\launcher.c /Fobuild\ /Fe:build\galtl_launcher.exe /link %LF% build\launcher.res /SUBSYSTEM:WINDOWS user32.lib || exit /b 1
cl %CF% test\ansi_test.c /Fobuild\ /Fe:build\ansi_test.exe /link user32.lib gdi32.lib winmm.lib version.lib || exit /b 1
dumpbin /nologo /dependents build\winmm.dll
dumpbin /nologo /dependents build\winmm.dll | findstr /i "vcruntime msvcp ucrtbase api-ms-win-crt" && (echo unexpected CRT dependency & exit /b 1)
rem 確認沒有嵌入 PDB 路徑（/Brepro 自己的 REPRO 除錯項目不含路徑）
dumpbin /nologo /headers build\winmm.dll build\galtl_launcher.exe | findstr /i "pdb" && (echo unexpected PDB path & exit /b 1)
echo build ok
exit /b 0
