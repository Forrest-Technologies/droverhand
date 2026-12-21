@echo off
setlocal
if /i "%~1"=="arm64" (set "target=amd64_arm64") else if /i "%~1"=="x64" (set "target=amd64") else exit /b 2
set "PATH=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer;%PATH%"
for /f "tokens=*" %%i in ( 'vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath' ) do set "vs=%%i"
if not defined vs exit /b 1
call "%vs%\VC\Auxiliary\Build\vcvarsall.bat" %target% || exit /b 1
"%~2" "%~dp0build.py"
