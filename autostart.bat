@echo off
REM Dung: autostart.bat server   (tren PC)
REM       autostart.bat client   (tren laptop)
REM       autostart.bat off      (tat tu khoi dong)
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\mini-kvm.bat"
if /i "%~1"=="off" ( del "%STARTUP%" 2>nul & echo Da tat tu khoi dong. & goto :eof )
if /i not "%~1"=="server" if /i not "%~1"=="client" ( echo Dung: autostart.bat server^|client^|off & goto :eof )
> "%STARTUP%" echo @echo off
>> "%STARTUP%" echo cd /d "%~dp0"
>> "%STARTUP%" echo start "Mini KVM" /min python kvm.py %~1
echo Da bat tu khoi dong (%~1). Tat bang: autostart.bat off
