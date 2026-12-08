@echo off
cd /d "%~dp0"
title Mini KVM [LAPTOP]
python kvm.py client
pause
