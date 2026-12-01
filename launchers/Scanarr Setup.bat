@echo off
rem Scanarr setup for Windows - double-click this file.
rem It downloads the newest setup script from GitHub, so this file never needs updating.
rem PowerShell runs it for this one time only: no administrator rights, no settings changed.
title Scanarr setup
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-windows.ps1 | iex"
echo.
pause
