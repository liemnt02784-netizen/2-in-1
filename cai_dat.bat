@echo off
REM Cai app 2 in 1:  cai_dat.bat server   (tren PC)
REM                cai_dat.bat client   (tren laptop)
cd /d "%~dp0"
if /i not "%~1"=="server" if /i not "%~1"=="client" ( echo Dung: cai_dat.bat server  ^(PC^)   hoac   cai_dat.bat client  ^(laptop^) & pause & goto :eof )
echo [1/3] Cai thu vien...
python -m pip install -q -r requirements.txt || ( echo Loi cai thu vien. & pause & goto :eof )
echo [2/3] Khoa bi mat...
python kvm.py init || ( pause & goto :eof )
echo [3/3] Cai app...
python kvm_tray.pyw --install %~1
echo.
echo Xong! Bieu tuong ban phim nam o goc phai duoi man hinh (canh dong ho).
pause
