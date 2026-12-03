@echo off
rem Pool kiosk PC setup: allows kiosk sounds and makes the kiosk start after every reboot.
rem Double-click this file on the kiosk PC. setup-kiosk-pc.ps1 must be in the same folder.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-kiosk-pc.ps1" %*
