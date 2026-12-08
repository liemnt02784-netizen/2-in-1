@echo off
REM Chuot phai -> Run as administrator. Mo cong 24800 (TCP + UDP), chi cho may trong mang LAN.
netsh advfirewall firewall delete rule name="Mini KVM" >nul 2>&1
netsh advfirewall firewall add rule name="Mini KVM" dir=in action=allow protocol=TCP localport=24800 remoteip=localsubnet profile=any
netsh advfirewall firewall add rule name="Mini KVM" dir=in action=allow protocol=UDP localport=24800 remoteip=localsubnet profile=any
echo Xong.
pause
