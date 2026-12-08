@echo off
setlocal
rem Run in an x64 MSVC developer prompt, with matching headers in the build directory.
cd /d "%~dp0.." || exit /b 1
set "build=relay\dist\containment"
if not "%~1"=="" set "build=%~1"
if not exist "%build%\llama.h" exit /b 1
cl /nologo /std:c++17 /W4 /O2 /MT /EHsc windows\worker.cpp /Fo:"%build%\worker.obj" /Fe:"%build%\worker.exe" /link /DEPENDENTLOADFLAG:0x800 || exit /b 1
cl /nologo /std:c++17 /W3 /O2 /MT /EHsc /I"%build%" windows\engine.cpp /Fo:"%build%\engine.obj" /Fe:"%build%\engine.exe" /link /DEPENDENTLOADFLAG:0x800 || exit /b 1
