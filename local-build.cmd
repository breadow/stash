@echo off
setlocal
cd /d "%~dp0"
call gnu.cmd fmt --check || exit /b 1
call gnu.cmd test --locked --release || exit /b 1
call gnu.cmd build --locked --release || exit /b 1
if not exist local mkdir local
copy /y target\gnu\release\stash.exe local\Stash.exe >nul || exit /b 1
start "" /wait local\Stash.exe --verify
if errorlevel 1 exit /b 1
if not exist target\verify\passed.txt exit /b 1
type target\verify\passed.txt
echo.
echo Local build ready at "%CD%\local\Stash.exe"
