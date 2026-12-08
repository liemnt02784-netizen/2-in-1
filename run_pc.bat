@echo off
cd /d "%~dp0"
title Mini KVM [PC]
python kvm.py server
pause
